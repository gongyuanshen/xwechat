"""Custom date range and single-chat scope validation, context binding, and deep relationship analysis."""
from __future__ import annotations

from collections import Counter
from contextlib import closing, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import date, datetime, timedelta
import hashlib
import json
import math
from pathlib import Path
import re
import sqlite3
from typing import Any

from fastapi import HTTPException

from ..account_identity import account_identity_candidates
from ..chat_helpers import (
    REPLY_SYSTEM_TYPES,
    ReplyTurns,
    _load_contact_rows,
    _pick_display_name,
    _should_keep_session,
)
from ..chat_search_index import (
    _load_session_table_targets,
    get_chat_search_index_db_path,
    get_chat_search_index_status,
)
from ..snapshot_registry import resolve_account_database_dir
from . import WrappedIdentityError, resolve_wrapped_self_username
from .exclusions import excluded_sessions, open_report_index, read_exclusions

MAX_CUSTOM_RANGE_DAYS = 3660
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_WEEKDAY_LABELS_ZH = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")
_PERIOD_BUCKETS: tuple[tuple[str, str, int, int], ...] = (
    ("night", "凌晨 00:00–05:59", 0, 6),
    ("morning", "上午 06:00–11:59", 6, 12),
    ("afternoon", "下午 12:00–17:59", 12, 18),
    ("evening", "夜晚 18:00–23:59", 18, 24),
)


def _mask_scope_name(name: str) -> str:
    text = str(name or "").strip()
    if not text:
        return ""
    return "*" * max(1, min(len(text), 6))


@dataclass(frozen=True)
class WrappedScope:
    account: Path
    year: int
    start_date: str
    end_date: str
    start_ts: int
    end_ts: int
    days: int
    is_custom_range: bool
    username: str | None = None
    display_name: str | None = None
    is_group: bool = False

    @property
    def is_default_annual(self) -> bool:
        return (not self.is_custom_range) and (self.username is None)

    @property
    def scope_type(self) -> str:
        if self.username:
            return "chat"
        if self.is_custom_range:
            return "range"
        return "global"

    def time_range_payload(self) -> dict[str, Any]:
        return {
            "startDate": self.start_date,
            "endDate": self.end_date,
            "days": int(self.days),
            "isCustom": bool(self.is_custom_range),
        }

    def chat_scope_payload(self) -> dict[str, Any] | None:
        if not self.username:
            return None
        display = str(self.display_name or self.username)
        return {
            "username": self.username,
            "displayName": display,
            "maskedName": _mask_scope_name(display),
            "isGroup": bool(self.is_group),
            "chatType": "group" if self.is_group else "private",
        }

    def identity_fields(self) -> dict[str, Any]:
        return {
            "scope": self.scope_type,
            "username": self.username,
            "startDate": self.start_date,
            "endDate": self.end_date,
            "days": int(self.days),
            "isCustomDateRange": bool(self.is_custom_range),
            "timeRange": self.time_range_payload(),
            "chatScope": self.chat_scope_payload(),
        }

    def cache_key(self, *, exclusion_version: str, snapshot_version: str) -> str:
        payload = json.dumps(
            {
                "account": self.account.name,
                "scope": self.scope_type,
                "year": int(self.year),
                "start_date": self.start_date,
                "end_date": self.end_date,
                "is_custom_range": bool(self.is_custom_range),
                "username": self.username or "",
                "exclusion_version": str(exclusion_version),
                "snapshot_version": str(snapshot_version),
            },
            ensure_ascii=True,
            sort_keys=True,
            separators=(",", ":"),
        )
        return hashlib.sha256(payload.encode("ascii")).hexdigest()[:32]


_active_scope: ContextVar[WrappedScope | None] = ContextVar("wrapped_query_scope", default=None)
_active_username_override: ContextVar[str | None] = ContextVar("wrapped_target_username_override", default=None)


@contextmanager
def bind_query_scope(scope: WrappedScope):
    token = _active_scope.set(scope)
    try:
        yield scope
    finally:
        _active_scope.reset(token)


@contextmanager
def bind_target_username(username: str | None):
    token = _active_username_override.set(username)
    try:
        yield username
    finally:
        _active_username_override.reset(token)


def active_query_scope() -> WrappedScope | None:
    return _active_scope.get()


def active_target_username() -> str | None:
    scope = _active_scope.get()
    if scope is not None:
        return scope.username
    return _active_username_override.get()


def parse_custom_date_range(
    start_date: str | None,
    end_date: str | None,
) -> tuple[str, str, datetime, datetime, int] | None:
    """Validate optional custom ISO YYYY-MM-DD range; reject malformed or inverted inputs with HTTP 422."""
    if start_date is None and end_date is None:
        return None
    if start_date is None or end_date is None:
        raise HTTPException(422, "自定义时段必须同时指定开始日期与结束日期（YYYY-MM-DD）。")
    if not isinstance(start_date, str) or not isinstance(end_date, str):
        raise HTTPException(422, "日期格式无效，请使用 YYYY-MM-DD 格式。")
    if not _ISO_DATE_RE.fullmatch(start_date) or not _ISO_DATE_RE.fullmatch(end_date):
        raise HTTPException(422, "日期格式无效，请使用 YYYY-MM-DD 格式。")
    try:
        start_dt = datetime.strptime(start_date, "%Y-%m-%d")
        end_dt = datetime.strptime(end_date, "%Y-%m-%d")
    except ValueError as exc:
        raise HTTPException(422, "自定义时段包含无效日期，请检查合法的公历日期。") from exc
    if (
        not (1970 <= start_dt.year <= 9998)
        or not (1970 <= end_dt.year <= 9998)
        or start_dt.strftime("%Y-%m-%d") != start_date
        or end_dt.strftime("%Y-%m-%d") != end_date
    ):
        raise HTTPException(422, "日期年份超出有效范围（1970–9998）或格式不规范。")
    if end_dt < start_dt:
        raise HTTPException(422, "结束日期不能早于开始日期。")
    days = (end_dt.date() - start_dt.date()).days + 1
    if days > MAX_CUSTOM_RANGE_DAYS:
        raise HTTPException(422, f"自定义时段跨度不能超过 {MAX_CUSTOM_RANGE_DAYS} 天。")
    return start_date, end_date, start_dt, end_dt + timedelta(days=1), int(days)


def selectable_scope_sessions(account: Path) -> set[str]:
    """Return all visible private chats and group chats belonging to this account."""
    path = resolve_account_database_dir(account) / "session.db"
    if not path.is_file():
        raise HTTPException(404, "缺少 session.db，无法核对年度报告会话范围。")
    owners = set(account_identity_candidates(account))
    try:
        sessions = _load_session_table_targets(account, required=True)
    except (ValueError, sqlite3.DatabaseError) as exc:
        raise HTTPException(500, "session.db 的会话表不可读，无法核对年度报告会话范围。") from exc
    return {
        name
        for name, row in sessions.items()
        if not row["is_hidden"]
        and not row["is_official"]
        and name not in owners
        and name != "filehelper"
        and _should_keep_session(name, include_official=False)
    }


def validate_scope_username(account: Path, username: str | None) -> tuple[str, str, bool] | None:
    """Validate optional single-chat username against account sessions and exclusions."""
    if username is None:
        return None
    if not isinstance(username, str) or not username or username.strip() != username:
        raise HTTPException(422, "目标会话 username 无效。")
    try:
        excluded = excluded_sessions()
    except RuntimeError:
        excluded = read_exclusions(account).usernames
    if username in excluded:
        raise HTTPException(422, "该私聊已加入年度报告排除名单，无法单独分析；请先取消排除。")
    selectable = selectable_scope_sessions(account)
    if username not in selectable:
        raise HTTPException(422, "所选会话不存在或不属于当前账号的可分析会话范围。")
    contacts = _load_contact_rows(resolve_account_database_dir(account) / "contact.db", [username])
    display_name = _pick_display_name(contacts.get(username), username)
    return username, display_name, username.endswith("@chatroom")


def list_wrapped_scope_sessions(account: Path) -> dict[str, Any]:
    """List selectable single private chats and group chats for the account."""
    settings = read_exclusions(account)
    selectable = sorted(selectable_scope_sessions(account) - settings.usernames)
    contacts = _load_contact_rows(resolve_account_database_dir(account) / "contact.db", selectable)
    items: list[dict[str, Any]] = []
    for u in selectable:
        display = _pick_display_name(contacts.get(u), u)
        is_group = u.endswith("@chatroom")
        items.append(
            {
                "username": u,
                "displayName": display,
                "maskedName": _mask_scope_name(display),
                "isGroup": is_group,
                "chatType": "group" if is_group else "private",
            }
        )
    items.sort(key=lambda item: (1 if item["isGroup"] else 0, item["displayName"].lower(), item["username"]))
    return {
        "account": account.name,
        **settings.identity(),
        "items": items,
    }


def build_wrapped_scope(
    *,
    account_dir: Path,
    year: int,
    parsed_range: tuple[str, str, datetime, datetime, int] | None,
    validated_chat: tuple[str, str, bool] | None,
) -> WrappedScope:
    if parsed_range is not None:
        start_date, end_date, start_dt, end_dt_exclusive, days = parsed_range
        start_ts = int(start_dt.timestamp())
        end_ts = int(end_dt_exclusive.timestamp())
        is_custom = True
    else:
        y = int(year)
        start_dt = datetime(y, 1, 1)
        end_dt_exclusive = datetime(y + 1, 1, 1)
        start_date = f"{y:04d}-01-01"
        end_date = f"{y:04d}-12-31"
        start_ts = int(start_dt.timestamp())
        end_ts = int(end_dt_exclusive.timestamp())
        days = int((end_dt_exclusive.date() - start_dt.date()).days)
        is_custom = False

    username = validated_chat[0] if validated_chat is not None else None
    display_name = validated_chat[1] if validated_chat is not None else None
    is_group = bool(validated_chat[2]) if validated_chat is not None else False
    return WrappedScope(
        account=account_dir,
        year=int(year),
        start_date=start_date,
        end_date=end_date,
        start_ts=start_ts,
        end_ts=end_ts,
        days=days,
        is_custom_range=is_custom,
        username=username,
        display_name=display_name,
        is_group=is_group,
    )


def _compute_ordinal_streak(ordinals: list[int]) -> int:
    if not ordinals:
        return 0
    ordered = sorted(set(ordinals))
    best = 1
    current = 1
    prev = ordered[0]
    for cur in ordered[1:]:
        if cur == prev + 1:
            current += 1
        else:
            current = 1
        if current > best:
            best = current
        prev = cur
    return int(best)


def _reply_summary(gaps: list[int]) -> dict[str, Any]:
    if not gaps:
        return {
            "count": 0,
            "avgSeconds": None,
            "p50Seconds": None,
            "p90Seconds": None,
            "fastestSeconds": None,
            "slowestSeconds": None,
        }
    ordered = sorted(int(g) for g in gaps)
    n = len(ordered)
    p50_idx = max(0, min(n - 1, int(math.ceil(0.50 * n) - 1)))
    p90_idx = max(0, min(n - 1, int(math.ceil(0.90 * n) - 1)))
    return {
        "count": n,
        "avgSeconds": round(sum(ordered) / float(n), 1),
        "p50Seconds": int(ordered[p50_idx]),
        "p90Seconds": int(ordered[p90_idx]),
        "fastestSeconds": int(ordered[0]),
        "slowestSeconds": int(ordered[-1]),
    }


def compute_single_chat_relationship_stats(
    *,
    account_dir: Path,
    scope: WrappedScope,
) -> dict[str, Any] | None:
    """Compute deterministic deep relationship metrics for a single private or group chat."""
    if not scope.username:
        return None

    my_username = resolve_wrapped_self_username(account_dir)
    if not my_username:
        raise WrappedIdentityError(f"单会话关系分析无法确认本人身份：account={account_dir.name}")
    index_path = get_chat_search_index_db_path(account_dir)
    index_status = get_chat_search_index_status(account_dir, source="auto")
    if not (index_path.exists() and bool((index_status.get("index") or {}).get("ready"))):
        return None

    ts_expr = (
        "CASE "
        "WHEN CAST(create_time AS INTEGER) > 1000000000000 "
        "THEN CAST(CAST(create_time AS INTEGER)/1000 AS INTEGER) "
        "ELSE CAST(create_time AS INTEGER) "
        "END"
    )
    sql = (
        "SELECT rowid, sender_username, "
        f"{ts_expr} AS ts, "
        "CAST(sort_seq AS INTEGER) AS sort_seq_i, "
        "CAST(local_id AS INTEGER) AS local_id_i "
        "FROM message_fts "
        f"WHERE {ts_expr} >= ? AND {ts_expr} < ? "
        "  AND db_stem NOT LIKE 'biz_message%' "
        f"  AND CAST(local_type AS INTEGER) NOT IN {REPLY_SYSTEM_TYPES} "
        "  AND username = ? "
        "ORDER BY ts ASC, sort_seq_i ASC, local_id_i ASC"
    )

    sent_count = 0
    received_count = 0
    active_ordinals: set[int] = set()
    hour_counts: Counter[int] = Counter()
    weekday_counts: Counter[int] = Counter()
    period_counts: Counter[str] = Counter()
    sender_counts: Counter[str] = Counter()

    first_ts: int | None = None
    last_ts: int | None = None

    conv_gap_seconds = 3600
    conversation_count = 0
    initiated_by_me = 0
    initiated_by_others = 0
    prev_any_ts: int | None = None

    turns = ReplyTurns()
    my_reply_gaps: list[int] = []
    their_reply_gaps: list[int] = []

    with closing(open_report_index(index_path)) as conn:
        has_fts = (
            conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='message_fts' LIMIT 1").fetchone()
            is not None
        )
        if not has_fts:
            return None
        with closing(conn.execute(sql, (scope.start_ts, scope.end_ts, scope.username))) as cur:
            for row in cur:
                rowid = int(row[0] or 0)
                sender = str(row[1] or "").strip()
                ts = int(row[2] or 0)
                if ts <= 0:
                    continue
                if not scope.is_group and sender not in {my_username, scope.username}:
                    raise WrappedIdentityError(
                        f"单聊出现未知发送者：account={account_dir.name}, rowid={rowid}"
                    )
                if first_ts is None:
                    first_ts = ts
                last_ts = ts

                dt = datetime.fromtimestamp(ts)
                active_ordinals.add(dt.date().toordinal())
                hour = int(dt.hour)
                weekday = int(dt.weekday())
                hour_counts[hour] += 1
                weekday_counts[weekday] += 1
                for bucket_key, _, lo, hi in _PERIOD_BUCKETS:
                    if lo <= hour < hi:
                        period_counts[bucket_key] += 1
                        break

                is_me = sender == my_username
                if is_me:
                    sent_count += 1
                else:
                    received_count += 1
                if sender:
                    sender_counts[sender] += 1

                if prev_any_ts is None or (ts - prev_any_ts) >= conv_gap_seconds:
                    conversation_count += 1
                    if is_me:
                        initiated_by_me += 1
                    else:
                        initiated_by_others += 1
                prev_any_ts = ts

                if not scope.is_group:
                    gap = turns.observe(ts, is_me)
                    if gap is not None:
                        if is_me:
                            my_reply_gaps.append(int(gap))
                        else:
                            their_reply_gaps.append(int(gap))

    total_messages = sent_count + received_count
    sent_ratio_pct = round(sent_count * 100.0 / total_messages, 1) if total_messages > 0 else 0.0
    received_ratio_pct = round(received_count * 100.0 / total_messages, 1) if total_messages > 0 else 0.0
    max_side = max(sent_count, received_count)
    balance_ratio = round(min(sent_count, received_count) / float(max_side), 2) if max_side > 0 else 0.0

    active_days = len(active_ordinals)
    active_day_ratio_pct = round(active_days * 100.0 / float(scope.days), 1) if scope.days > 0 else 0.0
    longest_streak_days = _compute_ordinal_streak(list(active_ordinals))

    peak_hour: int | None = None
    if hour_counts:
        peak_hour = max(range(24), key=lambda h: (int(hour_counts.get(h, 0)), -h))
    peak_weekday: int | None = None
    if weekday_counts:
        peak_weekday = max(range(7), key=lambda w: (int(weekday_counts.get(w, 0)), -w))

    period_distribution: list[dict[str, Any]] = []
    for bucket_key, label, _, _ in _PERIOD_BUCKETS:
        cnt = int(period_counts.get(bucket_key, 0))
        share = round(cnt * 100.0 / total_messages, 1) if total_messages > 0 else 0.0
        period_distribution.append(
            {
                "key": bucket_key,
                "label": label,
                "count": cnt,
                "sharePct": share,
            }
        )
    peak_period = (
        max(period_distribution, key=lambda item: (item["count"], -_PERIOD_BUCKETS.index(next(b for b in _PERIOD_BUCKETS if b[0] == item["key"]))))
        if total_messages > 0
        else None
    )

    my_rank_in_group: int | None = None
    if scope.is_group and my_username and sender_counts.get(my_username, 0) > 0:
        ordered_senders = sorted(sender_counts.items(), key=lambda kv: (-int(kv[1]), str(kv[0])))
        for rank_idx, (sender_name, _) in enumerate(ordered_senders, start=1):
            if sender_name == my_username:
                my_rank_in_group = rank_idx
                break

    return {
        "chatType": "group" if scope.is_group else "private",
        "totalMessages": int(total_messages),
        "sentMessages": int(sent_count),
        "receivedMessages": int(received_count),
        "sentRatioPct": float(sent_ratio_pct),
        "receivedRatioPct": float(received_ratio_pct),
        "balanceRatio": float(balance_ratio),
        "activeDays": int(active_days),
        "totalDays": int(scope.days),
        "activeDayRatioPct": float(active_day_ratio_pct),
        "longestStreakDays": int(longest_streak_days),
        "firstMessageDate": datetime.fromtimestamp(first_ts).strftime("%Y-%m-%d") if first_ts is not None else None,
        "lastMessageDate": datetime.fromtimestamp(last_ts).strftime("%Y-%m-%d") if last_ts is not None else None,
        "peakHour": peak_hour,
        "peakHourLabel": f"{peak_hour:02d}:00" if peak_hour is not None else "",
        "peakWeekday": peak_weekday,
        "peakWeekdayName": _WEEKDAY_LABELS_ZH[peak_weekday] if peak_weekday is not None else "",
        "activePeriods": period_distribution,
        "peakPeriodLabel": str(peak_period["label"]) if peak_period else "",
        "conversationCount": int(conversation_count),
        "initiatedByMe": int(initiated_by_me),
        "initiatedByOthers": int(initiated_by_others),
        "initiationRatePct": (
            round(initiated_by_me * 100.0 / float(conversation_count), 1)
            if conversation_count > 0
            else None
        ),
        "myReply": None if scope.is_group else _reply_summary(my_reply_gaps),
        "theirReply": None if scope.is_group else _reply_summary(their_reply_gaps),
        "distinctSendersCount": int(len(sender_counts)) if scope.is_group else None,
        "myRankInGroup": my_rank_in_group if scope.is_group else None,
    }
