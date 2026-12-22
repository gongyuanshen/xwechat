from ..data_source import normalize_data_source
from ..snapshot_registry import (
    SnapshotRegistryError,
    account_work,
    get_current_snapshot,
    resolve_account_database_dir,
    snapshot_generation,
)
from ..account_identity import account_identity_candidates, resolve_message_self_rowid
import asyncio
import base64
from contextlib import ExitStack, closing
import heapq
import io
from statistics import median
import csv
import html
import hashlib
import json
import re
import sqlite3
import threading
import time
import unicodedata
import uuid
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable, Collection, Iterator, Optional
from xml.etree.ElementTree import ParseError

from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, SecretStr


from ..access_control import local_only
from ..archive_checksums import file_checksums, write_file_checksums
from ..logging_config import get_logger

try:
    from pypinyin import Style, lazy_pinyin
except Exception:  # pragma: no cover - depends on optional runtime package availability
    class Style:  # type: ignore[no-redef]
        NORMAL = "normal"

    def lazy_pinyin(value: Any, *args: Any, **kwargs: Any) -> list[str]:  # type: ignore[no-redef]
        text = str(value or "")
        # Fallback without pypinyin: keep ASCII segments for deterministic sorting,
        # and place CJK/emoji under '#'. This keeps contacts API usable in minimal envs.
        return [text] if text.isascii() else []

from ..chat_helpers import (
    REPLY_SYSTEM_TYPES,
    ReplyTurns,
    _build_avatar_url,
    _decode_message_content,
    _decode_sqlite_text,
    _extract_sender_from_group_xml,
    _iter_message_db_paths,
    _load_contact_rows,
    _load_group_nickname_map_from_contact_db,
    _parse_app_message,
    _pick_avatar_url,
    _pick_display_name,
    _quote_ident,
    _resolve_account_dir,
    _resolve_msg_table_name,
    _should_keep_session,
)
from ..sqlite_diagnostics import SQLITE_HEADER, is_usable_sqlite_db, open_sqlite_readonly

from ..independent_html import export_css, protect_html_document
from ..archive_checksums import remove_file_export_artifacts
from ..export_crypto import (
    decode_export_content_key,
    encrypt_export_file_and_remove_source,
    erase_export_content_key,
)
from ..xlsx_export import build_xlsx_workbook


router = APIRouter()
logger = get_logger(__name__)


_SYSTEM_USERNAMES = {
    "filehelper",
    "fmessage",
    "floatbottle",
    "medianote",
    "newsapp",
    "qmessage",
    "qqmail",
    "tmessage",
    "brandsessionholder",
    "brandservicesessionholder",
    "notifymessage",
    "opencustomerservicemsg",
    "notification_messages",
    "userexperience_alarm",
}

_SOURCE_SCENE_LABELS = {
    1: "通过QQ号添加",
    3: "通过微信号添加",
    6: "通过手机号添加",
    10: "通过名片添加",
    14: "通过群聊添加",
    15: "通过搜索手机号添加",
    17: "通过名片分享添加",
    30: "通过扫一扫添加",
}

_COUNTRY_LABELS = {
    "AD": "安道尔",
    "AE": "阿联酋",
    "AG": "安提瓜和巴布达",
    "AU": "澳大利亚",
    "CN": "中国大陆",
    "CX": "圣诞岛",
    "DE": "德国",
    "DZ": "阿尔及利亚",
    "EC": "厄瓜多尔",
    "EG": "埃及",
    "ER": "厄立特里亚",
    "FR": "法国",
    "GB": "英国",
    "HK": "中国香港",
    "HR": "克罗地亚",
    "IE": "爱尔兰",
    "IS": "冰岛",
    "JE": "泽西岛",
    "JP": "日本",
    "KP": "朝鲜",
    "KR": "韩国",
    "MA": "摩洛哥",
    "MO": "中国澳门",
    "MP": "北马里亚纳群岛",
    "MV": "马尔代夫",
    "MY": "马来西亚",
    "NO": "挪威",
    "RU": "俄罗斯",
    "SB": "所罗门群岛",
    "SG": "新加坡",
    "SY": "叙利亚",
    "TH": "泰国",
    "TW": "中国台湾",
    "US": "美国",
    "UK": "英国",
    "VA": "梵蒂冈",
    "WF": "瓦利斯和富图纳",
    "CA": "加拿大",
    "CH": "瑞士",
    "IT": "意大利",
    "ES": "西班牙",
    "NL": "荷兰",
}

_CN_PROVINCE_LABELS = {
    "Anhui": "安徽",
    "Beijing": "北京",
    "Chongqing": "重庆",
    "Fujian": "福建",
    "Gansu": "甘肃",
    "Guangdong": "广东",
    "Guangxi": "广西",
    "Guizhou": "贵州",
    "Hainan": "海南",
    "Hebei": "河北",
    "Heilongjiang": "黑龙江",
    "Henan": "河南",
    "Hubei": "湖北",
    "Hunan": "湖南",
    "Inner Mongolia": "内蒙古",
    "Jiangsu": "江苏",
    "Jiangxi": "江西",
    "Jilin": "吉林",
    "Liaoning": "辽宁",
    "Ningxia": "宁夏",
    "Qinghai": "青海",
    "Shaanxi": "陕西",
    "Shandong": "山东",
    "Shanghai": "上海",
    "Shanxi": "山西",
    "Sichuan": "四川",
    "Tianjin": "天津",
    "Tibet": "西藏",
    "Xinjiang": "新疆",
    "Yunnan": "云南",
    "Zhejiang": "浙江",
}

_CN_CITY_LABELS = {
    "Anqing": "安庆",
    "Baoshan": "保山",
    "Bishan": "璧山",
    "Changning": "长宁",
    "Changping": "昌平",
    "Changsha": "长沙",
    "Chaoyang": "朝阳",
    "Chengdu": "成都",
    "Chow": "崇左",
    "Dalian": "大连",
    "Daqing": "大庆",
    "Deyang": "德阳",
    "Dongguan": "东莞",
    "Foshan": "佛山",
    "Fuzhou": "福州",
    "Guangyuan": "广元",
    "Guangzhou": "广州",
    "Haikou": "海口",
    "Haidian": "海淀",
    "Hangzhou": "杭州",
    "Harbin": "哈尔滨",
    "Hefei": "合肥",
    "Heze": "菏泽",
    "Heyuan": "河源",
    "Huizhou": "惠州",
    "Huangpu": "黄浦",
    "Huzhou": "湖州",
    "Jiaxing": "嘉兴",
    "Jinan": "济南",
    "Jing": "静安",
    "Jingdezhen": "景德镇",
    "Jinzhong": "晋中",
    "Kunming": "昆明",
    "Leshan": "乐山",
    "Linyi": "临沂",
    "Lishui": "丽水",
    "Liuzhou": "柳州",
    "Longyan": "龙岩",
    "Luzhou": "泸州",
    "Meishan": "眉山",
    "Mianyang": "绵阳",
    "Minhang": "闵行",
    "Nanchang": "南昌",
    "Nanchong": "南充",
    "Nanjing": "南京",
    "Neijiang": "内江",
    "Ningbo": "宁波",
    "Ningde": "宁德",
    "Peace": "和平",
    "Po": "普陀",
    "Pudong New District": "浦东新区",
    "Qingdao": "青岛",
    "Qingpu": "青浦",
    "Quanzhou": "泉州",
    "Shapingba": "沙坪坝",
    "Shaoyang": "邵阳",
    "Shenyang": "沈阳",
    "Shenzhen": "深圳",
    "Shiyan": "十堰",
    "Songjiang": "松江",
    "Suzhou": "苏州",
    "Taiyuan": "太原",
    "Taizhou": "台州",
    "Tongzhou": "通州",
    "Urumqi": "乌鲁木齐",
    "Wenzhou": "温州",
    "Wuhan": "武汉",
    "Wuwei": "武威",
    "Wuzhou": "梧州",
    "Xiamen": "厦门",
    "Xi'an": "西安",
    "Xianning": "咸宁",
    "Xining": "西宁",
    "Xingtai": "邢台",
    "Xuchang": "许昌",
    "Xuhui": "徐汇",
    "Xuzhou": "徐州",
    "Yaan": "雅安",
    "Yangpu": "杨浦",
    "Yangquan": "阳泉",
    "Yellowstone": "黄石",
    "Yibin": "宜宾",
    "Yongchuan": "永川",
    "Yueyang": "岳阳",
    "Yulin": "玉林",
    "Yuzhong": "渝中",
    "Zhaoqing": "肇庆",
    "Zhengzhou": "郑州",
    "Zhuhai": "珠海",
}

_CN_CITY_LABELS_BY_PROVINCE = {
    ("Anhui", "Suzhou"): "宿州",
    ("Beijing", "East"): "东城",
    ("Beijing", "West"): "西城",
    ("Jiangsu", "Taizhou"): "泰州",
    ("Shanghai", "Jing"): "静安",
    ("Sichuan", "Florida"): "佛罗里达",
    ("Tianjin", "west"): "河西",
    ("Zhejiang", "Taizhou"): "台州",
}

_REGION_LOOKUP_PATH = Path(__file__).resolve().parents[1] / "resources" / "contact_region_lookup.json"


class ContactTypeFilter(BaseModel):
    friends: bool = True
    groups: bool = True
    enterprise_friends: Optional[bool] = None
    enterprise_groups: Optional[bool] = None
    officials: bool = True
    official_subscriptions: Optional[bool] = None
    official_services: Optional[bool] = None
    former_friends: bool = False
    blocked: bool = False


class ContactExportScope(BaseModel):
    account: Optional[str] = Field(None, description="账号目录名（可选，默认使用第一个）")
    source: Optional[str] = Field("auto", description="数据源：auto/decrypted 使用已解密快照")
    contact_types: ContactTypeFilter = Field(default_factory=ContactTypeFilter)
    keyword: Optional[str] = Field(None, description="关键词筛选（可选）")
    selected_usernames: Optional[list[str]] = None
    preview_id: Optional[str] = None


class ContactExportRequest(ContactExportScope):
    output_dir: str = Field(..., description="导出目录绝对路径")
    format: str = Field("json", description="导出格式：html/json/txt/excel/vcf（兼容 csv）")
    include_avatar_link: bool = Field(True, description="是否导出 avatarLink 字段")
    encrypt: bool = Field(False, description="是否使用 WEC1 加密最终导出文件")
    content_key_base64: Optional[SecretStr] = Field(
        None,
        description="WEC1 的 32 字节 Base64 内容密钥；仅 encrypt=true 时使用",
    )


class ContactBrowserExportSealRequest(BaseModel):
    file_name: str = Field(..., min_length=1, max_length=180)
    content_base64: str = Field(..., min_length=1, max_length=100_000_000)


class GroupMembersExportPreviewRequest(BaseModel):
    account: str = Field(..., description="账号目录名")
    username: str = Field(..., description="群聊 username（必须以 @chatroom 结尾）")
    source: Optional[str] = Field("auto", description="数据源：auto/decrypted 使用已解密快照")
    include_stats: bool = Field(True, description="是否统计近30天发言数")
    privacy_mode: bool = Field(False, description="是否启用隐私模式脱敏")
    include_plaintext_fields: bool = Field(False, description="是否请求明文身份字段（隐私模式下禁止）")
    fields: Optional[list[str]] = Field(None, description="可选导出字段白名单")


class GroupMembersExportRequest(GroupMembersExportPreviewRequest):
    format: str = Field("csv", description="导出格式：csv 或 json")
    preview_id: Optional[str] = Field(None, description="预览校验 ID（提供时强制校验快照与成员未变化）")
    output_dir: Optional[str] = Field(None, description="保存目录绝对路径（可选；桌面端直写并生成 SHA-256 清单）")
    response_mode: str = Field("json", description="返回模式：json（含内容与 SHA-256 清单）或 file（直接返回文件字节）")


def _normalize_text(v: Any) -> str:
    if v is None:
        return ""
    return str(v).strip()


def _to_int(v: Any) -> int:
    try:
        return int(v or 0)
    except Exception:
        return 0


def _to_optional_int(v: Any) -> Optional[int]:
    if v is None:
        return None
    if isinstance(v, bool):
        return int(v)
    if isinstance(v, int):
        return v
    s = _normalize_text(v)
    if not s:
        return None
    try:
        return int(s)
    except Exception:
        return None


def _timestamp_date_text(value: Any) -> str:
    ts = _to_int(value)
    if ts <= 0:
        return ""
    if ts > 10_000_000_000:
        ts = ts // 1000
    try:
        return datetime.fromtimestamp(ts).strftime("%Y-%m-%d")
    except Exception:
        return ""


def _normalize_contacts_source(value: Optional[str]) -> str:
    normalized = str(value or "").strip().lower()
    if normalized in {"wechat", "snapshot", "output"}:
        return "decrypted"
    return normalize_data_source(value)


def _run_contacts_read(*, source: Optional[str], read: Callable[[str], Any]) -> tuple[Any, str]:
    source_active = _normalize_contacts_source(source)
    return read(source_active), source_active


def _pick_case_insensitive_value(item: dict[str, Any], *keys: str) -> Any:
    if not isinstance(item, dict):
        return None
    for key in keys:
        if key in item:
            return item.get(key)
    lowered = {str(k).lower(): v for k, v in item.items()}
    for key in keys:
        lk = str(key).lower()
        if lk in lowered:
            return lowered.get(lk)
    return None


_PINYIN_CLEAN_RE = re.compile(r"[^a-z0-9]+")
_PINYIN_ALPHA_RE = re.compile(r"[A-Za-z]")

_BUILTIN_OFFICIAL_HELPER_USERNAMES = {
    "gh_f0a92aa7146c",  # 微信收款助手，不作为普通公众号/服务号分类展示
}

_FRIEND_EXCLUDE_USERNAMES = {"medianote", "floatbottle", "qmessage", "qqmail", "fmessage"}


def _is_enterprise_openim_username(username: str) -> bool:
    lowered = _normalize_text(username).lower()
    return "@openim" in lowered and "@kefu.openim" not in lowered


def _is_allowed_enterprise_openim_by_local_type(username: str, local_type: int) -> bool:
    return _is_enterprise_openim_username(username) and int(local_type or 0) == 5

# 多音字姓氏：pypinyin 对单字默认读音不一定是姓氏读音（例如：曾= ceng / zeng）。
# 这里在“姓名首字”场景优先采用常见姓氏读音，用于联系人列表的分组/排序。
_SURNAME_PINYIN_OVERRIDES: dict[str, str] = {
    "曾": "zeng",
    "区": "ou",
    "仇": "qiu",
    "解": "xie",
    "单": "shan",
    "查": "zha",
    "乐": "yue",
    "朴": "piao",
    "盖": "ge",
    "缪": "miao",
}


@lru_cache(maxsize=16384)
def _build_contact_pinyin_key(name: str) -> str:
    text = _normalize_text(name)
    if not text:
        return ""
    if text.isascii():
        return _PINYIN_CLEAN_RE.sub("", text.lower())

    # Keep non-CJK segments so English names can be sorted/grouped as expected.
    first = text[0]
    override = _SURNAME_PINYIN_OVERRIDES.get(first)
    if override:
        rest = text[1:]
        parts = [override]
        if rest:
            parts.extend(lazy_pinyin(rest, style=Style.NORMAL, errors="default"))
    else:
        parts = lazy_pinyin(text, style=Style.NORMAL, errors="default")
    out: list[str] = []
    for part in parts:
        cleaned = _PINYIN_CLEAN_RE.sub("", _normalize_text(part).lower())
        if cleaned:
            out.append(cleaned)
    return "".join(out)


@lru_cache(maxsize=8192)
def _first_char_pinyin_initial(first: str) -> str:
    if not first:
        return "#"
    if "A" <= first <= "Z":
        return first
    if "a" <= first <= "z":
        return first.upper()

    override = _SURNAME_PINYIN_OVERRIDES.get(first)
    if override:
        return override[0].upper()

    # For CJK, try to convert the first character to pinyin initial.
    parts = lazy_pinyin(first, style=Style.NORMAL, errors="ignore")
    if parts:
        m = _PINYIN_ALPHA_RE.search(parts[0])
        if m:
            return m.group(0).upper()

    # Emoji / digits / symbols, etc.
    return "#"


@lru_cache(maxsize=16384)
def _build_contact_pinyin_initial(name: str) -> str:
    text = _normalize_text(name)
    if not text:
        return "#"
    return _first_char_pinyin_initial(text[0])


def _build_contact_pinyin_pair(name: str) -> tuple[str, str]:
    text = _normalize_text(name)
    if not text:
        return "", "#"
    return _build_contact_pinyin_key(text), _first_char_pinyin_initial(text[0])


from ..shared_utils import decode_protobuf_varint as _shared_decode_protobuf_varint


def _decode_varint(raw: bytes, offset: int) -> tuple[Optional[int], int]:
    return _shared_decode_protobuf_varint(raw, offset, advance_to_end_on_error=True)


_PROTO_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def _decode_proto_text(raw: bytes) -> str:
    if not raw:
        return ""
    try:
        text = raw.decode("utf-8", errors="ignore")
    except Exception:
        return ""
    return _PROTO_CTRL_RE.sub("", text).strip()


def _coerce_blob_bytes(value: Any) -> bytes:
    if value is None:
        return b""
    if isinstance(value, memoryview):
        return value.tobytes()
    if isinstance(value, (bytes, bytearray)):
        return bytes(value)
    if isinstance(value, list):
        try:
            return bytes([int(x) & 0xFF for x in value])
        except Exception:
            return b""
    if isinstance(value, dict):
        for key in ("hex", "data_hex", "dataHex"):
            raw = value.get(key)
            if raw:
                return _coerce_blob_bytes(str(raw))
        for key in ("base64", "b64", "data_b64", "dataB64"):
            raw = _normalize_text(value.get(key))
            if raw:
                try:
                    return base64.b64decode(raw, validate=True)
                except Exception:
                    return b""
        return b""

    text = _normalize_text(value)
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
    try:
        return base64.b64decode(text, validate=True)
    except Exception:
        return b""


def _parse_contact_extra_buffer(extra_buffer: Any) -> dict[str, Any]:
    out = {
        "gender": 0,
        "signature": "",
        "country": "",
        "province": "",
        "city": "",
        "source_scene": None,
        "add_time": None,
        "add_time_text": "",
        "enterprise_app_id": "",
        "enterprise_wording_id": "",
    }
    if extra_buffer is None:
        return out

    raw = extra_buffer if type(extra_buffer) is bytes else _coerce_blob_bytes(extra_buffer)
    if not raw:
        return out

    decode_varint = _shared_decode_protobuf_varint
    idx = 0
    n = len(raw)
    while idx < n:
        tag, idx_next = decode_varint(raw, idx, advance_to_end_on_error=True)
        if tag is None:
            break
        idx = idx_next
        field_no = tag >> 3
        wire_type = tag & 0x7

        if wire_type == 0:
            val, idx_next = decode_varint(raw, idx, advance_to_end_on_error=True)
            if val is None:
                break
            idx = idx_next
            if field_no == 2:
                # 性别: 1=男, 2=女, 0=未知
                out["gender"] = int(val)
            elif field_no == 8:
                out["source_scene"] = int(val)
            elif field_no == 41:
                # 微信联系人资料页的“添加时间”。实测位于 extra_buffer 的 field 41。
                out["add_time"] = int(val)
                out["add_time_text"] = _timestamp_date_text(val)
            continue

        if wire_type == 2:
            size, idx_next = decode_varint(raw, idx, advance_to_end_on_error=True)
            if size is None:
                break
            idx = idx_next
            end = idx + int(size)
            if end > n:
                break
            chunk = raw[idx:end]
            idx = end

            if field_no in {4, 5, 6, 7}:
                text = _decode_proto_text(chunk)
                if field_no == 4:
                    out["signature"] = text
                elif field_no == 5:
                    out["country"] = text
                elif field_no == 6:
                    out["province"] = text
                elif field_no == 7:
                    out["city"] = text
            elif field_no == 1:
                # OpenIM extra_buffer stores the app id as field 1 and the
                # enterprise wording id as field 2. Personal contacts use a
                # different (varint) field layout, so only keep text here.
                out["enterprise_app_id"] = _decode_proto_text(chunk)
            elif field_no == 2:
                wording_id = _decode_proto_text(chunk)
                if wording_id.endswith("@im.wxwork"):
                    out["enterprise_wording_id"] = wording_id
            continue

        if wire_type == 1:
            idx += 8
            continue
        if wire_type == 5:
            idx += 4
            continue

        break

    return out


def _parse_contact_custom_info(value: Any) -> list[dict[str, Any]]:
    try:
        payload = json.loads(_normalize_text(value))
    except (TypeError, ValueError):
        return []
    if not isinstance(payload, dict) or not isinstance(payload.get("custom_info"), list):
        return []
    sections = []
    for section in payload["custom_info"]:
        if not isinstance(section, dict) or not isinstance(section.get("detail"), list):
            continue
        details = []
        for detail in section["detail"]:
            if not isinstance(detail, dict):
                continue
            text = _normalize_text(detail.get("desc"))
            if not text:
                continue
            icon = _normalize_text(detail.get("icon"))
            details.append({
                "text": text,
                "icon": icon if icon.startswith("https://wwcdn.weixin.qq.com/") else "",
            })
        if details:
            sections.append({"title": _normalize_text(section.get("title")), "details": details})
    return sections


def _load_enterprise_contact_info(
    contact_db_path: Path,
    usernames: list[str],
    *,
    conn: Optional[sqlite3.Connection] = None,
) -> dict[str, dict[str, Any]]:
    targets = sorted({u for u in usernames if _is_enterprise_openim_username(u)})
    if not targets or (conn is None and (not contact_db_path.exists())):
        return {}
    owned_conn: Optional[sqlite3.Connection] = None
    active_conn = conn
    prev_row_factory = None
    try:
        if active_conn is None:
            owned_conn = open_sqlite_readonly(contact_db_path)
            active_conn = owned_conn
        prev_row_factory = active_conn.row_factory
        active_conn.row_factory = sqlite3.Row

        def query(sql: str) -> list[dict[str, Any]]:
            return [dict(row) for row in active_conn.execute(sql).fetchall()]

        quoted = ",".join(_sql_literal(u) for u in targets)
        rows = query(
            f"SELECT username, description, extra_buffer FROM contact WHERE username IN ({quoted}) "
            f"UNION ALL SELECT username, description, extra_buffer FROM stranger WHERE username IN ({quoted})"
        )
        parsed = {}
        wording_keys = set()
        for row in rows:
            username = _normalize_text(row.get("username"))
            if username in parsed:
                continue
            extra = _parse_contact_extra_buffer(row.get("extra_buffer"))
            sections = _parse_contact_custom_info(row.get("description")) or _parse_contact_custom_info(extra["signature"])
            key = (extra["enterprise_app_id"], extra["enterprise_wording_id"])
            parsed[username] = (key, sections)
            if all(key):
                wording_keys.add(key)

        wordings = {}
        if wording_keys:
            predicates = " OR ".join(
                f"(app_id={_sql_literal(app_id)} AND wording_id={_sql_literal(wording_id)})"
                for app_id, wording_id in sorted(wording_keys)
            )
            wording_rows = query(
                "SELECT app_id, wording_id, wording FROM openim_wording "
                f"WHERE lang_id=1 AND ({predicates})"
            )
            wordings = {(str(r["app_id"]), str(r["wording_id"])): _normalize_text(r["wording"]) for r in wording_rows}

        result = {}
        for username, (key, sections) in parsed.items():
            name = wordings.get(key, "")
            for section in sections:
                for detail in section["details"]:
                    if detail["text"] == key[1]:
                        detail["text"] = name
                section["details"] = [detail for detail in section["details"] if detail["text"]]
            sections = [section for section in sections if section["details"]]
            if name or sections:
                result[username] = {"enterpriseName": name, "enterpriseInfo": sections}
        return result
    except Exception as exc:
        logger.warning("[contacts] failed to read enterprise profile: %s", exc)
        return {}
    finally:
        if owned_conn is not None:
            owned_conn.close()
        elif active_conn is not None:
            active_conn.row_factory = prev_row_factory


def _attach_enterprise_contact_info(contact: dict[str, Any], enterprise_info: Optional[dict[str, Any]]) -> None:
    if not enterprise_info:
        return
    contact.update(enterprise_info)
    if enterprise_info.get("enterpriseInfo") and _parse_contact_custom_info(contact.get("signature")):
        contact["signature"] = ""


@lru_cache(maxsize=1)
def _load_region_lookup_data() -> dict[str, Any]:
    """Load generated country/province/city lookup data.

    The resource is generated from the already-present WeFlow region data
    (`WeFlow/electron/services/contactRegionLookupData.ts`), which itself was
    built from province-city-china + pypinyin.  Keep lookup best-effort: contact
    rendering must not fail just because this optional dictionary is missing.
    """

    try:
        with _REGION_LOOKUP_PATH.open("r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict):
            return data
    except (OSError, ValueError) as exc:
        logger.warning("Failed to load contact region lookup data from %s: %s", _REGION_LOOKUP_PATH, exc)
    return {}


def _region_lookup_key(value: Any) -> str:
    text = _normalize_text(value)
    if not text:
        return ""
    folded = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^0-9a-z]+", "", folded.lower())


def _lookup_region_country_label(country: str) -> str:
    key = _region_lookup_key(country)
    if not key:
        return ""
    data = _load_region_lookup_data()
    countries = data.get("countryNameByKey")
    if isinstance(countries, dict):
        label = countries.get(key)
        if isinstance(label, str):
            label = _normalize_text(label)
            # 微信资料页里 CN 通常展示为“中国大陆”，而公开 ISO 数据集只写“中国”。
            if label == "中国":
                return "中国大陆"
            if label == "香港":
                return "中国香港"
            if label == "澳门":
                return "中国澳门"
            if label == "台湾":
                return "中国台湾"
            return label
    return ""


def _lookup_region_province_label(province: str) -> str:
    key = _region_lookup_key(province)
    if not key:
        return ""
    data = _load_region_lookup_data()
    provinces = data.get("provinceNameByKey")
    if isinstance(provinces, dict):
        label = provinces.get(key)
        if isinstance(label, str):
            return _normalize_text(label)
    return ""


def _lookup_region_province_key(province: str) -> str:
    raw = _normalize_text(province)
    if not raw:
        return ""
    data = _load_region_lookup_data()
    by_name = data.get("provinceKeyByName")
    if isinstance(by_name, dict):
        direct = by_name.get(raw)
        if isinstance(direct, str) and direct:
            return direct
        translated = _CN_PROVINCE_LABELS.get(raw)
        if translated:
            direct = by_name.get(translated)
            if isinstance(direct, str) and direct:
                return direct
    key = _region_lookup_key(raw)
    provinces = data.get("provinceNameByKey")
    if key and isinstance(provinces, dict) and key in provinces:
        return key
    return ""


def _lookup_region_city_label(province: str, city: str) -> str:
    key = _region_lookup_key(city)
    if not key:
        return ""
    data = _load_region_lookup_data()
    province_key = _lookup_region_province_key(province)
    by_province = data.get("cityNameByProvinceKey")
    if province_key and isinstance(by_province, dict):
        province_cities = by_province.get(province_key)
        if isinstance(province_cities, dict):
            label = province_cities.get(key)
            if isinstance(label, str):
                return _normalize_text(label)
    cities = data.get("cityNameByKey")
    if isinstance(cities, dict):
        label = cities.get(key)
        if isinstance(label, str):
            return _normalize_text(label)
    return ""


def _is_mainland_china_country(country: str) -> bool:
    raw = _normalize_text(country)
    if raw in {"中国", "中国大陆", "中华人民共和国"}:
        return True
    key = _region_lookup_key(raw)
    return key in {"cn", "chn", "china", "156", "zhongguo", "zhongguodalu"}


def _country_label(country: str) -> str:
    c = _normalize_text(country)
    if not c:
        return ""
    if c in {"中国", "中国大陆", "中华人民共和国"}:
        return "中国大陆"
    if c == "香港":
        return "中国香港"
    if c == "澳门":
        return "中国澳门"
    if c == "台湾":
        return "中国台湾"
    if c.upper() in _COUNTRY_LABELS:
        return _COUNTRY_LABELS[c.upper()]
    return _lookup_region_country_label(c) or c


def _region_value_label(country: str, province: str, city: str, *, level: str) -> str:
    value = _normalize_text(province if level == "province" else city)
    if not value:
        return ""

    country_code = _normalize_text(country).upper()
    if country_code == "CN" or _is_mainland_china_country(country):
        if level == "province":
            return _CN_PROVINCE_LABELS.get(value) or _lookup_region_province_label(value) or value
        contextual = _CN_CITY_LABELS_BY_PROVINCE.get((_normalize_text(province), value))
        if contextual:
            return contextual
        return _CN_CITY_LABELS.get(value) or _lookup_region_city_label(province, value) or value

    # 港澳等地区的区名也常以英文 key 存在，先覆盖本库已验证的常见值。
    contextual_global = {
        ("HK", "Wong Tai Sin"): "黄大仙",
        ("HK", "Yau Tsim Mong"): "油尖旺",
        ("MO", "Cathedral"): "大堂区",
        ("MO", "Fatima"): "花地玛堂区",
        ("CH", "Geneve"): "日内瓦",
        ("RU", "Moscow"): "莫斯科",
        ("RU", "St. Peterburg"): "圣彼得堡",
        ("US", "California"): "加利福尼亚",
        ("US", "Louisiana"): "路易斯安那",
        ("US", "Cupertino"): "库比蒂诺",
        ("US", "New Orleans"): "新奥尔良",
        ("AU", "Victoria"): "维多利亚",
        ("AU", "Melbourne"): "墨尔本",
        ("JP", "Chiba-ken"): "千叶县",
        ("JP", "Abiko-shi"): "我孙子市",
        ("MY", "Pulau Pinang"): "槟城",
        ("MY", "Butterworth"): "北海",
        ("DE", "Berlin"): "柏林",
        ("IE", "Dublin"): "都柏林",
        ("AE", "Ash Shariqah"): "沙迦",
        ("FR", "Frejus"): "弗雷瑞斯",
    }
    return contextual_global.get((country_code, value)) or _lookup_region_city_label(province, value) or value


def _source_scene_label(source_scene: Optional[int]) -> str:
    if source_scene is None:
        return ""
    if source_scene in _SOURCE_SCENE_LABELS:
        return _SOURCE_SCENE_LABELS[source_scene]
    return f"场景码 {source_scene}"


def _official_account_kind(type_value: Any) -> str:
    t = _to_optional_int(type_value)
    if t == 0:
        return "subscription"
    if t == 1:
        return "service"
    if t in {2, 3}:
        return "enterprise"
    return "unknown"


def _resolve_official_filter(
    include_officials: bool,
    include_official_subscriptions: Optional[bool],
    include_official_services: Optional[bool],
) -> tuple[bool, bool]:
    subscriptions = bool(include_officials) if include_official_subscriptions is None else bool(include_official_subscriptions)
    services = bool(include_officials) if include_official_services is None else bool(include_official_services)
    return subscriptions, services


def _resolve_enterprise_filter(
    include_friends: bool,
    include_groups: bool,
    include_enterprise_friends: Optional[bool],
    include_enterprise_groups: Optional[bool],
) -> tuple[bool, bool]:
    enterprise_friends = (
        bool(include_friends)
        if include_enterprise_friends is None
        else bool(include_enterprise_friends)
    )
    enterprise_groups = (
        bool(include_groups)
        if include_enterprise_groups is None
        else bool(include_enterprise_groups)
    )
    return enterprise_friends, enterprise_groups


def _contact_type_selected(
    item: dict[str, Any],
    *,
    include_friends: bool,
    include_groups: bool,
    include_enterprise_friends: bool,
    include_enterprise_groups: bool,
    include_official_subscriptions: bool,
    include_official_services: bool,
    include_former_friends: bool,
    include_blocked: bool,
) -> bool:
    t = _normalize_text(item.get("type"))
    if t == "friend":
        return bool(include_friends)
    if t == "group":
        return bool(include_groups)
    if t == "enterprise_friend":
        return bool(include_enterprise_friends)
    if t == "enterprise_group":
        return bool(include_enterprise_groups)
    if t == "official":
        kind = _normalize_text(item.get("officialAccountKind"))
        if kind == "service":
            return bool(include_official_services)
        return bool(include_official_subscriptions)
    if t == "former_friend":
        return bool(include_former_friends)
    if t == "blocked":
        return bool(include_blocked)
    return False


def _filter_contacts_by_type(
    contacts: list[dict[str, Any]],
    *,
    include_friends: bool,
    include_groups: bool,
    include_enterprise_friends: Optional[bool],
    include_enterprise_groups: Optional[bool],
    include_officials: bool,
    include_official_subscriptions: Optional[bool],
    include_official_services: Optional[bool],
    include_former_friends: bool,
    include_blocked: bool,
) -> list[dict[str, Any]]:
    subscriptions, services = _resolve_official_filter(
        include_officials,
        include_official_subscriptions,
        include_official_services,
    )
    enterprise_friends, enterprise_groups = _resolve_enterprise_filter(
        include_friends,
        include_groups,
        include_enterprise_friends,
        include_enterprise_groups,
    )
    if not any([
        include_friends,
        include_groups,
        enterprise_friends,
        enterprise_groups,
        subscriptions,
        services,
        include_former_friends,
        include_blocked,
    ]):
        return []
    return [
        item
        for item in contacts
        if _contact_type_selected(
            item,
            include_friends=include_friends,
            include_groups=include_groups,
            include_enterprise_friends=enterprise_friends,
            include_enterprise_groups=enterprise_groups,
            include_official_subscriptions=subscriptions,
            include_official_services=services,
            include_former_friends=include_former_friends,
            include_blocked=include_blocked,
        )
    ]


def _build_region(country: str, province: str, city: str) -> str:
    parts: list[str] = []
    country_text = _country_label(country)
    province_text = _region_value_label(country, province, city, level="province")
    city_text = _region_value_label(country, province, city, level="city")
    if country_text:
        parts.append(country_text)
    if province_text:
        parts.append(province_text)
    if city_text:
        parts.append(city_text)
    return "·".join(parts)


def _safe_export_part(s: str) -> str:
    cleaned = re.sub(r"[^0-9A-Za-z._-]+", "_", str(s or "").strip())
    cleaned = cleaned.strip("._-")
    return cleaned or "account"


def _is_valid_contact_username(username: str) -> bool:
    u = _normalize_text(username)
    if not u:
        return False
    if u in _SYSTEM_USERNAMES:
        return False
    if u.startswith("fake_"):
        return False
    if (
        not _should_keep_session(u, include_official=True)
        and not u.startswith("gh_")
        and not u.startswith("weixin")
        and not _is_enterprise_openim_username(u)
    ):
        return False
    return True


def _get_table_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    try:
        rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
    except Exception:
        raise

    out: set[str] = set()
    for row in rows:
        try:
            raw_name = row["name"] if isinstance(row, sqlite3.Row) else row[1]
            name = _normalize_text(raw_name).lower()
        except Exception:
            continue
        if name:
            out.add(name)
    return out


def _build_contact_select_sql(table: str, columns: set[str], *, vcf: bool = False) -> Optional[str]:
    if "username" not in columns:
        return None

    specs: list[tuple[list[str], str, str]] = [
        (["username", "user_name", "userName"], "username", "''"),
        (["remark", "Remark"], "remark", "''"),
        (["nick_name", "nickname", "nickName"], "nick_name", "''"),
        (["alias", "Alias"], "alias", "''"),
        (["local_type", "localType"], "local_type", "0"),
        (["verify_flag", "verifyFlag"], "verify_flag", "0"),
        (["flag", "contact_flag", "contactFlag"], "flag", "0"),
        (["quan_pin", "quanPin"], "quan_pin", "''"),
        (["big_head_url", "bigHeadUrl", "big_head_img_url", "bigHeadImgUrl", "avatarUrl"], "big_head_url", "''"),
        (["small_head_url", "smallHeadUrl", "small_head_img_url", "smallHeadImgUrl"], "small_head_url", "''"),
        (["description", "Description"], "description", "''"),
        (["extra_buffer", "extraBuffer"], "extra_buffer", "x''"),
    ]

    if vcf:
        # Only an explicit phone field; never infer a number from a handle, note or source.
        specs.append((["remark_phone", "phone_number", "mobile_phone", "phone"], "phone", "NULL"))
    select_parts: list[str] = []
    for candidates, alias, fallback in specs:
        source = ""
        for candidate in candidates:
            if candidate.lower() in columns:
                source = candidate
                break
        if source:
            if source == alias:
                select_parts.append(source)
            else:
                select_parts.append(f"{source} AS {alias}")
        else:
            select_parts.append(f"{fallback} AS {alias}")
    return f"SELECT {', '.join(select_parts)} FROM {table}"


def _row_tuple_to_contact_dict(row: tuple[Any, ...], *, table: str, vcf: bool = False) -> dict[str, Any]:
    username = _normalize_text(row[0])
    extra_info = _parse_contact_extra_buffer(row[11])
    entry: dict[str, Any] = {
        "username": username,
        "remark": _normalize_text(row[1]),
        "nick_name": _normalize_text(row[2]),
        "alias": _normalize_text(row[3]),
        "local_type": _to_int(row[4]),
        "verify_flag": _to_int(row[5]),
        "flag": _to_int(row[6]),
        "quan_pin": _normalize_text(row[7]),
        "big_head_url": _normalize_text(row[8]),
        "small_head_url": _normalize_text(row[9]),
        "description": _normalize_text(row[10]),
        "_table": table,
        "gender": _to_int(extra_info.get("gender")),
        "signature": _normalize_text(extra_info.get("signature")),
        "country": _normalize_text(extra_info.get("country")),
        "province": _normalize_text(extra_info.get("province")),
        "city": _normalize_text(extra_info.get("city")),
        "source_scene": _to_optional_int(extra_info.get("source_scene")),
        "add_time": _to_optional_int(extra_info.get("add_time")),
        "add_time_text": _normalize_text(extra_info.get("add_time_text")),
    }
    if vcf:
        entry["phone"] = _normalize_text(row[12])
        entry["remark"] = str(row[1] or "")
    return entry


def _load_contact_rows_map(
    contact_db_path: Path,
    *,
    include_stranger: bool = False,
    vcf: bool = False,
    readonly: bool = False,
    strict: bool = False,
    cancel_event: Optional[threading.Event] = None,
    on_cancelled: Optional[Callable[[], BaseException]] = None,
) -> dict[str, dict[str, Any]]:
    def _check_cancel() -> None:
        if cancel_event is not None and cancel_event.is_set():
            raise (on_cancelled() if on_cancelled is not None else RuntimeError("Contact read cancelled"))

    _check_cancel()
    out: dict[str, dict[str, Any]] = {}
    if not contact_db_path.is_file():
        if strict:
            raise sqlite3.DatabaseError(f"Contact database is missing: {contact_db_path}")
        if vcf:
            raise HTTPException(404, "当前快照没有联系人数据库。")
        return out

    try:
        conn = open_sqlite_readonly(contact_db_path) if readonly else sqlite3.connect(str(contact_db_path))
    except sqlite3.DatabaseError as exc:
        raise sqlite3.DatabaseError(f"Cannot read contact database {contact_db_path}: {exc}") from exc
    if cancel_event is not None:
        conn.set_progress_handler(lambda: 1 if cancel_event.is_set() else 0, 1000)
    try:
        if strict:
            check_rows = conn.execute("PRAGMA quick_check").fetchall()
            check_values = [_normalize_text(r[0]).lower() for r in check_rows if r and r[0] is not None]
            if check_values != ["ok"]:
                raise sqlite3.DatabaseError(f"Contact database failed integrity check: {contact_db_path}")

        def read_rows(table: str) -> list[tuple[Any, ...]]:
            _check_cancel()
            columns = _get_table_columns(conn, table)
            sql = _build_contact_select_sql(table, columns, vcf=vcf)
            if not sql:
                if (table == "contact" or columns):
                    raise sqlite3.OperationalError(f"Required username column is missing from {table}.")
                return []
            return conn.execute(sql).fetchall()

        table_names = ("contact", "stranger") if include_stranger else ("contact",)
        for table in table_names:
            rows = read_rows(table)
            for idx, row in enumerate(rows):
                if cancel_event is not None and idx % 200 == 0:
                    _check_cancel()
                username = _normalize_text(row[0])
                if (not username) or (username in out):
                    continue
                out[username] = _row_tuple_to_contact_dict(row, table=table, vcf=vcf)
        return out
    except sqlite3.OperationalError as exc:
        if cancel_event is not None and cancel_event.is_set():
            raise (on_cancelled() if on_cancelled is not None else exc) from exc
        raise sqlite3.DatabaseError(f"Cannot read contact database {contact_db_path}: {exc}") from exc
    except sqlite3.DatabaseError as exc:
        raise sqlite3.DatabaseError(f"Cannot read contact database {contact_db_path}: {exc}") from exc
    finally:
        conn.close()


def _load_official_account_type_map(contact_db_path: Path) -> dict[str, int]:
    out: dict[str, int] = {}
    if not contact_db_path.exists():
        return out

    conn = sqlite3.connect(str(contact_db_path))
    conn.row_factory = sqlite3.Row
    try:
        tables = {
            _normalize_text(row["name"] if "name" in row.keys() else row[0]).lower(): _normalize_text(row["name"] if "name" in row.keys() else row[0])
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        table_name = tables.get("biz_info")
        if not table_name:
            return out
        columns = _get_table_columns(conn, table_name)
        if "username" not in columns or "type" not in columns:
            return out
        try:
            rows = conn.execute(f"SELECT username, type FROM {table_name}").fetchall()
        except Exception:
            return out
        for row in rows:
            username = _normalize_text(row["username"] if "username" in row.keys() else "")
            account_type = _to_optional_int(row["type"] if "type" in row.keys() else None)
            if username and account_type is not None:
                out[username] = account_type
        return out
    finally:
        conn.close()


def _load_session_sort_timestamps(session_db_path: Path) -> dict[str, int]:
    out: dict[str, int] = {}
    if not session_db_path.exists():
        return out

    conn = sqlite3.connect(str(session_db_path))
    conn.row_factory = sqlite3.Row
    try:
        rows: list[sqlite3.Row] = []
        queries = [
            "SELECT username, COALESCE(sort_timestamp, 0) AS ts FROM SessionTable",
            "SELECT username, COALESCE(last_timestamp, 0) AS ts FROM SessionTable",
        ]
        for sql in queries:
            try:
                rows = conn.execute(sql).fetchall()
                break
            except Exception:
                continue

        for row in rows:
            username = _normalize_text(row["username"] if "username" in row.keys() else "")
            if not username:
                continue
            ts = _to_int(row["ts"] if "ts" in row.keys() else 0)
            prev = out.get(username, 0)
            if ts > prev:
                out[username] = ts
        return out
    finally:
        conn.close()


def _load_session_group_usernames(session_db_path: Path) -> set[str]:
    out: set[str] = set()
    if not session_db_path.exists():
        return out

    conn = sqlite3.connect(str(session_db_path))
    conn.row_factory = sqlite3.Row
    try:
        queries = [
            "SELECT username FROM SessionTable",
            "SELECT username FROM sessiontable",
        ]
        for sql in queries:
            try:
                rows = conn.execute(sql).fetchall()
            except Exception:
                continue
            for row in rows:
                username = _normalize_text(row["username"] if "username" in row.keys() else "")
                if username and ("@chatroom" in username):
                    out.add(username)
            return out
        return out
    finally:
        conn.close()


def _load_decrypted_enterprise_group_usernames(contact_db_path: Path) -> set[str]:
    out: set[str] = set()
    if not contact_db_path.exists():
        return out

    conn: Optional[sqlite3.Connection] = None
    try:
        conn = sqlite3.connect(str(contact_db_path))
        rows = conn.execute(
            "SELECT username_ FROM chat_room_info_detail "
            "WHERE (chat_room_status_ & 131072) != 0"
        ).fetchall()
    except sqlite3.Error:
        return out
    finally:
        if conn is not None:
            conn.close()

    for row in rows:
        username = _normalize_text(row[0] if row else "")
        if username.endswith("@chatroom"):
            out.add(username)
    return out


def _infer_contact_type_fields(
    username: str,
    *,
    local_type: int,
    flag: int,
    verify_flag: int,
    quan_pin: str,
    alias: str,
    remark: str,
) -> Optional[str]:
    if not username:
        return None

    if username.endswith("@chatroom"):
        return "group"

    lowered_username = username.lower()
    is_openim_enterprise = "@openim" in lowered_username and "@kefu.openim" not in lowered_username

    if is_openim_enterprise and local_type != 5:
        return None

    if lowered_username == "weixin":
        return "official"

    is_gh = username.startswith("gh_")
    if (
        is_gh
        and username not in _BUILTIN_OFFICIAL_HELPER_USERNAMES
        and local_type in {1, 4}
    ):
        return "official"
    if local_type == 4 and verify_flag != 0:
        return "official"

    if (not is_gh) and ((flag & 8) == 8):
        return "blocked"

    is_former_friend_residual = (not is_gh) and (
        (local_type == 0 and bool(quan_pin))
        or (local_type == 3 and flag != 4 and bool(quan_pin or alias or remark))
    )
    if is_former_friend_residual:
        return "former_friend"

    if is_openim_enterprise:
        return "friend"

    if lowered_username.startswith("weixin") and lowered_username != "weixin":
        return "friend"

    if local_type == 1 and username not in _FRIEND_EXCLUDE_USERNAMES:
        return "friend"

    return None


def _infer_contact_type(username: str, row: dict[str, Any]) -> Optional[str]:
    if not username:
        return None

    if username.endswith("@chatroom"):
        return "group"

    return _infer_contact_type_fields(
        username,
        local_type=_to_int(_pick_case_insensitive_value(row, "local_type", "localType", "WCDB_CT_local_type")),
        flag=_to_int(_pick_case_insensitive_value(row, "flag", "contact_flag", "contactFlag", "WCDB_CT_flag")),
        verify_flag=_to_int(_pick_case_insensitive_value(row, "verify_flag", "verifyFlag", "VerifyFlag")),
        quan_pin=_normalize_text(_pick_case_insensitive_value(row, "quan_pin", "quanPin", "WCDB_CT_quan_pin")),
        alias=_normalize_text(_pick_case_insensitive_value(row, "alias", "Alias", "WCDB_CT_alias")),
        remark=_normalize_text(_pick_case_insensitive_value(row, "remark", "Remark", "WCDB_CT_remark")),
    )


def _matches_keyword(contact: dict[str, Any], keyword: str) -> bool:
    kw = _normalize_text(keyword).lower()
    if not kw:
        return True

    fields = [
        contact.get("username", ""),
        contact.get("displayName", ""),
        contact.get("remark", ""),
        contact.get("nickname", ""),
        contact.get("alias", ""),
        contact.get("region", ""),
        contact.get("source", ""),
        contact.get("country", ""),
        contact.get("province", ""),
        contact.get("city", ""),
    ]
    for field in fields:
        if kw in _normalize_text(field).lower():
            return True
    return False


def _attach_official_account_kind(
    item: dict[str, Any],
    official_account_type_map: dict[str, int],
) -> dict[str, Any]:
    if _normalize_text(item.get("type")) != "official":
        item.pop("officialAccountType", None)
        item.pop("officialAccountKind", None)
        return item

    username = _normalize_text(item.get("username"))
    if username in official_account_type_map:
        account_type = official_account_type_map.get(username)
        item["officialAccountType"] = account_type
        item["officialAccountKind"] = _official_account_kind(account_type)
    else:
        item["officialAccountKind"] = "unknown"
    return item


def _profile_contact_type(username: str, row: Optional[dict[str, Any]] = None) -> str:
    inferred = _infer_contact_type(username, row or {})
    if inferred and inferred != "former_friend":
        return inferred
    if "@chatroom" in username:
        return "group"
    if username.startswith("gh_") or username == "weixin":
        return "official"
    return "friend"


def _pick_contact_row_value(row: dict[str, Any], *keys: str) -> Any:
    return _pick_case_insensitive_value(row, *keys)


def _pick_contact_row_text(row: dict[str, Any], *keys: str) -> str:
    return _normalize_text(_pick_contact_row_value(row, *keys))


def _normalize_contact_profile_row(row: dict[str, Any], fallback_username: str) -> dict[str, Any]:
    username = (
        _pick_contact_row_text(row, "username", "user_name", "userName", "UserName")
        or _normalize_text(fallback_username)
    )
    extra_info = _parse_contact_extra_buffer(
        _pick_contact_row_value(row, "extra_buffer", "extraBuffer", "ExtraBuffer")
    )

    country = _pick_contact_row_text(row, "country", "Country") or _normalize_text(extra_info.get("country"))
    province = _pick_contact_row_text(row, "province", "Province") or _normalize_text(extra_info.get("province"))
    city = _pick_contact_row_text(row, "city", "City") or _normalize_text(extra_info.get("city"))
    signature = (
        _pick_contact_row_text(row, "signature", "sign", "description", "desc", "Description")
        or _normalize_text(extra_info.get("signature"))
    )
    source_scene = _to_optional_int(
        _pick_contact_row_value(row, "source_scene", "sourceScene", "SourceScene")
    )
    if source_scene is None:
        source_scene = _to_optional_int(extra_info.get("source_scene"))
    add_time = _to_optional_int(
        _pick_contact_row_value(row, "add_time", "addTime", "AddTime")
    )
    if add_time is None:
        add_time = _to_optional_int(extra_info.get("add_time"))
    add_time_text = (
        _pick_contact_row_text(row, "add_time_text", "addTimeText", "AddTimeText")
        or _normalize_text(extra_info.get("add_time_text"))
        or _timestamp_date_text(add_time)
    )

    return {
        "username": username,
        "remark": _pick_contact_row_text(row, "remark", "Remark", "WCDB_CT_remark"),
        "nick_name": _pick_contact_row_text(row, "nick_name", "nickname", "nickName", "NickName", "WCDB_CT_nick_name"),
        "alias": _pick_contact_row_text(row, "alias", "Alias", "WCDB_CT_alias"),
        "local_type": _to_int(_pick_contact_row_value(row, "local_type", "localType", "LocalType", "WCDB_CT_local_type")),
        "verify_flag": _to_int(_pick_contact_row_value(row, "verify_flag", "verifyFlag", "VerifyFlag")),
        "flag": _to_int(_pick_contact_row_value(row, "flag", "contact_flag", "contactFlag", "WCDB_CT_flag")),
        "quan_pin": _pick_contact_row_text(row, "quan_pin", "quanPin", "WCDB_CT_quan_pin"),
        "big_head_url": _pick_contact_row_text(
            row,
            "big_head_url",
            "bigHeadUrl",
            "bigHeadURL",
            "big_head_img_url",
            "bigHeadImgUrl",
            "avatarUrl",
        ),
        "small_head_url": _pick_contact_row_text(
            row,
            "small_head_url",
            "smallHeadUrl",
            "smallHeadURL",
            "small_head_img_url",
            "smallHeadImgUrl",
        ),
        "gender": _to_int(_pick_contact_row_value(row, "gender", "Gender") or extra_info.get("gender")),
        "signature": signature,
        "country": country,
        "province": province,
        "city": city,
        "source_scene": source_scene,
        "add_time": add_time,
        "add_time_text": add_time_text,
    }


def _contact_item_from_profile_row(
    *,
    account_dir: Path,
    base_url: str,
    username: str,
    row: Optional[dict[str, Any]],
    display_name_fallback: str = "",
    avatar_link_fallback: str = "",
) -> dict[str, Any]:
    normalized = _normalize_contact_profile_row(row or {}, username) if row else {"username": username}
    resolved_username = _normalize_text(normalized.get("username")) or username
    display_name = _pick_display_name(normalized, resolved_username)
    if display_name == resolved_username and display_name_fallback:
        display_name = display_name_fallback
    avatar_link = _normalize_text(_pick_avatar_url(normalized) or avatar_link_fallback)
    country = _normalize_text(normalized.get("country"))
    province = _normalize_text(normalized.get("province"))
    city = _normalize_text(normalized.get("city"))
    source_scene = _to_optional_int(normalized.get("source_scene"))
    add_time = _to_optional_int(normalized.get("add_time"))
    add_time_text = _normalize_text(normalized.get("add_time_text")) or _timestamp_date_text(add_time)
    return {
        "username": resolved_username,
        "displayName": _normalize_text(display_name) or display_name_fallback or resolved_username,
        "remark": _normalize_text(normalized.get("remark")),
        "nickname": _normalize_text(normalized.get("nick_name")),
        "alias": _normalize_text(normalized.get("alias")),
        "gender": _to_int(normalized.get("gender")),
        "signature": _normalize_text(normalized.get("signature")),
        "type": _profile_contact_type(resolved_username, normalized),
        "country": country,
        "province": province,
        "city": city,
        "region": _build_region(country, province, city),
        "sourceScene": source_scene,
        "source": _source_scene_label(source_scene),
        "addTime": add_time,
        "addTimeText": add_time_text,
        "commonChatroomCount": None,
        "commonChatrooms": [],
        "avatar": base_url + _build_avatar_url(account_dir.name, resolved_username),
        "avatarLink": avatar_link,
        "pinyinKey": _build_contact_pinyin_key(_normalize_text(display_name) or resolved_username),
        "pinyinInitial": _build_contact_pinyin_initial(_normalize_text(display_name) or resolved_username),
    }


def _sql_literal(value: str) -> str:
    return "'" + str(value or "").replace("'", "''") + "'"


def _query_decrypted_group_announcement(contact_db_path: Path, username: str) -> str:
    u = _normalize_text(username)
    if not u.endswith("@chatroom") or not contact_db_path.exists():
        return ""
    conn: Optional[sqlite3.Connection] = None
    try:
        conn = sqlite3.connect(str(contact_db_path))
        row = conn.execute(
            "SELECT announcement_ FROM chat_room_info_detail WHERE username_ = ? LIMIT 1",
            (u,),
        ).fetchone()
        return _normalize_text(row[0] if row else "")
    except sqlite3.Error:
        return ""
    finally:
        if conn is not None:
            conn.close()


def _get_contact_profile_decrypted(
    *,
    account_dir: Path,
    base_url: str,
    username: str,
) -> tuple[dict[str, Any], bool]:
    contact_db_path = resolve_account_database_dir(account_dir) / "contact.db"
    row: Optional[dict[str, Any]] = None
    enterprise_info: Optional[dict[str, Any]] = None
    announcement = ""

    if contact_db_path.is_file():
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = open_sqlite_readonly(contact_db_path)
            for table in ("contact", "stranger"):
                columns = _get_table_columns(conn, table)
                sql = _build_contact_select_sql(table, columns, vcf=False)
                if not sql:
                    if table == "contact" or columns:
                        raise sqlite3.OperationalError(f"Required username column is missing from {table}.")
                    continue
                fetched = conn.execute(f"{sql} WHERE username = ? LIMIT 1", (username,)).fetchone()
                if fetched is not None:
                    row = _row_tuple_to_contact_dict(fetched, table=table, vcf=False)
                    break

            if _is_enterprise_openim_username(username):
                enterprise_info = _load_enterprise_contact_info(
                    contact_db_path,
                    [username],
                    conn=conn,
                ).get(username)

            if username.endswith("@chatroom"):
                try:
                    arow = conn.execute(
                        "SELECT announcement_ FROM chat_room_info_detail WHERE username_ = ? LIMIT 1",
                        (username,),
                    ).fetchone()
                    announcement = _normalize_text(arow[0] if arow else "")
                except sqlite3.Error:
                    announcement = ""
        except sqlite3.DatabaseError as exc:
            raise sqlite3.DatabaseError(f"Cannot read contact database {contact_db_path}: {exc}") from exc
        finally:
            if conn is not None:
                conn.close()

    contact = _contact_item_from_profile_row(
        account_dir=account_dir,
        base_url=base_url,
        username=username,
        row=row,
    )
    _attach_enterprise_contact_info(contact, enterprise_info)
    contact["announcement"] = announcement
    return (
        contact,
        row is not None,
    )


_CONTACTS_ROSTER_CACHE_MAX_ENTRIES = 16
_CONTACTS_ROSTER_CACHE_LOCK = threading.RLock()
_CONTACTS_ROSTER_CACHE: dict[
    tuple[Any, ...],
    tuple[tuple[dict[str, Any], ...], tuple[tuple[str, ...], ...], dict[str, int]],
] = {}


def clear_contacts_roster_cache() -> None:
    """Clear the in-memory contacts roster cache (primarily for tests)."""
    with _CONTACTS_ROSTER_CACHE_LOCK:
        _CONTACTS_ROSTER_CACHE.clear()


def _sqlite_file_fingerprint(db_path: Path) -> tuple[Any, ...]:
    if not db_path.is_file():
        return ("missing",)
    st = db_path.stat()
    with db_path.open("rb") as fh:
        header = fh.read(32)
    wal_path = Path(f"{db_path}-wal")
    if wal_path.is_file():
        wst = wal_path.stat()
        wal_fp: Any = (wst.st_size, wst.st_mtime_ns)
    else:
        wal_fp = None
    return ("file", st.st_size, st.st_mtime_ns, header, wal_fp)


def _contact_search_haystack(contact: dict[str, Any]) -> tuple[str, ...]:
    return (
        str(contact.get("username") or "").strip().lower(),
        str(contact.get("displayName") or "").strip().lower(),
        str(contact.get("remark") or "").strip().lower(),
        str(contact.get("nickname") or "").strip().lower(),
        str(contact.get("alias") or "").strip().lower(),
        str(contact.get("region") or "").strip().lower(),
        str(contact.get("source") or "").strip().lower(),
        str(contact.get("country") or "").strip().lower(),
        str(contact.get("province") or "").strip().lower(),
        str(contact.get("city") or "").strip().lower(),
    )


def _load_session_metadata_for_contacts(session_db_path: Path) -> tuple[dict[str, int], set[str]]:
    ts_map: dict[str, int] = {}
    group_usernames: set[str] = set()
    if not session_db_path.is_file():
        return ts_map, group_usernames

    conn = open_sqlite_readonly(session_db_path)
    try:
        tables = {
            _normalize_text(r[0]).lower(): _normalize_text(r[0])
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            if r and r[0]
        }
        table_name = tables.get("sessiontable")
        if not table_name:
            return ts_map, group_usernames
        columns = _get_table_columns(conn, table_name)
        if "username" not in columns:
            return ts_map, group_usernames
        quoted_table = _quote_ident(table_name)
        if "sort_timestamp" in columns:
            sql = f"SELECT username, COALESCE(sort_timestamp, 0) FROM {quoted_table}"
        elif "last_timestamp" in columns:
            sql = f"SELECT username, COALESCE(last_timestamp, 0) FROM {quoted_table}"
        else:
            sql = f"SELECT username, 0 FROM {quoted_table}"
        for raw_username, raw_ts in conn.execute(sql).fetchall():
            username = _normalize_text(raw_username)
            if not username:
                continue
            ts = _to_int(raw_ts)
            prev = ts_map.get(username, 0)
            if ts > prev:
                ts_map[username] = ts
            if "@chatroom" in username:
                group_usernames.add(username)
        return ts_map, group_usernames
    except sqlite3.DatabaseError as exc:
        raise sqlite3.DatabaseError(f"Cannot read session database {session_db_path}: {exc}") from exc
    finally:
        conn.close()


def _load_contacts_roster_uncached(
    *,
    account_dir: Path,
    base_url: str,
    vcf: bool = False,
) -> tuple[list[dict[str, Any]], tuple[tuple[str, ...], ...], dict[str, int]]:
    db_dir = resolve_account_database_dir(account_dir)
    contact_db_path = db_dir / "contact.db"
    session_db_path = db_dir / "session.db"

    if vcf and not contact_db_path.is_file():
        raise HTTPException(404, "当前快照没有联系人数据库。")

    owners = set(account_identity_candidates(account_dir)) if vcf else set()
    session_ts_map, session_group_usernames = _load_session_metadata_for_contacts(session_db_path)

    official_account_type_map: dict[str, int] = {}
    enterprise_group_usernames: set[str] = set()
    seen_usernames: set[str] = set()
    contacts: list[dict[str, Any]] = []

    if contact_db_path.is_file():
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = open_sqlite_readonly(contact_db_path)
            tables = {
                _normalize_text(r[0]).lower(): _normalize_text(r[0])
                for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
                if r and r[0]
            }

            biz_table = tables.get("biz_info")
            if biz_table:
                biz_cols = _get_table_columns(conn, biz_table)
                if "username" in biz_cols and "type" in biz_cols:
                    try:
                        for b_user, b_type in conn.execute(
                            f"SELECT username, type FROM {_quote_ident(biz_table)}"
                        ).fetchall():
                            u = _normalize_text(b_user)
                            account_type = _to_optional_int(b_type)
                            if u and account_type is not None:
                                official_account_type_map[u] = account_type
                    except sqlite3.Error:
                        pass

            room_detail_table = tables.get("chat_room_info_detail")
            if room_detail_table:
                try:
                    for (r_user,) in conn.execute(
                        f"SELECT username_ FROM {_quote_ident(room_detail_table)} "
                        "WHERE (chat_room_status_ & 131072) != 0"
                    ).fetchall():
                        u = _normalize_text(r_user)
                        if u.endswith("@chatroom"):
                            enterprise_group_usernames.add(u)
                except sqlite3.Error:
                    pass

            table_names = ("contact",) if vcf else ("contact", "stranger")
            for table in table_names:
                columns = _get_table_columns(conn, table)
                sql = _build_contact_select_sql(table, columns, vcf=vcf)
                if not sql:
                    if table == "contact" or columns:
                        raise sqlite3.OperationalError(f"Required username column is missing from {table}.")
                    continue
                for row in conn.execute(sql).fetchall():
                    username = _normalize_text(row[0])
                    if (not username) or (username in seen_usernames):
                        continue
                    seen_usernames.add(username)

                    local_type = _to_int(row[4])
                    verify_flag = _to_int(row[5])
                    flag = _to_int(row[6])
                    allow_verified_stranger = (table == "stranger") and (verify_flag != 0)
                    if not _is_valid_contact_username(username) and not allow_verified_stranger:
                        continue

                    remark_clean = _normalize_text(row[1])
                    nick_name = _normalize_text(row[2])
                    alias = _normalize_text(row[3])
                    quan_pin = _normalize_text(row[7])

                    contact_type = _infer_contact_type_fields(
                        username,
                        local_type=local_type,
                        flag=flag,
                        verify_flag=verify_flag,
                        quan_pin=quan_pin,
                        alias=alias,
                        remark=remark_clean,
                    )
                    if contact_type is None:
                        continue
                    if contact_type == "friend" and _is_allowed_enterprise_openim_by_local_type(username, local_type):
                        contact_type = "enterprise_friend"
                    elif contact_type == "group" and username in enterprise_group_usernames:
                        contact_type = "enterprise_group"

                    if vcf:
                        if (
                            contact_type != "friend"
                            or local_type != 1
                            or username in owners
                            or username.startswith("gh_")
                            or verify_flag
                            or (flag & 8)
                        ):
                            continue

                    extra_info = _parse_contact_extra_buffer(row[11])
                    remark_for_pick = str(row[1] or "") if vcf else remark_clean
                    display_name = (
                        remark_clean
                        or nick_name
                        or alias
                        or username
                    )
                    big_head = _normalize_text(row[8])
                    small_head = _normalize_text(row[9])
                    avatar_link = _normalize_text(
                        _pick_avatar_url({"big_head_url": big_head, "small_head_url": small_head}) or ""
                    )
                    avatar = base_url + _build_avatar_url(account_dir.name, username)
                    country = extra_info["country"]
                    province = extra_info["province"]
                    city = extra_info["city"]
                    source_scene = extra_info["source_scene"]
                    gender = extra_info["gender"]
                    signature = extra_info["signature"]
                    add_time = extra_info["add_time"]
                    add_time_text = extra_info["add_time_text"] or _timestamp_date_text(add_time)
                    region = _build_region(country, province, city) if (country or province or city) else ""
                    source_label = _source_scene_label(source_scene) if source_scene is not None else ""

                    item: dict[str, Any] = {
                        "username": username,
                        "displayName": display_name,
                        "remark": remark_for_pick if vcf else remark_clean,
                        "nickname": nick_name,
                        "alias": alias,
                        "gender": gender,
                        "signature": signature,
                        "type": contact_type,
                        "country": country,
                        "province": province,
                        "city": city,
                        "region": region,
                        "sourceScene": source_scene,
                        "source": source_label,
                        "addTime": add_time,
                        "addTimeText": add_time_text,
                        "commonChatroomCount": None,
                        "avatar": avatar,
                        "avatarLink": avatar_link,
                        "_sortTs": int(session_ts_map.get(username, 0) or 0),
                    }
                    if vcf:
                        item["phone"] = _normalize_text(row[12])
                    _attach_official_account_kind(item, official_account_type_map)
                    contacts.append(item)
        except sqlite3.DatabaseError as exc:
            raise sqlite3.DatabaseError(f"Cannot read contact database {contact_db_path}: {exc}") from exc
        finally:
            if conn is not None:
                conn.close()

    if not vcf:
        for username in session_group_usernames:
            if username in seen_usernames:
                continue
            if not _is_valid_contact_username(username):
                continue

            item = {
                "username": username,
                "displayName": username,
                "remark": "",
                "nickname": "",
                "alias": "",
                "gender": 0,
                "signature": "",
                "type": "enterprise_group" if username in enterprise_group_usernames else "group",
                "country": "",
                "province": "",
                "city": "",
                "region": "",
                "sourceScene": None,
                "source": "",
                "addTime": None,
                "addTimeText": "",
                "commonChatroomCount": None,
                "avatar": base_url + _build_avatar_url(account_dir.name, username),
                "avatarLink": "",
                "_sortTs": _to_int(session_ts_map.get(username, 0)),
            }
            contacts.append(item)

    contacts.sort(
        key=lambda x: (
            -_to_int(x.get("_sortTs", 0)),
            _normalize_text(x.get("displayName", "")).lower(),
            _normalize_text(x.get("username", "")).lower(),
        )
    )
    haystacks: list[tuple[str, ...]] = []
    for item in contacts:
        item.pop("_sortTs", None)
        name_for_pinyin = _normalize_text(item.get("displayName")) or _normalize_text(item.get("username"))
        pinyin_key, pinyin_initial = _build_contact_pinyin_pair(name_for_pinyin)
        item["pinyinKey"] = pinyin_key
        item["pinyinInitial"] = pinyin_initial
        haystacks.append(_contact_search_haystack(item))
    counts = _build_counts(contacts)
    return contacts, tuple(haystacks), counts


def _get_cached_contacts_roster(
    *,
    account_dir: Path,
    base_url: str,
) -> tuple[tuple[dict[str, Any], ...], tuple[tuple[str, ...], ...], dict[str, int]]:
    db_dir = resolve_account_database_dir(account_dir)
    contact_db_path = db_dir / "contact.db"
    session_db_path = db_dir / "session.db"
    cache_key = (
        account_dir.name,
        str(contact_db_path.resolve()),
        _sqlite_file_fingerprint(contact_db_path),
        str(session_db_path.resolve()),
        _sqlite_file_fingerprint(session_db_path),
        base_url,
    )
    with _CONTACTS_ROSTER_CACHE_LOCK:
        cached = _CONTACTS_ROSTER_CACHE.get(cache_key)
        if cached is not None:
            _CONTACTS_ROSTER_CACHE[cache_key] = _CONTACTS_ROSTER_CACHE.pop(cache_key)
            return cached

    contacts, haystacks, counts = _load_contacts_roster_uncached(
        account_dir=account_dir,
        base_url=base_url,
        vcf=False,
    )
    entry = (tuple(contacts), haystacks, counts)
    with _CONTACTS_ROSTER_CACHE_LOCK:
        _CONTACTS_ROSTER_CACHE[cache_key] = entry
        while len(_CONTACTS_ROSTER_CACHE) > _CONTACTS_ROSTER_CACHE_MAX_ENTRIES:
            oldest_key = next(iter(_CONTACTS_ROSTER_CACHE))
            _CONTACTS_ROSTER_CACHE.pop(oldest_key, None)
    return entry


def _collect_contacts_for_account(
    *,
    account_dir: Path,
    base_url: str,
    keyword: Optional[str],
    include_friends: bool,
    include_groups: bool,
    include_officials: bool,
    include_enterprise_friends: Optional[bool] = None,
    include_enterprise_groups: Optional[bool] = None,
    include_official_subscriptions: Optional[bool] = None,
    include_official_services: Optional[bool] = None,
    include_former_friends: bool = False,
    include_blocked: bool = False,
    source: Optional[str] = None,
    vcf: bool = False,
) -> list[dict[str, Any]]:
    official_subscriptions, official_services = _resolve_official_filter(
        include_officials,
        include_official_subscriptions,
        include_official_services,
    )
    enterprise_friends, enterprise_groups = _resolve_enterprise_filter(
        include_friends,
        include_groups,
        include_enterprise_friends,
        include_enterprise_groups,
    )
    if not any([
        include_friends,
        include_groups,
        enterprise_friends,
        enterprise_groups,
        official_subscriptions,
        official_services,
        include_former_friends,
        include_blocked,
    ]):
        return []

    _normalize_contacts_source(source)  # rejects unsupported sources with 400

    if vcf:
        all_contacts, haystacks, _ = _load_contacts_roster_uncached(
            account_dir=account_dir,
            base_url=base_url,
            vcf=True,
        )
    else:
        all_contacts, haystacks, _ = _get_cached_contacts_roster(
            account_dir=account_dir,
            base_url=base_url,
        )

    kw = _normalize_text(keyword or "").lower()
    out: list[dict[str, Any]] = []
    for item, haystack in zip(all_contacts, haystacks):
        if kw and not any(kw in field for field in haystack):
            continue
        if not _contact_type_selected(
            item,
            include_friends=bool(include_friends),
            include_groups=bool(include_groups),
            include_enterprise_friends=enterprise_friends,
            include_enterprise_groups=enterprise_groups,
            include_official_subscriptions=official_subscriptions,
            include_official_services=official_services,
            include_former_friends=bool(include_former_friends),
            include_blocked=bool(include_blocked),
        ):
            continue
        out.append(dict(item))
    return out


def _build_counts(contacts: list[dict[str, Any]]) -> dict[str, int]:
    counts = {
        "friends": 0,
        "groups": 0,
        "enterpriseFriends": 0,
        "enterpriseGroups": 0,
        "officials": 0,
        "officialSubscriptions": 0,
        "officialServices": 0,
        "officialEnterprises": 0,
        "officialUnknown": 0,
        "official_subscription": 0,
        "official_service": 0,
        "official_enterprise": 0,
        "official_unknown": 0,
        "services": 0,
        "formerFriends": 0,
        "former_friends": 0,
        "former_friend": 0,
        "blocked": 0,
        "total": 0,
    }
    for item in contacts:
        t = _normalize_text(item.get("type"))
        if t == "friend":
            counts["friends"] += 1
        elif t == "group":
            counts["groups"] += 1
        elif t == "enterprise_friend":
            counts["enterpriseFriends"] += 1
        elif t == "enterprise_group":
            counts["enterpriseGroups"] += 1
        elif t == "official":
            counts["officials"] += 1
            kind = _normalize_text(item.get("officialAccountKind")) or "unknown"
            if kind == "service":
                counts["officialServices"] += 1
                counts["official_service"] += 1
                counts["services"] += 1
            elif kind == "enterprise":
                counts["officialEnterprises"] += 1
                counts["official_enterprise"] += 1
                counts["officialSubscriptions"] += 1
                counts["official_subscription"] += 1
            elif kind == "unknown":
                counts["officialUnknown"] += 1
                counts["official_unknown"] += 1
                counts["officialSubscriptions"] += 1
                counts["official_subscription"] += 1
            else:
                counts["officialSubscriptions"] += 1
                counts["official_subscription"] += 1
        elif t == "former_friend":
            counts["formerFriends"] += 1
            counts["former_friends"] += 1
            counts["former_friend"] += 1
        elif t == "blocked":
            counts["blocked"] += 1
    counts["total"] = len(contacts)
    return counts


def _build_export_contacts(
    contacts: list[dict[str, Any]],
    *,
    include_avatar_link: bool,
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for item in contacts:
        row = {
            "username": _normalize_text(item.get("username")),
            "displayName": _normalize_text(item.get("displayName")),
            "remark": _normalize_text(item.get("remark")),
            "nickname": _normalize_text(item.get("nickname")),
            "alias": _normalize_text(item.get("alias")),
            "type": _normalize_text(item.get("type")),
            "officialAccountKind": _normalize_text(item.get("officialAccountKind")),
            "officialAccountType": item.get("officialAccountType") if item.get("officialAccountType") is not None else "",
            "region": _normalize_text(item.get("region")),
            "country": _normalize_text(item.get("country")),
            "province": _normalize_text(item.get("province")),
            "city": _normalize_text(item.get("city")),
            "source": _normalize_text(item.get("source")),
            "sourceScene": _to_optional_int(item.get("sourceScene")),
        }
        if include_avatar_link:
            row["avatarLink"] = _normalize_text(item.get("avatarLink")) or _normalize_text(item.get("avatar"))
        out.append(row)
    return out


def _write_json_export(
    output_path: Path,
    *,
    account: str,
    source: str,
    contacts: list[dict[str, Any]],
    include_avatar_link: bool,
    keyword: str,
    contact_types: ContactTypeFilter,
) -> None:
    payload = {
        "exportedAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "account": account,
        "source": source,
        "count": len(contacts),
        "filters": {
            "keyword": keyword,
            "contactTypes": {
                "friends": bool(contact_types.friends),
                "groups": bool(contact_types.groups),
                "enterpriseFriends": (
                    bool(contact_types.friends)
                    if contact_types.enterprise_friends is None
                    else bool(contact_types.enterprise_friends)
                ),
                "enterpriseGroups": (
                    bool(contact_types.groups)
                    if contact_types.enterprise_groups is None
                    else bool(contact_types.enterprise_groups)
                ),
                "officials": bool(contact_types.officials),
                "officialSubscriptions": (
                    bool(contact_types.officials)
                    if contact_types.official_subscriptions is None
                    else bool(contact_types.official_subscriptions)
                ),
                "officialServices": (
                    bool(contact_types.officials)
                    if contact_types.official_services is None
                    else bool(contact_types.official_services)
                ),
                "formerFriends": bool(contact_types.former_friends),
                "blocked": bool(contact_types.blocked),
            },
            "includeAvatarLink": bool(include_avatar_link),
        },
        "contacts": contacts,
    }
    output_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def _contact_export_columns(include_avatar_link: bool) -> list[tuple[str, str]]:
    columns: list[tuple[str, str]] = [
        ("username", "用户名"),
        ("displayName", "显示名称"),
        ("remark", "备注"),
        ("nickname", "昵称"),
        ("alias", "微信号"),
        ("type", "类型"),
        ("officialAccountKind", "公众号类型"),
        ("officialAccountType", "公众号类型码"),
        ("region", "地区"),
        ("country", "国家/地区码"),
        ("province", "省份"),
        ("city", "城市"),
        ("source", "来源"),
        ("sourceScene", "来源场景码"),
    ]
    if include_avatar_link:
        columns.append(("avatarLink", "头像链接"))
    return columns


def _write_csv_export(
    output_path: Path,
    *,
    contacts: list[dict[str, Any]],
    include_avatar_link: bool,
) -> None:
    columns = _contact_export_columns(include_avatar_link)

    with output_path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow([label for _, label in columns])
        for item in contacts:
            writer.writerow([_normalize_text(item.get(key, "")) for key, _ in columns])


def _write_txt_export(
    output_path: Path,
    *,
    account: str,
    source: str,
    contacts: list[dict[str, Any]],
    include_avatar_link: bool,
) -> None:
    columns = _contact_export_columns(include_avatar_link)
    lines = ["联系人导出", f"账号: {account}", f"数据源: {source}", f"数量: {len(contacts)}", ""]
    for index, contact in enumerate(contacts, start=1):
        lines.append(f"[{index}] " + " | ".join(
            f"{label}: {_normalize_text(contact.get(key, ''))}" for key, label in columns if _normalize_text(contact.get(key, ""))
        ))
    output_path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8", newline="\n")


def _write_html_export(
    output_path: Path,
    *,
    export_id: str,
    account: str,
    source: str,
    contacts: list[dict[str, Any]],
    include_avatar_link: bool,
) -> tuple[Path, Path | None]:
    identity_fields = [("username", "用户名"), ("displayName", "显示名称")]
    detail_fields = [
        ("remark", "备注"),
        ("nickname", "昵称"),
        ("alias", "微信号"),
        ("region", "地区"),
        ("source", "来源"),
    ]

    def render_value(value: Any) -> str:
        text = _normalize_text(value)
        if not text:
            return '<span class="empty-value">未填写</span>'
        return html.escape(text)

    def render_card(contact: dict[str, Any]) -> str:
        display_name = next(
            (
                _normalize_text(contact.get(key))
                for key in ("displayName", "remark", "nickname", "username")
                if _normalize_text(contact.get(key))
            ),
            "未命名联系人",
        )
        initial = display_name[:1].upper() if display_name else "?"
        avatar_url = _normalize_text(contact.get("avatarLink")) if include_avatar_link else ""
        if avatar_url and not re.match(r"^https?://", avatar_url, flags=re.IGNORECASE):
            avatar_url = ""

        avatar_image = f'<span class="contact-avatar fallback">{html.escape(initial)}</span>'
        if avatar_url:
            escaped_avatar_url = html.escape(avatar_url, quote=True)
            avatar_image += (
                f'<img class="contact-avatar" src="{escaped_avatar_url}" alt="{html.escape(display_name, quote=True)}的头像" '
                'loading="lazy" referrerpolicy="no-referrer" onerror="this.hidden=true">'
            )

        identity = "".join(
            f'<div class="contact-field"><span>{html.escape(label)}</span><b>{render_value(contact.get(key, ""))}</b></div>'
            for key, label in identity_fields
        )
        details = "".join(
            f'<div class="contact-field"><span>{html.escape(label)}</span><b>{render_value(contact.get(key, ""))}</b></div>'
            for key, label in detail_fields
        )
        return f'''<article class="contact-card">
  <div class="contact-head"><figure><div class="avatar-frame">{avatar_image}</div></figure><div class="identity-fields">{identity}</div></div>
  <div class="contact-details">{details}</div>
</article>'''

    cards = "\n".join(render_card(contact) for contact in contacts)
    content = f'<section class="contact-grid">{cards}</section>' if cards else '<div class="empty-state">没有符合条件的联系人</div>'
    document = f'''<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>联系人导出</title><style>{export_css("contacts")}</style></head><body><div class="records-page"><main class="records-frame"><header class="masthead"><div><h1>联系人</h1><span class="count">共<strong>{len(contacts)}</strong>个联系人</span></div><div class="export-meta">账号 {html.escape(account)} · 数据源 {html.escape(source)}</div></header><div class="section-bar"><strong>全部联系人</strong><span>已显示 {len(contacts)} 个</span></div>{content}</main></div></body></html>
'''
    document = protect_html_document(document, stylesheet_tag="", runtime_tag="")
    output_path.write_text(document, encoding="utf-8", newline="\n")
    return write_file_checksums(output_path, export_id), None


def _write_excel_export(
    output_path: Path,
    *,
    contacts: list[dict[str, Any]],
    include_avatar_link: bool,
) -> None:
    columns = _contact_export_columns(include_avatar_link)
    workbook = build_xlsx_workbook(
        [("联系人", [label for _, label in columns], [[_normalize_text(item.get(key, "")) for key, _ in columns] for item in contacts])]
    )
    output_path.write_bytes(workbook)


@router.get("/api/chat/contacts/profile", summary="获取单个联系人资料")
def get_chat_contact_profile(
    request: Request,
    account: Optional[str] = None,
    username: str = "",
    source: Optional[str] = None,
):
    account_dir = _resolve_account_dir(account)
    base_url = str(request.base_url).rstrip("/")
    normalized_username = _normalize_text(username)
    if not normalized_username:
        raise HTTPException(status_code=400, detail="username is required.")

    def read_profile(source_active: str) -> tuple[dict[str, Any], bool]:
        return _get_contact_profile_decrypted(
            account_dir=account_dir,
            base_url=base_url,
            username=normalized_username,
        )

    (contact, found), source_norm = _run_contacts_read(
        
        source=source,
        read=read_profile,
    )

    return JSONResponse(
        content={
            "status": "success",
            "account": account_dir.name,
            "source": source_norm,
            "found": bool(found),
            "snapshotGeneration": snapshot_generation(account_dir),
            "contact": contact,
        }
    )


_GROUP_MEMBERS_CACHE_TTL_SECONDS = 120.0
_GROUP_MEMBERS_CACHE_MAX_ENTRIES = 128
_GROUP_MEMBERS_STATS_WINDOW_DAYS = 30
_CHATROOM_MEMBER_FLAG_ADMIN = 0x800
_GROUP_MEMBERS_CACHE_LOCK = threading.RLock()
_GROUP_MEMBERS_CACHE: dict[
    tuple[Path, Path, str, bool],
    tuple[float, dict[str, Any]],
] = {}


def clear_group_members_panel_cache() -> None:
    """Clear the in-memory group members panel cache (primarily for tests)."""
    with _GROUP_MEMBERS_CACHE_LOCK:
        _GROUP_MEMBERS_CACHE.clear()


def _parse_chatroom_admin_usernames_from_ext_buffer(
    ext_buffer: Any,
    member_usernames: set[str],
) -> set[str]:
    """Extract admin usernames from `chat_room.ext_buffer` protobuf member flags (`flag & 0x800`)."""
    raw = _coerce_blob_bytes(ext_buffer)
    if not raw or not member_usernames:
        return set()

    def iter_fields(buf: bytes):
        idx = 0
        n = len(buf)
        while idx < n:
            tag, idx_next = _decode_varint(buf, idx)
            if tag is None or idx_next <= idx:
                break
            idx = idx_next
            field_no = int(tag) >> 3
            wire_type = int(tag) & 0x7
            if wire_type == 0:
                val, idx_next = _decode_varint(buf, idx)
                if val is None or idx_next <= idx:
                    break
                idx = idx_next
                yield field_no, wire_type, int(val)
            elif wire_type == 2:
                size, idx_next = _decode_varint(buf, idx)
                if size is None or idx_next <= idx:
                    break
                idx = idx_next
                end = idx + int(size)
                if end > n:
                    break
                chunk = buf[idx:end]
                idx = end
                yield field_no, wire_type, chunk
            elif wire_type == 1:
                idx += 8
            elif wire_type == 5:
                idx += 4
            else:
                break

    admins: set[str] = set()
    for _, wire_type, chunk in iter_fields(raw):
        if wire_type != 2 or not isinstance(chunk, (bytes, bytearray)) or not chunk:
            continue
        username_candidate = ""
        member_flag = 0
        for sfno, swire, sval in iter_fields(bytes(chunk)):
            if swire == 2 and sfno == 1 and isinstance(sval, (bytes, bytearray)) and len(sval) <= 256:
                try:
                    decoded = bytes(sval).decode("utf-8", errors="strict").strip()
                except Exception:
                    continue
                if decoded in member_usernames:
                    username_candidate = decoded
            elif swire == 0 and sfno == 3 and isinstance(sval, int):
                member_flag = int(sval)
        if username_candidate and (member_flag & _CHATROOM_MEMBER_FLAG_ADMIN):
            admins.add(username_candidate)
    return admins


def _parse_delimited_usernames(raw: Any) -> set[str]:
    text = _normalize_text(raw)
    if not text:
        return set()
    return {part.strip() for part in re.split(r"[,;\s]+", text) if part.strip()}


def _iter_message_sender_counts(
    conn: sqlite3.Connection,
    table_name: str,
    columns: Collection[str],
    *,
    cutoff_ts: Optional[int] = None,
    cancel_event: Optional[threading.Event] = None,
) -> Iterator[tuple[Optional[int], str, int]]:
    """Use the same sender attribution for the member panel and the detail drawer."""
    quoted = _quote_ident(table_name)
    window = " AND CAST(m.create_time AS INTEGER) >= ?" if cutoff_ts is not None else ""
    params = (cutoff_ts,) if cutoff_ts is not None else ()
    rows = conn.execute(
        f"""
        SELECT m.real_sender_id, n.user_name, COUNT(*)
        FROM {quoted} m
        LEFT JOIN Name2Id n ON m.real_sender_id = n.rowid
        WHERE COALESCE(m.local_type, 0) NOT IN (10000, 266287972401){window}
        GROUP BY m.real_sender_id, n.user_name
        """,
        params,
    )
    has_unmapped = False
    for sender_id, raw_name, count in rows:
        sender = _decode_sqlite_text(raw_name).strip()
        if sender:
            yield sender_id, sender, count
        else:
            has_unmapped = True
    if not has_unmapped:
        return

    # A single unmapped row ID can represent multiple senders. Only those videos need XML.
    msg = "m.message_content" if "message_content" in columns else "NULL"
    comp = "m.compress_content" if "compress_content" in columns else "NULL"
    videos = conn.execute(
        f"SELECT {comp}, {msg}, m.real_sender_id FROM {quoted} m "
        "LEFT JOIN Name2Id n ON m.real_sender_id = n.rowid "
        f"WHERE m.local_type = 43 AND COALESCE(TRIM(n.user_name), '') = ''{window}",
        params,
    )
    for pos, (compressed, content, sender_id) in enumerate(videos):
        if cancel_event is not None and pos % 500 == 0 and cancel_event.is_set():
            raise _SessionDetailCancelled()
        context = f"视频发言人无法识别 ({table_name}, real_sender_id={sender_id})"
        try:
            sender = _extract_sender_from_group_xml(_decode_message_content(compressed, content), local_type=43)
        except ParseError as exc:
            raise sqlite3.DatabaseError(context) from exc
        if not sender:
            raise sqlite3.DatabaseError(context)
        yield None, sender, 1


class _GroupMembersCancelled(Exception):
    """Raised internally when cooperative cancellation detects client disconnect."""


def _load_group_recent_message_counts(
    account_dir: Path,
    group_username: str,
    *,
    window_days: int = _GROUP_MEMBERS_STATS_WINDOW_DAYS,
    cancel_event: Optional[threading.Event] = None,
) -> dict[str, int]:
    """Count per-sender non-system messages in *group_username* within the recent window."""
    cutoff_ts = int(time.time()) - max(1, int(window_days)) * 86400
    counts: dict[str, int] = {}
    for db_path in _iter_message_db_paths(account_dir):
        if cancel_event is not None and cancel_event.is_set():
            raise _GroupMembersCancelled()
        try:
            with closing(open_sqlite_readonly(db_path)) as conn:
                if cancel_event is not None:
                    conn.set_progress_handler(lambda: 1 if cancel_event.is_set() else 0, 1000)
                conn.row_factory = sqlite3.Row
                table_name = _resolve_msg_table_name(conn, group_username)
                if not table_name:
                    continue
                columns = _get_table_columns(conn, _quote_ident(table_name))
                conn.text_factory = bytes
                for _, sender, count in _iter_message_sender_counts(
                    conn,
                    table_name,
                    columns,
                    cutoff_ts=cutoff_ts,
                    cancel_event=cancel_event,
                ):
                    counts[sender] = counts.get(sender, 0) + count
        except _SessionDetailCancelled as exc:
            raise _GroupMembersCancelled() from exc
        except sqlite3.OperationalError as exc:
            if cancel_event is not None and cancel_event.is_set():
                raise _GroupMembersCancelled() from exc
            raise HTTPException(
                status_code=500,
                detail=f"统计群成员近{window_days}天发言数失败: {exc}",
            ) from exc
        except sqlite3.DatabaseError as exc:
            raise HTTPException(
                status_code=500,
                detail=f"统计群成员近{window_days}天发言数失败: {exc}",
            ) from exc
    return counts


def _build_group_members_panel_data(
    *,
    account_dir: Path,
    contact_db_path: Path,
    group_username: str,
    include_stats: bool,
    cancel_event: Optional[threading.Event] = None,
) -> dict[str, Any]:
    if cancel_event is not None and cancel_event.is_set():
        raise _GroupMembersCancelled()
    if not contact_db_path.is_file():
        raise HTTPException(status_code=400, detail="Decrypted contact database unavailable.")
    if not is_usable_sqlite_db(contact_db_path):
        raise HTTPException(status_code=400, detail="Decrypted contact database is not a usable SQLite database.")

    conn = open_sqlite_readonly(contact_db_path)
    conn.row_factory = sqlite3.Row
    if cancel_event is not None:
        conn.set_progress_handler(lambda: 1 if cancel_event.is_set() else 0, 1000)
    try:
        tables = {
            _normalize_text(r[0]).lower(): _normalize_text(r[0])
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            if _normalize_text(r[0])
        }
        if not {"chat_room", "chatroom_member", "name2id"}.issubset(tables):
            raise HTTPException(status_code=400, detail="Decrypted contact database is missing chatroom tables.")

        chat_room_cols = _get_table_columns(conn, tables["chat_room"])
        member_cols = _get_table_columns(conn, tables["chatroom_member"])
        contact_cols = _get_table_columns(conn, tables["contact"]) if "contact" in tables else set()
        stranger_cols = _get_table_columns(conn, tables["stranger"]) if "stranger" in tables else set()

        owner_col = next((c for c in ("owner", "owner_") if c in chat_room_cols), None)
        admin_col = next((c for c in ("admin", "admins", "admin_list", "admins_") if c in chat_room_cols), None)
        has_ext_buffer = "ext_buffer" in chat_room_cols

        room_select = ["id"]
        room_select.append(f"{owner_col} AS owner" if owner_col else "'' AS owner")
        room_select.append(f"{admin_col} AS admins" if admin_col else "'' AS admins")
        room_select.append("ext_buffer" if has_ext_buffer else "NULL AS ext_buffer")

        room_row = conn.execute(
            f"SELECT {', '.join(room_select)} FROM chat_room WHERE username = ? LIMIT 1",
            (group_username,),
        ).fetchone()
        if room_row is None:
            return {
                "roomFound": False,
                "groupName": "",
                "members": [],
                "totalCount": 0,
                "ownerCount": 0,
                "adminCount": 0,
            }

        group_name = ""
        for tbl_key, tbl_cols in (("contact", contact_cols), ("stranger", stranger_cols)):
            actual_tbl = tables.get(tbl_key)
            if not actual_tbl or "username" not in tbl_cols:
                continue
            name_select = [
                f"{col} AS {col}" if col in tbl_cols else f"'' AS {col}"
                for col in ("remark", "nick_name", "alias")
            ]
            grow = conn.execute(
                f"SELECT {', '.join(name_select)} FROM {_quote_ident(actual_tbl)} WHERE username = ? LIMIT 1",
                (group_username,),
            ).fetchone()
            if grow is not None:
                group_name = (
                    _normalize_text(grow["remark"])
                    or _normalize_text(grow["nick_name"])
                    or _normalize_text(grow["alias"])
                )
                if group_name:
                    break
        if not group_name:
            group_name = group_username

        room_id = room_row["id"]
        owner_username = _normalize_text(room_row["owner"])
        admin_usernames: set[str] = _parse_delimited_usernames(room_row["admins"])
        ext_buffer = room_row["ext_buffer"]

        if not owner_username and "chat_room_info_detail" in tables:
            detail_cols = _get_table_columns(conn, tables["chat_room_info_detail"])
            detail_owner_col = next((c for c in ("owner_", "owner") if c in detail_cols), None)
            detail_user_col = next((c for c in ("username_", "username") if c in detail_cols), None)
            if detail_owner_col and detail_user_col:
                drow = conn.execute(
                    f"SELECT {detail_owner_col} FROM chat_room_info_detail WHERE {detail_user_col} = ? LIMIT 1",
                    (group_username,),
                ).fetchone()
                if drow is not None:
                    owner_username = _normalize_text(drow[0])

        def _coalesce_contact_col(col: str) -> str:
            parts: list[str] = []
            if col in contact_cols:
                parts.append(f"NULLIF(c.{col}, '')")
            if col in stranger_cols:
                parts.append(f"NULLIF(s.{col}, '')")
            parts.append("''")
            return f"COALESCE({', '.join(parts)})"

        member_flag_col = next((c for c in ("flag", "member_flag") if c in member_cols), None)
        member_role_col = "role" if "role" in member_cols else None
        extra_member_select = [
            f"cm.{member_flag_col} AS member_flag" if member_flag_col else "0 AS member_flag",
            f"cm.{member_role_col} AS member_role" if member_role_col else "'' AS member_role",
        ]
        joins = [
            "JOIN name2id nm ON nm.rowid = cm.member_id",
        ]
        if "contact" in tables and "username" in contact_cols:
            joins.append("LEFT JOIN contact c ON c.username = nm.username")
        if "stranger" in tables and "username" in stranger_cols:
            joins.append("LEFT JOIN stranger s ON s.username = nm.username")

        sql = (
            "SELECT nm.username AS username, "
            f"{_coalesce_contact_col('remark')} AS remark, "
            f"{_coalesce_contact_col('nick_name')} AS nick_name, "
            f"{_coalesce_contact_col('alias')} AS alias, "
            f"{', '.join(extra_member_select)} "
            "FROM chatroom_member cm "
            + " ".join(joins)
            + " WHERE cm.room_id = ? "
            "ORDER BY cm.rowid"
        )
        rows = conn.execute(sql, (room_id,)).fetchall()
    except HTTPException:
        raise
    except sqlite3.OperationalError as exc:
        if cancel_event is not None and cancel_event.is_set():
            raise _GroupMembersCancelled() from exc
        raise HTTPException(status_code=400, detail=f"Decrypted group member lookup failed: {exc}") from exc
    except sqlite3.Error as exc:
        raise HTTPException(status_code=400, detail=f"Decrypted group member lookup failed: {exc}") from exc
    finally:
        conn.close()

    if cancel_event is not None and cancel_event.is_set():
        raise _GroupMembersCancelled()

    raw_members: list[dict[str, Any]] = []
    seen_usernames: set[str] = set()
    for idx, row in enumerate(rows):
        member_username = _normalize_text(row["username"])
        if not member_username or member_username in seen_usernames:
            continue
        seen_usernames.add(member_username)
        member_flag = _to_int(row["member_flag"])
        member_role = _normalize_text(row["member_role"]).lower()
        if member_role == "owner" and not owner_username:
            owner_username = member_username
        elif member_role == "admin" or (member_flag & _CHATROOM_MEMBER_FLAG_ADMIN):
            admin_usernames.add(member_username)
        raw_members.append(
            {
                "username": member_username,
                "remark": _normalize_text(row["remark"]),
                "nickname": _normalize_text(row["nick_name"]),
                "alias": _normalize_text(row["alias"]),
                "_order": idx,
            }
        )

    member_usernames_list = [m["username"] for m in raw_members]
    member_usernames_set = set(member_usernames_list)
    if ext_buffer is not None:
        admin_usernames.update(
            _parse_chatroom_admin_usernames_from_ext_buffer(ext_buffer, member_usernames_set)
        )

    if cancel_event is not None and cancel_event.is_set():
        raise _GroupMembersCancelled()

    group_nicknames = (
        _load_group_nickname_map_from_contact_db(
            contact_db_path, group_username, member_usernames_list
        )
        if member_usernames_list
        else {}
    )
    recent_counts = (
        _load_group_recent_message_counts(
            account_dir,
            group_username,
            cancel_event=cancel_event,
        )
        if include_stats
        else None
    )

    if cancel_event is not None and cancel_event.is_set():
        raise _GroupMembersCancelled()

    enriched: list[dict[str, Any]] = []
    for item in raw_members:
        u = item["username"]
        group_nick = _normalize_text(group_nicknames.get(u, ""))
        remark = item["remark"]
        nickname = item["nickname"]
        alias = item["alias"]
        display_name = group_nick or remark or nickname or alias or u
        is_owner = bool(owner_username and u == owner_username)
        is_admin = bool((not is_owner) and (u in admin_usernames))
        role = "owner" if is_owner else ("admin" if is_admin else "member")
        enriched.append(
            {
                "username": u,
                "displayName": display_name,
                "groupNickname": group_nick,
                "remark": remark,
                "nickname": nickname,
                "alias": alias,
                "avatarPath": _build_avatar_url(account_dir.name, u),
                "role": role,
                "isOwner": is_owner,
                "isAdmin": is_admin,
                "recentMessageCount30d": int(recent_counts.get(u, 0)) if recent_counts is not None else None,
                "pinyinKey": _build_contact_pinyin_key(display_name),
                "_order": item["_order"],
            }
        )

    enriched.sort(
        key=lambda m: (
            0 if m["isOwner"] else (1 if m["isAdmin"] else 2),
            m["_order"],
        )
    )
    owner_count = sum(1 for m in enriched if m["isOwner"])
    admin_count = sum(1 for m in enriched if m["isAdmin"])
    return {
        "roomFound": True,
        "groupName": group_name,
        "members": enriched,
        "totalCount": len(enriched),
        "ownerCount": owner_count,
        "adminCount": admin_count,
    }


_GROUP_MEMBER_ROLE_LABELS: dict[str, str] = {
    "owner": "群主",
    "admin": "管理员",
    "member": "成员",
}

_GROUP_MEMBER_EXPORT_COLUMNS: tuple[tuple[str, str], ...] = (
    ("wxid", "wxid"),
    ("displayName", "显示名称"),
    ("groupNickname", "群昵称"),
    ("remark", "通讯录备注"),
    ("nickname", "微信昵称"),
    ("alias", "微信号"),
    ("roleLabel", "群身份"),
    ("recentMessageCount30d", "近30天发言数"),
)

_GROUP_MEMBER_PRIVACY_COLUMNS: tuple[tuple[str, str], ...] = (
    ("displayName", "显示名称（已脱敏）"),
    ("roleLabel", "群身份"),
    ("recentMessageCount30d", "近30天发言数"),
)

_GROUP_MEMBER_ALL_FIELD_KEYS: frozenset[str] = frozenset(k for k, _ in _GROUP_MEMBER_EXPORT_COLUMNS)
_GROUP_MEMBER_PLAINTEXT_FIELDS: frozenset[str] = frozenset(
    {"wxid", "username", "groupNickname", "remark", "nickname", "alias"}
)
_GROUP_MEMBER_PRIVACY_REDACTED_FIELDS: tuple[str, ...] = (
    "account",
    "groupUsername",
    "groupName",
    "wxid",
    "groupNickname",
    "remark",
    "nickname",
    "alias",
)
_GROUP_MEMBER_PRIVACY_GROUP_NAME = "已脱敏群聊"
_CSV_FORMULA_PREFIX_CHARS = ("=", "+", "-", "@", "\t", "\r")
_CSV_FORMULA_STRIPPED_PREFIX_CHARS = ("=", "+", "-", "@")


def _sanitize_csv_cell(value: Any) -> str:
    """Escape values that spreadsheet software may evaluate as formulas."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    text = str(value)
    if not text:
        return ""
    stripped = text.lstrip(" \t\r\n")
    if text[0] in _CSV_FORMULA_PREFIX_CHARS or (
        stripped and stripped[0] in _CSV_FORMULA_STRIPPED_PREFIX_CHARS
    ):
        return "'" + text
    return text


def _resolve_group_snapshot_time(
    account_dir: Path,
    database_dir: Path,
    snapshot_generation: str,
    contact_db_path: Path,
) -> str:
    if snapshot_generation != "legacy":
        pointer = get_current_snapshot(account_dir)
        if (
            pointer is not None
            and _normalize_text(pointer.get("generation_path")) == f"verified_snapshots/{snapshot_generation}"
        ):
            published = _normalize_text(pointer.get("published_at"))
            if published:
                return published
        manifest_path = database_dir.parents[1] / "manifest.json"
        if manifest_path.is_file():
            try:
                manifest_data = json.loads(manifest_path.read_text(encoding="utf-8"))
            except (OSError, ValueError, TypeError) as exc:
                raise SnapshotRegistryError(
                    f"无法读取或解析快照清单 {manifest_path.name}: {exc}"
                ) from exc
            if not isinstance(manifest_data, dict):
                raise SnapshotRegistryError(
                    f"快照清单格式无效 {manifest_path.name}: 期望 JSON 对象"
                )
            for key in ("published_at", "generated_at", "created_at"):
                ts_text = _normalize_text(manifest_data.get(key))
                if ts_text:
                    return ts_text
    mtime = contact_db_path.stat().st_mtime
    return datetime.fromtimestamp(mtime, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _load_group_members_panel_snapshot(
    *,
    account_dir: Path,
    group_username: str,
    include_stats: bool,
    cancel_event: Optional[threading.Event] = None,
) -> tuple[dict[str, Any], str, str, bool]:
    database_dir = resolve_account_database_dir(account_dir)
    snapshot_generation = (
        database_dir.parents[1].name if database_dir != account_dir else "legacy"
    )
    contact_db_path = database_dir / "contact.db"
    if not contact_db_path.is_file():
        raise HTTPException(status_code=400, detail="Decrypted contact database unavailable.")
    snapshot_time = _resolve_group_snapshot_time(
        account_dir,
        database_dir,
        snapshot_generation,
        contact_db_path,
    )

    # A legacy WAL commit need not touch the main database's size or timestamp.
    cache_key = (account_dir.resolve(), database_dir.resolve(), group_username, bool(include_stats))
    now = time.monotonic()
    with _GROUP_MEMBERS_CACHE_LOCK:
        cached_entry = _GROUP_MEMBERS_CACHE.get(cache_key) if snapshot_generation != "legacy" else None
        if cached_entry is not None:
            cached_at, cached_payload = cached_entry
            if (now - cached_at) < _GROUP_MEMBERS_CACHE_TTL_SECONDS:
                return cached_payload, snapshot_generation, snapshot_time, True
            _GROUP_MEMBERS_CACHE.pop(cache_key, None)

    payload = _build_group_members_panel_data(
        account_dir=account_dir,
        contact_db_path=contact_db_path,
        group_username=group_username,
        include_stats=bool(include_stats),
        cancel_event=cancel_event,
    )
    if snapshot_generation == "legacy":
        return payload, snapshot_generation, snapshot_time, False
    with _GROUP_MEMBERS_CACHE_LOCK:
        expired_keys = [
            k
            for k, (ts, _) in _GROUP_MEMBERS_CACHE.items()
            if (now - ts) >= _GROUP_MEMBERS_CACHE_TTL_SECONDS
        ]
        for k in expired_keys:
            _GROUP_MEMBERS_CACHE.pop(k, None)
        if len(_GROUP_MEMBERS_CACHE) >= _GROUP_MEMBERS_CACHE_MAX_ENTRIES:
            oldest_key = min(_GROUP_MEMBERS_CACHE.items(), key=lambda kv: kv[1][0])[0]
            _GROUP_MEMBERS_CACHE.pop(oldest_key, None)
        _GROUP_MEMBERS_CACHE[cache_key] = (now, payload)
    return payload, snapshot_generation, snapshot_time, False


def _validate_group_export_target(account: str, username: str) -> tuple[Path, str]:
    req_account = _normalize_text(account)
    if not req_account:
        raise HTTPException(status_code=400, detail="请指定账号。")
    group_username = _normalize_text(username)
    if (
        not group_username
        or any(ch in group_username for ch in ("/", "\\", "\x00"))
        or any(ord(ch) < 32 for ch in group_username)
    ):
        raise HTTPException(status_code=400, detail="无效的群聊标识。")
    if not group_username.endswith("@chatroom"):
        raise HTTPException(status_code=400, detail="仅支持导出群聊成员名单，当前会话不是群聊。")
    try:
        account_dir = _resolve_account_dir(req_account)
    except SnapshotRegistryError as exc:
        raise HTTPException(
            status_code=409,
            detail=f"当前快照不可用或已损坏，请检查快照状态：{exc}",
        ) from exc
    if account_dir.name != req_account:
        raise HTTPException(status_code=409, detail="账号已变化，请重新确认。")
    return account_dir, group_username


def _resolve_group_export_columns(
    *,
    privacy_mode: bool,
    include_plaintext_fields: bool,
    fields: Optional[list[str]],
) -> list[tuple[str, str]]:
    normalized_fields: Optional[list[str]] = None
    if fields is not None:
        cleaned_list = [_normalize_text(item) for item in fields if _normalize_text(item)]
        if not cleaned_list:
            raise HTTPException(status_code=422, detail="导出字段列表不能为空。")
        valid_inputs = _GROUP_MEMBER_ALL_FIELD_KEYS | {"username"}
        unknown = [f for f in cleaned_list if f not in valid_inputs]
        if unknown:
            raise HTTPException(status_code=422, detail=f"不支持的导出字段：{', '.join(unknown)}")
        normalized_fields = cleaned_list

    if privacy_mode:
        if include_plaintext_fields:
            raise HTTPException(
                status_code=403,
                detail="隐私模式下禁止明文导出 wxid、群昵称、备注、昵称或微信号等未授权字段。",
            )
        if normalized_fields is not None:
            forbidden = [f for f in normalized_fields if f in _GROUP_MEMBER_PLAINTEXT_FIELDS]
            if forbidden:
                raise HTTPException(
                    status_code=403,
                    detail=f"隐私模式下禁止明文导出未授权字段：{', '.join(forbidden)}",
                )
            privacy_map = dict(_GROUP_MEMBER_PRIVACY_COLUMNS)
            selected: list[tuple[str, str]] = []
            seen: set[str] = set()
            for key in normalized_fields:
                if key in privacy_map and key not in seen:
                    seen.add(key)
                    selected.append((key, privacy_map[key]))
            if not selected:
                raise HTTPException(status_code=422, detail="导出字段列表不能为空。")
            return selected
        return list(_GROUP_MEMBER_PRIVACY_COLUMNS)

    if normalized_fields is not None:
        full_map = dict(_GROUP_MEMBER_EXPORT_COLUMNS)
        selected = []
        seen = set()
        for raw_key in normalized_fields:
            key = "wxid" if raw_key == "username" else raw_key
            if key in full_map and key not in seen:
                seen.add(key)
                selected.append((key, full_map[key]))
        return selected
    return list(_GROUP_MEMBER_EXPORT_COLUMNS)


def _build_group_member_export_rows(
    panel_members: list[dict[str, Any]],
    *,
    privacy_mode: bool,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for idx, member in enumerate(panel_members, start=1):
        role = _normalize_text(member.get("role")) or "member"
        role_label = _GROUP_MEMBER_ROLE_LABELS.get(role, "成员")
        recent_count = member.get("recentMessageCount30d")
        if privacy_mode:
            rows.append(
                {
                    "index": idx,
                    "displayName": f"成员 {idx:04d}",
                    "role": role,
                    "roleLabel": role_label,
                    "isOwner": bool(member.get("isOwner")),
                    "isAdmin": bool(member.get("isAdmin")),
                    "recentMessageCount30d": recent_count,
                }
            )
        else:
            rows.append(
                {
                    "wxid": _normalize_text(member.get("username")),
                    "displayName": _normalize_text(member.get("displayName")),
                    "groupNickname": _normalize_text(member.get("groupNickname")),
                    "remark": _normalize_text(member.get("remark")),
                    "nickname": _normalize_text(member.get("nickname")),
                    "alias": _normalize_text(member.get("alias")),
                    "role": role,
                    "roleLabel": role_label,
                    "isOwner": bool(member.get("isOwner")),
                    "isAdmin": bool(member.get("isAdmin")),
                    "recentMessageCount30d": recent_count,
                }
            )
    return rows


def _compute_group_members_preview_id(
    *,
    account: str,
    group_username: str,
    group_name: str,
    snapshot_generation: str,
    privacy_mode: bool,
    include_stats: bool,
    columns: list[tuple[str, str]],
    rows: list[dict[str, Any]],
) -> str:
    material = json.dumps(
        [
            account,
            group_username,
            group_name,
            snapshot_generation,
            bool(privacy_mode),
            bool(include_stats),
            [key for key, _ in columns],
            rows,
        ],
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(material).hexdigest()


def _serialize_group_members_csv(
    rows: list[dict[str, Any]],
    columns: list[tuple[str, str]],
) -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\r\n")
    writer.writerow([label for _, label in columns])
    for row in rows:
        writer.writerow([_sanitize_csv_cell(row.get(key)) for key, _ in columns])
    return buf.getvalue().encode("utf-8-sig")


def _serialize_group_members_json(
    *,
    account: str,
    group_username: str,
    group_name: str,
    source: str,
    privacy_mode: bool,
    include_stats: bool,
    snapshot_generation: str,
    snapshot_time: str,
    exported_at: str,
    total_count: int,
    owner_count: int,
    admin_count: int,
    columns: list[tuple[str, str]],
    rows: list[dict[str, Any]],
) -> bytes:
    selected_keys = {key for key, _ in columns}
    serialized_members: list[dict[str, Any]] = []
    for row in rows:
        if privacy_mode:
            item: dict[str, Any] = {"index": row["index"]}
            if "displayName" in selected_keys:
                item["displayName"] = row["displayName"]
            if "roleLabel" in selected_keys:
                item["role"] = row["role"]
                item["roleLabel"] = row["roleLabel"]
                item["isOwner"] = row["isOwner"]
                item["isAdmin"] = row["isAdmin"]
            if "recentMessageCount30d" in selected_keys:
                item["recentMessageCount30d"] = row["recentMessageCount30d"]
            serialized_members.append(item)
        else:
            item = {}
            for key in ("wxid", "displayName", "groupNickname", "remark", "nickname", "alias"):
                if key in selected_keys:
                    item[key] = row[key]
            if "roleLabel" in selected_keys:
                item["role"] = row["role"]
                item["roleLabel"] = row["roleLabel"]
                item["isOwner"] = row["isOwner"]
                item["isAdmin"] = row["isAdmin"]
            if "recentMessageCount30d" in selected_keys:
                item["recentMessageCount30d"] = row["recentMessageCount30d"]
            serialized_members.append(item)

    payload = {
        "schemaVersion": 1,
        "exportType": "group_members",
        "exportedAt": exported_at,
        "account": "hidden" if privacy_mode else account,
        "source": source,
        "privacyMode": bool(privacy_mode),
        "redactedFields": list(_GROUP_MEMBER_PRIVACY_REDACTED_FIELDS) if privacy_mode else [],
        "group": {
            "username": "" if privacy_mode else group_username,
            "name": _GROUP_MEMBER_PRIVACY_GROUP_NAME if privacy_mode else group_name,
        },
        "snapshot": {
            "generation": snapshot_generation,
            "publishedAt": snapshot_time,
        },
        "statsWindowDays": _GROUP_MEMBERS_STATS_WINDOW_DAYS,
        "includeStats": bool(include_stats),
        "summary": {
            "totalCount": int(total_count),
            "ownerCount": int(owner_count),
            "adminCount": int(admin_count),
        },
        "members": serialized_members,
    }
    return (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


async def _run_cancellable_group_members_work(
    request: Request,
    fn: Callable[[threading.Event], Any],
) -> Any:
    cancel_event = threading.Event()
    worker_task = asyncio.create_task(asyncio.to_thread(fn, cancel_event))

    async def _watch_disconnect() -> None:
        while not worker_task.done():
            if await request.is_disconnected():
                cancel_event.set()
                return
            await asyncio.sleep(0.05)

    watcher_task = asyncio.create_task(_watch_disconnect())
    try:
        return await worker_task
    except asyncio.CancelledError:
        cancel_event.set()
        try:
            await asyncio.wait_for(asyncio.shield(worker_task), timeout=5.0)
        except (asyncio.TimeoutError, Exception) as exc:
            logger.warning("[group_members_export] worker cleanup wait did not finish cleanly: %s", exc)
        raise
    except _GroupMembersCancelled as exc:
        raise HTTPException(
            status_code=499,
            detail="群成员导出请求已取消。",
        ) from exc
    except SnapshotRegistryError as exc:
        raise HTTPException(
            status_code=409,
            detail=f"当前快照不可用或已变更，请重试：{exc}",
        ) from exc
    finally:
        cancel_event.set()
        watcher_task.cancel()
        try:
            await watcher_task
        except asyncio.CancelledError:
            pass


@router.get("/api/chat/contacts/group_members", summary="分页获取群成员（含角色、群昵称、近30天发言统计与缓存）")
def get_chat_group_members(
    request: Request,
    account: Optional[str] = None,
    username: str = "",
    limit: int = 40,
    offset: int = 0,
    keyword: Optional[str] = None,
    include_stats: bool = True,
    source: Optional[str] = None,
):
    account_dir = _resolve_account_dir(account)
    base_url = str(request.base_url).rstrip("/")
    group_username = _normalize_text(username)
    if not group_username:
        raise HTTPException(status_code=400, detail="username is required.")
    if limit < 1 or offset < 0:
        raise HTTPException(status_code=400, detail="limit must be positive and offset must not be negative.")
    clamped_limit = min(int(limit), 2000)

    def read_panel(_source_active: str) -> tuple[dict[str, Any], str, str, bool]:
        return _load_group_members_panel_snapshot(
            account_dir=account_dir,
            group_username=group_username,
            include_stats=bool(include_stats),
        )

    (panel, snapshot_generation, snapshot_time, from_cache), _ = _run_contacts_read(
        source=source,
        read=read_panel,
    )

    all_members: list[dict[str, Any]] = panel["members"]
    kw = _normalize_text(keyword).lower()
    if kw:
        filtered_members = [
            m
            for m in all_members
            if kw in m["displayName"].lower()
            or kw in m["groupNickname"].lower()
            or kw in m["remark"].lower()
            or kw in m["nickname"].lower()
            or kw in m["alias"].lower()
            or kw in m["username"].lower()
            or kw in m["pinyinKey"].lower()
        ]
    else:
        filtered_members = all_members

    filtered_count = len(filtered_members)
    page_rows = filtered_members[offset : offset + clamped_limit]
    has_more = (offset + len(page_rows)) < filtered_count

    members = [
        {
            "username": m["username"],
            "displayName": m["displayName"],
            "groupNickname": m["groupNickname"],
            "remark": m["remark"],
            "nickname": m["nickname"],
            "alias": m["alias"],
            "avatar": base_url + m["avatarPath"],
            "role": m["role"],
            "isOwner": m["isOwner"],
            "isAdmin": m["isAdmin"],
            "recentMessageCount30d": m["recentMessageCount30d"],
            "pinyinKey": m["pinyinKey"],
        }
        for m in page_rows
    ]
    return {
        "status": "success",
        "account": account_dir.name,
        "username": group_username,
        "groupName": panel.get("groupName") or group_username,
        "snapshotGeneration": snapshot_generation,
        "snapshotTime": snapshot_time,
        "totalCount": panel["totalCount"],
        "filteredCount": filtered_count,
        "ownerCount": panel["ownerCount"],
        "adminCount": panel["adminCount"],
        "statsWindowDays": _GROUP_MEMBERS_STATS_WINDOW_DAYS,
        "cached": from_cache,
        "members": members,
        "hasMore": has_more,
        "nextOffset": offset + len(members),
    }


@router.post("/api/chat/contacts/group_members/export/preview", summary="预览群成员名单导出元信息")
async def preview_group_members_export(
    request: Request,
    req: GroupMembersExportPreviewRequest,
):
    local_only(request)
    account_dir, group_username = _validate_group_export_target(req.account, req.username)
    privacy_mode = bool(req.privacy_mode)
    columns = _resolve_group_export_columns(
        privacy_mode=privacy_mode,
        include_plaintext_fields=bool(req.include_plaintext_fields),
        fields=req.fields,
    )

    def _work(cancel_event: threading.Event) -> dict[str, Any]:
        with account_work(account_dir):
            (panel, snapshot_gen, snapshot_time, _from_cache), source_norm = _run_contacts_read(
                source=req.source,
                read=lambda _src: _load_group_members_panel_snapshot(
                    account_dir=account_dir,
                    group_username=group_username,
                    include_stats=bool(req.include_stats),
                    cancel_event=cancel_event,
                ),
            )
            if not panel.get("roomFound"):
                raise HTTPException(
                    status_code=404,
                    detail="当前账号下未找到该群聊，请确认账号与群聊归属。",
                )
            group_name = _normalize_text(panel.get("groupName")) or group_username
            rows = _build_group_member_export_rows(panel["members"], privacy_mode=privacy_mode)
            preview_id = _compute_group_members_preview_id(
                account=account_dir.name,
                group_username=group_username,
                group_name=group_name,
                snapshot_generation=snapshot_gen,
                privacy_mode=privacy_mode,
                include_stats=bool(req.include_stats),
                columns=columns,
                rows=rows,
            )
            return {
                "status": "success",
                "account": "hidden" if privacy_mode else account_dir.name,
                "username": "" if privacy_mode else group_username,
                "groupName": _GROUP_MEMBER_PRIVACY_GROUP_NAME if privacy_mode else group_name,
                "source": source_norm,
                "privacyMode": privacy_mode,
                "redactedFields": list(_GROUP_MEMBER_PRIVACY_REDACTED_FIELDS) if privacy_mode else [],
                "columns": [{"key": k, "label": label} for k, label in columns],
                "snapshotGeneration": snapshot_gen,
                "snapshotTime": snapshot_time,
                "totalCount": panel["totalCount"],
                "ownerCount": panel["ownerCount"],
                "adminCount": panel["adminCount"],
                "statsWindowDays": _GROUP_MEMBERS_STATS_WINDOW_DAYS,
                "includeStats": bool(req.include_stats),
                "previewId": preview_id,
            }

    return await _run_cancellable_group_members_work(request, _work)


@router.post("/api/chat/contacts/group_members/export", summary="导出群成员名单为 CSV 或 JSON")
async def export_group_members(
    request: Request,
    req: GroupMembersExportRequest,
):
    local_only(request)
    fmt = _normalize_text(req.format).lower()
    if fmt not in {"csv", "json"}:
        raise HTTPException(status_code=400, detail="仅支持导出为 CSV 或 JSON 格式。")
    response_mode = _normalize_text(req.response_mode).lower() or "json"
    if response_mode not in {"json", "file"}:
        raise HTTPException(status_code=400, detail="不支持的导出返回模式。")

    account_dir, group_username = _validate_group_export_target(req.account, req.username)
    privacy_mode = bool(req.privacy_mode)
    columns = _resolve_group_export_columns(
        privacy_mode=privacy_mode,
        include_plaintext_fields=bool(req.include_plaintext_fields),
        fields=req.fields,
    )

    output_dir_path: Optional[Path] = None
    output_dir_raw = _normalize_text(req.output_dir)
    if output_dir_raw:
        if "\x00" in output_dir_raw:
            raise HTTPException(status_code=400, detail="output_dir 路径无效。")
        candidate_dir = Path(output_dir_raw).expanduser()
        if not candidate_dir.is_absolute():
            raise HTTPException(status_code=400, detail="output_dir 必须是绝对路径。")
        output_dir_path = candidate_dir

    def _work(cancel_event: threading.Event) -> tuple[dict[str, Any], bytes, str]:
        with account_work(account_dir):
            (panel, snapshot_gen, snapshot_time, _from_cache), source_norm = _run_contacts_read(
                source=req.source,
                read=lambda _src: _load_group_members_panel_snapshot(
                    account_dir=account_dir,
                    group_username=group_username,
                    include_stats=bool(req.include_stats),
                    cancel_event=cancel_event,
                ),
            )
            if not panel.get("roomFound"):
                raise HTTPException(
                    status_code=404,
                    detail="当前账号下未找到该群聊，请确认账号与群聊归属。",
                )
            group_name = _normalize_text(panel.get("groupName")) or group_username
            rows = _build_group_member_export_rows(panel["members"], privacy_mode=privacy_mode)
            current_preview_id = _compute_group_members_preview_id(
                account=account_dir.name,
                group_username=group_username,
                group_name=group_name,
                snapshot_generation=snapshot_gen,
                privacy_mode=privacy_mode,
                include_stats=bool(req.include_stats),
                columns=columns,
                rows=rows,
            )
            expected_preview = _normalize_text(req.preview_id)
            if expected_preview and expected_preview != current_preview_id:
                raise HTTPException(
                    status_code=409,
                    detail="群成员快照或导出配置已变化，请重新预览后再导出。",
                )
            if cancel_event.is_set():
                raise _GroupMembersCancelled()

            export_id = uuid.uuid4().hex
            now_utc = datetime.now(timezone.utc)
            exported_at = now_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
            ts_slug = now_utc.strftime("%Y%m%d_%H%M%S")
            if privacy_mode:
                file_name = f"group_members_redacted_{ts_slug}_{export_id[:8]}.{fmt}"
            else:
                safe_group = _safe_export_part(group_username.removesuffix("@chatroom") or group_username)
                file_name = f"group_members_{safe_group}_{ts_slug}_{export_id[:8]}.{fmt}"

            if fmt == "csv":
                payload_bytes = _serialize_group_members_csv(rows, columns)
                mime_type = "text/csv; charset=utf-8"
            else:
                payload_bytes = _serialize_group_members_json(
                    account=account_dir.name,
                    group_username=group_username,
                    group_name=group_name,
                    source=source_norm,
                    privacy_mode=privacy_mode,
                    include_stats=bool(req.include_stats),
                    snapshot_generation=snapshot_gen,
                    snapshot_time=snapshot_time,
                    exported_at=exported_at,
                    total_count=panel["totalCount"],
                    owner_count=panel["ownerCount"],
                    admin_count=panel["adminCount"],
                    columns=columns,
                    rows=rows,
                )
                mime_type = "application/json; charset=utf-8"

            manifest = file_checksums(file_name, payload_bytes, export_id)
            sha256_hex = manifest["files"][0]["sha256"]
            checksums_json = json.dumps(manifest, ensure_ascii=False, separators=(",", ":"))
            checksums_file_name = file_name + ".checksums.json"

            output_path_str = ""
            integrity_manifest_path_str = ""
            if output_dir_path is not None:
                if cancel_event.is_set():
                    raise _GroupMembersCancelled()
                try:
                    output_dir_path.mkdir(parents=True, exist_ok=True)
                except OSError as exc:
                    raise HTTPException(
                        status_code=400,
                        detail=f"无法准备导出目录: {exc}",
                    ) from exc
                target_path = output_dir_path / file_name
                try:
                    target_path.write_bytes(payload_bytes)
                    manifest_path = write_file_checksums(target_path, export_id)
                except OSError as exc:
                    cleanup_note = ""
                    try:
                        remove_file_export_artifacts(target_path)
                    except Exception as cleanup_exc:
                        logger.warning(
                            "[group_members_export] failed to clean up partial export artifact %s: %s",
                            target_path.name,
                            cleanup_exc,
                        )
                        cleanup_note = f"（清理残余文件失败: {cleanup_exc}）"
                    raise HTTPException(
                        status_code=500,
                        detail=f"写入群成员导出文件失败: {exc}{cleanup_note}",
                    ) from exc
                output_path_str = str(target_path)
                integrity_manifest_path_str = str(manifest_path)

            result = {
                "status": "success",
                "account": "hidden" if privacy_mode else account_dir.name,
                "username": "" if privacy_mode else group_username,
                "groupName": _GROUP_MEMBER_PRIVACY_GROUP_NAME if privacy_mode else group_name,
                "source": source_norm,
                "format": fmt,
                "privacyMode": privacy_mode,
                "redactedFields": list(_GROUP_MEMBER_PRIVACY_REDACTED_FIELDS) if privacy_mode else [],
                "snapshotGeneration": snapshot_gen,
                "snapshotTime": snapshot_time,
                "exportedAt": exported_at,
                "totalCount": panel["totalCount"],
                "ownerCount": panel["ownerCount"],
                "adminCount": panel["adminCount"],
                "statsWindowDays": _GROUP_MEMBERS_STATS_WINDOW_DAYS,
                "includeStats": bool(req.include_stats),
                "previewId": current_preview_id,
                "fileName": file_name,
                "mimeType": mime_type,
                "byteLength": len(payload_bytes),
                "integrityFormat": "xwechat-sha256",
                "sha256": sha256_hex,
                "checksumsFileName": checksums_file_name,
                "checksums": checksums_json,
                "outputPath": output_path_str,
                "integrityManifestPath": integrity_manifest_path_str,
                "content": payload_bytes.decode("utf-8"),
                "contentBase64": base64.b64encode(payload_bytes).decode("ascii"),
            }
            return result, payload_bytes, mime_type

    result, payload_bytes, mime_type = await _run_cancellable_group_members_work(request, _work)
    if response_mode == "file":
        return Response(
            content=payload_bytes,
            media_type=mime_type,
            headers={
                "Content-Disposition": f'attachment; filename="{result["fileName"]}"',
                "X-Export-SHA256": result["sha256"],
                "X-Export-Integrity-Format": "xwechat-sha256",
                "X-Export-Checksums-FileName": result["checksumsFileName"],
                "X-Snapshot-Generation": result["snapshotGeneration"],
                "X-Snapshot-Time": result["snapshotTime"],
                "X-Privacy-Mode": "true" if result["privacyMode"] else "false",
                "Cache-Control": "no-store",
            },
        )
    return result


@router.get("/api/chat/contacts", summary="获取联系人列表")
def list_chat_contacts(
    request: Request,
    account: Optional[str] = None,
    source: Optional[str] = None,
    keyword: Optional[str] = None,
    include_friends: bool = True,
    include_groups: bool = True,
    include_enterprise_friends: Optional[bool] = None,
    include_enterprise_groups: Optional[bool] = None,
    include_officials: bool = True,
    include_official_subscriptions: Optional[bool] = None,
    include_official_services: Optional[bool] = None,
    include_former_friends: bool = False,
    include_blocked: bool = False,
):
    account_dir = _resolve_account_dir(account)
    base_url = str(request.base_url).rstrip("/")

    (all_contacts, haystacks, cached_counts), source_norm = _run_contacts_read(
        source=source,
        read=lambda _source_active: _get_cached_contacts_roster(
            account_dir=account_dir,
            base_url=base_url,
        ),
    )

    kw = _normalize_text(keyword or "").lower()
    if kw:
        matched_contacts = [
            item
            for item, haystack in zip(all_contacts, haystacks)
            if any(kw in field for field in haystack)
        ]
        counts = _build_counts(matched_contacts)
    else:
        matched_contacts = all_contacts
        counts = dict(cached_counts)

    contacts = _filter_contacts_by_type(
        matched_contacts,
        include_friends=bool(include_friends),
        include_groups=bool(include_groups),
        include_enterprise_friends=include_enterprise_friends,
        include_enterprise_groups=include_enterprise_groups,
        include_officials=bool(include_officials),
        include_official_subscriptions=include_official_subscriptions,
        include_official_services=include_official_services,
        include_former_friends=bool(include_former_friends),
        include_blocked=bool(include_blocked),
    )

    return JSONResponse(
        content={
            "status": "success",
            "account": account_dir.name,
            "source": source_norm,
            "total": len(contacts),
            "counts": counts,
            "snapshotGeneration": snapshot_generation(account_dir),
            "contacts": contacts,
        }
    )


_FORBIDDEN_SNAPSHOT_DIFF_PATH_PARAMS = frozenset({
    "path",
    "db_path",
    "database_path",
    "contact_db",
    "contact_db_path",
    "current_path",
    "previous_path",
    "base_path",
    "target_path",
    "generation_path",
})


def _load_snapshot_auxiliary_contact_metadata(
    contact_db_path: Path,
    *,
    cancel_event: Optional[threading.Event] = None,
    on_cancelled: Optional[Callable[[], BaseException]] = None,
) -> tuple[dict[str, int], set[str]]:
    """Read optional biz_info and enterprise group flags strictly read-only from contact.db."""
    official_types: dict[str, int] = {}
    enterprise_groups: set[str] = set()
    conn = open_sqlite_readonly(contact_db_path)
    conn.row_factory = sqlite3.Row
    if cancel_event is not None:
        conn.set_progress_handler(lambda: 1 if cancel_event.is_set() else 0, 1000)
    try:
        tables = {
            _normalize_text(row[0]).lower(): _normalize_text(row[0])
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            if row and _normalize_text(row[0])
        }
        biz_table = tables.get("biz_info")
        if biz_table:
            biz_cols = _get_table_columns(conn, biz_table)
            if "username" in biz_cols and "type" in biz_cols:
                for row in conn.execute(f"SELECT username, type FROM {_quote_ident(biz_table)}").fetchall():
                    username = _normalize_text(row["username"])
                    account_type = _to_optional_int(row["type"])
                    if username and account_type is not None:
                        official_types[username] = account_type
        detail_table = tables.get("chat_room_info_detail")
        if detail_table:
            detail_cols = _get_table_columns(conn, detail_table)
            if "username_" in detail_cols and "chat_room_status_" in detail_cols:
                rows = conn.execute(
                    f"SELECT username_ FROM {_quote_ident(detail_table)} "
                    "WHERE (chat_room_status_ & 131072) != 0"
                ).fetchall()
                for row in rows:
                    username = _normalize_text(row[0] if row else "")
                    if username.endswith("@chatroom"):
                        enterprise_groups.add(username)
        return official_types, enterprise_groups
    except sqlite3.OperationalError as exc:
        if cancel_event is not None and cancel_event.is_set():
            raise (on_cancelled() if on_cancelled is not None else exc) from exc
        raise sqlite3.DatabaseError(f"Cannot read contact metadata from {contact_db_path}: {exc}") from exc
    finally:
        conn.close()


def load_snapshot_contacts_map(
    contact_db_path: Path,
    *,
    cancel_event: Optional[threading.Event] = None,
    on_cancelled: Optional[Callable[[], BaseException]] = None,
) -> dict[str, dict[str, Any]]:
    """Read and normalize the complete contact roster from one snapshot's contact.db only.

    Never reads session.db, never synthesizes session groups, and omits avatar URLs.
    """
    contact_rows = _load_contact_rows_map(
        contact_db_path,
        include_stranger=True,
        readonly=True,
        strict=True,
        cancel_event=cancel_event,
        on_cancelled=on_cancelled,
    )
    official_account_type_map, enterprise_group_usernames = _load_snapshot_auxiliary_contact_metadata(
        contact_db_path,
        cancel_event=cancel_event,
        on_cancelled=on_cancelled,
    )

    normalized: dict[str, dict[str, Any]] = {}
    for idx, (username, row) in enumerate(contact_rows.items()):
        if cancel_event is not None and idx % 200 == 0 and cancel_event.is_set():
            raise (on_cancelled() if on_cancelled is not None else RuntimeError("Contact normalization cancelled"))

        allow_verified_stranger = (
            _normalize_text(row.get("_table")) == "stranger"
            and _to_int(row.get("verify_flag")) != 0
        )
        if not _is_valid_contact_username(username) and not allow_verified_stranger:
            continue

        contact_type = _infer_contact_type(username, row)
        if contact_type is None:
            continue
        if contact_type == "friend" and _is_allowed_enterprise_openim_by_local_type(
            username,
            _to_int(row.get("local_type")),
        ):
            contact_type = "enterprise_friend"
        elif contact_type == "group" and username in enterprise_group_usernames:
            contact_type = "enterprise_group"

        display_name = _pick_display_name(row, username) or username
        item: dict[str, Any] = {
            "username": username,
            "displayName": display_name,
            "remark": _normalize_text(row.get("remark")),
            "nickname": _normalize_text(row.get("nick_name")),
            "alias": _normalize_text(row.get("alias")),
            "type": contact_type,
        }
        _attach_official_account_kind(item, official_account_type_map)
        normalized[username] = item
    return normalized


@router.get("/api/chat/contacts/changes", summary="对比同一账号两次已发布通讯录快照的变更")
async def get_chat_contact_changes(
    request: Request,
    account: str = Query(..., min_length=1, pattern=r"\S"),
    category: str = Query("all"),
    keyword: Optional[str] = Query(None),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    current_generation: Optional[str] = Query(None),
    previous_generation: Optional[str] = Query(None),
):
    from ..snapshot_diff import (
        SnapshotDiffCancelled,
        SnapshotDiffError,
        compare_account_contact_snapshots,
    )

    local_only(request)
    for forbidden in request.query_params.keys():
        if forbidden.lower() in _FORBIDDEN_SNAPSHOT_DIFF_PATH_PARAMS:
            raise HTTPException(
                status_code=422,
                detail={
                    "code": "invalid_parameter",
                    "message": "不允许从前端传入数据库或快照路径。",
                },
            )

    cancel_event = threading.Event()
    worker_task = asyncio.create_task(
        asyncio.to_thread(
            compare_account_contact_snapshots,
            account,
            category=category,
            keyword=keyword,
            limit=limit,
            offset=offset,
            current_generation=current_generation,
            previous_generation=previous_generation,
            cancel_event=cancel_event,
        )
    )

    async def _watch_disconnect() -> None:
        while not worker_task.done():
            if await request.is_disconnected():
                cancel_event.set()
                return
            await asyncio.sleep(0.05)

    watcher_task = asyncio.create_task(_watch_disconnect())
    try:
        return await worker_task
    except asyncio.CancelledError:
        cancel_event.set()
        try:
            await asyncio.wait_for(asyncio.shield(worker_task), timeout=5.0)
        except BaseException:
            pass
        raise
    except SnapshotDiffCancelled as exc:
        raise HTTPException(
            status_code=499,
            detail={
                "code": "snapshot_diff_cancelled",
                "message": "通讯录快照对比请求已取消。",
            },
        ) from exc
    except SnapshotDiffError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail={
                "code": exc.code,
                "message": exc.message,
            },
        ) from exc
    finally:
        cancel_event.set()
        watcher_task.cancel()
        try:
            await watcher_task
        except asyncio.CancelledError:
            pass


_VCARD_PHONE_DELIMITER_RE = re.compile(r"[,，;；、\r\n]+")
_VCARD_PHONE_FRAGMENT_RE = re.compile(r"\+?[0-9() .-]*[0-9][0-9() .-]*")


def _parse_vcard_phones(raw_phone: Any) -> tuple[list[str], list[str]]:
    raw = _normalize_text(raw_phone)
    if not raw:
        return [], []

    phones: list[str] = []
    seen_valid: set[str] = set()
    invalid: list[str] = []
    seen_invalid: set[str] = set()

    non_empty = [part.strip() for part in _VCARD_PHONE_DELIMITER_RE.split(raw) if part.strip()]
    if not non_empty:
        return [], [raw]

    for fragment in non_empty:
        if _VCARD_PHONE_FRAGMENT_RE.fullmatch(fragment):
            if fragment not in seen_valid:
                seen_valid.add(fragment)
                phones.append(fragment)
        else:
            if fragment not in seen_invalid:
                seen_invalid.add(fragment)
                invalid.append(fragment)

    return phones, invalid


def _format_vcard_phone_error(invalid_phones: list[str]) -> str:
    if not invalid_phones:
        return ""
    return f"电话字段包含无效号码片段：{'、'.join(invalid_phones)}"


def _vcard_line(key: str, value: str) -> str:
    value = (value.replace("\\", "\\\\").replace("\r\n", "\n").replace("\r", "\n")
             .replace("\n", "\\n").replace(",", "\\,").replace(";", "\\;"))
    # RFC 6350 section 3.2 folds at UTF-8 byte boundaries, counting the continuation space.
    lines = []
    part = key + ":"
    size = len(part)
    for char in value:
        width = len(char.encode("utf-8"))
        if size + width > 75:
            lines.append(part)
            part, size = " ", 1
        part += char
        size += width
    lines.append(part)
    return "\r\n".join(lines)


@router.post("/api/chat/contacts/export/vcf", summary="预览或生成已选择的个人好友名片")
def contact_vcards(request: Request, req: ContactExportScope):
    local_only(request)
    if not req.account:
        raise HTTPException(400, "请指定账号。")
    return _contact_vcards(_resolve_account_dir(req.account), req)


def _contact_vcards(account_dir: Path, req: ContactExportScope):
    if not req.contact_types.friends:
        raise HTTPException(400, "请勾选个人好友。")
    if account_dir.name != req.account:
        raise HTTPException(409, "联系人账号已变化。")
    contacts = _collect_contacts_for_account(
        account_dir=account_dir, base_url="", source=req.source, keyword=req.keyword,
        include_friends=True, include_groups=False, include_officials=False,
        include_enterprise_friends=False, include_enterprise_groups=False, vcf=True,
    )
    cards = []
    for row in contacts:
        phones, invalid_phones = _parse_vcard_phones(row["phone"])
        phone_error = _format_vcard_phone_error(invalid_phones)
        cards.append({
            "username": row["username"],
            "name": row["nickname"] or row["displayName"],
            "remark": row["remark"],
            "phone": ", ".join(phones) if (phones and not invalid_phones) else row["phone"],
            "phones": phones,
            "invalidPhones": invalid_phones,
            "phoneValid": not invalid_phones,
            "phoneError": phone_error,
        })
    preview = hashlib.sha256(json.dumps([req.account, req.keyword or "", cards], ensure_ascii=False).encode()).hexdigest()
    selected = req.selected_usernames
    if selected is None and req.preview_id is None:
        return {"account": req.account, "cards": cards, "previewId": preview}
    if not selected or len(set(selected)) != len(selected):
        raise HTTPException(400, "请勾选个人好友，不能重复选择。")
    if preview != req.preview_id:
        raise HTTPException(409, "联系人或筛选条件已变化，请重新预览。")
    by_id = {row["username"]: row for row in cards}
    lines = []
    for username in selected:
        if username not in by_id:
            raise HTTPException(400, "名单含有不属于此账号或当前筛选范围的个人好友。")
        card = by_id[username]
        if card["invalidPhones"]:
            raise HTTPException(
                422,
                f"所选好友的电话字段格式不正确：{card['name']}（{card['phoneError']}），请核对后重新选择。",
            )
        uid = uuid.uuid5(uuid.NAMESPACE_URL, f"xwechat:{req.account}/{username}")
        lines.extend(["BEGIN:VCARD", "VERSION:4.0", f"UID:{uid.urn}", _vcard_line("FN", card["name"])])
        if card["remark"]:
            lines.append(_vcard_line("NOTE", card["remark"]))
        for phone in card["phones"]:
            lines.append(_vcard_line("TEL;VALUE=text", phone))
        lines.append("END:VCARD")
    return {"account": req.account, "count": len(selected), "content": "\r\n".join(lines) + "\r\n"}


@router.post("/api/chat/contacts/export", summary="导出联系人")
def export_chat_contacts(request: Request, req: ContactExportRequest):
    fmt = _normalize_text(req.format).lower()
    if fmt not in {"html", "json", "txt", "excel", "csv", "vcf"}:
        raise HTTPException(400, "Unsupported contact export format.")
    if fmt == "vcf":
        local_only(request)
        if not req.account or not req.selected_usernames:
            raise HTTPException(400, "请先选择账号和个人好友。")
    elif req.selected_usernames is not None or req.preview_id is not None:
        raise HTTPException(400, "仅 VCF 格式支持逐人选择。")
    account_dir = _resolve_account_dir(req.account)
    if fmt == "vcf":
        vcard = _contact_vcards(account_dir, req)

    output_dir_raw = _normalize_text(req.output_dir)
    if not output_dir_raw:
        raise HTTPException(status_code=400, detail="output_dir is required.")

    output_dir = Path(output_dir_raw).expanduser()
    if not output_dir.is_absolute():
        raise HTTPException(status_code=400, detail="output_dir must be an absolute path.")

    export_id = uuid.uuid4().hex
    try:
        output_dir.mkdir(parents=True, exist_ok=True)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Failed to prepare output_dir: {e}")

    if fmt == "vcf":
        source_norm = _normalize_contacts_source(req.source)
    else:
        base_url = str(request.base_url).rstrip("/")
        contacts, source_norm = _run_contacts_read(
            source=req.source,
            read=lambda source_active: _collect_contacts_for_account(
                account_dir=account_dir,
                base_url=base_url,
                keyword=req.keyword,
                include_friends=bool(req.contact_types.friends),
                include_groups=bool(req.contact_types.groups),
                include_enterprise_friends=req.contact_types.enterprise_friends,
                include_enterprise_groups=req.contact_types.enterprise_groups,
                include_officials=bool(req.contact_types.officials),
                include_official_subscriptions=req.contact_types.official_subscriptions,
                include_official_services=req.contact_types.official_services,
                include_former_friends=bool(req.contact_types.former_friends),
                include_blocked=bool(req.contact_types.blocked),
                source=source_active,
            ),
        )

        export_contacts = _build_export_contacts(
            contacts,
            include_avatar_link=bool(req.include_avatar_link),
        )

    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    safe_account = _safe_export_part(account_dir.name)
    extension = "xlsx" if fmt == "excel" else fmt
    encrypted_requested = bool(req.encrypt)
    if fmt == "vcf":
        ts += "_" + export_id[:8]
    requested_output_path = output_dir / f"contacts_{safe_account}_{ts}.{extension}"
    plaintext_output_path = (
        requested_output_path.with_name(
            f".{requested_output_path.name}.{export_id}.plain"
        )
        if encrypted_requested
        else requested_output_path
    )
    output_path = plaintext_output_path
    encrypted_output_path: Path | None = None

    try:
        content_key = decode_export_content_key(
            req.content_key_base64.get_secret_value() if req.content_key_base64 else None,
            enabled=bool(req.encrypt),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    try:
        if fmt == "vcf":
            output_path.write_bytes(vcard["content"].encode("utf-8"))
        elif fmt == "json":
            _write_json_export(
                output_path,
                account=account_dir.name,
                source=source_norm,
                contacts=export_contacts,
                include_avatar_link=bool(req.include_avatar_link),
                keyword=_normalize_text(req.keyword),
                contact_types=req.contact_types,
            )
        elif fmt == "csv":
            _write_csv_export(
                output_path,
                contacts=export_contacts,
                include_avatar_link=bool(req.include_avatar_link),
            )
        elif fmt == "txt":
            _write_txt_export(
                output_path,
                account=account_dir.name,
                source=source_norm,
                contacts=export_contacts,
                include_avatar_link=bool(req.include_avatar_link),
            )
        elif fmt == "html":
            integrity_manifest_path, integrity_signature_path = _write_html_export(
                output_path,
                export_id=export_id,
                account=account_dir.name,
                source=source_norm,
                contacts=export_contacts,
                include_avatar_link=bool(req.include_avatar_link),
            )
        else:
            _write_excel_export(
                output_path,
                contacts=export_contacts,
                include_avatar_link=bool(req.include_avatar_link),
            )
        if fmt != "html":
            integrity_manifest_path = write_file_checksums(output_path, export_id)
        if content_key is not None:
            encrypted_path = requested_output_path.with_name(requested_output_path.name + ".wec")
            if encrypted_path.exists():
                encrypted_path = requested_output_path.with_name(
                    f"{requested_output_path.stem}_{export_id}{requested_output_path.suffix}.wec"
                )
            encrypted_output_path = encrypted_path
            encrypt_export_file_and_remove_source(
                plaintext_output_path,
                encrypted_path,
                export_id=export_id,
                content_key=content_key,
                overwrite=False,
            )
            remove_file_export_artifacts(plaintext_output_path)
            output_path = encrypted_path
    except Exception as e:
        if encrypted_requested:
            try:
                remove_file_export_artifacts(plaintext_output_path)
            finally:
                if encrypted_output_path is not None:
                    encrypted_output_path.unlink(missing_ok=True)
        raise HTTPException(status_code=500, detail=f"Failed to export contacts: {e}")
    finally:
        erase_export_content_key(content_key)

    return {
        "status": "success",
        "account": account_dir.name,
        "source": source_norm,
        "format": fmt,
        "outputPath": str(output_path),
        "integrityManifestPath": "" if encrypted_requested else str(integrity_manifest_path),
        "integritySignaturePath": "",
        "integrityFormat": "WEC1" if encrypted_requested else "xwechat-sha256",
        "authoritativeSealFormat": (
            "WEC1"
            if encrypted_requested
            else ""
        ),
        "count": vcard["count"] if fmt == "vcf" else len(export_contacts),
    }


@router.get("/api/chat/contacts/export/style", summary="获取联系人导出样式")
def get_chat_contacts_export_style():
    return Response(content=export_css("contacts"), media_type="text/css; charset=utf-8")


@router.post("/api/chat/contacts/export/seal", summary="生成浏览器联系人导出的校验信息")
def seal_chat_contacts_browser_export(req: ContactBrowserExportSealRequest):
    try:
        payload = base64.b64decode(req.content_base64, validate=True)
    except Exception as exc:
        raise HTTPException(status_code=400, detail="Invalid export payload.") from exc
    if len(payload) > 64 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Export payload is too large.")
    file_name = Path(req.file_name).name
    try:
        if file_name.lower().endswith((".html", ".htm")):
            payload = protect_html_document(
                payload.decode("utf-8"), stylesheet_tag="", runtime_tag="",
            ).encode("utf-8")
        manifest = file_checksums(file_name, payload, uuid.uuid4().hex)
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "status": "success", "integrityFormat": "xwechat-sha256",
        "checksumsFileName": file_name + ".checksums.json",
        "checksums": json.dumps(manifest, ensure_ascii=False, separators=(",", ":")),
        "protectedContentBase64": base64.b64encode(payload).decode("ascii"),
    }


# ---------------------------------------------------------------------------
# Phase B3: Two-phase session detail (detail-fast & detail-extra)
# ---------------------------------------------------------------------------

_SESSION_DETAIL_ANNOUNCEMENT_SUMMARY_MAX_LEN = 140
_SESSION_DETAIL_TOP_SENDERS_LIMIT = 10
_SESSION_DETAIL_EXTRA_CACHE_MAX_ENTRIES = 256
_SESSION_DETAIL_EXTRA_CACHE_LOCK = threading.RLock()
_SESSION_DETAIL_EXTRA_CACHE: dict[
    tuple[Path, str, Path],
    dict[str, Any],
] = {}
_SESSION_DETAIL_KIND_KEYS = (
    "text",
    "image",
    "video",
    "emoji",
    "file",
    "transfer",
    "redPacket",
    "call",
    "link",
    "voice",
    "quote",
    "location",
    "system",
    "other",
)


class _SessionDetailCancelled(Exception):
    """Raised internally when cooperative cancellation detects client disconnect."""


def clear_session_detail_cache() -> None:
    """Clear the snapshot-generation-level session detail extra cache (for tests)."""
    with _SESSION_DETAIL_EXTRA_CACHE_LOCK:
        _SESSION_DETAIL_EXTRA_CACHE.clear()


def _session_detail_error(status_code: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"code": code, "message": message})


def _validate_session_detail_username(username: str) -> str:
    cleaned = _normalize_text(username)
    if (
        not cleaned
        or any(ch in cleaned for ch in ("/", "\\", "\x00"))
        or any(ord(ch) < 32 for ch in cleaned)
    ):
        raise _session_detail_error(400, "SESSION_DETAIL_INVALID_USERNAME", "无效的会话用户名。")
    return cleaned


def _format_detail_timestamp(ts: Optional[int]) -> str:
    if not ts or int(ts) <= 0:
        return ""
    try:
        return datetime.fromtimestamp(int(ts)).strftime("%Y-%m-%d %H:%M")
    except Exception:
        return ""


def _summarize_announcement(text: str, max_len: int = _SESSION_DETAIL_ANNOUNCEMENT_SUMMARY_MAX_LEN) -> str:
    cleaned = re.sub(r"\s+", " ", str(text or "")).strip()
    if len(cleaned) <= max_len:
        return cleaned
    return cleaned[: max(1, max_len - 1)].rstrip() + "…"


def _open_session_detail_sqlite(
    db_path: Path,
    *,
    missing_code: str,
    corrupt_code: str,
    label: str,
    required: bool = True,
) -> Optional[sqlite3.Connection]:
    if not db_path.is_file():
        if required:
            raise _session_detail_error(404, missing_code, f"缺少解密数据库文件: {label}")
        return None
    try:
        if int(db_path.stat().st_size) <= len(SQLITE_HEADER):
            raise _session_detail_error(500, corrupt_code, f"数据库文件损坏或无法读取: {label}")
        with db_path.open("rb") as fh:
            if fh.read(len(SQLITE_HEADER)) != SQLITE_HEADER:
                raise _session_detail_error(500, corrupt_code, f"数据库文件损坏或无法读取: {label}")
    except HTTPException:
        raise
    except OSError as exc:
        raise _session_detail_error(500, corrupt_code, f"数据库文件损坏或无法读取: {label}") from exc

    conn: Optional[sqlite3.Connection] = None
    try:
        conn = open_sqlite_readonly(db_path)
        conn.execute("PRAGMA schema_version").fetchone()
        has_table = conn.execute("SELECT name FROM sqlite_master WHERE type='table' LIMIT 1").fetchone()
        if has_table is None:
            conn.close()
            raise _session_detail_error(500, corrupt_code, f"数据库文件损坏或无法读取: {label}")
        conn.row_factory = sqlite3.Row
        return conn
    except HTTPException:
        raise
    except sqlite3.Error as exc:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
        raise _session_detail_error(500, corrupt_code, f"数据库文件损坏或无法读取: {label}") from exc


def _session_detail_message_db_paths(account_dir: Path, username: str) -> list[Path]:
    all_paths = _iter_message_db_paths(account_dir)
    if username.startswith("gh_"):
        selected = all_paths
    else:
        non_biz = [p for p in all_paths if not p.name.lower().startswith("biz_")]
        selected = non_biz or all_paths
    if not selected:
        raise _session_detail_error(
            404,
            "SESSION_DETAIL_MESSAGE_DB_MISSING",
            "未找到可用的消息数据库分片（message_*.db）。",
        )
    return selected


def _session_detail_snapshot_generation(account_dir: Path, database_dir: Path) -> str:
    return database_dir.parents[1].name if database_dir != account_dir else "legacy"


def _load_single_contact_profile_fast(
    contact_db_path: Path,
    username: str,
) -> tuple[Optional[dict[str, Any]], str, Optional[int], Optional[dict[str, Any]]]:
    """Targeted single-row lookup in `contact.db` for <100ms detail-fast."""
    conn = _open_session_detail_sqlite(
        contact_db_path,
        missing_code="SESSION_DETAIL_CONTACT_DB_MISSING",
        corrupt_code="SESSION_DETAIL_CONTACT_DB_CORRUPT",
        label="contact.db",
        required=True,
    )
    assert conn is not None
    with closing(conn):
        try:
            tables = {
                _normalize_text(r[0]).lower(): _normalize_text(r[0])
                for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
                if _normalize_text(r[0])
            }
            profile_row: Optional[dict[str, Any]] = None
            for tbl_key in ("contact", "stranger"):
                actual = tables.get(tbl_key)
                if not actual:
                    continue
                cols = _get_table_columns(conn, actual)
                select_sql = _build_contact_select_sql(actual, cols)
                if not select_sql:
                    continue
                row = conn.execute(f"{select_sql} WHERE username = ? LIMIT 1", (username,)).fetchone()
                if row is not None:
                    profile_row = dict(row)
                    break

            enterprise_info: Optional[dict[str, Any]] = None
            if _is_enterprise_openim_username(username):
                enterprise_info = _load_enterprise_contact_info(
                    contact_db_path,
                    [username],
                    conn=conn,
                ).get(username)

            announcement = ""
            member_count: Optional[int] = None
            if username.endswith("@chatroom"):
                detail_tbl = tables.get("chat_room_info_detail")
                if detail_tbl:
                    detail_cols = _get_table_columns(conn, detail_tbl)
                    user_col = next((c for c in ("username_", "username") if c in detail_cols), None)
                    ann_col = next((c for c in ("announcement_", "announcement") if c in detail_cols), None)
                    if user_col and ann_col:
                        arow = conn.execute(
                            f"SELECT {_quote_ident(ann_col)} FROM {_quote_ident(detail_tbl)} "
                            f"WHERE {_quote_ident(user_col)} = ? LIMIT 1",
                            (username,),
                        ).fetchone()
                        if arow is not None:
                            announcement = _normalize_text(arow[0])

                if "chat_room" in tables and "chatroom_member" in tables:
                    room_tbl = _quote_ident(tables["chat_room"])
                    member_tbl = _quote_ident(tables["chatroom_member"])
                    room_row = conn.execute(
                        f"SELECT id FROM {room_tbl} WHERE username = ? LIMIT 1",
                        (username,),
                    ).fetchone()
                    if room_row is not None:
                        cnt_row = conn.execute(
                            f"SELECT COUNT(*) FROM {member_tbl} WHERE room_id = ?",
                            (room_row["id"],),
                        ).fetchone()
                        member_count = int(cnt_row[0] or 0) if cnt_row is not None else 0
            return profile_row, announcement, member_count, enterprise_info
        except sqlite3.Error as exc:
            raise _session_detail_error(
                500,
                "SESSION_DETAIL_CONTACT_DB_CORRUPT",
                f"读取联系人资料失败 (contact.db): {exc}",
            ) from exc


def _query_session_first_last_message_time_fast(
    account_dir: Path,
    database_dir: Path,
    username: str,
) -> tuple[Optional[int], Optional[int], bool]:
    """Indexed MIN/MAX(create_time) across message shards for <100ms detail-fast."""
    first_ts: Optional[int] = None
    last_ts: Optional[int] = None
    has_messages = False

    message_db_paths = _session_detail_message_db_paths(account_dir, username)
    for db_path in message_db_paths:
        conn = _open_session_detail_sqlite(
            db_path,
            missing_code="SESSION_DETAIL_MESSAGE_DB_MISSING",
            corrupt_code="SESSION_DETAIL_MESSAGE_DB_CORRUPT",
            label=db_path.name,
            required=True,
        )
        assert conn is not None
        with closing(conn):
            try:
                table_name = _resolve_msg_table_name(conn, username)
                if not table_name:
                    continue
                quoted = _quote_ident(table_name)
                columns = conn.execute(f"PRAGMA table_info({quoted})").fetchall()
                declared_type = next((r["type"] for r in columns if r["name"].lower() == "create_time"), "")
                # Integer affinity can use indexed endpoints; other imported schemas still need numeric ordering.
                if "INT" in declared_type.upper():
                    row = conn.execute(
                        f"SELECT (SELECT create_time FROM {quoted} WHERE create_time > 0 "
                        f"AND typeof(create_time) = 'integer' ORDER BY create_time LIMIT 1) AS min_ts, "
                        f"(SELECT create_time FROM {quoted} WHERE create_time > 0 "
                        f"AND typeof(create_time) = 'integer' ORDER BY create_time DESC LIMIT 1) AS max_ts, "
                        f"EXISTS(SELECT 1 FROM {quoted}) AS has_any"
                    ).fetchone()
                else:
                    row = conn.execute(
                        f"SELECT MIN(CASE WHEN CAST(create_time AS INTEGER) > 0 THEN CAST(create_time AS INTEGER) END) AS min_ts, "
                        f"MAX(CASE WHEN CAST(create_time AS INTEGER) > 0 THEN CAST(create_time AS INTEGER) END) AS max_ts, "
                        f"EXISTS(SELECT 1 FROM {quoted}) AS has_any FROM {quoted}"
                    ).fetchone()
                if row is None:
                    continue
                if bool(row["has_any"]):
                    has_messages = True
                min_val = _to_optional_int(row["min_ts"])
                max_val = _to_optional_int(row["max_ts"])
                if min_val and min_val > 0:
                    first_ts = min_val if first_ts is None else min(first_ts, min_val)
                if max_val and max_val > 0:
                    last_ts = max_val if last_ts is None else max(last_ts, max_val)
            except sqlite3.Error as exc:
                raise _session_detail_error(
                    500,
                    "SESSION_DETAIL_MESSAGE_DB_CORRUPT",
                    f"读取消息时间范围失败 ({db_path.name}): {exc}",
                ) from exc

    session_db_path = database_dir / "session.db"
    if last_ts is None and session_db_path.exists():
        sconn = _open_session_detail_sqlite(
            session_db_path,
            missing_code="SESSION_DETAIL_SESSION_DB_CORRUPT",
            corrupt_code="SESSION_DETAIL_SESSION_DB_CORRUPT",
            label="session.db",
            required=False,
        )
        if sconn is not None:
            with closing(sconn):
                try:
                    has_session_tbl = sconn.execute(
                        "SELECT 1 FROM sqlite_master WHERE type='table' AND lower(name)='sessiontable'"
                    ).fetchone()
                    if has_session_tbl is not None:
                        srow = sconn.execute(
                            "SELECT last_timestamp FROM SessionTable WHERE username = ? LIMIT 1",
                            (username,),
                        ).fetchone()
                        if srow is not None:
                            ts_val = _to_optional_int(srow["last_timestamp"])
                            if ts_val and ts_val > 0:
                                last_ts = ts_val
                except sqlite3.Error as exc:
                    raise _session_detail_error(
                        500,
                        "SESSION_DETAIL_SESSION_DB_CORRUPT",
                        f"读取会话表失败 (session.db): {exc}",
                    ) from exc

    return first_ts, last_ts, has_messages


@router.get("/api/chat/sessions/{username}/detail-fast", summary="会话详情 Phase 1（极速基础资料与时间范围）")
def get_chat_session_detail_fast(
    request: Request,
    username: str,
    account: str = Query(..., min_length=1, pattern=r"\S"),
    source: Optional[str] = None,
):
    started_at = time.perf_counter()
    session_username = _validate_session_detail_username(username)
    account_dir = _resolve_account_dir(account)
    base_url = str(request.base_url).rstrip("/")

    def read_fast(_source_active: str) -> dict[str, Any]:
        database_dir = resolve_account_database_dir(account_dir)
        snapshot_generation = _session_detail_snapshot_generation(account_dir, database_dir)
        contact_db_path = database_dir / "contact.db"

        profile_row, announcement, member_count, enterprise_info = _load_single_contact_profile_fast(
            contact_db_path,
            session_username,
        )
        contact = _contact_item_from_profile_row(
            account_dir=account_dir,
            base_url=base_url,
            username=session_username,
            row=profile_row,
        )
        _attach_enterprise_contact_info(contact, enterprise_info)

        first_ts, last_ts, has_messages = _query_session_first_last_message_time_fast(
            account_dir,
            database_dir,
            session_username,
        )
        is_group = session_username.endswith("@chatroom")
        elapsed_ms = round((time.perf_counter() - started_at) * 1000.0, 2)
        return {
            "status": "success",
            "account": account_dir.name,
            "username": session_username,
            "wxid": session_username,
            "alias": contact["alias"],
            "displayName": contact["displayName"],
            "remark": contact["remark"],
            "nickname": contact["nickname"],
            "signature": contact["signature"],
            "gender": contact["gender"],
            "avatar": contact["avatar"],
            "avatarLink": contact["avatarLink"],
            "isGroup": is_group,
            "type": contact["type"],
            "found": profile_row is not None,
            "region": contact["region"],
            "country": contact["country"],
            "province": contact["province"],
            "city": contact["city"],
            "sourceScene": contact["sourceScene"],
            "source": contact["source"],
            "addTime": contact["addTime"],
            "addTimeText": contact["addTimeText"],
            "enterpriseName": contact.get("enterpriseName", ""),
            "enterpriseInfo": contact.get("enterpriseInfo", []),
            "announcement": announcement if is_group else "",
            "announcementSummary": _summarize_announcement(announcement) if is_group else "",
            "memberCount": member_count if is_group else None,
            "firstMessageTime": first_ts,
            "firstMessageTimeText": _format_detail_timestamp(first_ts),
            "lastMessageTime": last_ts,
            "lastMessageTimeText": _format_detail_timestamp(last_ts),
            "hasMessages": bool(has_messages),
            "snapshotGeneration": snapshot_generation,
            "elapsedMs": elapsed_ms,
        }

    result, _ = _run_contacts_read(source=source, read=read_fast)
    return JSONResponse(content=result)


def _classify_local_type_fast(local_type: int) -> Optional[str]:
    """Return kind key when determinable purely from `local_type`, else None (needs appmsg XML parse)."""
    if local_type == 1:
        return "text"
    if local_type == 3:
        return "image"
    if local_type == 34:
        return "voice"
    if local_type in (43, 62):
        return "video"
    if local_type == 47:
        return "emoji"
    if local_type == 48:
        return "location"
    if local_type == 50:
        return "call"
    if local_type in (10000, 266287972401):
        return "system"
    if local_type == 244813135921:
        return "quote"
    if local_type == 25769803825:
        return "file"

    base_type = local_type & 0xFFFFFFFF
    sub_type = local_type >> 32
    if local_type == 49:
        return None
    if base_type == 49 and sub_type > 0:
        if sub_type in (6, 74):
            return "file"
        if sub_type == 2000:
            return "transfer"
        if sub_type in (2001, 2003):
            return "redPacket"
        if sub_type == 57:
            return "quote"
        # Share cards 4/5/68 are links only when the app-message parser finds a URL.
        if sub_type in (3, 33, 36, 51):
            return "link"
        if sub_type == 62:
            return "system"
        return None
    return "other"


def _classify_appmsg_kind(raw_text: str) -> str:
    parsed = _parse_app_message(raw_text)
    rt = str(parsed.get("renderType") or "").strip()
    if rt in ("text", "file", "transfer", "redPacket", "quote", "link", "system"):
        return rt
    return "other"


def _load_common_groups_for_contact(
    *,
    account_dir: Path,
    contact_db_path: Path,
    target_username: str,
    self_candidates: list[str],
    cancel_event: threading.Event,
) -> list[dict[str, Any]]:
    if cancel_event.is_set():
        raise _SessionDetailCancelled()
    conn = _open_session_detail_sqlite(
        contact_db_path,
        missing_code="SESSION_DETAIL_CONTACT_DB_MISSING",
        corrupt_code="SESSION_DETAIL_CONTACT_DB_CORRUPT",
        label="contact.db",
        required=True,
    )
    assert conn is not None
    with closing(conn):
        conn.set_progress_handler(lambda: 1 if cancel_event.is_set() else 0, 2000)
        try:
            tables = {
                _normalize_text(r[0]).lower(): _normalize_text(r[0])
                for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
                if _normalize_text(r[0])
            }
            if not {"chat_room", "chatroom_member", "name2id"}.issubset(tables):
                return []

            room_tbl = _quote_ident(tables["chat_room"])
            member_tbl = _quote_ident(tables["chatroom_member"])
            n2i_tbl = _quote_ident(tables["name2id"])

            if not self_candidates:
                return []
            placeholders = ",".join("?" for _ in self_candidates)

            rows = conn.execute(
                f"""
                SELECT cr.username AS room_username,
                       (SELECT COUNT(*) FROM {member_tbl} cm2 WHERE cm2.room_id = cr.id) AS member_count
                FROM {room_tbl} cr
                JOIN {member_tbl} cm ON cm.room_id = cr.id
                JOIN {n2i_tbl} nm ON nm.rowid = cm.member_id
                WHERE nm.username = ?
                  AND EXISTS (
                    SELECT 1 FROM {member_tbl} own
                    JOIN {n2i_tbl} me ON me.rowid = own.member_id
                    WHERE own.room_id = cr.id AND me.username IN ({placeholders})
                  )
                """,
                (target_username, *self_candidates),
            ).fetchall()
        except sqlite3.OperationalError as exc:
            if cancel_event.is_set():
                raise _SessionDetailCancelled() from exc
            raise _session_detail_error(
                500,
                "SESSION_DETAIL_CONTACT_DB_CORRUPT",
                f"查询共同群聊失败 (contact.db): {exc}",
            ) from exc
        except sqlite3.Error as exc:
            raise _session_detail_error(
                500,
                "SESSION_DETAIL_CONTACT_DB_CORRUPT",
                f"查询共同群聊失败 (contact.db): {exc}",
            ) from exc

    matched: list[tuple[str, int]] = []
    seen_rooms: set[str] = set()
    for r in rows:
        room_username = _normalize_text(r["room_username"])
        if not room_username or room_username in seen_rooms:
            continue
        seen_rooms.add(room_username)
        matched.append((room_username, int(r["member_count"] or 0)))

    if not matched:
        return []
    if cancel_event.is_set():
        raise _SessionDetailCancelled()

    room_usernames = [u for u, _ in matched]
    contact_rows = _load_contact_rows(contact_db_path, room_usernames)
    groups = [
        {
            "username": room_username,
            "displayName": _pick_display_name(contact_rows.get(room_username), room_username),
            "avatarPath": _build_avatar_url(account_dir.name, room_username),
            "memberCount": count,
        }
        for room_username, count in matched
    ]
    groups.sort(key=lambda g: (-int(g["memberCount"]), g["displayName"]))
    return groups


def _reply_stream(conn, table, cols, username, my_rowid, mapped, sender_flag) -> sqlite3.Cursor:
    # Match the annual index order without reading message bodies. An unknown participant
    # breaks the turn rather than being attributed to the peer.
    seq = "CAST(m.sort_seq AS INTEGER)" if "sort_seq" in cols else "NULL"
    local_id = "CAST(m.local_id AS INTEGER)" if "local_id" in cols else "m.rowid"
    join, args = "", ()
    if mapped and my_rowid is not None:
        join = "LEFT JOIN Name2Id n ON m.real_sender_id = n.rowid"
        direction = "CASE WHEN n.rowid = ? THEN 1 WHEN n.user_name = ? THEN 0 END"
        args = (my_rowid, username)
    elif sender_flag:
        flag = f"m.{_quote_ident(sender_flag)}"
        direction = f"CASE WHEN {flag} IN (0, 1) THEN CAST({flag} AS INTEGER) END"
    elif mapped:
        join = "LEFT JOIN Name2Id n ON m.real_sender_id = n.rowid"
        direction = "CASE WHEN n.user_name = ? THEN 0 END"
        args = (username,)
    else:
        direction = "NULL"
    return conn.execute(f"""
        SELECT CASE WHEN CAST(m.create_time AS INTEGER) > 1000000000000
               THEN CAST(m.create_time AS INTEGER) / 1000 ELSE CAST(m.create_time AS INTEGER) END AS ts,
               {seq}, {local_id}, {direction}
        FROM {table} m {join}
        WHERE m.local_type NOT IN {REPLY_SYSTEM_TYPES}
        ORDER BY 1, 2, 3
    """, args)


def _reply_intervals(streams: list[sqlite3.Cursor], cancel: threading.Event) -> dict[str, Any]:
    turns = ReplyTurns()
    mine, theirs = [], []
    first = last = unknown_first = unknown_last = None
    unknown = undated = 0
    try:
        for ts, _, _, sender in heapq.merge(*streams, key=lambda row: tuple(
            (v is not None, v) for v in row[:3]
        )):
            if cancel.is_set():
                raise _SessionDetailCancelled()
            if ts is None or ts <= 0:
                undated += 1
                continue
            gap = turns.observe(ts, None if sender is None else bool(sender))
            if sender is None:
                unknown += 1
                unknown_first = unknown_first or ts
                unknown_last = ts
                continue
            first = first or ts
            last = ts
            if gap is not None:
                (mine if sender else theirs).append(gap)
    except sqlite3.Error as exc:
        if cancel.is_set():
            raise _SessionDetailCancelled() from exc
        raise _session_detail_error(500, "SESSION_DETAIL_REPLY_FAILED", f"读取回复间隔失败: {exc}") from exc

    return {
        "mine": {"samples": len(mine), "medianSeconds": median(mine) if mine else None},
        "theirs": {"samples": len(theirs), "medianSeconds": median(theirs) if theirs else None},
        "first": first, "last": last, "undated": undated, "unknownSenders": unknown,
        "unknownFirst": unknown_first, "unknownLast": unknown_last,
    }


def _build_session_detail_extra_data(
    *,
    account_dir: Path,
    contact_db_path: Path,
    message_db_paths: list[Path],
    session_username: str,
    cancel_event: threading.Event,
) -> dict[str, Any]:
    """Compute deep session statistics across message shards with cooperative cancellation."""
    if cancel_event.is_set():
        raise _SessionDetailCancelled()

    # Validate contact.db explicitly up front so corruption never returns partial/zero stats.
    contact_probe = _open_session_detail_sqlite(
        contact_db_path,
        missing_code="SESSION_DETAIL_CONTACT_DB_MISSING",
        corrupt_code="SESSION_DETAIL_CONTACT_DB_CORRUPT",
        label="contact.db",
        required=True,
    )
    if contact_probe is not None:
        contact_probe.close()

    is_group = session_username.endswith("@chatroom")
    self_candidates = account_identity_candidates(account_dir)
    self_username = self_candidates[0]
    self_usernames_lower = {
        u.strip().lower()
        for u in (*self_candidates, account_dir.name)
        if isinstance(u, str) and u.strip()
    }

    kind_counts: dict[str, int] = {k: 0 for k in _SESSION_DETAIL_KIND_KEYS}
    total_messages = 0
    my_message_count = 0
    sender_counts: dict[str, int] = {}
    raw_shards: list[dict[str, Any]] = []

    private = (not is_group and session_username.lower() not in self_usernames_lower
               and _should_keep_session(session_username, include_official=False))
    streams: list[sqlite3.Cursor] = []
    with ExitStack() as readers:
        for db_path in message_db_paths:
            if cancel_event.is_set():
                raise _SessionDetailCancelled()

            conn = _open_session_detail_sqlite(
                db_path,
                missing_code="SESSION_DETAIL_MESSAGE_DB_MISSING",
                corrupt_code="SESSION_DETAIL_MESSAGE_DB_CORRUPT",
                label=db_path.name,
                required=True,
            )
            assert conn is not None
            readers.enter_context(closing(conn))
            conn.set_progress_handler(lambda: 1 if cancel_event.is_set() else 0, 2000)
            try:
                table_name = _resolve_msg_table_name(conn, session_username)
                if not table_name:
                    continue

                quoted = _quote_ident(table_name)
                col_rows = conn.execute(f"PRAGMA table_info({quoted})").fetchall()
                cols = {
                    _decode_sqlite_text(r[1]).strip().lower(): _decode_sqlite_text(r[1]).strip()
                    for r in col_rows
                }
                if "local_type" not in cols or "create_time" not in cols:
                    raise _session_detail_error(
                        500,
                        "SESSION_DETAIL_MESSAGE_DB_CORRUPT",
                        f"消息表 {table_name} 缺少必要字段 ({db_path.name})。",
                    )

                # 1. Shard total + min/max timestamps
                summary_row = conn.execute(
                    f"""
                    SELECT COUNT(*) AS cnt,
                           MIN(CASE WHEN CAST(create_time AS INTEGER) > 0 THEN CAST(create_time AS INTEGER) END) AS min_ts,
                           MAX(CASE WHEN CAST(create_time AS INTEGER) > 0 THEN CAST(create_time AS INTEGER) END) AS max_ts
                    FROM {quoted}
                    """
                ).fetchone()
                shard_count = int(summary_row["cnt"] or 0) if summary_row is not None else 0
                if shard_count <= 0:
                    continue
                total_messages += shard_count
                try:
                    file_size = int(db_path.stat().st_size)
                except OSError as exc:
                    raise _session_detail_error(
                        500, "SESSION_DETAIL_SHARD_STAT_FAILED", f"读取消息分片大小失败 ({db_path.name})。"
                    ) from exc
                first_anchor = None
                if "local_id" in cols and "sort_seq" in cols:
                    first = conn.execute(
                        f"SELECT local_id FROM {quoted} ORDER BY create_time, sort_seq, local_id LIMIT 1"
                    ).fetchone()
                    if first and first[0] is not None and int(first[0]) > 0:
                        first_anchor = f"{db_path.stem}:{table_name}:{first[0]}"
                raw_shards.append(
                    {
                        "dbName": db_path.name,
                        "tableName": table_name,
                        "messageCount": shard_count,
                        "firstAnchorId": first_anchor,
                        "firstMessageTime": _to_optional_int(summary_row["min_ts"]),
                        "lastMessageTime": _to_optional_int(summary_row["max_ts"]),
                        "fileSizeBytes": file_size,
                    }
                )

                if cancel_event.is_set():
                    raise _SessionDetailCancelled()

                # 2. Per-kind counts (fast GROUP BY local_type + XML decode only for appmsg rows)
                type_rows = conn.execute(
                    f"SELECT COALESCE(local_type, 0) AS lt, COUNT(*) AS cnt FROM {quoted} GROUP BY COALESCE(local_type, 0)"
                ).fetchall()
                appmsg_types_to_parse: list[int] = []
                for tr in type_rows:
                    lt = int(tr["lt"] or 0)
                    cnt = int(tr["cnt"] or 0)
                    fast_kind = _classify_local_type_fast(lt)
                    if fast_kind is not None:
                        kind_counts[fast_kind] += cnt
                    else:
                        appmsg_types_to_parse.append(lt)

                if appmsg_types_to_parse:
                    if cancel_event.is_set():
                        raise _SessionDetailCancelled()
                    msg_col = cols.get("message_content")
                    comp_col = cols.get("compress_content")
                    if not msg_col and not comp_col:
                        for lt in appmsg_types_to_parse:
                            cnt_match = next((int(tr["cnt"] or 0) for tr in type_rows if int(tr["lt"] or 0) == lt), 0)
                            kind_counts["other"] += cnt_match
                    else:
                        placeholders = ",".join("?" for _ in appmsg_types_to_parse)
                        sel_comp = _quote_ident(comp_col) if comp_col else "NULL"
                        sel_msg = _quote_ident(msg_col) if msg_col else "NULL"
                        conn.text_factory = bytes
                        cursor = conn.execute(
                            f"SELECT {sel_comp} AS cc, {sel_msg} AS mc FROM {quoted} "
                            f"WHERE COALESCE(local_type, 0) IN ({placeholders})",
                            appmsg_types_to_parse,
                        )
                        processed = 0
                        for row in cursor:
                            processed += 1
                            if processed % 500 == 0 and cancel_event.is_set():
                                raise _SessionDetailCancelled()
                            decoded = _decode_message_content(row["cc"], row["mc"]).strip()
                            kind = _classify_appmsg_kind(decoded) if decoded else "other"
                            kind_counts[kind] += 1
                        conn.text_factory = str

                if cancel_event.is_set():
                    raise _SessionDetailCancelled()

                # 3. My message count & (for groups) active senders
                my_rowid, resolved_self = resolve_message_self_rowid(conn, account_dir)
                if my_rowid is not None:
                    self_username = resolved_self
                if resolved_self:
                    self_usernames_lower.add(resolved_self.strip().lower())
                has_name2id = conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND lower(name)='name2id'"
                ).fetchone() is not None
                has_real_sender = "real_sender_id" in cols
                is_sender_col = cols.get("is_sender") or cols.get("is_send")

                if has_name2id and has_real_sender and (is_group or my_rowid is not None or not is_sender_col):
                    conn.text_factory = bytes
                    for sender_id, sender, count in _iter_message_sender_counts(
                        conn, table_name, cols, cancel_event=cancel_event,
                    ):
                        if (
                            (my_rowid is not None and sender_id is not None and int(sender_id) == my_rowid)
                            or sender.lower() in self_usernames_lower
                        ):
                            my_message_count += count
                        if is_group:
                            sender_counts[sender] = sender_counts.get(sender, 0) + count
                    conn.text_factory = str
                elif is_sender_col:
                    mrow = conn.execute(
                        f"""
                        SELECT COUNT(*) FROM {quoted}
                        WHERE CAST({_quote_ident(is_sender_col)} AS INTEGER) = 1
                          AND COALESCE(local_type, 0) NOT IN (10000, 266287972401)
                        """
                    ).fetchone()
                    my_message_count += int(mrow[0])

                if private and not db_path.name.lower().startswith("biz_"):
                    streams.append(_reply_stream(
                        conn, quoted, cols, session_username, my_rowid,
                        has_name2id and has_real_sender, is_sender_col,
                    ))
            except _SessionDetailCancelled:
                raise
            except HTTPException:
                raise
            except sqlite3.OperationalError as exc:
                if cancel_event.is_set():
                    raise _SessionDetailCancelled() from exc
                raise _session_detail_error(
                    500,
                    "SESSION_DETAIL_MESSAGE_DB_CORRUPT",
                    f"统计消息分片失败 ({db_path.name}): {exc}",
                ) from exc
            except sqlite3.Error as exc:
                raise _session_detail_error(
                    500,
                    "SESSION_DETAIL_MESSAGE_DB_CORRUPT",
                    f"统计消息分片失败 ({db_path.name}): {exc}",
                ) from exc

        intervals = _reply_intervals(streams, cancel_event) if private else None

    if cancel_event.is_set():
        raise _SessionDetailCancelled()

    common_groups: list[dict[str, Any]] = []
    top_senders: list[dict[str, Any]] = []

    if is_group:
        ranked = sorted(sender_counts.items(), key=lambda kv: (-kv[1], kv[0]))[:_SESSION_DETAIL_TOP_SENDERS_LIMIT]
        ranked_usernames = [u for u, _ in ranked]
        contact_rows = _load_contact_rows(contact_db_path, ranked_usernames) if ranked_usernames else {}
        group_nicks = (
            _load_group_nickname_map_from_contact_db(contact_db_path, session_username, ranked_usernames)
            if ranked_usernames
            else {}
        )
        for u, cnt in ranked:
            gn = _normalize_text(group_nicks.get(u, ""))
            display_name = gn or _pick_display_name(contact_rows.get(u), u)
            top_senders.append(
                {
                    "username": u,
                    "displayName": display_name,
                    "avatarPath": _build_avatar_url(account_dir.name, u),
                    "isSelf": u.lower() in self_usernames_lower,
                    "count": cnt,
                    "ratio": round(cnt / total_messages, 4) if total_messages > 0 else 0.0,
                }
            )
    else:
        common_groups = _load_common_groups_for_contact(
            account_dir=account_dir,
            contact_db_path=contact_db_path,
            target_username=session_username,
            self_candidates=self_candidates,
            cancel_event=cancel_event,
        )

    raw_shards.sort(key=lambda s: s["dbName"].lower())
    shard_distribution = [
        {
            "dbName": s["dbName"],
            "tableName": s["tableName"],
            "messageCount": s["messageCount"],
            "firstAnchorId": s["firstAnchorId"],
            "ratio": round(s["messageCount"] / total_messages, 4) if total_messages > 0 else 0.0,
            "firstMessageTime": s["firstMessageTime"],
            "lastMessageTime": s["lastMessageTime"],
            "fileSizeBytes": s["fileSizeBytes"],
        }
        for s in raw_shards
    ]

    return {
        "isGroup": is_group,
        "generatedAt": datetime.now(timezone.utc).isoformat(),
        "totalMessages": total_messages,
        "myMessageCount": my_message_count,
        "selfUsername": self_username,
        "myMessageRatio": round(my_message_count / total_messages, 4) if total_messages > 0 else 0.0,
        "kindCounts": kind_counts,
        "replyIntervals": intervals,
        "commonGroupCount": len(common_groups),
        "commonGroups": common_groups,
        "topSenders": top_senders,
        "shardDistribution": shard_distribution,
    }


def _compute_session_detail_extra(
    *,
    account_dir: Path,
    session_username: str,
    source: Optional[str],
    refresh: bool,
    cancel_event: threading.Event,
) -> tuple[dict[str, Any], str, bool]:
    def read_extra(_source_active: str) -> tuple[dict[str, Any], str, bool]:
        database_dir = resolve_account_database_dir(account_dir)
        snapshot_generation = _session_detail_snapshot_generation(account_dir, database_dir)
        contact_db_path = database_dir / "contact.db"
        if not contact_db_path.is_file():
            raise _session_detail_error(
                404,
                "SESSION_DETAIL_CONTACT_DB_MISSING",
                "缺少解密数据库文件: contact.db",
            )
        message_db_paths = _session_detail_message_db_paths(account_dir, session_username)
        # Legacy databases are mutable (including commits confined to WAL) and cannot share a generation cache.
        cache_key = (account_dir.resolve(), session_username, database_dir.resolve()) if snapshot_generation != "legacy" else None

        if cache_key is not None and not refresh:
            with _SESSION_DETAIL_EXTRA_CACHE_LOCK:
                cached_payload = _SESSION_DETAIL_EXTRA_CACHE.get(cache_key)
                if cached_payload is not None:
                    return cached_payload, snapshot_generation, True

        payload = _build_session_detail_extra_data(
            account_dir=account_dir,
            contact_db_path=contact_db_path,
            message_db_paths=message_db_paths,
            session_username=session_username,
            cancel_event=cancel_event,
        )
        if cancel_event.is_set():
            raise _SessionDetailCancelled()

        if cache_key is not None:
            with _SESSION_DETAIL_EXTRA_CACHE_LOCK:
                if len(_SESSION_DETAIL_EXTRA_CACHE) >= _SESSION_DETAIL_EXTRA_CACHE_MAX_ENTRIES:
                    oldest_key = next(iter(_SESSION_DETAIL_EXTRA_CACHE))
                    _SESSION_DETAIL_EXTRA_CACHE.pop(oldest_key, None)
                _SESSION_DETAIL_EXTRA_CACHE[cache_key] = payload
        return payload, snapshot_generation, False

    result, _ = _run_contacts_read(source=source, read=read_extra)
    return result


@router.get("/api/chat/sessions/{username}/detail-extra", summary="会话详情 Phase 2（深度统计、关系与分片分布，支持取消与快照级缓存）")
async def get_chat_session_detail_extra(
    request: Request,
    username: str,
    account: str = Query(..., min_length=1, pattern=r"\S"),
    source: Optional[str] = None,
    refresh: bool = False,
):
    session_username = _validate_session_detail_username(username)
    account_dir = _resolve_account_dir(account)
    base_url = str(request.base_url).rstrip("/")

    cancel_event = threading.Event()
    worker_task = asyncio.create_task(
        asyncio.to_thread(
            _compute_session_detail_extra,
            account_dir=account_dir,
            session_username=session_username,
            source=source,
            refresh=bool(refresh),
            cancel_event=cancel_event,
        )
    )

    async def _watch_disconnect() -> None:
        while not worker_task.done():
            if await request.is_disconnected():
                cancel_event.set()
                return
            await asyncio.sleep(0.05)

    watcher_task = asyncio.create_task(_watch_disconnect())
    try:
        payload, snapshot_generation, from_cache = await worker_task
    except asyncio.CancelledError:
        cancel_event.set()
        raise
    except _SessionDetailCancelled as exc:
        raise _session_detail_error(499, "SESSION_DETAIL_CANCELLED", "会话详情统计请求已取消。") from exc
    finally:
        cancel_event.set()
        watcher_task.cancel()
        try:
            await watcher_task
        except asyncio.CancelledError:
            pass

    common_groups = [
        {
            "username": g["username"],
            "displayName": g["displayName"],
            "avatar": base_url + g["avatarPath"],
            "memberCount": g["memberCount"],
        }
        for g in payload["commonGroups"]
    ]
    top_senders = [
        {
            "username": s["username"],
            "displayName": s["displayName"],
            "avatar": base_url + s["avatarPath"],
            "isSelf": s["isSelf"],
            "count": s["count"],
            "ratio": s["ratio"],
        }
        for s in payload["topSenders"]
    ]

    return {
        "status": "success",
        "account": account_dir.name,
        "username": session_username,
        "isGroup": payload["isGroup"],
        "snapshotGeneration": snapshot_generation,
        "generatedAt": payload["generatedAt"],
        "cached": from_cache,
        "totalMessages": payload["totalMessages"],
        "myMessageCount": payload["myMessageCount"],
        "selfUsername": payload["selfUsername"],
        "myMessageRatio": payload["myMessageRatio"],
        "kindCounts": dict(payload["kindCounts"]),
        "replyIntervals": payload["replyIntervals"],
        "commonGroupCount": payload["commonGroupCount"],
        "commonGroups": common_groups,
        "topSenders": top_senders,
        "shardDistribution": list(payload["shardDistribution"]),
    }


def _register_chat_contacts_runtime_caches() -> None:
    from ..runtime_caches import register_lru_cache, register_runtime_cache_clearer

    register_lru_cache("chat_contacts._build_contact_pinyin_key", _build_contact_pinyin_key)
    register_lru_cache("chat_contacts._build_contact_pinyin_initial", _build_contact_pinyin_initial)
    register_lru_cache("chat_contacts._first_char_pinyin_initial", _first_char_pinyin_initial)
    register_runtime_cache_clearer("chat_contacts.contacts_roster", clear_contacts_roster_cache)
    register_runtime_cache_clearer("chat_contacts.group_members_panel", clear_group_members_panel_cache)
    register_runtime_cache_clearer("chat_contacts.session_detail", clear_session_detail_cache)


_register_chat_contacts_runtime_caches()
