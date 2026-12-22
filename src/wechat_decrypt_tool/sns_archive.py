"""Local read-only Moments (SNS) anti-delete retention archive.

Mirrors the transactional cross-generation archive discipline of
`snapshot_archive.py` while keeping all writes isolated inside a dedicated
per-account SQLite archive (`sns_retention.db`). Source databases such as
`sns.db` are opened strictly read-only and are never modified.
"""
from __future__ import annotations

import base64
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import html
import json
import re
import sqlite3
import threading
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

from .sqlite_diagnostics import SQLITE_HEADER, open_sqlite_readonly

try:
    import zstandard as zstd  # type: ignore
except Exception:
    zstd = None


SNS_RETENTION_DB_NAME = "sns_retention.db"
RETAINED_POST_BADGE_TEXT = "本地留存 · 当前快照不可见"

_ZSTD_MAGIC = b"\x28\xb5\x2f\xfd"
_SNS_XML_CDATA_BLOCK_RE = re.compile(r"<!\[CDATA\[[\s\S]*?\]\]>", flags=re.IGNORECASE)
_SNS_XML_NONSTANDARD_AMP_RE = re.compile(
    r"&(?!(?:amp|lt|gt|quot|apos|#\d+|#x[0-9a-fA-F]+);)(?:[a-zA-Z][a-zA-Z0-9]*;)?"
)
_SNS_XML_INVALID_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")

_REQUIRED_SCHEMA: dict[str, set[str]] = {
    "sns_retention_config": {"account", "enabled", "updated_at"},
    "sns_retention_state": {
        "account",
        "generation",
        "snapshot_version",
        "source_manifest_json",
        "post_count",
        "completed_at",
    },
    "sns_retained_posts": {
        "account",
        "post_id",
        "tid",
        "user_name",
        "content",
        "content_is_blob",
        "create_time",
        "post_type",
        "content_desc",
        "location",
        "source_name",
        "title",
        "content_url",
        "first_seen_generation",
        "last_seen_generation",
        "first_seen_version",
        "last_seen_version",
        "first_seen_at",
        "last_seen_at",
    },
}

_WRITE_LOCK = threading.RLock()


class SnsRetentionError(RuntimeError):
    """Raised when the local SNS retention archive is corrupt, invalid, or unreadable."""


def to_unsigned_i64_str(value: Any) -> str:
    """Convert a signed/unsigned 64-bit integer value to canonical unsigned decimal string."""
    if isinstance(value, bool):
        raise ValueError("Boolean is not a valid 64-bit Moments post ID")
    x = int(value)
    return str(x & 0xFFFFFFFFFFFFFFFF)


def to_signed_i64(value: Any) -> int:
    """Convert a signed/unsigned 64-bit integer value to SQLite signed int64."""
    if isinstance(value, bool):
        raise ValueError("Boolean is not a valid 64-bit Moments post ID")
    x = int(value) & 0xFFFFFFFFFFFFFFFF
    return x - (1 << 64) if x >= (1 << 63) else x


def parse_unsigned_post_id(post_id: str) -> tuple[str, int]:
    """Validate and parse an unsigned 64-bit decimal post ID into (u64_str, signed_i64)."""
    raw = str(post_id or "")
    if not raw.isascii() or not raw.isdigit() or len(raw) > 20:
        raise ValueError(f"Invalid unsigned 64-bit post ID: {post_id!r}")
    value = int(raw, 10)
    if value >= (1 << 64):
        raise ValueError(f"Post ID out of unsigned 64-bit range: {post_id!r}")
    return str(value), to_signed_i64(value)


def build_sns_snapshot_status(sns_db_path: Path) -> dict[str, Any]:
    """Compute a deterministic version fingerprint for a local sns.db snapshot."""
    candidates = [sns_db_path, Path(f"{sns_db_path}-wal")]
    file_stats: list[tuple[str, int, int]] = []
    for candidate in candidates:
        try:
            stat = candidate.stat()
        except FileNotFoundError:
            continue
        file_stats.append((candidate.name, int(stat.st_mtime_ns), int(stat.st_size)))

    db_available = any(name == "sns.db" for name, _mtime, _size in file_stats)
    if not db_available:
        return {"status": "ok", "available": False, "version": "", "mtimeNs": 0, "size": 0}

    version_payload = json.dumps([str(sns_db_path), file_stats], ensure_ascii=True, separators=(",", ":"))
    version = hashlib.sha256(version_payload.encode("utf-8")).hexdigest()[:24]
    return {
        "status": "ok",
        "available": True,
        "version": version,
        "mtimeNs": max((mtime for _name, mtime, _size in file_stats), default=0),
        "size": sum(size for _name, _mtime, size in file_stats),
    }


def get_sns_retention_db_path(account_dir: Path) -> Path:
    return Path(account_dir) / SNS_RETENTION_DB_NAME


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


from .shared_utils import safe_int as _safe_int


def _looks_like_xml_text(s: str) -> bool:
    if not s:
        return False
    t = str(s).lstrip()
    if t.startswith('"') and t.endswith('"'):
        t = t.strip('"').lstrip()
    return t.startswith("<")


def _sanitize_xml(xml_text: str) -> str:
    s = str(xml_text or "")
    if not s:
        return ""
    s = _SNS_XML_INVALID_CHARS_RE.sub("", s)

    def _xml_entity(match: re.Match[str]) -> str:
        return html.escape(html.unescape(match.group()))

    parts: list[str] = []
    last = 0
    for m in _SNS_XML_CDATA_BLOCK_RE.finditer(s):
        head = s[last : m.start()]
        if head:
            parts.append(_SNS_XML_NONSTANDARD_AMP_RE.sub(_xml_entity, head))
        parts.append(m.group(0))
        last = m.end()
    tail = s[last:]
    if tail:
        parts.append(_SNS_XML_NONSTANDARD_AMP_RE.sub(_xml_entity, tail))
    return "".join(parts)


def _decode_content_blob(value: Any) -> str:
    if value is None:
        return ""

    def _unwrap(text: str) -> str:
        text = text.strip().removeprefix("\ufeff")
        return text if _looks_like_xml_text(text) else html.unescape(text)

    if isinstance(value, (bytes, bytearray, memoryview)):
        raw = bytes(value)
        if raw and zstd is not None and raw.startswith(_ZSTD_MAGIC):
            try:
                raw = zstd.decompress(raw)
            except Exception:
                pass
        return _unwrap(raw.decode("utf-8", errors="ignore"))

    text = _unwrap(str(value or ""))
    if not text or _looks_like_xml_text(text):
        return text

    def _accept(decoded: str) -> str:
        candidate = _unwrap(decoded)
        return candidate if _looks_like_xml_text(candidate) else ""

    t_hex = text[2:] if text.lower().startswith("0x") else text
    if len(t_hex) >= 16 and len(t_hex) % 2 == 0 and re.fullmatch(r"[0-9a-fA-F]+", t_hex):
        try:
            raw = bytes.fromhex(t_hex)
            if raw and zstd is not None and raw.startswith(_ZSTD_MAGIC):
                try:
                    raw = zstd.decompress(raw)
                except Exception:
                    raw = b""
            if raw:
                accepted = _accept(raw.decode("utf-8", errors="ignore"))
                if accepted:
                    return accepted
        except Exception:
            pass

    if len(text) >= 24 and len(text) % 4 == 0 and re.fullmatch(r"[A-Za-z0-9+/=]+", text):
        try:
            raw = base64.b64decode(text)
            if raw and zstd is not None and raw.startswith(_ZSTD_MAGIC):
                try:
                    raw = zstd.decompress(raw)
                except Exception:
                    raw = b""
            if raw:
                accepted = _accept(raw.decode("utf-8", errors="ignore"))
                if accepted:
                    return accepted
        except Exception:
            pass

    return text


def _extract_post_metadata(raw_content: Any) -> Optional[dict[str, Any]]:
    xml_text = _decode_content_blob(raw_content)
    if not xml_text:
        return None
    try:
        root = ET.fromstring(_sanitize_xml(xml_text))
    except ET.ParseError:
        return None

    post_node = root if root.tag == "TimelineObject" else root.find(".//TimelineObject")
    create_time = _safe_int((post_node if post_node is not None else root).findtext("createTime"))
    type_raw = (root.findtext(".//ContentObject/type") or "").strip()
    post_type = _safe_int(type_raw or root.findtext(".//type"))

    def _find(*paths: str) -> str:
        for p in paths:
            val = root.findtext(p)
            if isinstance(val, str) and val.strip():
                return val.strip()
        return ""

    content_desc = _find(".//TimelineObject/contentDesc", ".//contentDesc")
    title = _find(
        ".//ContentObject/title",
        ".//ContentObject/linkTitle",
        ".//ContentObject/name",
    )
    content_url = html.unescape(
        _find(
            ".//ContentObject/contentUrl",
            ".//ContentObject/linkUrl",
            ".//ContentObject/url",
            ".//ContentObject/jumpUrl",
        )
    ).replace("&amp;", "&").strip()

    source_name = ""
    for el in root.iter():
        tag = str(el.tag or "").lower()
        if tag in {"appname", "sourcename"}:
            val = str(el.text or "").strip()
            if val:
                source_name = html.unescape(val).strip()
                break
        for k, v in (el.attrib or {}).items():
            if str(k or "").lower() in {"appname", "sourcename"}:
                val = str(v or "").strip()
                if val:
                    source_name = html.unescape(val).strip()
                    break
        if source_name:
            break

    location = ""
    loc_node = root.find(".//location")
    if loc_node is not None:
        def _loc(key: str) -> str:
            return (
                str(loc_node.get(key) or loc_node.findtext(key) or "")
                .replace("\u00a0", " ")
                .replace("\u2006", " ")
                .strip()
            )
        city = _loc("city")
        poi = _loc("poiName") or _loc("poi") or _loc("label")
        address = _loc("address") or _loc("poiAddress")
        if city and poi and poi.startswith(city):
            rest = poi[len(city) :].lstrip(" ·")
            if rest:
                poi = rest
        if city and (poi or address):
            location = f"{city}·{poi or address}".strip()
        else:
            location = poi or address or city

    return {
        "create_time": create_time,
        "post_type": post_type,
        "content_desc": content_desc,
        "location": location,
        "source_name": source_name,
        "title": title,
        "content_url": content_url,
    }


def _validate_existing_file_header(db_path: Path) -> None:
    try:
        if not db_path.is_file():
            raise SnsRetentionError("朋友圈本地留存库路径无效，无法读取。")
        size = int(db_path.stat().st_size)
        if size <= len(SQLITE_HEADER):
            raise SnsRetentionError("朋友圈本地留存库已损坏（文件为空或已截断），请检查或清除本地留存库。")
        with db_path.open("rb") as fh:
            header = fh.read(len(SQLITE_HEADER))
        if header != SQLITE_HEADER:
            raise SnsRetentionError("朋友圈本地留存库已损坏（非有效 SQLite 文件），请检查或清除本地留存库。")
    except SnsRetentionError:
        raise
    except OSError as exc:
        raise SnsRetentionError(f"读取朋友圈本地留存库失败：{exc}") from exc


def _validate_retention_schema(conn: sqlite3.Connection, *, check_integrity: bool = False) -> None:
    try:
        if check_integrity:
            qc = conn.execute("PRAGMA quick_check(1)").fetchone()
            if qc is None or str(qc[0] or "").strip().lower() != "ok":
                raise SnsRetentionError("朋友圈本地留存库完整性校验失败，数据库可能已损坏。")

        tables = {
            str(row[0])
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            if row and row[0]
        }
        missing_tables = set(_REQUIRED_SCHEMA) - tables
        if missing_tables:
            raise SnsRetentionError(
                "朋友圈本地留存库结构不完整（缺少表：" + "、".join(sorted(missing_tables)) + "），请清除后重新开启。"
            )
        for table_name, required_cols in _REQUIRED_SCHEMA.items():
            cols = {
                str(row[1])
                for row in conn.execute(f'PRAGMA table_info("{table_name}")').fetchall()
                if row and len(row) > 1 and row[1]
            }
            missing_cols = required_cols - cols
            if missing_cols:
                raise SnsRetentionError(
                    f"朋友圈本地留存库表 {table_name} 结构已损坏（缺少字段："
                    + "、".join(sorted(missing_cols))
                    + "），请清除后重新开启。"
                )
    except SnsRetentionError:
        raise
    except sqlite3.Error as exc:
        raise SnsRetentionError(f"朋友圈本地留存库已损坏或不可读：{exc}") from exc


def open_sns_retention_readonly(account_dir: Path, *, check_integrity: bool = False) -> sqlite3.Connection:
    """Open an existing sns_retention.db strictly read-only after validating header & schema."""
    db_path = get_sns_retention_db_path(account_dir)
    _validate_existing_file_header(db_path)
    try:
        conn = open_sqlite_readonly(db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=5000")
    except sqlite3.Error as exc:
        raise SnsRetentionError(f"无法打开朋友圈本地留存库：{exc}") from exc
    try:
        _validate_retention_schema(conn, check_integrity=check_integrity)
    except Exception:
        conn.close()
        raise
    return conn


def _create_retention_tables(conn: sqlite3.Connection) -> None:
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA busy_timeout=5000")
    conn.execute("BEGIN IMMEDIATE")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS sns_retention_config (
            account TEXT PRIMARY KEY,
            enabled INTEGER NOT NULL CHECK(enabled IN (0, 1)),
            updated_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS sns_retention_state (
            account TEXT PRIMARY KEY,
            generation TEXT NOT NULL,
            snapshot_version TEXT NOT NULL,
            source_manifest_json TEXT NOT NULL DEFAULT '{}',
            post_count INTEGER NOT NULL DEFAULT 0,
            completed_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS sns_retained_posts (
            account TEXT NOT NULL,
            post_id TEXT NOT NULL,
            tid INTEGER NOT NULL,
            user_name TEXT NOT NULL DEFAULT '',
            content BLOB,
            content_is_blob INTEGER NOT NULL DEFAULT 0 CHECK(content_is_blob IN (0, 1)),
            create_time INTEGER NOT NULL DEFAULT 0,
            post_type INTEGER NOT NULL DEFAULT 1,
            content_desc TEXT NOT NULL DEFAULT '',
            location TEXT NOT NULL DEFAULT '',
            source_name TEXT NOT NULL DEFAULT '',
            title TEXT NOT NULL DEFAULT '',
            content_url TEXT NOT NULL DEFAULT '',
            first_seen_generation TEXT NOT NULL DEFAULT '',
            last_seen_generation TEXT NOT NULL DEFAULT '',
            first_seen_version TEXT NOT NULL DEFAULT '',
            last_seen_version TEXT NOT NULL DEFAULT '',
            first_seen_at TEXT NOT NULL,
            last_seen_at TEXT NOT NULL,
            PRIMARY KEY (account, post_id)
        ) WITHOUT ROWID
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_sns_retained_account_user_tid "
        "ON sns_retained_posts(account, user_name, tid DESC)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_sns_retained_account_tid "
        "ON sns_retained_posts(account, tid DESC)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_sns_retained_account_create_time "
        "ON sns_retained_posts(account, create_time DESC)"
    )
    conn.commit()


def _open_retention_rw(account_dir: Path, *, create_if_missing: bool) -> sqlite3.Connection:
    db_path = get_sns_retention_db_path(account_dir)
    existed = db_path.exists()
    if existed:
        _validate_existing_file_header(db_path)
    elif not create_if_missing:
        raise FileNotFoundError(str(db_path))
    else:
        db_path.parent.mkdir(parents=True, exist_ok=True)

    try:
        conn = sqlite3.connect(str(db_path))
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=5000")
    except sqlite3.Error as exc:
        raise SnsRetentionError(f"无法打开朋友圈本地留存库：{exc}") from exc

    try:
        if existed:
            _validate_retention_schema(conn, check_integrity=True)
        else:
            _create_retention_tables(conn)
    except Exception:
        conn.close()
        raise
    return conn


def read_sns_retention_config(account_dir: Path, *, check_integrity: bool = False) -> dict[str, Any]:
    """Read per-account SNS retention toggle. Default is OFF when the archive DB does not exist.

    Raises SnsRetentionError if sns_retention.db exists but is corrupt or invalid.
    """
    account = account_dir.name
    db_path = get_sns_retention_db_path(account_dir)
    if not db_path.exists():
        return {"account": account, "enabled": False, "updated_at": "", "exists": False}

    with closing(open_sns_retention_readonly(account_dir, check_integrity=check_integrity)) as conn:
        try:
            row = conn.execute(
                "SELECT account, enabled, updated_at FROM sns_retention_config WHERE account = ?",
                (account,),
            ).fetchone()
        except sqlite3.Error as exc:
            raise SnsRetentionError(f"读取朋友圈本地留存配置失败：{exc}") from exc

        if row is None:
            return {"account": account, "enabled": False, "updated_at": "", "exists": True}

        enabled_val = row["enabled"]
        if type(enabled_val) is not int or enabled_val not in (0, 1):
            raise SnsRetentionError("朋友圈本地留存配置值无效，数据库可能已损坏。")
        return {
            "account": account,
            "enabled": bool(enabled_val),
            "updated_at": str(row["updated_at"] or ""),
            "exists": True,
        }


def is_sns_retention_enabled(account_dir: Path) -> bool:
    return bool(read_sns_retention_config(account_dir)["enabled"])


def get_sns_retention_cache_fingerprint(account_dir: Path) -> str:
    """Return a compact cache key fragment for sns_retention.db (empty when absent)."""
    db_path = get_sns_retention_db_path(account_dir)
    if not db_path.exists():
        return ""
    stats: list[tuple[str, int, int]] = []
    for candidate in (db_path, Path(f"{db_path}-wal")):
        try:
            st = candidate.stat()
        except FileNotFoundError:
            continue
        stats.append((candidate.name, int(st.st_mtime_ns), int(st.st_size)))
    if not stats:
        return ""
    raw = json.dumps([account_dir.name, stats], ensure_ascii=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def _archive_size_bytes(account_dir: Path) -> int:
    db_path = get_sns_retention_db_path(account_dir)
    total = 0
    for candidate in (db_path, Path(f"{db_path}-wal"), Path(f"{db_path}-shm")):
        try:
            total += int(candidate.stat().st_size)
        except FileNotFoundError:
            continue
        except OSError:
            continue
    return total


def archive_sns_snapshot_generation(
    account_dir: Path,
    *,
    sns_db_path: Path,
    generation_name: str,
    snapshot_version: Optional[str] = None,
    source_manifest: Optional[dict[str, Any]] = None,
    stopped: Optional[Callable[[], bool]] = None,
) -> Optional[dict[str, Any]]:
    """Transactionally archive observed SnsTimeLine posts from one read-only sns.db snapshot.

    Returns completion state dict, or None when stopped at a batch boundary or when
    sns.db does not exist / lacks SnsTimeLine. Never modifies sns.db.
    """
    stop_fn = stopped or (lambda: False)
    if not sns_db_path.exists():
        return None
    if stop_fn():
        return None

    account = account_dir.name
    version = str(snapshot_version or "").strip() or build_sns_snapshot_status(sns_db_path)["version"]
    if not version:
        return None
    gen_label = str(generation_name or "").strip() or "legacy"

    with _WRITE_LOCK:
        # Must already be enabled (or called right after setting enabled=1).
        cfg = read_sns_retention_config(account_dir, check_integrity=True)
        if not cfg["enabled"]:
            return None

        with closing(_open_retention_rw(account_dir, create_if_missing=False)) as ret_conn:
            existing_state = ret_conn.execute(
                "SELECT generation, snapshot_version, post_count, completed_at "
                "FROM sns_retention_state WHERE account = ?",
                (account,),
            ).fetchone()
            if existing_state is not None and str(existing_state["snapshot_version"] or "") == version:
                if not generation_name or str(existing_state["generation"] or "") == gen_label:
                    return dict(existing_state)

            with closing(open_sqlite_readonly(sns_db_path)) as sns_conn:
                sns_conn.row_factory = sqlite3.Row
                cols = {
                    str(r[1])
                    for r in sns_conn.execute("PRAGMA table_info(SnsTimeLine)").fetchall()
                    if r and len(r) > 1 and r[1]
                }
                if not {"tid", "user_name", "content"}.issubset(cols):
                    return None

                now_iso = _utc_now_iso()
                records: list[tuple[Any, ...]] = []
                cursor = sns_conn.execute("SELECT tid, user_name, content FROM SnsTimeLine")
                while True:
                    if stop_fn():
                        return None
                    batch = cursor.fetchmany(400)
                    if not batch:
                        break
                    for row in batch:
                        raw_tid = row["tid"]
                        if raw_tid is None or isinstance(raw_tid, bool):
                            continue
                        try:
                            signed_tid = to_signed_i64(raw_tid)
                            post_id = to_unsigned_i64_str(signed_tid)
                        except (TypeError, ValueError):
                            continue

                        raw_content = row["content"]
                        meta = _extract_post_metadata(raw_content)
                        if meta is None or int(meta["post_type"]) == 7:
                            continue

                        if isinstance(raw_content, (bytes, bytearray, memoryview)):
                            stored_content: Any = bytes(raw_content)
                            is_blob = 1
                        else:
                            stored_content = str(raw_content or "")
                            is_blob = 0

                        records.append(
                            (
                                account,
                                post_id,
                                signed_tid,
                                str(row["user_name"] or "").strip(),
                                stored_content,
                                is_blob,
                                int(meta["create_time"]),
                                int(meta["post_type"]),
                                str(meta["content_desc"]),
                                str(meta["location"]),
                                str(meta["source_name"]),
                                str(meta["title"]),
                                str(meta["content_url"]),
                                gen_label,
                                gen_label,
                                version,
                                version,
                                now_iso,
                                now_iso,
                            )
                        )

            if stop_fn():
                return None

            manifest_json = json.dumps(source_manifest or {}, ensure_ascii=False, sort_keys=True)
            try:
                ret_conn.execute("BEGIN IMMEDIATE")
                if records:
                    ret_conn.executemany(
                        """
                        INSERT INTO sns_retained_posts (
                            account, post_id, tid, user_name, content, content_is_blob,
                            create_time, post_type, content_desc, location, source_name,
                            title, content_url, first_seen_generation, last_seen_generation,
                            first_seen_version, last_seen_version, first_seen_at, last_seen_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(account, post_id) DO UPDATE SET
                            tid = excluded.tid,
                            user_name = CASE WHEN excluded.user_name != '' THEN excluded.user_name ELSE sns_retained_posts.user_name END,
                            content = excluded.content,
                            content_is_blob = excluded.content_is_blob,
                            create_time = CASE WHEN excluded.create_time > 0 THEN excluded.create_time ELSE sns_retained_posts.create_time END,
                            post_type = excluded.post_type,
                            content_desc = excluded.content_desc,
                            location = excluded.location,
                            source_name = excluded.source_name,
                            title = excluded.title,
                            content_url = excluded.content_url,
                            last_seen_generation = excluded.last_seen_generation,
                            last_seen_version = excluded.last_seen_version,
                            last_seen_at = excluded.last_seen_at
                        """,
                        records,
                    )
                total_retained = int(
                    ret_conn.execute(
                        "SELECT COUNT(*) FROM sns_retained_posts WHERE account = ? AND post_type != 7",
                        (account,),
                    ).fetchone()[0]
                )
                ret_conn.execute(
                    """
                    INSERT INTO sns_retention_state (
                        account, generation, snapshot_version, source_manifest_json, post_count, completed_at
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(account) DO UPDATE SET
                        generation = excluded.generation,
                        snapshot_version = excluded.snapshot_version,
                        source_manifest_json = excluded.source_manifest_json,
                        post_count = excluded.post_count,
                        completed_at = excluded.completed_at
                    """,
                    (account, gen_label, version, manifest_json, total_retained, now_iso),
                )
                ret_conn.commit()
            except sqlite3.Error as exc:
                try:
                    ret_conn.rollback()
                except Exception:
                    pass
                raise SnsRetentionError(f"写入朋友圈本地留存库失败：{exc}") from exc

            return {
                "generation": gen_label,
                "snapshot_version": version,
                "post_count": total_retained,
                "completed_at": now_iso,
            }


def sync_sns_retention_for_snapshot(
    account_dir: Path,
    *,
    sns_db_path: Path,
    snapshot_version: str,
    generation_name: str,
) -> bool:
    """Fast-path check + archival when retention is enabled and snapshot version changed.

    Returns True if retention is enabled, False otherwise.
    Raises SnsRetentionError if the retention DB is corrupt or unreadable.
    """
    cfg = read_sns_retention_config(account_dir, check_integrity=False)
    if not cfg["enabled"]:
        return False

    account = account_dir.name
    with closing(open_sns_retention_readonly(account_dir, check_integrity=False)) as conn:
        try:
            row = conn.execute(
                "SELECT snapshot_version FROM sns_retention_state WHERE account = ?",
                (account,),
            ).fetchone()
        except sqlite3.Error as exc:
            raise SnsRetentionError(f"读取朋友圈本地留存状态失败：{exc}") from exc
        if row is not None and str(row["snapshot_version"] or "") == str(snapshot_version or ""):
            return True

    archive_sns_snapshot_generation(
        account_dir,
        sns_db_path=sns_db_path,
        generation_name=generation_name,
        snapshot_version=snapshot_version,
    )
    return True


def _count_retained_and_disappeared(
    account_dir: Path,
    *,
    sns_db_path: Optional[Path],
) -> tuple[int, int]:
    db_path = get_sns_retention_db_path(account_dir)
    if not db_path.exists():
        return 0, 0
    account = account_dir.name
    with closing(open_sns_retention_readonly(account_dir, check_integrity=True)) as ret_conn:
        try:
            total = int(
                ret_conn.execute(
                    "SELECT COUNT(*) FROM sns_retained_posts WHERE account = ? AND post_type != 7",
                    (account,),
                ).fetchone()[0]
            )
        except sqlite3.Error as exc:
            raise SnsRetentionError(f"统计朋友圈本地留存条目失败：{exc}") from exc

    if total == 0 or sns_db_path is None or not sns_db_path.exists():
        return total, 0

    try:
        with closing(open_sqlite_readonly(sns_db_path)) as sns_conn:
            cols = {
                str(r[1])
                for r in sns_conn.execute("PRAGMA table_info(SnsTimeLine)").fetchall()
                if r and len(r) > 1 and r[1]
            }
            if "tid" not in cols:
                return total, total
            sns_conn.execute("ATTACH DATABASE ? AS ret", (db_path.resolve().as_uri() + "?mode=ro",))
            disappeared = int(
                sns_conn.execute(
                    """
                    SELECT COUNT(*)
                    FROM ret.sns_retained_posts r
                    LEFT JOIN main.SnsTimeLine cur ON cur.tid = r.tid
                    WHERE r.account = ? AND r.post_type != 7 AND cur.tid IS NULL
                    """,
                    (account,),
                ).fetchone()[0]
            )
            return total, disappeared
    except sqlite3.Error as exc:
        raise SnsRetentionError(f"核对朋友圈本地留存差异失败：{exc}") from exc


def get_sns_retention_status(
    account_dir: Path,
    *,
    sns_db_path: Optional[Path] = None,
    generation_name: str = "",
) -> dict[str, Any]:
    """Return full retention toggle & archive status for an account."""
    account = account_dir.name
    current_version = (
        build_sns_snapshot_status(sns_db_path)["version"]
        if sns_db_path is not None and sns_db_path.exists()
        else ""
    )
    cfg = read_sns_retention_config(account_dir, check_integrity=True)
    if cfg["enabled"] and sns_db_path is not None and sns_db_path.exists() and current_version:
        sync_sns_retention_for_snapshot(
            account_dir,
            sns_db_path=sns_db_path,
            snapshot_version=current_version,
            generation_name=generation_name,
        )

    last_generation = ""
    last_snapshot_version = ""
    last_archived_at = ""
    if cfg["exists"]:
        with closing(open_sns_retention_readonly(account_dir, check_integrity=False)) as conn:
            try:
                state_row = conn.execute(
                    "SELECT generation, snapshot_version, completed_at "
                    "FROM sns_retention_state WHERE account = ?",
                    (account,),
                ).fetchone()
            except sqlite3.Error as exc:
                raise SnsRetentionError(f"读取朋友圈留存进度失败：{exc}") from exc
            if state_row is not None:
                last_generation = str(state_row["generation"] or "")
                last_snapshot_version = str(state_row["snapshot_version"] or "")
                last_archived_at = str(state_row["completed_at"] or "")

    retained_count, disappeared_count = _count_retained_and_disappeared(
        account_dir,
        sns_db_path=sns_db_path,
    )
    return {
        "status": "ok",
        "account": account,
        "enabled": bool(cfg["enabled"]),
        "retainedCount": retained_count,
        "disappearedCount": disappeared_count,
        "archiveSizeBytes": _archive_size_bytes(account_dir),
        "lastGeneration": last_generation,
        "lastSnapshotVersion": last_snapshot_version,
        "lastArchivedAt": last_archived_at,
        "updatedAt": str(cfg["updated_at"] or ""),
        "snapshotVersion": current_version,
        "badgeText": RETAINED_POST_BADGE_TEXT,
    }


def set_sns_retention_enabled(
    account_dir: Path,
    enabled: bool,
    *,
    sns_db_path: Optional[Path] = None,
    generation_name: str = "",
) -> dict[str, Any]:
    """Toggle per-account Moments local read-only retention ON or OFF."""
    if type(enabled) is not bool:
        raise ValueError("enabled must be a boolean")
    account = account_dir.name
    db_path = get_sns_retention_db_path(account_dir)

    with _WRITE_LOCK:
        if not enabled and not db_path.exists():
            # Keep default OFF clean without creating an unused DB file.
            return get_sns_retention_status(
                account_dir,
                sns_db_path=sns_db_path,
                generation_name=generation_name,
            )

        now_iso = _utc_now_iso()
        with closing(_open_retention_rw(account_dir, create_if_missing=enabled)) as conn:
            try:
                conn.execute("BEGIN IMMEDIATE")
                conn.execute(
                    """
                    INSERT INTO sns_retention_config (account, enabled, updated_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT(account) DO UPDATE SET
                        enabled = excluded.enabled,
                        updated_at = excluded.updated_at
                    """,
                    (account, 1 if enabled else 0, now_iso),
                )
                if enabled:
                    # Force re-check/archival of the current snapshot when explicitly enabling.
                    conn.execute(
                        "DELETE FROM sns_retention_state WHERE account = ?",
                        (account,),
                    )
                conn.commit()
            except sqlite3.Error as exc:
                try:
                    conn.rollback()
                except Exception:
                    pass
                raise SnsRetentionError(f"更新朋友圈本地留存设置失败：{exc}") from exc

        if enabled and sns_db_path is not None and sns_db_path.exists():
            archive_sns_snapshot_generation(
                account_dir,
                sns_db_path=sns_db_path,
                generation_name=generation_name or "legacy",
            )

    return get_sns_retention_status(
        account_dir,
        sns_db_path=sns_db_path,
        generation_name=generation_name,
    )


def clear_sns_retention_archive(
    account_dir: Path,
    *,
    sns_db_path: Optional[Path] = None,
    generation_name: str = "",
) -> dict[str, Any]:
    """Clear all locally retained Moments posts for this account.

    Never touches sns.db. If sns_retention.db is corrupt, removes the corrupt
    archive files cleanly so the user can recover to default OFF.
    """
    account = account_dir.name
    db_path = get_sns_retention_db_path(account_dir)
    current_version = (
        build_sns_snapshot_status(sns_db_path)["version"]
        if sns_db_path is not None and sns_db_path.exists()
        else ""
    )
    gen_label = str(generation_name or "").strip() or "legacy"

    with _WRITE_LOCK:
        if not db_path.exists():
            status = get_sns_retention_status(
                account_dir,
                sns_db_path=sns_db_path,
                generation_name=generation_name,
            )
            status["clearedPosts"] = 0
            status["recoveredFromCorruption"] = False
            return status

        recovered = False
        cleared_posts = 0
        try:
            conn = _open_retention_rw(account_dir, create_if_missing=False)
        except SnsRetentionError:
            # Explicit user clear recovers from a corrupt local archive DB by
            # removing only sns_retention.db and its WAL/SHM sidecars.
            for candidate in (db_path, Path(f"{db_path}-wal"), Path(f"{db_path}-shm")):
                try:
                    candidate.unlink(missing_ok=True)
                except OSError as exc:
                    raise SnsRetentionError(f"清除损坏的朋友圈本地留存库失败：{exc}") from exc
            recovered = True
        else:
            with closing(conn):
                now_iso = _utc_now_iso()
                try:
                    conn.execute("BEGIN IMMEDIATE")
                    cleared_posts = int(
                        conn.execute(
                            "DELETE FROM sns_retained_posts WHERE account = ?",
                            (account,),
                        ).rowcount
                    )
                    if current_version:
                        conn.execute(
                            """
                            INSERT INTO sns_retention_state (
                                account, generation, snapshot_version, source_manifest_json, post_count, completed_at
                            ) VALUES (?, ?, ?, '{}', 0, ?)
                            ON CONFLICT(account) DO UPDATE SET
                                generation = excluded.generation,
                                snapshot_version = excluded.snapshot_version,
                                source_manifest_json = '{}',
                                post_count = 0,
                                completed_at = excluded.completed_at
                            """,
                            (account, gen_label, current_version, now_iso),
                        )
                    else:
                        conn.execute("DELETE FROM sns_retention_state WHERE account = ?", (account,))
                    conn.commit()
                except sqlite3.Error as exc:
                    try:
                        conn.rollback()
                    except Exception:
                        pass
                    raise SnsRetentionError(f"清除朋友圈本地留存记录失败：{exc}") from exc

    status = get_sns_retention_status(
        account_dir,
        sns_db_path=sns_db_path,
        generation_name=generation_name,
    )
    status["clearedPosts"] = cleared_posts
    status["recoveredFromCorruption"] = recovered
    return status


def get_retained_posts_by_tids(account_dir: Path, tids: Iterable[int]) -> dict[int, dict[str, Any]]:
    """Lookup retained posts for this account by SQLite signed int64 tid / unsigned 64-bit post_id."""
    tid_map: dict[str, int] = {}
    for raw_tid in tids:
        if raw_tid is None or isinstance(raw_tid, bool):
            continue
        try:
            signed_tid = to_signed_i64(raw_tid)
            u64_str = to_unsigned_i64_str(signed_tid)
        except (TypeError, ValueError):
            continue
        tid_map[u64_str] = signed_tid

    if not tid_map:
        return {}

    db_path = get_sns_retention_db_path(account_dir)
    if not db_path.exists():
        return {}

    account = account_dir.name
    post_ids = sorted(tid_map.keys())
    marks = ",".join("?" for _ in post_ids)
    with closing(open_sns_retention_readonly(account_dir, check_integrity=False)) as conn:
        try:
            rows = conn.execute(
                f"""
                SELECT post_id, tid, user_name, content, content_is_blob, post_type,
                       first_seen_generation, last_seen_generation, last_seen_at
                FROM sns_retained_posts
                WHERE account = ? AND post_type != 7 AND post_id IN ({marks})
                """,
                (account, *post_ids),
            ).fetchall()
        except sqlite3.Error as exc:
            raise SnsRetentionError(f"读取朋友圈本地留存动态失败：{exc}") from exc

    result: dict[int, dict[str, Any]] = {}
    for row in rows:
        pid = str(row["post_id"] or "").strip()
        if pid not in tid_map:
            continue
        signed_tid = tid_map[pid]
        result[signed_tid] = {
            "post_id": pid,
            "tid": signed_tid,
            "user_name": str(row["user_name"] or "").strip(),
            "content": row["content"],
            "content_is_blob": int(row["content_is_blob"] or 0),
            "post_type": int(row["post_type"] or 1),
            "first_seen_generation": str(row["first_seen_generation"] or ""),
            "last_seen_generation": str(row["last_seen_generation"] or ""),
            "last_seen_at": str(row["last_seen_at"] or ""),
        }
    return result


def get_disappeared_author_counts(account_dir: Path, sns_db_path: Path) -> dict[str, int]:
    """Return per-author count of retained posts no longer present in sns.db."""
    db_path = get_sns_retention_db_path(account_dir)
    if not db_path.exists() or not sns_db_path.exists():
        return {}
    # Validate retention DB explicitly before attaching so corruption surfaces cleanly.
    with closing(open_sns_retention_readonly(account_dir, check_integrity=False)):
        pass

    account = account_dir.name
    try:
        with closing(open_sqlite_readonly(sns_db_path)) as conn:
            conn.row_factory = sqlite3.Row
            conn.execute("ATTACH DATABASE ? AS ret", (db_path.resolve().as_uri() + "?mode=ro",))
            rows = conn.execute(
                """
                SELECT r.user_name AS username, COUNT(*) AS cnt
                FROM ret.sns_retained_posts r
                LEFT JOIN main.SnsTimeLine cur ON cur.tid = r.tid
                WHERE r.account = ? AND r.post_type != 7 AND cur.tid IS NULL
                GROUP BY r.user_name
                """,
                (account,),
            ).fetchall()
    except sqlite3.Error as exc:
        raise SnsRetentionError(f"读取朋友圈留存联系人统计失败：{exc}") from exc

    out: dict[str, int] = {}
    for row in rows:
        uname = str(row["username"] or "").strip()
        cnt = int(row["cnt"] or 0)
        if uname and cnt > 0:
            out[uname] = cnt
    return out
