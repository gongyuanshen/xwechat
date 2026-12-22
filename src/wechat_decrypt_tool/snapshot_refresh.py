"""Explicit, process-local refresh of verified independent snapshot generations.

One worker owns one selected account until stopped or failed. Only proven
publications enter history retention; each build checks available disk space.
Stopping never interrupts an in-progress decrypt, and shutdown really joins it.
"""
from __future__ import annotations

from copy import deepcopy
from collections import deque
from concurrent.futures import ThreadPoolExecutor, wait
from contextlib import ExitStack, closing, contextmanager
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import stat
import threading
import time
from typing import Any

from .account_source_policy import source_metadata_is_imported_snapshot
from .account_identity import (
    account_identity_candidates,
    canonical_account_name,
    resolve_account_self_rowid,
)
from .app_paths import get_output_dir
from .chat_accounts import resolve_chat_account_context
from .credential_vault import CredentialVaultLockedError
from .chat_helpers import (
    _build_avatar_url,
    _decode_message_content,
    _extract_at_usernames_from_source,
    _decode_sqlite_text,
    _extract_sender_from_group_xml,
    _extract_xml_attr,
    _extract_xml_tag_text,
    _infer_message_brief_by_local_type,
    _load_contact_rows,
    _load_group_nickname_map_from_contact_db,
    _parse_app_message,
    _parse_location_message,
    _pick_display_name,
    _quote_ident,
    _resolve_snapshot_tables,
    _should_keep_session,
    _split_group_sender_prefix,
)
from .independent_snapshot import (
    _capture_scope, _check_ancestors, _reject_link, _shm_identities,
    _source_inventory, SnapshotBuildError, SnapshotVerification,
    build_verified_snapshot,
)
from .key_store import load_account_keys_store
from .logging_config import get_logger
from .snapshot_archive import archive_published_snapshot, read_archive_state
from .snapshot_events import (
    clear_account_events,
    notify_snapshot_change,
    publish_new_messages,
    publish_new_messages_error,
)
from .snapshot_registry import (
    SnapshotRegistryError, publish_snapshot, read_current_snapshot,
    require_no_legacy_database_write, settled_snapshot_directories, snapshot_publication_scope,
    begin_account_work, hold_pending_snapshot_candidate, hold_snapshot_generation, require_account_available,
)
from .snapshot_retention import discard_unpublished_snapshot, reclaim_snapshot_history, retired_snapshot_directories, snapshot_file_inventory
from .sqlite_diagnostics import is_usable_sqlite_db
from .windows_wal_capture import WalCaptureError, open_source_file, session_hint_changed

logger = get_logger(__name__)

MAX_NEW_MESSAGES_PER_BATCH = 20
SNAPSHOT_REFRESH_ERROR_CODE = "snapshot_refresh_failed"
NEW_MESSAGE_PREVIEW_MAX_LEN = 120
_SOURCE_PROBE_INTERVAL_SECONDS = 0.2
_SESSION_HINT_INTERVAL_SECONDS = 0.04
_COLD_ARCHIVE_SHARD_YIELD_SECONDS = 0.005
_MAX_DEFERRED_ARCHIVE_GENERATIONS = 4
_CHAT_MESSAGE_DB_RE = re.compile(r"^message(_\d+)?\.db$", re.IGNORECASE)
_MENTION_END_CHARS = r"(?:$|[\s\u2005,，.。!！?？:：;；)）\]】])"
_MENTION_START_CHARS = r"(?:^|[\s\u2005(（\[【:：,，])"
_STAGE_SAMPLES = deque(maxlen=128)
_STAGE_SAMPLES_LOCK = threading.Lock()
_COLD_ARCHIVE_TLS = threading.local()


@contextmanager
def _snapshot_stage(stage: str):
    start = time.perf_counter()
    sample = {"stage": stage, "ok": True}
    try:
        yield sample
    except BaseException:
        sample["ok"] = False
        raise
    finally:
        sample.update(durationMs=round((time.perf_counter() - start) * 1000, 2),
                      finishedAtMs=time.time_ns() // 1_000_000)
        with _STAGE_SAMPLES_LOCK:
            _STAGE_SAMPLES.append(sample)


def _timed_snapshot_stage(stage, operation, *args, **kwargs):
    with _snapshot_stage(stage) as sample:
        result = operation(*args, **kwargs)
        sample["ok"] = result is not False
        return result


def snapshot_diagnostic_samples():
    with _STAGE_SAMPLES_LOCK:
        return list(_STAGE_SAMPLES)


class SnapshotRefreshError(RuntimeError):
    def __init__(self, stage: str, message: str, status_code: int = 400):
        super().__init__(message)
        self.stage = stage
        self.status_code = status_code


class _SnapshotAppLocked(SnapshotRefreshError):
    def __init__(self, cause: CredentialVaultLockedError):
        super().__init__("app_locked", str(cause), cause.status_code)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _manifest_db_slice(manifest: dict[str, Any], db_name: str) -> dict[str, Any]:
    targets = {db_name.lower(), f"{db_name.lower()}-wal", f"{db_name.lower()}-journal"}
    return {
        key: entry
        for key, entry in manifest.items()
        if Path(str(key)).name.lower() in targets
    }


def _list_chat_message_dbs(db_dir: Path) -> list[Path]:
    if not db_dir.is_dir():
        return []
    found = [p for p in db_dir.glob("*.db") if _CHAT_MESSAGE_DB_RE.match(p.name)]
    found.sort(key=lambda p: p.name.lower())
    return found


def _open_readonly_sqlite(path: Path, *, stage: str = "new_messages") -> sqlite3.Connection:
    if not path.is_file() or not is_usable_sqlite_db(path):
        raise SnapshotRefreshError(stage, f"Corrupt or unreadable SQLite database: {path.name}", 500)
    try:
        conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)
        conn.row_factory = sqlite3.Row
        return conn
    except sqlite3.Error as exc:
        raise SnapshotRefreshError(stage, f"Failed to open SQLite database {path.name}: {exc}", 500) from exc


def _text_mentions_any_name(text: str, names: set[str]) -> bool:
    if not text or not names or "@" not in text:
        return False
    for name in names:
        cleaned = str(name or "").strip()
        if not cleaned or cleaned.lower() in {"所有人", "all"}:
            continue
        pattern = _MENTION_START_CHARS + "@" + re.escape(cleaned) + _MENTION_END_CHARS
        if re.search(pattern, text, flags=re.IGNORECASE):
            return True
    return False


def _text_mentions_all(text: str) -> bool:
    if not text or "@" not in text:
        return False
    pattern = _MENTION_START_CHARS + r"@(?:所有人|all)" + _MENTION_END_CHARS
    return re.search(pattern, text, flags=re.IGNORECASE) is not None


def _truncate_preview(text: str, max_len: int = NEW_MESSAGE_PREVIEW_MAX_LEN) -> str:
    cleaned = re.sub(r"\s+", " ", str(text or "")).strip()
    if len(cleaned) <= max_len:
        return cleaned
    return cleaned[: max(1, max_len - 1)].rstrip() + "…"


def _classify_message_kind_and_preview(local_type: int, body_text: str) -> tuple[str, str]:
    raw_text = str(body_text or "").strip()
    base_type = local_type & 0xFFFFFFFF
    sub_type = local_type >> 32

    if local_type == 1:
        return "text", _truncate_preview(raw_text or "[文本]")
    if local_type == 3:
        return "image", "[图片]"
    if local_type == 34:
        duration = _extract_xml_attr(raw_text, "voicelength")
        return "voice", f"[语音 {duration}秒]" if duration else "[语音]"
    if local_type == 42:
        nick = _extract_xml_attr(raw_text, "nickname")
        return "card", _truncate_preview(f"[名片] {nick}" if nick else "[名片]")
    if local_type in (43, 62):
        return "video", "[视频]"
    if local_type == 47:
        return "emoji", "[动画表情]"
    if local_type == 48:
        parsed = _parse_location_message(raw_text)
        loc_name = (
            str(parsed.get("locationPoiname") or "").strip()
            or str(parsed.get("locationLabel") or "").strip()
            or str(parsed.get("content") or "").strip()
        )
        return "location", _truncate_preview(f"[位置] {loc_name}" if loc_name else "[位置]")
    if local_type == 50:
        voip_msg = str(_extract_xml_tag_text(raw_text, "msg") or "").strip()
        return "call", _truncate_preview(voip_msg or "[通话]")
    if local_type == 244813135921:
        parsed = _parse_app_message(raw_text)
        reply_text = str(parsed.get("content") or "").strip()
        return "quote", _truncate_preview(reply_text or "[引用消息]")
    if local_type == 25769803825:
        parsed = _parse_app_message(raw_text)
        title_text = str(parsed.get("title") or "").strip()
        return "file", _truncate_preview(f"[文件] {title_text}" if title_text else "[文件]")

    if local_type == 49 or base_type == 49 or "<appmsg" in raw_text.lower():
        parsed = _parse_app_message(raw_text)
        rt = str(parsed.get("renderType") or "").strip()
        title_text = str(parsed.get("title") or "").strip()
        content_text = str(parsed.get("content") or "").strip()
        if rt == "file" or (base_type == 49 and sub_type in (6, 74)):
            return "file", _truncate_preview(f"[文件] {title_text}" if title_text else (content_text or "[文件]"))
        if rt == "transfer" or (base_type == 49 and sub_type == 2000):
            amount = str(parsed.get("amount") or "").strip()
            label = content_text or amount or title_text
            return "transfer", _truncate_preview(f"[转账] {label}" if label else "[转账]")
        if rt == "redPacket" or (base_type == 49 and sub_type in (2001, 2003)):
            label = content_text or title_text
            return "red_packet", _truncate_preview(f"[红包] {label}" if label else "[红包]")
        if rt == "quote" or (base_type == 49 and sub_type == 57):
            return "quote", _truncate_preview(content_text or "[引用消息]")
        if rt == "link" or (base_type == 49 and sub_type in (3, 4, 5, 33, 36, 51, 68)):
            label = title_text or content_text
            return "link", _truncate_preview(f"[链接] {label}" if label else "[链接]")
        if rt == "chatHistory" or (base_type == 49 and sub_type == 19):
            return "chat_history", _truncate_preview(f"[聊天记录] {title_text}" if title_text else "[聊天记录]")
        if rt == "system":
            return "other", _truncate_preview(content_text or "[消息]")
        return "appmsg", _truncate_preview(content_text or title_text or "[应用消息]")

    if raw_text and not raw_text.startswith("<") and not raw_text.startswith('"<'):
        return "other", _truncate_preview(raw_text)
    return "other", _truncate_preview(_infer_message_brief_by_local_type(local_type) or "[消息]")


def _collect_username_seeds(db_dir: Path, message_dbs: list[Path]) -> set[str]:
    seeds: set[str] = set()
    contact_db = db_dir / "contact.db"
    if contact_db.exists():
        with closing(_open_readonly_sqlite(contact_db)) as conn:
            tables = {
                str(r[0]).lower(): str(r[0])
                for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
                if r[0]
            }
            for tbl_key in ("contact", "stranger", "chat_room"):
                actual = tables.get(tbl_key)
                if not actual:
                    continue
                cols = {str(r[1]).lower() for r in conn.execute(f"PRAGMA table_info({_quote_ident(actual)})").fetchall()}
                if "username" in cols:
                    for row in conn.execute(f"SELECT username FROM {_quote_ident(actual)}").fetchall():
                        u = _decode_sqlite_text(row[0]).strip()
                        if u:
                            seeds.add(u)

    session_db = db_dir / "session.db"
    if session_db.exists():
        with closing(_open_readonly_sqlite(session_db)) as conn:
            has_session = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND lower(name)='sessiontable'"
            ).fetchone()
            if has_session is not None:
                for row in conn.execute("SELECT username FROM SessionTable").fetchall():
                    u = _decode_sqlite_text(row[0]).strip()
                    if u:
                        seeds.add(u)

    for msg_db in message_dbs:
        with closing(_open_readonly_sqlite(msg_db)) as conn:
            has_name2id = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND lower(name)='name2id'"
            ).fetchone()
            if has_name2id is not None:
                for row in conn.execute("SELECT user_name FROM Name2Id").fetchall():
                    u = _decode_sqlite_text(row[0]).strip()
                    if u:
                        seeds.add(u)
    return seeds


def _map_message_tables(conn: sqlite3.Connection, seeds: set[str]) -> dict[str, str]:
    lower_to_actual: dict[str, str] = {}
    for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
        name = _decode_sqlite_text(r[0]).strip()
        if name and name.lower().startswith(("msg_", "chat_")):
            lower_to_actual[name.lower()] = name
    if not lower_to_actual:
        return {}
    mapped: dict[str, str] = {}
    for table_name, username in _resolve_snapshot_tables(lower_to_actual, seeds):
        mapped.setdefault(table_name, username)
    return mapped


def _load_self_account_display_names(account_dir: Path) -> set[str]:
    names: set[str] = set()
    info_path = account_dir / "account.json"
    if info_path.is_file():
        try:
            data = json.loads(info_path.read_text(encoding="utf-8"))
        except Exception:
            data = {}
        if isinstance(data, dict):
            for key in ("nickname", "nick_name", "displayName", "display_name", "alias"):
                val = str(data.get(key) or "").strip()
                if val:
                    names.add(val)
    return names


def detect_new_incoming_messages(
    *,
    account: str,
    account_dir: Path,
    previous_generation: Path | None,
    previous_generation_account: str | None,
    previous_manifest: dict[str, Any] | None,
    previous_capture_floor: int,
    current_generation: Path,
    current_generation_account: str,
    current_manifest: dict[str, Any],
    revision: int,
    max_messages: int = MAX_NEW_MESSAGES_PER_BATCH,
    is_backfill: bool = False,
) -> dict[str, Any] | None:
    """Detect newly persisted incoming messages between two verified snapshot generations.

    Strictly excludes:
    - first full decrypt (no previous generation / revision <= 1)
    - explicit backfill batches (`is_backfill=True`)
    - rows older than the previous observation (even when its message tables are empty)
    - outgoing messages and rows without evidence of incoming direction
    - system / pat notifications (`local_type` 10000 / 266287972401)
    """
    if is_backfill:
        return None
    if (
        previous_generation is None
        or not previous_generation_account
        or not previous_manifest
        or int(revision) <= 1
    ):
        return None
    if previous_generation.name == current_generation.name:
        return None

    prev_db_dir = previous_generation / "databases" / previous_generation_account
    curr_db_dir = current_generation / "databases" / current_generation_account
    if not prev_db_dir.is_dir():
        raise SnapshotRefreshError("new_messages", f"Previous snapshot database directory missing: {prev_db_dir}", 500)
    if not curr_db_dir.is_dir():
        raise SnapshotRefreshError("new_messages", f"Current snapshot database directory missing: {curr_db_dir}", 500)

    curr_dbs = _list_chat_message_dbs(curr_db_dir)
    changed_dbs = [
        db_path
        for db_path in curr_dbs
        if _manifest_db_slice(current_manifest, db_path.name) != _manifest_db_slice(previous_manifest, db_path.name)
    ]
    if not changed_dbs:
        return None

    prev_dbs = _list_chat_message_dbs(prev_db_dir)
    seeds = _collect_username_seeds(curr_db_dir, curr_dbs) | _collect_username_seeds(prev_db_dir, prev_dbs)

    prev_table_max_local_id: dict[tuple[str, str], int] = {}
    changed_names = {db.name.lower() for db in changed_dbs}
    for prev_db in prev_dbs:
        if prev_db.name.lower() not in changed_names:
            continue
        with closing(_open_readonly_sqlite(prev_db)) as conn:
            for table_name in _map_message_tables(conn, seeds):
                quoted = _quote_ident(table_name)
                row = conn.execute(f"SELECT COALESCE(MAX(local_id), 0) FROM {quoted}").fetchone()
                prev_table_max_local_id[(prev_db.name.lower(), table_name.lower())] = int(row[0])

    self_candidates = list(account_identity_candidates(account_dir))
    self_usernames_lower = {
        u.strip().lower()
        for u in (*self_candidates, account, canonical_account_name(account))
        if isinstance(u, str) and u.strip()
    }

    candidates: list[dict[str, Any]] = []

    for curr_db in changed_dbs:
        with closing(_open_readonly_sqlite(curr_db)) as conn:
            conn.text_factory = bytes
            my_rowid, resolved_self = resolve_account_self_rowid(conn, account_dir)
            if resolved_self:
                self_usernames_lower.add(resolved_self.strip().lower())
            has_name2id = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND lower(name)='name2id'"
            ).fetchone() is not None
            mapped = _map_message_tables(conn, seeds)
            for table_name, username in mapped.items():
                if not _should_keep_session(username, include_official=False):
                    continue
                quoted = _quote_ident(table_name)
                col_rows = conn.execute(f"PRAGMA table_info({quoted})").fetchall()
                cols = {
                    _decode_sqlite_text(r[1]).strip().lower(): _decode_sqlite_text(r[1]).strip()
                    for r in col_rows
                }
                if not {"local_id", "local_type", "create_time"}.issubset(cols):
                    raise SnapshotRefreshError(
                        "new_messages",
                        f"Message table {table_name} in {curr_db.name} is missing required columns",
                        500,
                    )

                source_col = cols.get("source") or cols.get("msg_source")
                is_sender_col = cols.get("is_sender") or cols.get("is_send")
                has_real_sender = "real_sender_id" in cols
                select_parts = [
                    f"m.{_quote_ident(cols['local_id'])} AS local_id",
                    f"m.{_quote_ident(cols['server_id'])} AS server_id" if "server_id" in cols else "0 AS server_id",
                    f"m.{_quote_ident(cols['local_type'])} AS local_type",
                    f"m.{_quote_ident(cols['sort_seq'])} AS sort_seq" if "sort_seq" in cols else "0 AS sort_seq",
                    f"m.{_quote_ident(cols['real_sender_id'])} AS real_sender_id" if has_real_sender else "NULL AS real_sender_id",
                    f"m.{_quote_ident(cols['create_time'])} AS create_time",
                    f"m.{_quote_ident(cols['message_content'])} AS message_content" if "message_content" in cols else "NULL AS message_content",
                    f"m.{_quote_ident(cols['compress_content'])} AS compress_content" if "compress_content" in cols else "NULL AS compress_content",
                    f"m.{_quote_ident(source_col)} AS msg_source" if source_col else "NULL AS msg_source",
                    f"m.{_quote_ident(is_sender_col)} AS explicit_is_sender" if is_sender_col else "NULL AS explicit_is_sender",
                    "n.user_name AS sender_username" if (has_name2id and has_real_sender) else "'' AS sender_username",
                ]
                join_sql = (
                    f"LEFT JOIN Name2Id n ON m.{_quote_ident(cols['real_sender_id'])} = n.rowid"
                    if (has_name2id and has_real_sender)
                    else ""
                )

                table_key = (curr_db.name.lower(), table_name.lower())
                prev_lid = prev_table_max_local_id.get(table_key)
                where = f"CAST(m.{_quote_ident(cols['create_time'])} AS INTEGER) >= ?"
                params = [previous_capture_floor]
                if prev_lid is not None:
                    where += f" AND m.{_quote_ident(cols['local_id'])} > ?"
                    params.append(prev_lid)
                rows = conn.execute(
                    f"SELECT {', '.join(select_parts)} FROM {quoted} m {join_sql} WHERE {where}", params
                )

                is_group = username.endswith("@chatroom")
                for r in rows:
                    create_time = int(r["create_time"] or 0)
                    local_type = int(r["local_type"] or 0)
                    if local_type in (10000, 266287972401):
                        continue

                    explicit_is_sender = r["explicit_is_sender"]
                    if explicit_is_sender is not None and int(explicit_is_sender) != 0:
                        continue
                    real_sender_id = r["real_sender_id"]
                    if my_rowid is not None and real_sender_id is not None and int(real_sender_id) == int(my_rowid):
                        continue

                    sender_username = _decode_sqlite_text(r["sender_username"]).strip()
                    if explicit_is_sender is None and (my_rowid is None or not sender_username):
                        continue
                    raw_text = _decode_message_content(r["compress_content"], r["message_content"]).strip()
                    body_text = raw_text
                    if is_group and body_text and not body_text.startswith("<") and not body_text.startswith('"<'):
                        sender_prefix, body_text = _split_group_sender_prefix(body_text, sender_username)
                        if not sender_username and sender_prefix:
                            sender_username = sender_prefix
                    if is_group and not sender_username and (body_text.startswith("<") or body_text.startswith('"<')):
                        xml_sender = _extract_sender_from_group_xml(body_text, local_type=local_type)
                        if xml_sender:
                            sender_username = xml_sender
                    if not is_group and not sender_username:
                        sender_username = username
                    if sender_username and sender_username.lower() in self_usernames_lower:
                        continue

                    at_usernames = _extract_at_usernames_from_source(r["msg_source"]) if is_group else []
                    kind, preview = _classify_message_kind_and_preview(local_type, body_text)
                    raw_server_id = r["server_id"]
                    server_id_str = (
                        _decode_sqlite_text(raw_server_id).strip()
                        if isinstance(raw_server_id, (bytes, bytearray, str))
                        else (str(int(raw_server_id)) if raw_server_id else "0")
                    )
                    if not server_id_str:
                        server_id_str = "0"
                    candidates.append(
                        {
                            "account": account,
                            "username": username,
                            "sender_username": sender_username,
                            "is_group": is_group,
                            "at_usernames": at_usernames,
                            "body_text": body_text,
                            "kind": kind,
                            "local_type": local_type,
                            "preview": preview,
                            "anchorId": f"{curr_db.stem}:{table_name}:{int(r['local_id'])}",
                            "create_time": create_time,
                            "sort_seq": int(r["sort_seq"] or 0),
                            "server_id": server_id_str,
                            "local_id": int(r["local_id"] or 0),
                        }
                    )

    if not candidates:
        return None

    contact_db = curr_db_dir / "contact.db"
    referenced_usernames = {c["username"] for c in candidates} | {
        c["sender_username"] for c in candidates if c["sender_username"]
    } | {u for u in self_candidates if u}
    contact_rows: dict[str, dict[str, Any]] = {}
    if contact_db.exists():
        # Validate readability explicitly before loading contact display names.
        with closing(_open_readonly_sqlite(contact_db)):
            pass
        contact_rows = _load_contact_rows(contact_db, sorted(referenced_usernames))

    base_self_names = _load_self_account_display_names(account_dir)
    for self_u in self_candidates:
        row = contact_rows.get(self_u)
        if not row:
            continue
        for key in ("nick_name", "remark", "alias"):
            val = str(row.get(key) or "").strip()
            if val:
                base_self_names.add(val)

    group_senders: dict[str, set[str]] = {}
    for c in candidates:
        if c["is_group"]:
            members = group_senders.setdefault(c["username"], set(self_candidates))
            if c["sender_username"]:
                members.add(c["sender_username"])
    group_nicknames_by_room: dict[str, dict[str, str]] = {}
    if contact_db.exists() and group_senders:
        for room_id, members in group_senders.items():
            group_nicknames_by_room[room_id] = _load_group_nickname_map_from_contact_db(
                contact_db, room_id, sorted(members)
            )

    candidates.sort(key=lambda item: (item["create_time"], item["sort_seq"], item["local_id"], item["username"]))
    total_count = len(candidates)
    cap = max(1, int(max_messages))
    kept = candidates[-cap:] if total_count > cap else candidates
    truncated_count = total_count - len(kept)

    messages: list[dict[str, Any]] = []
    for item in kept:
        username = item["username"]
        sender_username = item["sender_username"]
        is_group = bool(item["is_group"])
        room_nicks = group_nicknames_by_room.get(username, {}) if is_group else {}

        session_display_name = _pick_display_name(contact_rows.get(username), username)
        if is_group:
            sender_display_name = (
                str(room_nicks.get(sender_username) or "").strip()
                or _pick_display_name(contact_rows.get(sender_username), sender_username)
            )
            at_list = item["at_usernames"]
            mentions_all = any(u.lower() == "notify@all" for u in at_list) or _text_mentions_all(item["body_text"])
            self_room_names = set(base_self_names)
            for self_u in self_candidates:
                gn = str(room_nicks.get(self_u) or "").strip()
                if gn:
                    self_room_names.add(gn)
            direct_mention = any(
                u.lower() in self_usernames_lower
                for u in at_list
                if u.lower() != "notify@all"
            )
            mentions_me = direct_mention or _text_mentions_any_name(item["body_text"], self_room_names)
        else:
            sender_display_name = (
                _pick_display_name(contact_rows.get(sender_username), sender_username)
                if sender_username
                else session_display_name
            )
            mentions_me = False
            mentions_all = False

        messages.append(
            {
                "account": account,
                "username": username,
                "session_display_name": session_display_name,
                "sender_username": sender_username,
                "sender_display_name": sender_display_name,
                "avatar_path": _build_avatar_url(account, username),
                "sender_avatar_path": _build_avatar_url(account, sender_username or username),
                "is_group": is_group,
                "mentions_me": bool(mentions_me),
                "mentions_direct": direct_mention if is_group else False,
                "anchorId": item["anchorId"],
                "previewTruncated": item["kind"] == "text" and len(re.sub(r"\s+", " ", item["body_text"]).strip()) > NEW_MESSAGE_PREVIEW_MAX_LEN,
                "mentions_all": bool(mentions_all),
                "kind": item["kind"],
                "local_type": item["local_type"],
                "preview": item["preview"],
                "create_time": item["create_time"],
                "server_id": item["server_id"],
                "local_id": item["local_id"],
                "snapshotGeneration": current_generation.name,
            }
        )

    return {
        "account": account,
        "snapshotGeneration": current_generation.name,
        "previousGeneration": previous_generation.name,
        "revision": int(revision),
        "emittedAt": _now(),
        "total_count": total_count,
        "truncated_count": truncated_count,
        "messages": messages,
    }


def _retained_bytes(parent: Path) -> int:
    total = 0
    with snapshot_file_inventory():
        _check_ancestors(parent)
        roots = retired_snapshot_directories()
        if parent.exists():
            roots.extend(settled_snapshot_directories(parent))
        while roots:
            directory = roots.pop()
            _reject_link(directory, directory.lstat())
            with os.scandir(directory) as entries:
                for entry in entries:
                    # NTFS supplies file sizes in the enumeration; recheck directories before descent.
                    info = entry.stat(follow_symlinks=False)
                    _reject_link(Path(entry.path), info)
                    if stat.S_ISDIR(info.st_mode):
                        roots.append(Path(entry.path))
                    else:
                        total += info.st_size
    return total


def _source_change_token(source: Path) -> tuple:
    """Read small change hints; only the existing full capture can verify bytes.

    Live SHM headers are read through the same mapped, locked WAL protocol as a
    capture. Commit length plus the WAL header salt detects commits and resets
    without treating a spill of uncommitted frames as a database change.
    """
    root = source.stat()
    names = _source_inventory(source)
    identities = _shm_identities(source, names)
    entries = []
    with _capture_scope(source, names) as (pinned, boundaries), ExitStack() as opened:
        for name in names:
            path = source / name
            if path in pinned:
                stream, size = pinned[path]
            else:
                stream = opened.enter_context(open_source_file(path))
                size = os.fstat(stream.fileno()).st_size
            before = os.fstat(stream.fileno())
            stream.seek(0)
            head_size = min(size, 128)
            head = stream.read(head_size)
            after = os.fstat(stream.fileno())
            if (len(head) != head_size or not os.path.samestat(before, after)
                    or not os.path.samestat(after, path.stat())):
                raise SnapshotBuildError("source_changed", f"Source identity or length changed during probe: {name}")
            if path in pinned and name.lower().endswith("-wal"):
                entries.append((name, before.st_dev, before.st_ino, size, head))
            else:
                entries.append((name, before.st_dev, before.st_ino, before.st_size,
                                before.st_mtime_ns, after.st_size, after.st_mtime_ns, size, head))
        initial_names, final_names = set(names), set(_source_inventory(source))
        # A first WAL can appear between scans. Signal a change, never attest to its contents here.
        added = final_names - initial_names
        if (initial_names - final_names
                or any(not name.lower().endswith(".db-wal") or name[:-4] not in identities for name in added)
                or identities != _shm_identities(source, names)):
            raise SnapshotBuildError("source_changed", "Source inventory changed during probe")
        if not os.path.samestat(root, source.stat()):
            raise SnapshotBuildError("source_changed", "Source directory was replaced during probe")
    return ((root.st_dev, root.st_ino), tuple(entries), tuple(identities.items()), tuple(sorted(added)),
            tuple((name, tuple(boundary.items())) for name, boundary in boundaries.items()))


def _session_probe_hint(source: Path, token: tuple):
    _, _, identities, _, boundaries = token
    for name, boundary in boundaries:
        if Path(name).name.casefold() == 'session.db':
            return source / (name + '-shm'), dict(identities)[name], dict(boundary)['mx_frame']
    return None


def _wait_for_probe(wake: threading.Event, delay: float, hint) -> bool:
    if hint is not None:
        deadline = time.monotonic() + delay
        while delay > _SESSION_HINT_INTERVAL_SECONDS:
            if wake.wait(_SESSION_HINT_INTERVAL_SECONDS):
                return True
            if session_hint_changed(*hint):
                return False
            delay = deadline - time.monotonic()
    return wake.wait(max(0, delay))


class _ArchiveYieldControl:
    """Coordinate per-shard cooperative yielding between cold archive and live refresh."""

    def __init__(
        self,
        stop_event: threading.Event,
        *,
        shard_yield_seconds: float = _COLD_ARCHIVE_SHARD_YIELD_SECONDS,
    ) -> None:
        self._stop = stop_event
        self._shard_yield_seconds = max(0.0, float(shard_yield_seconds))
        self._cond = threading.Condition()
        self._live_depth = 0
        self._yield_count = 0

    @property
    def live_active(self) -> bool:
        return self._live_depth > 0

    @property
    def yield_count(self) -> int:
        with self._cond:
            return self._yield_count

    @contextmanager
    def prioritize_live(self):
        with self._cond:
            self._live_depth += 1
        try:
            yield
        finally:
            with self._cond:
                self._live_depth = max(0, self._live_depth - 1)
                if self._live_depth == 0:
                    self._cond.notify_all()

    def wake_for_stop(self) -> None:
        with self._cond:
            self._cond.notify_all()

    def maybe_yield(self, *, shard_boundary: bool = False) -> bool:
        """Pause while a live incremental refresh has priority; yield at shard boundaries."""
        yielded = False
        with self._cond:
            while self._live_depth > 0 and not self._stop.is_set():
                yielded = True
                self._cond.wait(timeout=0.05)
        if yielded:
            with self._cond:
                self._yield_count += 1
            return True
        if shard_boundary and not self._stop.is_set():
            # Briefly yield CPU/GIL at each shard boundary so active-session reads
            # and WAL change probes are not starved by multi-shard archiving.
            if self._shard_yield_seconds > 0:
                self._stop.wait(self._shard_yield_seconds)
            else:
                time.sleep(0)
            with self._cond:
                self._yield_count += 1
            return True
        return False


def _needs_multi_shard_archive(
    account_dir: Path,
    current_manifest: dict[str, Any] | None,
    archive_generation: str | None,
) -> bool:
    if archive_generation is None:
        return True
    if not isinstance(current_manifest, dict):
        return False
    shard_names = {
        Path(str(key)).name.lower()
        for key in current_manifest
        if _CHAT_MESSAGE_DB_RE.match(Path(str(key)).name)
    }
    if len(shard_names) <= 1:
        return False
    archived = read_archive_state(account_dir)
    if archived is None:
        return True
    try:
        prev_manifest = json.loads(archived["manifest_json"])
    except Exception:
        return False
    if not isinstance(prev_manifest, dict):
        return False
    if _manifest_db_slice(current_manifest, "message_resource.db") != _manifest_db_slice(
        prev_manifest, "message_resource.db"
    ):
        return True
    changed_shards = [
        name
        for name in shard_names
        if _manifest_db_slice(current_manifest, name) != _manifest_db_slice(prev_manifest, name)
    ]
    return len(changed_shards) > 1


class SnapshotRefreshService:
    def __init__(self) -> None:
        # ponytail: one process-local worker; parallel accounts need explicit scheduling.
        self._lock = threading.RLock()
        self._states: dict[str, dict[str, Any]] = {}
        self._active: str | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._yield_control: _ArchiveYieldControl | None = None
        self._closed = False

    @staticmethod
    def _validate_account(account: str) -> str:
        if not isinstance(account, str) or not account.strip():
            raise SnapshotRefreshError("validation", "An explicit account is required")
        if any(char in account for char in ("/", "\\", ":", "\x00")) or account in {".", ".."}:
            raise SnapshotRefreshError("validation", "Invalid account")
        return account.strip()

    def _state(self, account: str) -> dict[str, Any]:
        if account in self._states:
            return self._states[account]
        context = resolve_chat_account_context(account)
        if context.name != account:
            raise SnapshotRefreshError("validation", "Select the canonical account explicitly")
        current = read_current_snapshot(context.account_dir)
        state = {
            "account": account, "enabled": False, "running": False, "phase": "disabled", "user_paused": False,
            "interval_seconds": 30, "last_checked_at": None, "last_success_at": None,
            "probe_interval_seconds": _SOURCE_PROBE_INTERVAL_SECONDS, "last_check_trigger": None,
            "request_id": 0, "completed_request_id": 0,
            "revision": 0, "generation": None, "guarantee": "stable_observation", "error": None, "source_busy": None,
            "retained_bytes": _retained_bytes(get_output_dir() / "verified_snapshots"),
            "source_path": context.db_storage_path,
            "restart_policy": "disabled",
            "archive_generation": None, "last_archive_at": None, "archive_progress": None,
            "retention": None,
        }
        archived = read_archive_state(context.account_dir)
        if archived is not None:
            state.update(archive_generation=archived["generation"], last_archive_at=archived["completed_at"])
        if current is not None:
            pointer, result = current
            state.update(revision=pointer["revision"], generation=Path(pointer["generation_path"]).name,
                         last_success_at=pointer["published_at"], guarantee=result["guarantee"])
        self._states[account] = state
        return state

    def _public(self, state: dict[str, Any]) -> dict[str, Any]:
        context = resolve_chat_account_context(state["account"])
        reason = ""
        if source_metadata_is_imported_snapshot(context.source_info):
            reason = "导入的历史记录，不连接本机微信"
        elif not context.db_storage_path:
            reason = "尚未绑定本机微信数据目录"
        return deepcopy({**state, "active_account": self._active,
                         "refresh_available": not reason, "unavailable_reason": reason})

    def status(self, account: str) -> dict[str, Any]:
        account = self._validate_account(account)
        with self._lock:
            return self._public(self._state(account))

    def _inputs(self, account: str, *, persist_source: bool = True):
        try:
            store = load_account_keys_store(strict=True)
        except CredentialVaultLockedError as exc:
            raise _SnapshotAppLocked(exc) from exc
        except Exception as exc:
            raise SnapshotRefreshError("key", f"Cannot read account key store: {exc}", 500) from exc
        if not persist_source:
            _check_ancestors(get_output_dir().absolute() / "databases" / account)
        try:
            context = (resolve_chat_account_context(account) if persist_source
                       else resolve_chat_account_context(account, persist_source=False))
        except CredentialVaultLockedError as exc:
            raise _SnapshotAppLocked(exc) from exc
        if context.name != account:
            raise SnapshotRefreshError("validation", "Selected account identity changed")
        if source_metadata_is_imported_snapshot(context.source_info):
            raise SnapshotRefreshError("source", "Imported snapshots cannot be refreshed from this computer")
        source = Path(context.db_storage_path)
        if not context.db_storage_path or not source.is_absolute() or source.name.lower() != "db_storage":
            raise SnapshotRefreshError("source", "Selected account has no explicit absolute db_storage source")
        _check_ancestors(source)
        source = source.resolve(strict=True)
        if not source.is_dir():
            raise SnapshotRefreshError("source", "Selected db_storage source is not a directory")
        entry = store.get(account)
        if not isinstance(entry, dict):
            raise SnapshotRefreshError("key", "Selected account has no saved database key")
        binding = entry.get("db_key_source_db_storage_path")
        if not isinstance(binding, str) or not binding or not Path(binding).is_absolute():
            raise SnapshotRefreshError("key", "Saved database key has no explicit source binding")
        if not persist_source:
            # The account resolver has already normalized its source path.
            _check_ancestors(Path(binding))
        if Path(binding).resolve(strict=True) != source:
            raise SnapshotRefreshError("key", "Saved database key source does not match selected account source")
        key = entry.get("db_key")
        if not isinstance(key, str) or re.fullmatch(r"[0-9a-fA-F]{64}", key) is None:
            raise SnapshotRefreshError("key", "Saved database key must contain exactly 64 hexadecimal characters")
        return context, source, key

    def start(self, account: str, *, interval_seconds: float = 30, resume: bool = False) -> dict[str, Any]:
        if isinstance(interval_seconds, bool) or not math.isfinite(interval_seconds) or interval_seconds < 1:
            raise SnapshotRefreshError("validation", "interval_seconds must be a finite number of at least 1")
        return self._launch(account, continuous=True, interval_seconds=interval_seconds, resume=resume)

    def once(self, account: str) -> dict[str, Any]:
        return self._launch(account, continuous=False)

    def _launch(self, account: str, *, continuous: bool, interval_seconds: float | None = None,
                resume: bool = False) -> dict[str, Any]:
        account = self._validate_account(account)
        with self._lock:
            if self._closed:
                raise SnapshotRefreshError("shutdown", "Snapshot refresh service is shutting down", 409)
            with snapshot_publication_scope():
                try:
                    account_dir = get_output_dir() / "databases" / account
                    require_account_available(account_dir)
                    require_no_legacy_database_write(account_dir)
                except SnapshotRegistryError as exc:
                    raise SnapshotRefreshError("busy", str(exc), 409) from exc
            state = self._state(account)
            if continuous and state["user_paused"] and not resume:
                raise SnapshotRefreshError("paused", "用户已暂停后台同步，请主动恢复后再启动。", 409)
            if self._active is not None:
                active_state = self._states[self._active]
                if self._active == account and active_state["enabled"]:
                    if not continuous:
                        active_state["request_id"] += 1
                        if not active_state["running"] and active_state["phase"] != "source_busy":
                            active_state.update(phase="checking", running=True)
                        self._wake.set()
                        return self._public(active_state)
                    if interval_seconds == active_state["interval_seconds"]:
                        return self._public(active_state)
                raise SnapshotRefreshError("busy", f"Snapshot refresh is already active for {self._active}; stop it first", 409)
            if continuous:
                state.update(interval_seconds=interval_seconds)
            state.update(enabled=continuous, running=True, phase="checking", error=None, source_busy=None)
            try:
                work_lease = begin_account_work(get_output_dir() / "databases" / account)
            except SnapshotRegistryError as exc:
                state.update(enabled=False, running=False, phase="disabled")
                raise SnapshotRefreshError("busy", str(exc), 409) from exc
            self._stop.clear()
            self._wake.clear()
            self._active = account
            state["request_id"] += 1
            self._thread = threading.Thread(target=self._run, args=(account, work_lease), name="independent-snapshot-refresh", daemon=True)
            try:
                self._thread.start()
            except Exception as exc:
                state["request_id"] -= 1
                work_lease.release()
                self._fail(state, "worker", exc)
                self._active = None
                self._thread = None
                raise SnapshotRefreshError("worker", str(exc), 500) from exc
            if continuous:
                state["user_paused"] = False
            return self._public(state)

    def stop_and_join(self, account: str) -> None:
        """Stop only this account family and wait outside the control lock."""
        family = canonical_account_name(account)
        with self._lock:
            thread = None
            if self._active is not None and canonical_account_name(self._active) == family:
                state = self._states[self._active]
                state.update(enabled=False, source_busy=None)
                if state["phase"] != "failed":
                    state["phase"] = "stopping"
                self._stop.set()
                self._wake.set()
                if self._yield_control is not None:
                    self._yield_control.wake_for_stop()
                thread = self._thread
        if thread is not None:
            thread.join()

    def forget_account(self, account: str) -> None:
        """Forget deleted metadata only after the real worker has exited."""
        family = canonical_account_name(account)
        with self._lock:
            if self._active is not None and canonical_account_name(self._active) == family:
                raise SnapshotRefreshError("busy", "Account refresh worker is still active", 409)
            for name in list(self._states):
                if canonical_account_name(name) == family:
                    self._states.pop(name)
                    clear_account_events(name)

    def stop(self, account: str, *, user_paused: bool = False) -> dict[str, Any]:
        account = self._validate_account(account)
        with self._lock:
            state = self._state(account)
            state.update(enabled=False, source_busy=None)
            if user_paused:
                state["user_paused"] = True
            if self._active == account:
                self._stop.set()
                self._wake.set()
                if self._yield_control is not None:
                    self._yield_control.wake_for_stop()
                if state["phase"] != "failed":
                    state["phase"] = "stopping"
            elif state["phase"] != "failed":
                state["phase"] = "stopped"
            return self._public(state)

    def shutdown(self) -> None:
        with self._lock:
            self._closed = True
            thread = self._thread
            if self._active is not None:
                state = self._states[self._active]
                state.update(enabled=False, source_busy=None)
                if state["phase"] != "failed":
                    state["phase"] = "stopping"
            self._stop.set()
            self._wake.set()
            if self._yield_control is not None:
                self._yield_control.wake_for_stop()
        if thread is not None:
            thread.join()

    def _fail(self, state: dict[str, Any], stage: str, exc: Exception) -> None:
        state.update(enabled=False, running=False, phase="failed", source_busy=None, error={
            "code": SNAPSHOT_REFRESH_ERROR_CODE, "stage": getattr(exc, "stage", stage),
            "type": type(exc).__name__, "message": str(exc),
        })
        logger.exception("[snapshot-refresh] account=%s stage=%s failed", state["account"], state["error"]["stage"])
        notify_snapshot_change(state["account"])

    def _mark_source_busy(self, state: dict[str, Any], stage: str, exc: WalCaptureError | SnapshotBuildError) -> bool:
        if exc.stage != "source_busy":
            return False
        with self._lock:
            if not self._stop.is_set():
                state.update(phase="source_busy", running=False, source_busy={"stage": stage, "message": str(exc)})
        return True

    def _emit_new_messages(
        self,
        *,
        account: str,
        account_dir: Path,
        previous_generation: Path,
        previous_generation_account: str,
        current_generation: Path,
        current_generation_account: str,
        current_manifest: dict[str, Any],
        revision: int,
    ) -> dict[str, Any] | None:
        try:
            previous_result = json.loads((previous_generation / "manifest.json").read_text(encoding="utf-8"))
            observed_at = datetime.fromisoformat(previous_result["observation_started_at"])
            if observed_at.utcoffset() is None:
                raise SnapshotRefreshError("new_messages", "Previous observation time lacks a timezone", 500)
            batch = detect_new_incoming_messages(
                account=account,
                account_dir=account_dir,
                previous_generation=previous_generation,
                previous_generation_account=previous_generation_account,
                previous_manifest=previous_result["manifest"],
                # Source rows use whole seconds; include the capture's starting second.
                previous_capture_floor=int(observed_at.timestamp()),
                current_generation=current_generation,
                current_generation_account=current_generation_account,
                current_manifest=current_manifest,
                revision=revision,
            )
        except Exception as exc:
            publish_new_messages_error(
                account,
                {
                    "account": account,
                    "snapshotGeneration": current_generation.name,
                    "code": "NEW_MESSAGE_DETECTION_FAILED",
                    "stage": "new_messages",
                    "message": str(exc),
                    "emittedAt": _now(),
                },
            )
            if isinstance(exc, SnapshotRefreshError):
                raise
            raise SnapshotRefreshError("new_messages", f"Failed to detect new incoming messages: {exc}", 500) from exc
        if batch is None:
            return None
        return publish_new_messages(account, batch)

    def _archive(self, state, account_dir: Path, generation: Path, *, background=False) -> bool:
        if self._stop.is_set():
            return False
        yield_control = getattr(_COLD_ARCHIVE_TLS, "yield_control", None) if background else None
        last_databases_done = 0
        if not background:
            with self._lock:
                state.update(phase="archiving", running=True, archive_progress=dict(
                    initial=state["archive_generation"] is None,
                    messages_processed=0, databases_done=0, databases_total=0))

        def progress(value):
            nonlocal last_databases_done
            with self._lock:
                state["archive_progress"] = value
            if yield_control is not None:
                databases_done = int(value.get("databases_done") or 0) if isinstance(value, dict) else 0
                shard_boundary = databases_done > last_databases_done
                if shard_boundary:
                    last_databases_done = databases_done
                yield_control.maybe_yield(shard_boundary=shard_boundary)

        def check_stopped() -> bool:
            if self._stop.is_set():
                return True
            if yield_control is not None and yield_control.live_active:
                yield_control.maybe_yield(shard_boundary=False)
            return self._stop.is_set()

        completed = archive_published_snapshot(
            account_dir, generation, progress=progress, stopped=check_stopped
        )
        if completed is None:
            return False
        with self._lock:
            state.update(archive_generation=completed["generation"], last_archive_at=completed["completed_at"])
            if not background:
                state.update(phase="idle", running=False)
        if not background:
            notify_snapshot_change(state["account"])
        return True

    def _retain(self, state, account_dir, parent):
        retention = reclaim_snapshot_history(account_dir)
        retained = _retained_bytes(parent) if state["retained_bytes"] is None or retention["removed_generations"] else None
        with self._lock:
            state["retention"] = retention
            if retained is not None:
                state["retained_bytes"] = retained

    def _run(self, account: str, work_lease) -> None:
        state = self._states[account]
        source_at_start: Path | None = None
        source_identity: tuple[int, int] | None = None
        continuous = state["enabled"]
        # Never retain verification state across a stop, lock, failure or account handoff.
        verification = SnapshotVerification() if continuous else None
        stopped_for_lock = False
        trigger = "initial"
        next_probe = None
        stage = "source"
        yield_control = _ArchiveYieldControl(self._stop)
        with self._lock:
            self._yield_control = yield_control
        # At most one published generation can have outstanding regular post-work.
        # Multi-shard cold archives run in a single cooperative lane that yields at
        # shard/batch boundaries so live incremental refreshes publish sub-second.
        pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="snapshot-post")
        pending = {}
        cold_archive_lock = threading.Lock()
        cold_archive_queue: deque[tuple[Path, ExitStack]] = deque()
        cold_archive_future = None
        cold_archive_running = False
        cold_archive_failed = threading.Event()

        def is_cold_archive_active() -> bool:
            with cold_archive_lock:
                return cold_archive_running or bool(cold_archive_queue)

        def pending_cold_archive_count() -> int:
            with cold_archive_lock:
                return len(cold_archive_queue)

        def set_pending(name: str, job) -> None:
            with self._lock:
                pending[name] = job

        def has_pending() -> bool:
            with self._lock:
                return bool(pending)

        def pending_all_done() -> bool:
            with self._lock:
                return bool(pending) and all(job.done() for job in pending.values())

        def check_cold_archive_error() -> None:
            nonlocal cold_archive_future, stage
            if cold_archive_future is not None and (cold_archive_future.done() or cold_archive_failed.is_set()):
                fut = cold_archive_future
                cold_archive_future = None
                cold_archive_failed.clear()
                err = fut.exception()
                if err is not None:
                    stage = "archive"
                    raise err

        def wait_cold_archive() -> None:
            nonlocal cold_archive_future, stage
            if cold_archive_future is not None:
                fut = cold_archive_future
                cold_archive_future = None
                cold_archive_failed.clear()
                err = fut.exception()
                if err is not None:
                    stage = "archive"
                    raise err

        def drain_cold_archive(account_dir: Path) -> bool:
            nonlocal cold_archive_running
            last_archived_gen: str | None = None
            while True:
                with cold_archive_lock:
                    if self._stop.is_set() or not cold_archive_queue:
                        cold_archive_running = False
                        break
                    gen_path, hold_stack = cold_archive_queue[0]
                try:
                    _COLD_ARCHIVE_TLS.yield_control = yield_control
                    ok = _timed_snapshot_stage(
                        "archive", self._archive, state, account_dir, gen_path, background=True
                    )
                except BaseException:
                    with cold_archive_lock:
                        cold_archive_running = False
                    cold_archive_failed.set()
                    self._wake.set()
                    raise
                finally:
                    _COLD_ARCHIVE_TLS.yield_control = None
                    with cold_archive_lock:
                        if cold_archive_queue and cold_archive_queue[0][0] == gen_path:
                            cold_archive_queue.popleft()
                    hold_stack.close()
                if not ok:
                    with cold_archive_lock:
                        cold_archive_running = False
                    return False
                last_archived_gen = gen_path.name
            if self._stop.is_set():
                return False
            notified = False
            with self._lock:
                if (
                    last_archived_gen is not None
                    and state["phase"] == "archiving"
                    and state["generation"] == last_archived_gen
                    and state["archive_generation"] == last_archived_gen
                    and not pending
                    and not is_cold_archive_active()
                    and not self._stop.is_set()
                ):
                    state.update(phase="waiting", running=False)
                    notified = True
            if notified:
                notify_snapshot_change(account)
            return True

        def enqueue_cold_archive(account_dir: Path, gen_path: Path) -> None:
            nonlocal cold_archive_future, cold_archive_running
            check_cold_archive_error()
            hold_stack = ExitStack()
            hold_stack.enter_context(hold_snapshot_generation(account_dir, gen_path))
            should_start = False
            try:
                with cold_archive_lock:
                    cold_archive_queue.append((gen_path, hold_stack))
                    if not cold_archive_running:
                        cold_archive_running = True
                        should_start = True
            except BaseException:
                hold_stack.close()
                raise
            if should_start:
                try:
                    wait_cold_archive()
                    cold_archive_future = pool.submit(drain_cold_archive, account_dir)
                except BaseException:
                    with cold_archive_lock:
                        cold_archive_running = False
                    raise

        def finish_publication():
            nonlocal stage
            with self._lock:
                items = list(pending.items())
            if not items:
                return
            failures = [(name, error) for name, job in items if (error := job.exception()) is not None]
            with self._lock:
                pending.clear()
            if failures:
                stage, error = failures[0]
                if len(failures) == 1:
                    raise error
                detail = "; ".join(f"{name}: {exc}" for name, exc in failures)
                raise SnapshotRefreshError(stage, detail, 500) from ExceptionGroup(
                    "Snapshot post-publication failures", [exc for _, exc in failures])
            with self._lock:
                if (
                    state["phase"] == "archiving"
                    and not pending
                    and not is_cold_archive_active()
                    and not self._stop.is_set()
                ):
                    state.update(phase="waiting", running=False)
            notify_snapshot_change(account)

        try:
            while not self._stop.is_set():
                if pending_all_done():
                    finish_publication()
                check_cold_archive_error()
                with self._lock:
                    # Consume only requests that preceded this check. Requests
                    # made during capture/decrypt remain set for a trailing check.
                    self._wake.clear()
                    request_id = state["request_id"]
                    state["last_check_trigger"] = trigger
                    if state["phase"] != "source_busy":
                        state.update(running=True, phase="checking")
                stage = "source"
                context, source, key = _timed_snapshot_stage(stage, self._inputs, account)
                if source_at_start is not None and source != source_at_start:
                    raise SnapshotRefreshError("source_changed", "Selected account source changed; start refresh again explicitly")
                source_at_start = source
                info = source.stat()
                identity = info.st_dev, info.st_ino
                if source_identity is not None and identity != source_identity:
                    raise SnapshotRefreshError("source_changed", "Selected source directory was replaced")
                source_identity = identity
                if continuous:
                    stage = "source_probe"
                    try:
                        # A change-triggered iteration already has a locked probe. The
                        # builder still captures independently and verifies both reads.
                        token, next_probe = next_probe, None
                        if token is None:
                            token = _timed_snapshot_stage(stage, _source_change_token, source)
                    except WalCaptureError as exc:
                        if not self._mark_source_busy(state, stage, exc):
                            raise
                        self._stop.wait(state["probe_interval_seconds"])
                        continue
                    if token[0] != source_identity:
                        raise SnapshotRefreshError("source_changed", "Selected source directory was replaced")
                with self._lock:
                    if self._stop.is_set():
                        break
                    state.update(source_path=str(source), running=True, phase="checking", source_busy=None)
                if pending_cold_archive_count() >= _MAX_DEFERRED_ARCHIVE_GENERATIONS:
                    wait_cold_archive()
                with ExitStack() as pending_candidate, ExitStack() as discard_candidate, ExitStack() as generations:
                    with snapshot_publication_scope():
                        current = read_current_snapshot(context.account_dir)
                        previous_pointer, previous = current if current is not None else (None, None)
                        if previous_pointer is not None:
                            generation = get_output_dir() / previous_pointer["generation_path"]
                            generations.enter_context(hold_snapshot_generation(context.account_dir, generation))
                    if previous_pointer is not None:
                        if has_pending() and generation.name != state["generation"]:
                            finish_publication()
                        if (
                            not has_pending()
                            and not is_cold_archive_active()
                            and state["archive_generation"] != generation.name
                        ):
                            if continuous and _needs_multi_shard_archive(
                                context.account_dir,
                                previous.get("manifest") if isinstance(previous, dict) else None,
                                state["archive_generation"],
                            ):
                                with self._lock:
                                    state.update(
                                        phase="archiving",
                                        running=True,
                                        archive_progress=dict(
                                            initial=state["archive_generation"] is None,
                                            messages_processed=0,
                                            databases_done=0,
                                            databases_total=0,
                                        ),
                                    )
                                enqueue_cold_archive(context.account_dir, generation)
                            else:
                                stage = "archive"
                                if not _timed_snapshot_stage(stage, self._archive, state, context.account_dir, generation):
                                    break
                                with self._lock:
                                    state.update(phase="checking", running=True)
                    with self._lock:
                        if self._stop.is_set():
                            break
                        state["phase"] = "building"
                    stage = "build"
                    parent = get_output_dir() / "verified_snapshots"

                    def remember_candidate(path, owner, identity):
                        # Keep the candidate registered as in-flight until the preceding inventory closes.
                        with self._lock:
                            retention_job = pending.get("retention")
                        if retention_job is not None:
                            wait([retention_job])
                        generations.enter_context(hold_snapshot_generation(context.account_dir, path))
                        pending_candidate.enter_context(hold_pending_snapshot_candidate(path))
                        discard_candidate.callback(discard_unpublished_snapshot, context.account_dir, path, owner, identity)

                    with yield_control.prioritize_live():
                        try:
                            result = _timed_snapshot_stage(stage, build_verified_snapshot, source, key, parent,
                                                           previous=previous, verification=verification,
                                                           stopped=self._stop.is_set, measure=_snapshot_stage,
                                                           on_candidate_ready=remember_candidate)
                        except SnapshotBuildError as exc:
                            if not continuous or exc.stage != "source_busy":
                                raise
                            # A failed capture does not keep its predecessor pinned while waiting.
                            generations.close()
                            self._mark_source_busy(state, stage, exc)
                            self._stop.wait(state["probe_interval_seconds"])
                            continue
                        finish_publication()
                        check_cold_archive_error()
                        with self._lock:
                            if self._stop.is_set():
                                break
                            # Publication and the unchanged acknowledgment both depend on the same input selection.
                            stage = "source_changed"
                            with snapshot_publication_scope():
                                with _snapshot_stage(stage):
                                    require_account_available(context.account_dir)
                                    try:
                                        current_context, current_source, current_key = self._inputs(account)
                                    except _SnapshotAppLocked:
                                        raise
                                    except Exception as exc:
                                        raise SnapshotRefreshError("source_changed", f"Account source validation changed during build: {exc}") from exc
                                    if (current_context.account_dir != context.account_dir or current_source != source
                                            or current_key.casefold() != key.casefold()):
                                        raise SnapshotRefreshError("source_changed", "Account source or saved key changed during build")
                                    current_info = current_source.stat()
                                    if (current_info.st_dev, current_info.st_ino) != source_identity:
                                        raise SnapshotRefreshError("source_changed", "Source directory was replaced during build")
                                    latest = read_current_snapshot(context.account_dir)
                                    if (latest[0] if latest is not None else None) != previous_pointer:
                                        raise SnapshotRefreshError("source_changed", "Published generation changed during build")
                                state["last_checked_at"] = _now()
                                if result is None:
                                    state.update(revision=previous_pointer["revision"],
                                                 generation=Path(previous_pointer["generation_path"]).name,
                                                 last_success_at=previous_pointer["published_at"], guarantee=previous["guarantee"],
                                                 phase="archiving" if is_cold_archive_active() else "unchanged",
                                                 running=is_cold_archive_active(), completed_request_id=request_id)
                                else:
                                    stage = "publish"
                                    generations.enter_context(hold_snapshot_generation(
                                        context.account_dir, Path(result["generation_path"])))
                                    # A publish exception is not proof that pointer replacement did not happen.
                                    discard_candidate.pop_all()
                                    pointer = _timed_snapshot_stage(stage, publish_snapshot, context.account_dir, result)
                                    # Release pending-candidate exclusion atomically under snapshot_publication_scope
                                    # now that _snapshot_current.json and the generation read hold protect this snapshot.
                                    pending_candidate.close()
                                    state.update(revision=pointer["revision"], generation=Path(pointer["generation_path"]).name,
                                                 last_success_at=pointer["published_at"], guarantee=result["guarantee"],
                                                 retained_bytes=None, completed_request_id=request_id,
                                                 phase="archiving", running=True)
                                    if not is_cold_archive_active():
                                        state["archive_progress"] = dict(
                                            initial=state["archive_generation"] is None,
                                            messages_processed=0, databases_done=0, databases_total=0)
                        if result is not None:
                            notify_snapshot_change(account)
                            if previous_pointer is not None and not self._stop.is_set():
                                stage = "new_messages"
                                _timed_snapshot_stage(stage, self._emit_new_messages,
                                    account=account,
                                    account_dir=context.account_dir,
                                    previous_generation=get_output_dir() / previous_pointer["generation_path"],
                                    previous_generation_account=previous_pointer["generation_account"],
                                    current_generation=Path(result["generation_path"]),
                                    current_generation_account=pointer["generation_account"],
                                    current_manifest=result["manifest"],
                                    revision=pointer["revision"],
                                )
                            stage = "archive"
                            published = Path(result["generation_path"])
                            if continuous and not self._stop.is_set():
                                if is_cold_archive_active() or _needs_multi_shard_archive(
                                    context.account_dir, result.get("manifest"), state["archive_generation"]
                                ):
                                    enqueue_cold_archive(context.account_dir, published)
                                else:
                                    set_pending(stage, pool.submit(_timed_snapshot_stage, stage, self._archive,
                                                                   state, context.account_dir, published, background=True))
                            elif not _timed_snapshot_stage(stage, self._archive, state, context.account_dir, published):
                                break
                if not self._stop.is_set():
                    stage = "retention"
                    if has_pending() or is_cold_archive_active():
                        set_pending(stage, pool.submit(_timed_snapshot_stage, stage, self._retain,
                                                       state, context.account_dir, parent))
                    else:
                        _timed_snapshot_stage(stage, self._retain, state, context.account_dir, parent)
                with self._lock:
                    if not state["enabled"] or self._stop.is_set():
                        break
                    if not pending and not is_cold_archive_active():
                        state["phase"] = "waiting"
                    interval = state["interval_seconds"]
                reconciliation_at = time.monotonic() + interval
                hint = _session_probe_hint(source, token)
                probe_now = has_pending()
                while not self._stop.is_set():
                    if pending_all_done():
                        finish_publication()
                    check_cold_archive_error()
                    remaining = max(0, reconciliation_at - time.monotonic())
                    delay = 0 if probe_now else state["probe_interval_seconds"]
                    probe_now = False
                    if state["phase"] != "source_busy":
                        delay = min(delay, remaining)
                    stage = "source_probe"
                    try:
                        requested = _wait_for_probe(self._wake, delay, None if state["phase"] == "source_busy" else hint)
                    except WalCaptureError as exc:
                        if not self._mark_source_busy(state, stage, exc):
                            raise
                        continue
                    check_cold_archive_error()
                    if requested:
                        trigger = "manual"
                        break
                    if self._stop.is_set():
                        break
                    stage = "source"
                    _, current_source, current_key = self._inputs(account)
                    if current_source != source_at_start:
                        raise SnapshotRefreshError("source_changed", "Selected account source changed; start refresh again explicitly")
                    stage = "source_probe"
                    try:
                        observed = _source_change_token(current_source)
                    except WalCaptureError as exc:
                        if not self._mark_source_busy(state, stage, exc):
                            raise
                        continue
                    if observed[0] != source_identity:
                        raise SnapshotRefreshError("source_changed", "Selected source directory was replaced")
                    if observed != token or current_key.casefold() != key.casefold():
                        next_probe = observed
                        trigger = "change"
                        break
                    if time.monotonic() >= reconciliation_at:
                        trigger = "reconciliation"
                        break
                    with self._lock:
                        if not self._stop.is_set() and not self._wake.is_set() and state["phase"] == "source_busy":
                            busy_post = bool(pending or is_cold_archive_active())
                            state.update(phase="archiving" if busy_post else "waiting",
                                         running=busy_post, source_busy=None)
        except _SnapshotAppLocked as exc:
            if continuous:
                self._stop.set()
                yield_control.wake_for_stop()
                stopped_for_lock = True
                logger.info("[snapshot-refresh] account=%s stopped after app lock", account)
            else:
                with self._lock:
                    self._fail(state, stage, exc)
        except Exception as exc:
            with self._lock:
                self._fail(state, stage, exc)
        finally:
            yield_control.wake_for_stop()
            # Do not advertise the slot as free while the old worker owns its account lease.
            pool.shutdown()
            with cold_archive_lock:
                leftover_holds = list(cold_archive_queue)
                cold_archive_queue.clear()
                cold_archive_running = False
            for _, hold_stack in leftover_holds:
                hold_stack.close()
            for drain in (finish_publication, wait_cold_archive):
                try:
                    drain()
                except Exception as exc:
                    with self._lock:
                        if state["phase"] == "failed":
                            logger.exception("[snapshot-refresh] additional failure during %s", stage)
                            state["error"]["message"] += f"; {stage}: {exc}"
                        else:
                            self._fail(state, stage, exc)
            with self._lock:
                self._yield_control = None
            try:
                work_lease.release()
            except Exception as exc:
                with self._lock:
                    self._fail(state, "worker_release", exc)
                raise
            with self._lock:
                if (stopped_for_lock or self._stop.is_set()) and state["phase"] != "failed":
                    state["phase"] = "stopped"
                state.update(enabled=False, running=False, source_busy=None)
                self._active = None


SNAPSHOT_REFRESH = SnapshotRefreshService()
