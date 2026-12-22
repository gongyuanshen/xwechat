"""Helpers shared by several annual report cards."""

from __future__ import annotations

import hashlib
import sqlite3
from datetime import date, datetime
from pathlib import Path

from ...chat_helpers import _decode_sqlite_text
from ..exclusions import excluded_sessions
from ..scope import active_query_scope, active_target_username


def _year_range_epoch_seconds(year: int) -> tuple[int, int]:
    scope = active_query_scope()
    if scope is not None:
        return int(scope.start_ts), int(scope.end_ts)
    # Keep the same semantics as other parts of the project: local time boundaries.
    start = int(datetime(year, 1, 1).timestamp())
    end = int(datetime(year + 1, 1, 1).timestamp())
    return start, end


def _active_date_range(year: int) -> tuple[date, date, int]:
    scope = active_query_scope()
    if scope is not None:
        return date.fromisoformat(scope.start_date), date.fromisoformat(scope.end_date), int(scope.days)
    y = int(year)
    start_day = date(y, 1, 1)
    end_day = date(y, 12, 31)
    return start_day, end_day, int((date(y + 1, 1, 1) - start_day).days)


def _mask_name(name: str) -> str:
    s = str(name or "").strip()
    if not s:
        return ""
    # 全星号：不保留任何原字符，长度封顶 6，数字类信息不经过本函数
    return "*" * max(1, min(len(s), 6))


def _table_matches_digest24(lower_name: str, digests: set[str]) -> bool:
    if not digests or len(lower_name) < 28:
        return False
    return any(lower_name[i:i + 24] in digests for i in range(4, len(lower_name) - 23))


def _list_message_tables(conn: sqlite3.Connection) -> list[str]:
    rows = conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    # The chat resolver accepts both full and legacy 24-character table digests.
    blocked = {hashlib.md5(u.encode("utf-8")).hexdigest()[:24] for u in excluded_sessions()}
    target = active_target_username()
    allowed = {hashlib.md5(target.encode("utf-8")).hexdigest()[:24]} if target else None
    names: list[str] = []
    for r in rows:
        if not r or not r[0]:
            continue
        name = _decode_sqlite_text(r[0]).strip()
        if not name:
            continue
        ln = name.lower()
        if ln.startswith(("msg_", "chat_")):
            if blocked and _table_matches_digest24(ln, blocked):
                continue
            if allowed is not None and not _table_matches_digest24(ln, allowed):
                continue
            names.append(name)
    return names


def _list_session_usernames(session_db_path: Path) -> list[str]:
    if not session_db_path.exists():
        return []

    conn = sqlite3.connect(str(session_db_path))
    try:
        try:
            rows = conn.execute("SELECT username FROM SessionTable").fetchall()
        except sqlite3.OperationalError:
            rows = conn.execute("SELECT username FROM Session").fetchall()
    except Exception:
        rows = []
    finally:
        conn.close()

    blocked = excluded_sessions()
    target = active_target_username()
    out: list[str] = []
    for r in rows:
        if not r or not r[0]:
            continue
        u = str(r[0]).strip()
        if not u or u in blocked:
            continue
        if target is not None and u != target:
            continue
        out.append(u)
    return out
