"""Persistent local scheduled-send and multi-bubble sequence scheduler (Phase B4).

All execution flows exclusively through ``NativeSendService`` (shared exclusive
action queue, live handle/account consistency checks, and behavioral pacing).

Safety invariants (AGENTS.md & docs/engineering-roadmap.md Section 4 B4 / 7.2):
- Unknown send outcomes (``outcome_unknown`` / ``needs_review`` / mid-run crash)
  immediately abort remaining segments, lock the job in ``needs_review``, and
  NEVER auto-resend.
- Due jobs whose scheduled time passed while the app was offline are marked
  ``missed`` at startup (no startup burst replay; user decides explicitly).
- Environment / account-switch / WeChat-not-running / quarantine blocks preserve
  the job in ``blocked`` state with explicit reason and emit an alert event.
- Every attempt uses a deterministic, stable ``intent_id`` per segment.
- Corrupt SQLite rows or invalid JSON payloads raise explicit errors rather than
  returning empty data or defaults.
"""
from __future__ import annotations

import asyncio
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
import json
import math
from pathlib import Path
import sqlite3
import threading
import time
from typing import Any, Callable, Iterator, Literal, Optional
import uuid

from ..app_paths import get_output_dir
from ..credential_vault import get_credential_vault
from ..logging_config import get_logger
from .errors import (
    ERR_NATIVE_INVALID_REQUEST,
    ERR_NATIVE_SEND_UNKNOWN,
    NativeAbiUnsupportedError,
    NativeAbiUnverifiedError,
    NativeAccountChangedError,
    NativeBridgeError,
    NativeBusyError,
    NativeIdentityError,
    NativeProcessQuarantinedError,
    NativeSendRejectedError,
    NativeSendUnknownError,
    NativeUnavailableError,
    NativeValidationError,
    WeChatBridgeError,
    WeChatRateLimitExceededError,
)
from .models import (
    MAX_DISPLAY_NAME_CHARS,
    MessageReviewResolution,
    NativeMentionTarget,
    NativeQuoteAction,
    NativeSendAction,
    NativeSendReceipt,
    compute_native_content_sha256,
    is_valid_identifier,
    validate_native_send_payload,
    validate_review_note,
    validate_send_receipt,
)
from .service import NativeSendService, NativeSequenceReceipt, get_native_send_service, resolve_expected_native_account_id

logger = get_logger(__name__)

ScheduleType = Literal["once", "daily", "weekly", "workdays"]
ScheduledJobStatus = Literal[
    "pending",
    "paused",
    "running",
    "blocked",
    "missed",
    "needs_review",
    "completed",
    "failed",
    "cancelled",
]
ScheduledEventType = Literal["blocked", "needs_review", "missed", "completed", "failed"]
JobVersion = tuple[str, ScheduledJobStatus, int, float]

SCHEDULE_TYPES: frozenset[str] = frozenset({"once", "daily", "weekly", "workdays"})
SCHEDULED_JOB_STATUSES: tuple[ScheduledJobStatus, ...] = (
    "pending",
    "paused",
    "running",
    "blocked",
    "missed",
    "needs_review",
    "completed",
    "failed",
    "cancelled",
)
SCHEDULED_JOB_STATUS_SET: frozenset[str] = frozenset(SCHEDULED_JOB_STATUSES)
SCHEDULED_EVENT_TYPES: frozenset[str] = frozenset(
    {"blocked", "needs_review", "missed", "completed", "failed"}
)

MAX_SEGMENTS_PER_JOB = 20
_CONFIRMED_SEGMENT_STATES = ("server_accepted", "local_outgoing_observed")
_UNCONFIRMED_SEGMENT_STATES = ("outcome_unknown", "blocked", "failed", "rejected", "aborted")
DEFAULT_POLL_INTERVAL_S = 1.0
DEFAULT_MISSED_GRACE_S = 60.0
WORKDAY_ISO_WEEKDAYS: tuple[int, ...] = (1, 2, 3, 4, 5)

ERR_SCHED_NOT_FOUND = "WECHAT_SCHED_NOT_FOUND"
ERR_SCHED_INVALID_STATE = "WECHAT_SCHED_INVALID_STATE"
ERR_SCHED_NEEDS_REVIEW_LOCKED = "WECHAT_SCHED_NEEDS_REVIEW_LOCKED"
ERR_SCHED_MISSED_EXPIRED = "WECHAT_SCHED_MISSED_EXPIRED"
ERR_SCHED_PARTIAL_BLOCKED = "WECHAT_SCHED_PARTIAL_BLOCKED"
ERR_SCHED_STORE_CORRUPT = "WECHAT_SCHED_STORE_CORRUPT"

_BLOCKED_EXCEPTION_TYPES = (
    NativeIdentityError,
    NativeAccountChangedError,
    NativeProcessQuarantinedError,
    NativeUnavailableError,
    NativeAbiUnsupportedError,
    NativeAbiUnverifiedError,
    NativeBusyError,
    WeChatRateLimitExceededError,
)


class ScheduledSendError(NativeBridgeError):
    """Base error for scheduled-send operations."""

    code: str = ERR_SCHED_INVALID_STATE
    status_code: int = 409
    detail: str = "定时发送任务状态不允许当前操作"


class ScheduledSendNotFoundError(ScheduledSendError):
    code: str = ERR_SCHED_NOT_FOUND
    status_code: int = 404
    detail: str = "未找到对应的定时发送任务"


class ScheduledSendStateError(ScheduledSendError):
    code: str = ERR_SCHED_INVALID_STATE
    status_code: int = 409
    detail: str = "定时发送任务当前状态不支持该操作"


class ScheduledSendStoreCorruptError(ScheduledSendError):
    code: str = ERR_SCHED_STORE_CORRUPT
    status_code: int = 500
    detail: str = "定时发送任务存储数据损坏，无法安全读取"


_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS scheduled_send_jobs (
    job_id TEXT PRIMARY KEY,
    account TEXT NOT NULL,
    username TEXT NOT NULL,
    display_name TEXT NOT NULL DEFAULT '',
    schedule_type TEXT NOT NULL,
    scheduled_at REAL NOT NULL,
    next_run_at REAL,
    weekdays_json TEXT NOT NULL DEFAULT '[]',
    segments_json TEXT NOT NULL,
    status TEXT NOT NULL,
    needs_review INTEGER NOT NULL DEFAULT 0,
    run_count INTEGER NOT NULL DEFAULT 0,
    last_run_at REAL,
    last_intent_prefix TEXT,
    last_sent_count INTEGER NOT NULL DEFAULT 0,
    segment_results_json TEXT NOT NULL DEFAULT '[]',
    block_code TEXT,
    block_reason TEXT NOT NULL DEFAULT '',
    missed_reason TEXT NOT NULL DEFAULT '',
    last_error_code TEXT,
    last_error_detail TEXT NOT NULL DEFAULT '',
    review_resolution TEXT,
    review_note TEXT NOT NULL DEFAULT '',
    reviewed_at REAL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_sched_jobs_account_status
    ON scheduled_send_jobs(account, status, next_run_at);
CREATE INDEX IF NOT EXISTS idx_sched_jobs_due
    ON scheduled_send_jobs(status, next_run_at);

CREATE TABLE IF NOT EXISTS scheduled_send_events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    account TEXT NOT NULL,
    job_id TEXT NOT NULL,
    username TEXT NOT NULL,
    display_name TEXT NOT NULL DEFAULT '',
    event_type TEXT NOT NULL,
    status TEXT NOT NULL,
    error_code TEXT,
    reason TEXT NOT NULL DEFAULT '',
    sent_count INTEGER NOT NULL DEFAULT 0,
    total_segments INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    acknowledged INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_sched_events_account_id
    ON scheduled_send_events(account, event_id);
CREATE INDEX IF NOT EXISTS idx_sched_events_type_id
    ON scheduled_send_events(event_type, event_id);
CREATE INDEX IF NOT EXISTS idx_sched_events_job_id
    ON scheduled_send_events(job_id, event_id);
"""


@dataclass(frozen=True)
class ScheduledSegment:
    content: str
    quote: Optional[NativeQuoteAction] = None
    mentions: tuple[NativeMentionTarget, ...] = ()

    def to_native_action(self) -> Optional[NativeSendAction]:
        if self.quote is None and not self.mentions:
            return None
        return NativeSendAction(quote=self.quote, mentions=self.mentions)

    def to_storage_dict(self) -> dict[str, Any]:
        quote_dict = None
        if self.quote is not None:
            quote_dict = {
                "message_key": self.quote.message_key,
                "server_id": self.quote.server_id,
                "local_id": self.quote.local_id,
                "create_time": self.quote.create_time,
                "local_type": self.quote.local_type,
                "author_id": self.quote.author_id,
                "display_name": self.quote.display_name,
                "text": self.quote.text,
                "fingerprint": self.quote.fingerprint,
            }
        mentions_list = [
            {"member_id": m.member_id, "display_name": m.display_name}
            for m in self.mentions
        ]
        return {
            "content": self.content,
            "quote": quote_dict,
            "mentions": mentions_list,
        }

    @classmethod
    def from_storage_dict(cls, raw: Any) -> "ScheduledSegment":
        if not isinstance(raw, dict):
            raise ScheduledSendStoreCorruptError("定时任务分段数据格式无效")
        content = raw.get("content")
        if not isinstance(content, str):
            raise ScheduledSendStoreCorruptError("定时任务分段缺少文本内容")
        quote_raw = raw.get("quote")
        mentions = raw.get("mentions")
        if not isinstance(mentions, list):
            raise ScheduledSendStoreCorruptError("定时任务 @成员数据格式无效")
        try:
            quote = NativeQuoteAction(**quote_raw) if quote_raw is not None else None
            targets = tuple(NativeMentionTarget(**item) for item in mentions)
        except TypeError as exc:
            raise ScheduledSendStoreCorruptError("定时任务引用或 @成员元数据损坏") from exc
        if quote is not None:
            # Never turn a corrupted identifier into a valid recipient by stringifying it.
            if (not all(isinstance(value, str) for value in (
                    quote.message_key, quote.server_id, quote.author_id, quote.display_name, quote.text, quote.fingerprint))
                    or not all(type(value) is int for value in (quote.local_id, quote.create_time, quote.local_type))):
                raise ScheduledSendStoreCorruptError("定时任务引用字段类型损坏")
        return cls(content=content, quote=quote, mentions=targets)


@dataclass(frozen=True)
class ScheduledSendJob:
    job_id: str
    account: str
    username: str
    display_name: str
    schedule_type: ScheduleType
    scheduled_at: float
    next_run_at: Optional[float]
    weekdays: tuple[int, ...]
    segments: tuple[ScheduledSegment, ...]
    status: ScheduledJobStatus
    needs_review: bool
    run_count: int
    last_run_at: Optional[float]
    last_intent_prefix: Optional[str]
    last_sent_count: int
    segment_results: tuple[dict[str, Any], ...]
    block_code: Optional[str]
    block_reason: str
    missed_reason: str
    last_error_code: Optional[str]
    last_error_detail: str
    review_resolution: Optional[MessageReviewResolution]
    review_note: str
    reviewed_at: Optional[float]
    created_at: float
    updated_at: float

    @property
    def has_failed_run_receipts(self) -> bool:
        # Pausing or changing a job's status does not change the last run's receipts.
        return self.last_sent_count > 0 and self.last_error_code is not None

    def next_version(self, now: float) -> float:
        # Two edits can share a clock tick, including pause -> resume -> stale cancel.
        return max(now, math.nextafter(self.updated_at, math.inf))

    def to_api_dict(self) -> dict[str, Any]:
        return {
            "job_id": self.job_id,
            "account": self.account,
            "username": self.username,
            "display_name": self.display_name,
            "schedule_type": self.schedule_type,
            "scheduled_at": self.scheduled_at,
            "next_run_at": self.next_run_at,
            "weekdays": list(self.weekdays),
            "segments": [seg.to_storage_dict() for seg in self.segments],
            "total_segments": len(self.segments),
            "status": self.status,
            "needs_review": self.needs_review,
            "run_count": self.run_count,
            "last_run_at": self.last_run_at,
            "last_intent_prefix": self.last_intent_prefix,
            "last_sent_count": self.last_sent_count,
            "has_failed_run_receipts": self.has_failed_run_receipts,
            "segment_results": list(self.segment_results),
            "block_code": self.block_code,
            "block_reason": self.block_reason,
            "missed_reason": self.missed_reason,
            "last_error_code": self.last_error_code,
            "last_error_detail": self.last_error_detail,
            "review_resolution": self.review_resolution,
            "review_note": self.review_note,
            "reviewed_at": self.reviewed_at,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


@dataclass(frozen=True)
class ScheduledSendEvent:
    event_id: int
    account: str
    job_id: str
    username: str
    display_name: str
    event_type: ScheduledEventType
    status: ScheduledJobStatus
    error_code: Optional[str]
    reason: str
    sent_count: int
    total_segments: int
    created_at: float
    acknowledged: bool

    def to_api_dict(self) -> dict[str, Any]:
        return {
            "event_id": self.event_id,
            "account": self.account,
            "job_id": self.job_id,
            "username": self.username,
            "display_name": self.display_name,
            "event_type": self.event_type,
            "status": self.status,
            "error_code": self.error_code,
            "reason": self.reason,
            "sent_count": self.sent_count,
            "total_segments": self.total_segments,
            "created_at": self.created_at,
            "acknowledged": self.acknowledged,
        }


def _validate_display_name(value: Optional[str]) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise NativeValidationError("展示名称必须为字符串")
    if "\x00" in value or "\r" in value or "\n" in value:
        raise NativeValidationError("展示名称不能包含换行或控制字符")
    cleaned = value.strip()
    if len(cleaned) > MAX_DISPLAY_NAME_CHARS:
        raise NativeValidationError(f"展示名称长度不能超过 {MAX_DISPLAY_NAME_CHARS} 个字符")
    return cleaned


def _validate_timestamp(value: Any, *, field_name: str = "scheduled_at") -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise NativeValidationError(f"{field_name} 必须为有效时间戳")
    try:
        ts = float(value)
        if not math.isfinite(ts) or ts <= 0:
            raise ValueError
        datetime.fromtimestamp(ts)
    except (OSError, OverflowError, ValueError) as exc:
        raise NativeValidationError(f"{field_name} 不是有效的本地时间") from exc
    return ts


def _normalize_weekdays(
    schedule_type: ScheduleType,
    scheduled_at: float,
    weekdays: Optional[list[int] | tuple[int, ...]],
) -> tuple[int, ...]:
    if schedule_type == "once" or schedule_type == "daily":
        if weekdays:
            raise NativeValidationError(f"排程类型 {schedule_type} 不支持指定 weekdays")
        return ()

    if schedule_type == "workdays":
        if weekdays:
            cleaned = _validate_weekday_list(weekdays)
            if cleaned != WORKDAY_ISO_WEEKDAYS:
                raise NativeValidationError("workdays 排程的星期必须为工作日 [1, 2, 3, 4, 5]")
        return WORKDAY_ISO_WEEKDAYS

    # weekly
    if not weekdays:
        local_dt = datetime.fromtimestamp(scheduled_at).astimezone()
        return (int(local_dt.isoweekday()),)
    return _validate_weekday_list(weekdays)


def _validate_weekday_list(weekdays: list[int] | tuple[int, ...]) -> tuple[int, ...]:
    if not isinstance(weekdays, (list, tuple)) or not weekdays:
        raise NativeValidationError("weekdays 必须为非空星期列表 (1-7)")
    seen: list[int] = []
    for item in weekdays:
        if isinstance(item, bool) or not isinstance(item, int) or item < 1 or item > 7:
            raise NativeValidationError("weekdays 中的每个值必须为 1(周一) 到 7(周日) 的整数")
        if item not in seen:
            seen.append(item)
    return tuple(sorted(seen))


def _validate_segments(username: str, segments: list[ScheduledSegment] | tuple[ScheduledSegment, ...]) -> tuple[ScheduledSegment, ...]:
    if not isinstance(segments, (list, tuple)) or not segments:
        raise NativeValidationError("至少需要一条待发送消息分段")
    if len(segments) > MAX_SEGMENTS_PER_JOB:
        raise NativeValidationError(f"单次连发队列最多支持 {MAX_SEGMENTS_PER_JOB} 条分段消息")
    validated: list[ScheduledSegment] = []
    for seg in segments:
        if not isinstance(seg, ScheduledSegment):
            raise NativeValidationError("分段消息结构无效")
        validate_native_send_payload(username, seg.content, seg.to_native_action())
        validated.append(seg)
    return tuple(validated)


def compute_next_occurrence(
    schedule_type: ScheduleType,
    anchor_ts: float,
    weekdays: tuple[int, ...],
    *,
    after_ts: float,
) -> Optional[float]:
    """Compute the next local-timezone execution timestamp strictly after *after_ts*."""
    if schedule_type == "once":
        return None

    anchor_dt = datetime.fromtimestamp(anchor_ts).astimezone()
    after_dt = datetime.fromtimestamp(after_ts).astimezone()
    target_h, target_m, target_s = anchor_dt.hour, anchor_dt.minute, anchor_dt.second

    if schedule_type == "daily":
        allowed_days = {1, 2, 3, 4, 5, 6, 7}
    elif schedule_type == "workdays":
        allowed_days = set(WORKDAY_ISO_WEEKDAYS)
    elif schedule_type == "weekly":
        allowed_days = set(weekdays) if weekdays else {int(anchor_dt.isoweekday())}
    else:
        raise NativeValidationError(f"不支持的排程类型: {schedule_type}")

    base_date = after_dt.date()
    for offset in range(0, 9):
        candidate_date = base_date + timedelta(days=offset)
        if candidate_date.isoweekday() not in allowed_days:
            continue
        candidate = datetime(
            candidate_date.year,
            candidate_date.month,
            candidate_date.day,
            target_h,
            target_m,
            target_s,
            anchor_dt.microsecond,
        )
        if candidate.timestamp() > after_ts:
            return candidate.timestamp()

    raise ScheduledSendStateError("无法计算下一次周期排程时间")


def _compute_initial_next_run(
    schedule_type: ScheduleType,
    scheduled_at: float,
    weekdays: tuple[int, ...],
    *,
    now: float,
) -> float:
    if schedule_type == "once":
        if scheduled_at <= now:
            raise NativeValidationError("单次定时发送时间必须晚于当前时间")
        return scheduled_at

    if scheduled_at > now:
        anchor_dt = datetime.fromtimestamp(scheduled_at).astimezone()
        if schedule_type == "daily":
            return scheduled_at
        if schedule_type == "workdays" and anchor_dt.isoweekday() in WORKDAY_ISO_WEEKDAYS:
            return scheduled_at
        if schedule_type == "weekly" and anchor_dt.isoweekday() in set(weekdays):
            return scheduled_at
        nxt = compute_next_occurrence(schedule_type, scheduled_at, weekdays, after_ts=max(now, scheduled_at))
        assert nxt is not None
        return nxt

    # Recurring schedule anchored at a past wall-clock reference: advance strictly into future
    nxt = compute_next_occurrence(schedule_type, scheduled_at, weekdays, after_ts=now)
    assert nxt is not None
    return nxt


def _parse_json_list(raw: Any, *, field_name: str) -> list[Any]:
    if not isinstance(raw, str):
        raise ScheduledSendStoreCorruptError(f"定时任务字段 {field_name} 类型损坏")
    try:
        parsed = json.loads(raw)
    except Exception as exc:
        raise ScheduledSendStoreCorruptError(f"定时任务字段 {field_name} JSON 损坏") from exc
    if not isinstance(parsed, list):
        raise ScheduledSendStoreCorruptError(f"定时任务字段 {field_name} 必须为数组")
    return parsed


def _row_to_job(row: sqlite3.Row) -> ScheduledSendJob:
    status = row["status"]
    if status not in SCHEDULED_JOB_STATUS_SET:
        raise ScheduledSendStoreCorruptError("定时任务状态值损坏")
    schedule_type = row["schedule_type"]
    if schedule_type not in SCHEDULE_TYPES:
        raise ScheduledSendStoreCorruptError("定时任务排程类型损坏")
    if (not is_valid_identifier(row["account"]) or "@" in row["account"]
            or not is_valid_identifier(row["username"]) or not is_valid_identifier(row["job_id"])
            or row["needs_review"] != int(status == "needs_review")
            or type(row["run_count"]) is not int or row["run_count"] < 0
            or (status == "pending" and row["next_run_at"] is None)):
        raise ScheduledSendStoreCorruptError("定时任务归属或执行状态损坏")

    weekdays_raw = _parse_json_list(row["weekdays_json"], field_name="weekdays_json")
    weekdays: list[int] = []
    for item in weekdays_raw:
        if isinstance(item, bool) or not isinstance(item, int) or item < 1 or item > 7:
            raise ScheduledSendStoreCorruptError("定时任务 weekdays 数据损坏")
        weekdays.append(item)

    segments_raw = _parse_json_list(row["segments_json"], field_name="segments_json")
    if not segments_raw:
        raise ScheduledSendStoreCorruptError("定时任务分段列表为空")
    segments = tuple(ScheduledSegment.from_storage_dict(item) for item in segments_raw)
    try:
        _validate_segments(row["username"], segments)
        anchor = _validate_timestamp(row["scheduled_at"])
        _validate_timestamp(row["updated_at"], field_name="updated_at")
        if row["next_run_at"] is not None:
            _validate_timestamp(row["next_run_at"], field_name="next_run_at")
        if tuple(weekdays) != _normalize_weekdays(schedule_type, anchor, weekdays):
            raise ScheduledSendStoreCorruptError("定时任务周期与执行日不一致")
    except NativeValidationError as exc:
        raise ScheduledSendStoreCorruptError("定时任务内容或执行时间损坏") from exc

    seg_results = _parse_json_list(row["segment_results_json"], field_name="segment_results_json")
    sent = row["last_sent_count"]
    resolution = row["review_resolution"]
    if resolution is not None and (resolution, status) not in {
        ("observed_sent", "completed"), ("confirmed_not_sent", "cancelled"),
    }:
        raise ScheduledSendStoreCorruptError("定时任务核对结论与状态不一致")
    # A later recurrence may have been edited. Validate the prefix against its own run.
    if type(sent) is not int or not 0 <= sent <= len(seg_results) <= MAX_SEGMENTS_PER_JOB:
        raise ScheduledSendStoreCorruptError("定时任务已确认分段数量损坏")
    for index, item in enumerate(seg_results):
        if not isinstance(item, dict) or type(item.get("index")) is not int or item["index"] != index:
            raise ScheduledSendStoreCorruptError("定时任务分段回执顺序损坏")
        confirmation = item.get("confirmation")
        if index < sent:
            if confirmation not in _CONFIRMED_SEGMENT_STATES or ("status" in item and item["status"] != confirmation):
                raise ScheduledSendStoreCorruptError("定时任务缺少有效的分段确认")
        elif confirmation is not None or item.get("status") not in _UNCONFIRMED_SEGMENT_STATES:
            raise ScheduledSendStoreCorruptError("定时任务分段确认与已确认数量不符")
        elif not row["last_error_code"] or (index > sent) != (item["status"] == "aborted"):
            raise ScheduledSendStoreCorruptError("定时任务失败分段或中止顺序损坏")
        elif item["status"] == "outcome_unknown" and status != "needs_review" and resolution is None:
            raise ScheduledSendStoreCorruptError("定时任务存在未经核对的未知结果")

    return ScheduledSendJob(
        job_id=str(row["job_id"]),
        account=str(row["account"]),
        username=str(row["username"]),
        display_name=str(row["display_name"] or ""),
        schedule_type=schedule_type,
        scheduled_at=float(row["scheduled_at"]),
        next_run_at=float(row["next_run_at"]) if row["next_run_at"] is not None else None,
        weekdays=tuple(weekdays),
        segments=segments,
        status=status,
        needs_review=bool(row["needs_review"]),
        run_count=int(row["run_count"]),
        last_run_at=float(row["last_run_at"]) if row["last_run_at"] is not None else None,
        last_intent_prefix=str(row["last_intent_prefix"]) if row["last_intent_prefix"] is not None else None,
        last_sent_count=sent,
        segment_results=tuple(seg_results),
        block_code=str(row["block_code"]) if row["block_code"] is not None else None,
        block_reason=str(row["block_reason"] or ""),
        missed_reason=str(row["missed_reason"] or ""),
        last_error_code=str(row["last_error_code"]) if row["last_error_code"] is not None else None,
        last_error_detail=str(row["last_error_detail"] or ""),
        review_resolution=row["review_resolution"],
        review_note=str(row["review_note"] or ""),
        reviewed_at=float(row["reviewed_at"]) if row["reviewed_at"] is not None else None,
        created_at=float(row["created_at"]),
        updated_at=float(row["updated_at"]),
    )


def _check_version(job: ScheduledSendJob, expected: JobVersion | None) -> None:
    if expected is None:
        return
    if expected[0] != job.username:
        raise ScheduledSendNotFoundError()
    if expected[1:] != (job.status, job.run_count, job.updated_at):
        raise ScheduledSendStateError("排程任务已变更，请刷新队列后核对", code="WECHAT_SCHED_STALE")


def _job_for_change(db: sqlite3.Connection, job_id: str, account: str, expected: JobVersion | None) -> ScheduledSendJob:
    row = db.execute(
        "SELECT * FROM scheduled_send_jobs WHERE job_id = ? AND account = ?", (job_id, account)
    ).fetchone()
    if row is None:
        raise ScheduledSendNotFoundError()
    job = _row_to_job(row)
    _check_version(job, expected)
    return job


def _row_to_event(row: sqlite3.Row) -> ScheduledSendEvent:
    event_type = row["event_type"]
    if event_type not in SCHEDULED_EVENT_TYPES:
        raise ScheduledSendStoreCorruptError(f"定时任务事件类型损坏: {event_type!r}")
    status = row["status"]
    if status not in SCHEDULED_JOB_STATUS_SET:
        raise ScheduledSendStoreCorruptError(f"定时任务事件状态损坏: {status!r}")
    return ScheduledSendEvent(
        event_id=int(row["event_id"]),
        account=str(row["account"]),
        job_id=str(row["job_id"]),
        username=str(row["username"]),
        display_name=str(row["display_name"] or ""),
        event_type=event_type,
        status=status,
        error_code=str(row["error_code"]) if row["error_code"] is not None else None,
        reason=str(row["reason"] or ""),
        sent_count=int(row["sent_count"]),
        total_segments=int(row["total_segments"]),
        created_at=float(row["created_at"]),
        acknowledged=bool(row["acknowledged"]),
    )


def _receipt_to_segment_result(index: int, receipt: NativeSendReceipt) -> dict[str, Any]:
    return {
        "index": index,
        "intent_id": receipt.intent_id,
        "status": receipt.status,
        "operation_id": receipt.operation_id,
        "confirmation": receipt.confirmation,
        "server_message_id": receipt.server_message_id,
        "local_id": receipt.local_id,
        "error_code": None,
    }


def _is_unknown_outcome_error(exc: BaseException) -> bool:
    if isinstance(exc, NativeSendUnknownError):
        return True
    if getattr(exc, "needs_review", False) or getattr(exc, "submission_attempted", False):
        return True
    if getattr(exc, "code", None) == ERR_NATIVE_SEND_UNKNOWN:
        return True
    return False


@dataclass(frozen=True)
class SchedulePlan:
    account: str
    username: str
    display_name: str
    schedule_type: ScheduleType
    scheduled_at: float
    weekdays: tuple[int, ...]
    segments: tuple[ScheduledSegment, ...]
    now: float
    next_run_at: float

    def occurrences(self) -> list[float]:
        times = [self.next_run_at]
        if self.schedule_type != "once":
            for _ in range(2):
                following = compute_next_occurrence(self.schedule_type, self.scheduled_at, self.weekdays, after_ts=times[-1])
                assert following is not None
                times.append(following)
        return times


class ScheduledSendService:
    """SQLite-backed scheduled send & multi-bubble sequence orchestrator."""

    def __init__(
        self,
        *,
        db_path: Path | str | None = None,
        send_service: Optional[NativeSendService] = None,
        desktop_approved: Callable[[], bool] | None = None,
        wall_clock: Callable[[], float] = time.time,
        poll_interval_s: float = DEFAULT_POLL_INTERVAL_S,
        missed_grace_s: float = DEFAULT_MISSED_GRACE_S,
    ) -> None:
        if db_path is None:
            root = get_output_dir() / "native_send"
            root.mkdir(parents=True, exist_ok=True)
            self.path = root / "scheduled_send.sqlite3"
        else:
            self.path = Path(db_path)
            self.path.parent.mkdir(parents=True, exist_ok=True)

        self._send_service = send_service
        self._desktop_approved = desktop_approved
        self._wall_clock = wall_clock
        self._poll_interval_s = max(0.05, float(poll_interval_s))
        self._missed_grace_s = max(1.0, float(missed_grace_s))

        self._db_lock = threading.RLock()
        self._event_cond = threading.Condition()
        self._event_seq = 0
        self._stopping = False
        self._task: Optional[asyncio.Task[None]] = None
        self._wakeup_event: Optional[asyncio.Event] = None
        self._loop_ref: Optional[asyncio.AbstractEventLoop] = None
        self._in_flight_jobs: set[str] = set()
        self._in_flight_lock = threading.Lock()

        with self._connection() as db:
            db.executescript(_SCHEMA_SQL)
            row = db.execute("SELECT COALESCE(MAX(event_id), 0) AS max_id FROM scheduled_send_events").fetchone()
            self._event_seq = int(row["max_id"]) if row is not None else 0

    @property
    def send_service(self) -> NativeSendService:
        if self._send_service is None:
            self._send_service = get_native_send_service()
        return self._send_service

    @contextmanager
    def _connection(self, *, write: bool = False) -> Iterator[sqlite3.Connection]:
        with self._db_lock:
            try:
                conn = sqlite3.connect(str(self.path), timeout=30.0)
            except sqlite3.DatabaseError as exc:
                raise ScheduledSendStoreCorruptError(f"无法打开定时发送数据库: {exc}") from exc
            try:
                with conn:
                    conn.row_factory = sqlite3.Row
                    conn.execute("PRAGMA journal_mode=WAL")
                    conn.execute("PRAGMA synchronous=FULL")
                    conn.execute("PRAGMA foreign_keys=ON")
                    if write:
                        # A SELECT alone does not lock out a second editor before UPDATE.
                        conn.execute("BEGIN IMMEDIATE")
                    yield conn
            except sqlite3.DatabaseError as exc:
                raise ScheduledSendStoreCorruptError(f"定时发送数据库读写失败: {exc}") from exc
            finally:
                conn.close()

    def _notify_wakeup(self) -> None:
        loop = self._loop_ref
        ev = self._wakeup_event
        if loop is not None and ev is not None and not loop.is_closed():
            loop.call_soon_threadsafe(ev.set)

    def _insert_event_in_tx(
        self,
        db: sqlite3.Connection,
        *,
        account: str,
        job_id: str,
        username: str,
        display_name: str,
        event_type: ScheduledEventType,
        status: ScheduledJobStatus,
        error_code: Optional[str],
        reason: str,
        sent_count: int,
        total_segments: int,
        now: float,
    ) -> int:
        cur = db.execute(
            """
            INSERT INTO scheduled_send_events (
                account, job_id, username, display_name, event_type, status,
                error_code, reason, sent_count, total_segments, created_at, acknowledged
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
            """,
            (
                account,
                job_id,
                username,
                display_name,
                event_type,
                status,
                error_code,
                reason,
                int(sent_count),
                int(total_segments),
                float(now),
            ),
        )
        return int(cur.lastrowid or 0)

    def _broadcast_event(self, event_id: int) -> None:
        with self._event_cond:
            if event_id > self._event_seq:
                self._event_seq = event_id
            self._event_cond.notify_all()

    # ------------------------------------------------------------------
    # Lifecycle & Startup Recovery
    # ------------------------------------------------------------------
    def recover_startup(self) -> dict[str, int]:
        """Recover interrupted runs and mark offline-overdue jobs as missed (NO replay)."""
        now = float(self._wall_clock())
        emitted_ids: list[int] = []
        interrupted_count = 0
        missed_count = 0

        with self._connection(write=True) as db:
            running_rows = db.execute(
                "SELECT * FROM scheduled_send_jobs WHERE status = 'running'"
            ).fetchall()
            for row in running_rows:
                job = _row_to_job(row)
                reason = "应用在上次执行定时发送期间异常中断，结果不确定，已禁止自动重发，请人工核对"
                db.execute(
                    """
                    UPDATE scheduled_send_jobs
                    SET status = 'needs_review',
                        needs_review = 1,
                        next_run_at = NULL,
                        last_error_code = 'INTERRUPTED_DURING_RUN',
                        last_error_detail = ?,
                        updated_at = ?
                    WHERE job_id = ? AND status = 'running'
                    """,
                    (reason, now, job.job_id),
                )
                eid = self._insert_event_in_tx(
                    db,
                    account=job.account,
                    job_id=job.job_id,
                    username=job.username,
                    display_name=job.display_name,
                    event_type="needs_review",
                    status="needs_review",
                    error_code="INTERRUPTED_DURING_RUN",
                    reason=reason,
                    sent_count=job.last_sent_count,
                    total_segments=len(job.segments),
                    now=now,
                )
                emitted_ids.append(eid)
                interrupted_count += 1

            overdue_rows = db.execute(
                """
                SELECT * FROM scheduled_send_jobs
                WHERE status = 'pending' AND next_run_at IS NOT NULL AND next_run_at < ?
                """,
                (now,),
            ).fetchall()
            for row in overdue_rows:
                job = _row_to_job(row)
                reason = "应用离线期间已错过预定发送时间，未自动补发，请手动决定是否补发或重新排程"
                db.execute(
                    """
                    UPDATE scheduled_send_jobs
                    SET status = 'missed',
                        next_run_at = NULL,
                        missed_reason = ?,
                        updated_at = ?
                    WHERE job_id = ? AND status = 'pending'
                    """,
                    (reason, now, job.job_id),
                )
                eid = self._insert_event_in_tx(
                    db,
                    account=job.account,
                    job_id=job.job_id,
                    username=job.username,
                    display_name=job.display_name,
                    event_type="missed",
                    status="missed",
                    error_code="SCHEDULE_MISSED_OFFLINE",
                    reason=reason,
                    sent_count=0,
                    total_segments=len(job.segments),
                    now=now,
                )
                emitted_ids.append(eid)
                missed_count += 1

        if emitted_ids:
            self._broadcast_event(max(emitted_ids))
        logger.info(
            "ScheduledSendService startup recovery: interrupted_needs_review=%d missed=%d",
            interrupted_count,
            missed_count,
        )
        return {
            "interrupted_needs_review": interrupted_count,
            "missed": missed_count,
        }

    async def start(self) -> None:
        """Start the background scheduler loop (runs startup recovery first)."""
        if self._task is not None and not self._task.done():
            return
        await asyncio.to_thread(self.recover_startup)
        self._stopping = False
        self._loop_ref = asyncio.get_running_loop()
        self._wakeup_event = asyncio.Event()
        self._task = asyncio.create_task(self._run_loop(), name="native-scheduled-send-loop")

    async def stop(self) -> None:
        """Stop picking up new jobs and wait for the background loop to exit cleanly."""
        self._stopping = True
        self._notify_wakeup()
        task = self._task
        try:
            if task is not None:
                await task
        finally:
            self._task = None
            self._wakeup_event = None
            self._loop_ref = None

    def check_health(self) -> None:
        if self._task is not None and self._task.done():
            raise ScheduledSendError("定时发送服务已异常停止，请检查本地日志", status_code=503,
                                     code="WECHAT_SCHED_STOPPED") from self._task.exception()

    async def _run_loop(self) -> None:
        while not self._stopping:
            try:
                await self.tick_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("ScheduledSendService tick failed")
                raise
            if self._stopping:
                break
            ev = self._wakeup_event
            assert ev is not None
            ev.clear()
            try:
                await asyncio.wait_for(ev.wait(), timeout=self._poll_interval_s)
            except asyncio.TimeoutError:
                continue

    def _due_jobs(self) -> list[ScheduledSendJob]:
        now = float(self._wall_clock())
        with self._connection() as db:
            rows = db.execute(
                """
                SELECT * FROM scheduled_send_jobs
                WHERE status = 'pending' AND next_run_at IS NOT NULL AND next_run_at <= ?
                ORDER BY next_run_at ASC, created_at ASC
                """,
                (now,),
            ).fetchall()
            return [_row_to_job(row) for row in rows]

    async def tick_once(self) -> list[ScheduledSendJob]:
        """Process due jobs in order without holding a database lock across delivery."""
        due_jobs = await asyncio.to_thread(self._due_jobs)
        processed: list[ScheduledSendJob] = []
        for job in due_jobs:
            if self._stopping:
                break
            assert job.next_run_at is not None
            lateness = float(self._wall_clock()) - job.next_run_at
            if lateness > self._missed_grace_s:
                updated = await asyncio.to_thread(
                    self._mark_job_missed,
                    job,
                    reason="系统休眠或离线导致错过预定发送时间，未自动补发，请手动决定",
                )
                if updated is not None:
                    processed.append(updated)
                continue
            updated = await self._execute_job(job.job_id, job.account, manual=False, resume_remaining=False, due=job)
            if updated is not None:
                processed.append(updated)
        return processed

    def _mark_job_missed(
        self,
        due: ScheduledSendJob,
        *,
        reason: str,
    ) -> Optional[ScheduledSendJob]:
        job_id, account = due.job_id, due.account
        event_id: Optional[int] = None
        updated_job: Optional[ScheduledSendJob] = None
        with self._connection(write=True) as db:
            now = float(self._wall_clock())
            row = db.execute(
                "SELECT * FROM scheduled_send_jobs WHERE job_id = ? AND account = ?",
                (job_id, account),
            ).fetchone()
            if row is None:
                return None
            job = _row_to_job(row)
            if job != due or job.next_run_at is None or now - job.next_run_at <= self._missed_grace_s:
                return None
            db.execute(
                """
                UPDATE scheduled_send_jobs
                SET status = 'missed',
                    next_run_at = NULL,
                    missed_reason = ?,
                    updated_at = ?
                WHERE job_id = ? AND account = ? AND status = 'pending'
                """,
                (reason, now, job_id, account),
            )
            event_id = self._insert_event_in_tx(
                db,
                account=job.account,
                job_id=job.job_id,
                username=job.username,
                display_name=job.display_name,
                event_type="missed",
                status="missed",
                error_code="SCHEDULE_MISSED_OFFLINE",
                reason=reason,
                sent_count=0,
                total_segments=len(job.segments),
                now=now,
            )
            refreshed = db.execute(
                "SELECT * FROM scheduled_send_jobs WHERE job_id = ? AND account = ?",
                (job_id, account),
            ).fetchone()
            assert refreshed is not None
            updated_job = _row_to_job(refreshed)
        if event_id is not None:
            self._broadcast_event(event_id)
        return updated_job

    # ------------------------------------------------------------------
    # CRUD & State Transitions
    # ------------------------------------------------------------------
    def plan_job(
        self,
        *,
        account: str,
        username: str,
        display_name: Optional[str] = None,
        schedule_type: ScheduleType,
        scheduled_at: float,
        weekdays: Optional[list[int]] = None,
        segments: list[ScheduledSegment],
    ) -> SchedulePlan:
        acct = str(account or "").strip()
        target = str(username or "").strip()
        if not is_valid_identifier(acct) or "@" in acct:
            raise NativeValidationError("无效的账号标识")
        if not is_valid_identifier(target):
            raise NativeValidationError("无效的目标会话标识")
        if schedule_type not in SCHEDULE_TYPES:
            raise NativeValidationError(f"不支持的排程类型: {schedule_type}")

        clean_name = _validate_display_name(display_name)
        ts = _validate_timestamp(scheduled_at, field_name="scheduled_at")
        norm_weekdays = _normalize_weekdays(schedule_type, ts, weekdays)
        validated_segments = _validate_segments(target, segments)

        now = float(self._wall_clock())
        if ts <= now:
            raise NativeValidationError("定时发送时间必须晚于当前时间")
        next_run = _compute_initial_next_run(schedule_type, ts, norm_weekdays, now=now)
        return SchedulePlan(acct, target, clean_name, schedule_type, ts, norm_weekdays, validated_segments, now, next_run)

    def create_job(
        self,
        *,
        account: str,
        username: str,
        display_name: Optional[str] = None,
        schedule_type: ScheduleType,
        scheduled_at: float,
        weekdays: Optional[list[int]] = None,
        segments: list[ScheduledSegment],
    ) -> ScheduledSendJob:
        plan = self.plan_job(account=account, username=username, display_name=display_name,
                             schedule_type=schedule_type, scheduled_at=scheduled_at, weekdays=weekdays, segments=segments)
        job_id = f"sched-{uuid.uuid4().hex[:16]}"
        segments_json = json.dumps([s.to_storage_dict() for s in plan.segments], ensure_ascii=False)
        weekdays_json = json.dumps(list(plan.weekdays))

        with self._connection() as db:
            db.execute(
                """
                INSERT INTO scheduled_send_jobs (
                    job_id, account, username, display_name, schedule_type,
                    scheduled_at, next_run_at, weekdays_json, segments_json,
                    status, needs_review, run_count, last_run_at, last_intent_prefix,
                    last_sent_count, segment_results_json, block_code, block_reason,
                    missed_reason, last_error_code, last_error_detail,
                    review_resolution, review_note, reviewed_at, created_at, updated_at
                ) VALUES (
                    ?, ?, ?, ?, ?,
                    ?, ?, ?, ?,
                    'pending', 0, 0, NULL, NULL,
                    0, '[]', NULL, '',
                    '', NULL, '',
                    NULL, '', NULL, ?, ?
                )
                """,
                (
                    job_id,
                    plan.account,
                    plan.username,
                    plan.display_name,
                    schedule_type,
                    plan.scheduled_at,
                    plan.next_run_at,
                    weekdays_json,
                    segments_json,
                    plan.now,
                    plan.now,
                ),
            )
            row = db.execute("SELECT * FROM scheduled_send_jobs WHERE job_id = ?", (job_id,)).fetchone()
            assert row is not None
            job = _row_to_job(row)

        self._notify_wakeup()
        return job

    def get_job(self, job_id: str, *, account: str) -> ScheduledSendJob:
        acct = str(account or "").strip()
        jid = str(job_id or "").strip()
        if not is_valid_identifier(acct):
            raise NativeValidationError("无效的账号标识")
        with self._connection() as db:
            row = db.execute(
                "SELECT * FROM scheduled_send_jobs WHERE job_id = ? AND account = ?",
                (jid, acct),
            ).fetchone()
        if row is None:
            raise ScheduledSendNotFoundError()
        return _row_to_job(row)

    def calendar_jobs(self, account: str, start: int, end: int) -> list[dict[str, Any]]:
        # One row per job. No recurring occurrences are synthesized, and no draft text leaves the queue.
        with self._connection() as db:
            rows = db.execute("""
                SELECT *, COALESCE(next_run_at, scheduled_at) AS planned_at
                FROM scheduled_send_jobs
                WHERE account=? AND COALESCE(next_run_at, scheduled_at)>=?
                  AND COALESCE(next_run_at, scheduled_at)<?
                ORDER BY planned_at, job_id
            """, (account, start, end))
            items = []
            for row in rows:
                job = _row_to_job(row)
                items.append(dict(account=job.account, job_id=job.job_id, username=job.username,
                                  display_name=job.display_name, status=job.status, needs_review=job.needs_review,
                                  has_failed_run_receipts=job.has_failed_run_receipts, planned_at=row["planned_at"],
                                  original_time=job.next_run_at is None))
            return items

    def list_jobs(
        self,
        *,
        account: str,
        username: Optional[str] = None,
        statuses: Optional[tuple[ScheduledJobStatus, ...]] = None,
        limit: int = 100,
        offset: int = 0,
        focus_job_id: str | None = None,
    ) -> tuple[list[ScheduledSendJob], int, dict[str, int]]:
        acct = str(account or "").strip()
        if not is_valid_identifier(acct):
            raise NativeValidationError("无效的账号标识")
        bounded_limit = max(1, min(200, int(limit)))

        clauses = ["account = ?"]
        params: list[Any] = [acct]
        if username is not None and username.strip():
            clauses.append("username = ?")
            params.append(username.strip())
        if statuses:
            placeholders = ",".join("?" for _ in statuses)
            clauses.append(f"status IN ({placeholders})")
            params.extend(statuses)
        where_sql = " AND ".join(clauses)

        count_clauses = ["account = ?"]
        count_params: list[Any] = [acct]
        if username is not None and username.strip():
            count_clauses.append("username = ?")
            count_params.append(username.strip())
        count_where = " AND ".join(count_clauses)

        with self._connection() as db:
            total_row = db.execute(
                f"SELECT COUNT(*) AS cnt FROM scheduled_send_jobs WHERE {where_sql}",
                params,
            ).fetchone()
            total = int(total_row["cnt"]) if total_row is not None else 0

            counts: dict[str, int] = {st: 0 for st in SCHEDULED_JOB_STATUSES}
            for crow in db.execute(
                f"SELECT status, COUNT(*) AS cnt FROM scheduled_send_jobs WHERE {count_where} GROUP BY status",
                count_params,
            ).fetchall():
                st = str(crow["status"])
                if st not in SCHEDULED_JOB_STATUS_SET:
                    raise ScheduledSendStoreCorruptError(f"定时任务状态值损坏: {st!r}")
                counts[st] = int(crow["cnt"])

            rows = db.execute(
                f"""
                SELECT * FROM scheduled_send_jobs
                WHERE {where_sql}
                ORDER BY
                    CASE WHEN job_id = ? THEN 0 ELSE 1 END,
                    CASE status
                        WHEN 'needs_review' THEN 0
                        WHEN 'blocked' THEN 1
                        WHEN 'missed' THEN 2
                        WHEN 'running' THEN 3
                        WHEN 'pending' THEN 4
                        WHEN 'paused' THEN 5
                        WHEN 'failed' THEN 6
                        WHEN 'completed' THEN 7
                        ELSE 8
                    END ASC,
                    COALESCE(next_run_at, scheduled_at) ASC,
                    updated_at DESC, job_id
                LIMIT ? OFFSET ?
                """,
                [*params, focus_job_id, bounded_limit, offset],
            ).fetchall()
            jobs = [_row_to_job(row) for row in rows]

        return jobs, total, counts

    def update_job(
        self,
        job_id: str,
        *,
        account: str,
        display_name: Optional[str] = None,
        schedule_type: Optional[ScheduleType] = None,
        scheduled_at: Optional[float] = None,
        weekdays: Optional[list[int]] = None,
        segments: Optional[list[ScheduledSegment]] = None,
        expected: JobVersion | None = None,
    ) -> ScheduledSendJob:
        acct = str(account or "").strip()
        if not is_valid_identifier(acct):
            raise NativeValidationError("无效的账号标识")

        now = float(self._wall_clock())
        with self._connection(write=True) as db:
            job = _job_for_change(db, job_id, acct, expected)

            if job.status == "needs_review" or job.needs_review:
                raise ScheduledSendStateError(
                    "该定时任务处于待人工核实状态，请先核销结果，禁止修改重发",
                    code=ERR_SCHED_NEEDS_REVIEW_LOCKED,
                )
            if job.status in {"running", "completed", "cancelled"}:
                raise ScheduledSendStateError(f"当前状态 ({job.status}) 不支持编辑任务")
            if job.has_failed_run_receipts:
                raise ScheduledSendStateError(
                    "上次未完整结束且已有分段回执，不能编辑或重新排程原任务",
                    code=ERR_SCHED_PARTIAL_BLOCKED,
                )

            new_display = _validate_display_name(display_name) if display_name is not None else job.display_name
            new_type: ScheduleType = schedule_type if schedule_type is not None else job.schedule_type
            if new_type not in SCHEDULE_TYPES:
                raise NativeValidationError(f"不支持的排程类型: {new_type}")
            new_ts = (
                _validate_timestamp(scheduled_at, field_name="scheduled_at")
                if scheduled_at is not None
                else job.scheduled_at
            )
            if scheduled_at is not None and new_ts <= now:
                raise NativeValidationError("改期时间必须晚于当前时间")
            effective_weekdays_input = (
                weekdays
                if weekdays is not None
                else (list(job.weekdays) if new_type in {"weekly", "workdays"} else None)
            )
            if new_type == "workdays" and weekdays is None:
                effective_weekdays_input = list(WORKDAY_ISO_WEEKDAYS)
            new_weekdays = _normalize_weekdays(new_type, new_ts, effective_weekdays_input)
            new_segments = (
                _validate_segments(job.username, segments)
                if segments is not None
                else job.segments
            )

            schedule_changed = (
                schedule_type is not None or scheduled_at is not None or weekdays is not None
            )
            if job.status == "paused":
                new_status: ScheduledJobStatus = "paused"
                new_next_run = _compute_initial_next_run(new_type, new_ts, new_weekdays, now=now) if schedule_changed else job.next_run_at
                new_block_code = job.block_code
                new_block_reason = job.block_reason
                new_missed_reason = job.missed_reason
            elif job.status in {"blocked", "missed", "failed"}:
                if not schedule_changed and new_type == "once" and new_ts <= now:
                    raise ScheduledSendStateError(
                        "原定发送时间已过期，请设置新的未来时间后再保存",
                        code=ERR_SCHED_MISSED_EXPIRED,
                    )
                new_status = "pending"
                new_next_run = _compute_initial_next_run(new_type, new_ts, new_weekdays, now=now)
                new_block_code = None
                new_block_reason = ""
                new_missed_reason = ""
            else:
                new_status = "pending"
                new_next_run = _compute_initial_next_run(new_type, new_ts, new_weekdays, now=now)
                new_block_code = None
                new_block_reason = ""
                new_missed_reason = ""

            db.execute(
                """
                UPDATE scheduled_send_jobs
                SET display_name = ?,
                    schedule_type = ?,
                    scheduled_at = ?,
                    next_run_at = ?,
                    weekdays_json = ?,
                    segments_json = ?,
                    status = ?,
                    block_code = ?,
                    block_reason = ?,
                    missed_reason = ?,
                    updated_at = ?
                WHERE job_id = ? AND account = ?
                """,
                (
                    new_display,
                    new_type,
                    new_ts,
                    new_next_run,
                    json.dumps(list(new_weekdays)),
                    json.dumps([s.to_storage_dict() for s in new_segments], ensure_ascii=False),
                    new_status,
                    new_block_code,
                    new_block_reason,
                    new_missed_reason,
                    job.next_version(now),
                    job_id,
                    acct,
                ),
            )
            refreshed = db.execute(
                "SELECT * FROM scheduled_send_jobs WHERE job_id = ? AND account = ?",
                (job_id, acct),
            ).fetchone()
            assert refreshed is not None
            updated = _row_to_job(refreshed)

        self._notify_wakeup()
        return updated

    def pause_job(self, job_id: str, *, account: str, expected: JobVersion | None = None) -> ScheduledSendJob:
        acct = str(account or "").strip()
        if not is_valid_identifier(acct):
            raise NativeValidationError("无效的账号标识")
        now = float(self._wall_clock())
        with self._connection(write=True) as db:
            job = _job_for_change(db, job_id, acct, expected)
            if job.status == "needs_review" or job.needs_review:
                raise ScheduledSendStateError(
                    "待人工核实任务不可暂停，请先执行人工核销",
                    code=ERR_SCHED_NEEDS_REVIEW_LOCKED,
                )
            if job.status not in {"pending", "blocked", "missed"}:
                raise ScheduledSendStateError(f"当前状态 ({job.status}) 不可暂停")
            db.execute(
                """
                UPDATE scheduled_send_jobs
                SET status = 'paused', updated_at = ?
                WHERE job_id = ? AND account = ?
                """,
                (job.next_version(now), job_id, acct),
            )
            refreshed = db.execute(
                "SELECT * FROM scheduled_send_jobs WHERE job_id = ? AND account = ?",
                (job_id, acct),
            ).fetchone()
            assert refreshed is not None
            return _row_to_job(refreshed)

    def resume_job(
        self,
        job_id: str,
        *,
        account: str,
        scheduled_at: Optional[float] = None,
        expected: JobVersion | None = None,
    ) -> ScheduledSendJob:
        acct = str(account or "").strip()
        if not is_valid_identifier(acct):
            raise NativeValidationError("无效的账号标识")
        now = float(self._wall_clock())
        with self._connection(write=True) as db:
            job = _job_for_change(db, job_id, acct, expected)

            # HARD INVARIANT: NEVER auto-resend or resume a needs_review job
            if job.status == "needs_review" or job.needs_review:
                raise ScheduledSendStateError(
                    "该任务结果不确定（待人工核实），严禁自动恢复或重发，请先人工核销",
                    code=ERR_SCHED_NEEDS_REVIEW_LOCKED,
                )
            if job.status not in {"paused", "blocked", "missed"}:
                raise ScheduledSendStateError(f"当前状态 ({job.status}) 不可恢复")

            if job.has_failed_run_receipts:
                raise ScheduledSendStateError(
                    "上次未完整结束且已有分段回执，不能恢复整批排程",
                    code=ERR_SCHED_PARTIAL_BLOCKED,
                )

            new_scheduled_at = (
                _validate_timestamp(scheduled_at, field_name="scheduled_at")
                if scheduled_at is not None
                else job.scheduled_at
            )
            if scheduled_at is not None and new_scheduled_at <= now:
                raise NativeValidationError("改期时间必须晚于当前时间")

            if job.schedule_type == "once":
                candidate_ts = (
                    new_scheduled_at
                    if scheduled_at is not None
                    else (job.next_run_at if job.next_run_at is not None else job.scheduled_at)
                )
                if candidate_ts <= now:
                    raise ScheduledSendStateError(
                        "该单次定时任务的预定时间已过，不会自动补发；请指定新的发送时间或手动点击“立即补发”",
                        code=ERR_SCHED_MISSED_EXPIRED,
                    )
                next_run = candidate_ts
            else:
                next_run = _compute_initial_next_run(
                    job.schedule_type, new_scheduled_at, job.weekdays, now=now
                )
                if next_run <= now:
                    next_run = compute_next_occurrence(
                        job.schedule_type, new_scheduled_at, job.weekdays, after_ts=now
                    )
                    assert next_run is not None

            db.execute(
                """
                UPDATE scheduled_send_jobs
                SET status = 'pending',
                    scheduled_at = ?,
                    next_run_at = ?,
                    block_code = NULL,
                    block_reason = '',
                    missed_reason = '',
                    updated_at = ?
                WHERE job_id = ? AND account = ?
                """,
                (new_scheduled_at, next_run, job.next_version(now), job_id, acct),
            )
            refreshed = db.execute(
                "SELECT * FROM scheduled_send_jobs WHERE job_id = ? AND account = ?",
                (job_id, acct),
            ).fetchone()
            assert refreshed is not None
            updated = _row_to_job(refreshed)

        self._notify_wakeup()
        return updated

    async def run_now(
        self,
        job_id: str,
        *,
        account: str,
        resume_remaining: bool = False,
        expected: JobVersion | None = None,
        request_epoch: int | None = None,
    ) -> ScheduledSendJob:
        """Explicit user-initiated immediate send (e.g. manual send of a missed/blocked job)."""
        result = await self._execute_job(
            job_id,
            account,
            manual=True,
            resume_remaining=bool(resume_remaining),
            expected=expected,
            request_epoch=request_epoch,
        )
        assert result is not None
        return result

    def review_job(
        self,
        job_id: str,
        *,
        account: str,
        resolution: MessageReviewResolution,
        note: str = "",
        expected: JobVersion | None = None,
    ) -> ScheduledSendJob:
        """Manually resolve a needs_review job WITHOUT ever triggering a resend."""
        acct = str(account or "").strip()
        if not is_valid_identifier(acct):
            raise NativeValidationError("无效的账号标识")
        if resolution not in ("observed_sent", "confirmed_not_sent"):
            raise NativeValidationError("无效的核销结论，仅支持 observed_sent 或 confirmed_not_sent")
        clean_note = validate_review_note(note)
        now = float(self._wall_clock())

        with self._connection(write=True) as db:
            job = _job_for_change(db, job_id, acct, expected)
            if job.status != "needs_review" and not job.needs_review:
                raise ScheduledSendStateError("该任务当前不处于待人工核实状态")

            if job.last_intent_prefix:
                self._review_native_intent(job, resolution, clean_note)
            final_status: ScheduledJobStatus = (
                "completed" if resolution == "observed_sent" else "cancelled"
            )
            db.execute(
                """
                UPDATE scheduled_send_jobs
                SET status = ?,
                    needs_review = 0,
                    next_run_at = NULL,
                    review_resolution = ?,
                    review_note = ?,
                    reviewed_at = ?,
                    updated_at = ?
                WHERE job_id = ? AND account = ?
                """,
                (final_status, resolution, clean_note, now, now, job_id, acct),
            )
            refreshed = db.execute(
                "SELECT * FROM scheduled_send_jobs WHERE job_id = ? AND account = ?",
                (job_id, acct),
            ).fetchone()
            assert refreshed is not None
            return _row_to_job(refreshed)

    def _review_native_intent(self, job: ScheduledSendJob, resolution: MessageReviewResolution, note: str) -> None:
        # A crash can leave only the run prefix in SQLite. Only the first uncertain bubble may be reviewed.
        prefix = job.last_intent_prefix
        assert prefix
        base = f"{job.job_id}:r{job.run_count}"
        offset = 0
        if prefix != base:
            suffix = prefix.removeprefix(base + ":s")
            if not suffix.isdecimal() or not 0 < int(suffix) < len(job.segments):
                raise ScheduledSendStoreCorruptError("定时任务执行标识损坏")
            offset = int(suffix)
        service = self.send_service
        for index, segment in enumerate(job.segments[offset:]):
            entry = service.ledger.get_message_by_intent(job.account, f"{prefix}:{index}")
            if entry is None:
                break
            if (entry.recipient != job.username or
                    entry.content_sha256 != compute_native_content_sha256(segment.content, segment.to_native_action())):
                raise ScheduledSendStateError("原生操作与定时任务分段不匹配，不能核销")
            if entry.status in _CONFIRMED_SEGMENT_STATES:
                continue
            if entry.needs_review:
                service.review_operation(entry.operation_id, resolution=resolution, note=note)
            elif entry.status in ("reviewed_sent", "reviewed_not_sent"):
                # A prior review in the chat or an interrupted two-store write must agree.
                if entry.metadata.get("review_resolution") != resolution:
                    raise ScheduledSendStateError("原生操作已经核销，结论不一致，请核对")
            break

    def cancel_job(self, job_id: str, *, account: str, expected: JobVersion | None = None) -> ScheduledSendJob:
        acct = str(account or "").strip()
        if not is_valid_identifier(acct):
            raise NativeValidationError("无效的账号标识")
        now = float(self._wall_clock())
        with self._connection(write=True) as db:
            job = _job_for_change(db, job_id, acct, expected)
            if job.status == "running":
                raise ScheduledSendStateError("任务正在执行中，无法直接取消")
            if job.status == "needs_review" or job.needs_review:
                raise ScheduledSendStateError(
                    "待人工核实任务请先通过人工核销记录实际发送结果，避免遗漏核对",
                    code=ERR_SCHED_NEEDS_REVIEW_LOCKED,
                )
            if job.status in {"completed", "cancelled"}:
                return job

            db.execute(
                """
                UPDATE scheduled_send_jobs
                SET status = 'cancelled',
                    next_run_at = NULL,
                    updated_at = ?
                WHERE job_id = ? AND account = ?
                """,
                (now, job_id, acct),
            )
            refreshed = db.execute(
                "SELECT * FROM scheduled_send_jobs WHERE job_id = ? AND account = ?",
                (job_id, acct),
            ).fetchone()
            assert refreshed is not None
            return _row_to_job(refreshed)

    def delete_job(self, job_id: str, *, account: str, expected: JobVersion | None = None) -> bool:
        acct = str(account or "").strip()
        if not is_valid_identifier(acct):
            raise NativeValidationError("无效的账号标识")
        with self._connection(write=True) as db:
            job = _job_for_change(db, job_id, acct, expected)
            if job.status == "running":
                raise ScheduledSendStateError("正在执行的任务不能删除")
            if job.status == "needs_review" or job.needs_review:
                raise ScheduledSendStateError(
                    "待人工核实任务必须先完成人工核销，严禁直接删除",
                    code=ERR_SCHED_NEEDS_REVIEW_LOCKED,
                )
            if job.status not in {"completed", "cancelled", "failed"}:
                raise ScheduledSendStateError("请先取消排程再删除记录")
            db.execute("DELETE FROM scheduled_send_events WHERE job_id = ? AND account = ?", (job_id, acct))
            db.execute(
                "DELETE FROM scheduled_send_jobs WHERE job_id = ? AND account = ?",
                (job_id, acct),
            )
        return True

    # ------------------------------------------------------------------
    # Execution (Exclusively Through NativeSendService)
    # ------------------------------------------------------------------
    async def _execute_job(
        self,
        job_id: str,
        account: str,
        *,
        manual: bool,
        resume_remaining: bool,
        due: Optional[ScheduledSendJob] = None,
        expected: JobVersion | None = None,
        request_epoch: int | None = None,
    ) -> Optional[ScheduledSendJob]:
        acct = str(account or "").strip()
        if not is_valid_identifier(acct):
            raise NativeValidationError("无效的账号标识")

        with self._in_flight_lock:
            if job_id in self._in_flight_jobs:
                if due is not None:
                    return None
                raise ScheduledSendStateError("该定时任务已在执行中")
            self._in_flight_jobs.add(job_id)

        try:
            with self._connection(write=True) as db:
                now = float(self._wall_clock())
                row = db.execute(
                    "SELECT * FROM scheduled_send_jobs WHERE job_id = ? AND account = ?",
                    (job_id, acct),
                ).fetchone()
                if row is None:
                    if due is not None:
                        return None
                    raise ScheduledSendNotFoundError()
                job = _row_to_job(row)
                _check_version(job, expected)
                if expected is not None and job.status not in {"blocked", "missed"}:
                    raise ScheduledSendStateError("仅支持手动处理已阻塞或错过的排程")
                # Earlier jobs in this batch may have awaited while this one changed.
                if due is not None and (job != due or job.next_run_at is None
                                        or not 0 <= now - job.next_run_at <= self._missed_grace_s):
                    return None

                if job.status == "needs_review" or job.needs_review:
                    raise ScheduledSendStateError(
                        "该任务处于待人工核实状态，严禁自动或手动重发，请先人工核销",
                        code=ERR_SCHED_NEEDS_REVIEW_LOCKED,
                    )

                allowed_statuses = (
                    {"pending", "paused", "blocked", "missed"} if manual else {"pending"}
                )
                if job.status not in allowed_statuses:
                    raise ScheduledSendStateError(f"当前状态 ({job.status}) 不允许执行发送")

                start_index = 0
                prior_results: list[dict[str, Any]] = []
                if job.has_failed_run_receipts:
                    if not (manual and resume_remaining and job.status == "blocked" and job.last_sent_count < len(job.segments)):
                        raise ScheduledSendStateError(
                            "上次未完整结束且已有分段回执，禁止重新执行整批任务",
                            code=ERR_SCHED_PARTIAL_BLOCKED,
                        )
                    start_index = job.last_sent_count
                    prior_results = list(job.segment_results[:start_index])

                run_seq = job.run_count + 1
                intent_prefix = f"{job.job_id}:r{run_seq}"
                if start_index:
                    intent_prefix += f":s{start_index}"

                db.execute(
                    """
                    UPDATE scheduled_send_jobs
                    SET status = 'running',
                        run_count = ?,
                        last_run_at = ?,
                        last_intent_prefix = ?,
                        last_sent_count = ?,
                        segment_results_json = ?,
                        block_code = NULL,
                        block_reason = '',
                        missed_reason = '',
                        last_error_code = NULL,
                        last_error_detail = '',
                        updated_at = ?
                    WHERE job_id = ? AND account = ?
                    """,
                    (
                        run_seq,
                        now,
                        intent_prefix,
                        start_index,
                        json.dumps(prior_results, ensure_ascii=False),
                        now,
                        job.job_id,
                        acct,
                    ),
                )

            target_segments = job.segments[start_index:]
            sent_receipts: list[NativeSendReceipt] = []

            try:
                await self._dispatch_segments(
                    job=job,
                    target_segments=target_segments,
                    intent_prefix=intent_prefix,
                    confirmed=sent_receipts,
                    request_epoch=request_epoch,
                )
                if len(sent_receipts) != len(target_segments):
                    raise NativeSendUnknownError("分段回执不完整，请人工核对")
            except BaseException as exc:
                failed = self._finalize_failure(
                    job=job,
                    intent_prefix=intent_prefix,
                    start_index=start_index,
                    prior_results=prior_results,
                    partial_receipts=sent_receipts,
                    failed_index=start_index + len(sent_receipts),
                    exc=exc,
                )
                if not isinstance(exc, WeChatBridgeError):
                    raise
                return failed

            return self._finalize_success(
                job=job,
                start_index=start_index,
                prior_results=prior_results,
                sent_receipts=sent_receipts,
            )
        finally:
            with self._in_flight_lock:
                self._in_flight_jobs.discard(job_id)

    async def _dispatch_segments(
        self,
        *,
        job: ScheduledSendJob,
        target_segments: tuple[ScheduledSegment, ...],
        intent_prefix: str,
        confirmed: list[NativeSendReceipt],
        request_epoch: int | None,
    ) -> None:
        vault = get_credential_vault()
        epoch, denial = await asyncio.to_thread(vault.authorize_request)

        def verify_before_submit() -> None:
            # The exclusive queue may have waited through a lock, unlock or backend handoff.
            if (denial or self._stopping or (self._desktop_approved and not self._desktop_approved())
                    or (request_epoch is not None and request_epoch != epoch)
                    or not vault.request_epoch_is_current(epoch)):
                raise ScheduledSendStateError("应用锁或服务状态已变更，请核对后手动处理",
                                              code=denial or "WECHAT_SCHED_ACCESS_CHANGED")

        verify_before_submit()
        expected_account = await asyncio.to_thread(resolve_expected_native_account_id, job.account)
        if not expected_account:
            raise NativeIdentityError("无法确认定时任务的发送账号")
        svc = self.send_service

        def record(receipt: NativeSendReceipt, intent_id: str) -> None:
            if len(confirmed) >= len(target_segments):
                raise NativeSendUnknownError("分段回执未确认或与当前任务不匹配，请人工核对")
            validate_send_receipt(receipt, account=job.account, session=job.username,
                                  content=target_segments[len(confirmed)].content, intent_id=intent_id)
            if any(prev.operation_id == receipt.operation_id for prev in confirmed):
                raise NativeSendUnknownError("分段回执重复，请人工核对")
            confirmed.append(receipt)

        if len(target_segments) > 1:
            try:
                sequence: NativeSequenceReceipt = await svc.send_sequence(
                    account=job.account,
                    username=job.username,
                    segments=[seg.content for seg in target_segments],
                    intent_prefix=intent_prefix,
                    segment_actions=[seg.to_native_action() for seg in target_segments],
                    expected_native_account_id=expected_account,
                    verify_before_submit=verify_before_submit,
                )
            except BaseException as exc:
                for index, receipt in enumerate(getattr(exc, "sent_segments", ())):
                    record(receipt, f"{intent_prefix}:{index}")
                raise
            if (sequence.account != job.account or sequence.session != job.username
                    or sequence.total_segments != len(target_segments)
                    or len(sequence.sent_segments) > len(target_segments)):
                raise NativeSendUnknownError("连发回执与当前任务不匹配，请人工核对")
            for index, receipt in enumerate(sequence.sent_segments):
                record(receipt, f"{intent_prefix}:{index}")
            if (sequence.interrupted is True and sequence.completed is False and sequence.remaining_segments
                    and tuple(sequence.remaining_segments) == tuple(s.content for s in target_segments[len(confirmed):])):
                raise ScheduledSendStateError("连发已中断，剩余分段未发送", code="WECHAT_SCHED_INTERRUPTED")
            if sequence.completed is not True or sequence.interrupted is not False or sequence.remaining_segments:
                raise NativeSendUnknownError("连发结果不明确，请人工核对")
            return

        seg = target_segments[0]
        intent_id = f"{intent_prefix}:0"
        receipt = await svc.send_text(
            account=job.account, username=job.username, content=seg.content, intent_id=intent_id,
            action=seg.to_native_action(), expected_native_account_id=expected_account,
            verify_before_submit=verify_before_submit,
        )
        record(receipt, intent_id)

    def _finalize_success(
        self,
        *,
        job: ScheduledSendJob,
        start_index: int,
        prior_results: list[dict[str, Any]],
        sent_receipts: list[NativeSendReceipt],
    ) -> ScheduledSendJob:
        now = float(self._wall_clock())
        all_results = list(prior_results)
        for offset, receipt in enumerate(sent_receipts):
            all_results.append(_receipt_to_segment_result(start_index + offset, receipt))

        total_sent = len(all_results)
        if job.schedule_type == "once":
            final_status: ScheduledJobStatus = "completed"
            next_run: Optional[float] = None
        else:
            final_status = "pending"
            next_run = compute_next_occurrence(
                job.schedule_type, job.scheduled_at, job.weekdays, after_ts=now
            )

        with self._connection() as db:
            update = db.execute(
                """
                UPDATE scheduled_send_jobs
                SET status = ?,
                    needs_review = 0,
                    next_run_at = ?,
                    last_sent_count = ?,
                    segment_results_json = ?,
                    block_code = NULL,
                    block_reason = '',
                    missed_reason = '',
                    last_error_code = NULL,
                    last_error_detail = '',
                    updated_at = ?
                WHERE job_id = ? AND account = ? AND status = 'running' AND run_count = ?
                """,
                (
                    final_status,
                    next_run,
                    total_sent,
                    json.dumps(all_results, ensure_ascii=False),
                    now,
                    job.job_id,
                    job.account,
                    job.run_count + 1,
                ),
            )
            if update.rowcount != 1:
                raise ScheduledSendStateError("本次执行已失效，未覆盖现有回执")
            event_id = self._insert_event_in_tx(
                db,
                account=job.account,
                job_id=job.job_id,
                username=job.username,
                display_name=job.display_name,
                event_type="completed",
                status=final_status,
                error_code=None,
                reason=f"已完成发送 ({total_sent}/{len(job.segments)})",
                sent_count=total_sent,
                total_segments=len(job.segments),
                now=now,
            )
            row = db.execute(
                "SELECT * FROM scheduled_send_jobs WHERE job_id = ? AND account = ?",
                (job.job_id, job.account),
            ).fetchone()
            assert row is not None
            updated = _row_to_job(row)

        self._broadcast_event(event_id)
        self._notify_wakeup()
        return updated

    def _finalize_failure(
        self,
        *,
        job: ScheduledSendJob,
        intent_prefix: str,
        start_index: int,
        prior_results: list[dict[str, Any]],
        partial_receipts: list[NativeSendReceipt],
        failed_index: int,
        exc: BaseException,
    ) -> ScheduledSendJob:
        now = float(self._wall_clock())
        all_results = list(prior_results)
        for offset, receipt in enumerate(partial_receipts):
            all_results.append(_receipt_to_segment_result(start_index + offset, receipt))
        total_sent = len(all_results)

        raw_code = getattr(exc, "code", None)
        raw_detail = getattr(exc, "detail", None) or str(exc) or type(exc).__name__

        if _is_unknown_outcome_error(exc):
            new_status: ScheduledJobStatus = "needs_review"
            event_type: ScheduledEventType = "needs_review"
            needs_review_int = 1
            err_code = str(raw_code or ERR_NATIVE_SEND_UNKNOWN)
            err_detail = str(raw_detail)
            block_code = None
            block_reason = ""
            seg_fail_status = "outcome_unknown"
        elif isinstance(exc, _BLOCKED_EXCEPTION_TYPES):
            new_status = "blocked"
            event_type = "blocked"
            needs_review_int = 0
            err_code = str(raw_code or "WECHAT_NATIVE_UNAVAILABLE")
            err_detail = str(raw_detail)
            block_code = err_code
            block_reason = err_detail
            seg_fail_status = "blocked"
        elif isinstance(exc, (NativeSendRejectedError, NativeValidationError)):
            new_status = "failed"
            event_type = "failed"
            needs_review_int = 0
            err_code = str(raw_code or ERR_NATIVE_INVALID_REQUEST)
            err_detail = str(raw_detail)
            block_code = None
            block_reason = ""
            seg_fail_status = "rejected" if isinstance(exc, NativeSendRejectedError) else "failed"
        elif isinstance(exc, WeChatBridgeError):
            new_status = "blocked"
            event_type = "blocked"
            needs_review_int = 0
            err_code = str(raw_code or "WECHAT_BRIDGE_ERROR")
            err_detail = str(raw_detail)
            block_code = err_code
            block_reason = err_detail
            seg_fail_status = "blocked"
        else:
            # Unexpected non-bridge exception during send -> fail-closed as needs_review (NEVER auto-resend)
            new_status = "needs_review"
            event_type = "needs_review"
            needs_review_int = 1
            err_code = ERR_NATIVE_SEND_UNKNOWN
            err_detail = f"发送过程中发生未预期异常（{type(exc).__name__}），结果不确定且已禁止自动重发，请人工核对"
            block_code = None
            block_reason = ""
            seg_fail_status = "outcome_unknown"

        # Record failed segment and explicitly mark all remaining segments as aborted
        for idx in range(total_sent, len(job.segments)):
            if idx == failed_index:
                all_results.append(
                    {
                        "index": idx,
                        "intent_id": f"{intent_prefix}:{idx - start_index}",
                        "status": seg_fail_status,
                        "operation_id": None,
                        "confirmation": None,
                        "server_message_id": None,
                        "local_id": None,
                        "error_code": err_code,
                    }
                )
            else:
                all_results.append(
                    {
                        "index": idx,
                        "intent_id": f"{intent_prefix}:{idx - start_index}",
                        "status": "aborted",
                        "operation_id": None,
                        "confirmation": None,
                        "server_message_id": None,
                        "local_id": None,
                        "error_code": None,
                    }
                )

        with self._connection() as db:
            update = db.execute(
                """
                UPDATE scheduled_send_jobs
                SET status = ?,
                    needs_review = ?,
                    next_run_at = NULL,
                    last_sent_count = ?,
                    segment_results_json = ?,
                    block_code = ?,
                    block_reason = ?,
                    last_error_code = ?,
                    last_error_detail = ?,
                    updated_at = ?
                WHERE job_id = ? AND account = ? AND status = 'running' AND run_count = ?
                """,
                (
                    new_status,
                    needs_review_int,
                    total_sent,
                    json.dumps(all_results, ensure_ascii=False),
                    block_code,
                    block_reason,
                    err_code,
                    err_detail,
                    now,
                    job.job_id,
                    job.account,
                    job.run_count + 1,
                ),
            )
            if update.rowcount != 1:
                raise ScheduledSendStateError("本次执行已失效，未覆盖现有回执")
            event_id = self._insert_event_in_tx(
                db,
                account=job.account,
                job_id=job.job_id,
                username=job.username,
                display_name=job.display_name,
                event_type=event_type,
                status=new_status,
                error_code=err_code,
                reason=err_detail,
                sent_count=total_sent,
                total_segments=len(job.segments),
                now=now,
            )
            row = db.execute(
                "SELECT * FROM scheduled_send_jobs WHERE job_id = ? AND account = ?",
                (job.job_id, job.account),
            ).fetchone()
            assert row is not None
            updated = _row_to_job(row)

        self._broadcast_event(event_id)
        return updated

    # ------------------------------------------------------------------
    # Event Feed (Desktop Poll + SSE) & Diagnostics Summary
    # ------------------------------------------------------------------
    def list_events(
        self,
        *,
        account: Optional[str] = None,
        after_id: int = 0,
        types: Optional[tuple[ScheduledEventType, ...]] = None,
        unacknowledged_only: bool = False,
        limit: int = 100,
    ) -> tuple[list[ScheduledSendEvent], int]:
        bounded_limit = max(1, min(200, int(limit)))
        min_id = max(0, int(after_id))

        clauses = ["event_id > ?"]
        params: list[Any] = [min_id]
        if account is not None and account.strip():
            acct = account.strip()
            if not is_valid_identifier(acct):
                raise NativeValidationError("无效的账号标识")
            clauses.append("account = ?")
            params.append(acct)
        if types:
            placeholders = ",".join("?" for _ in types)
            clauses.append(f"event_type IN ({placeholders})")
            params.extend(types)
        if unacknowledged_only:
            clauses.append("acknowledged = 0")

        where_sql = " AND ".join(clauses)
        with self._connection() as db:
            max_row = db.execute(
                "SELECT COALESCE(MAX(event_id), 0) AS max_id FROM scheduled_send_events"
            ).fetchone()
            latest_id = int(max_row["max_id"]) if max_row is not None else 0
            rows = db.execute(
                f"""
                SELECT * FROM scheduled_send_events
                WHERE {where_sql}
                ORDER BY event_id ASC
                LIMIT ?
                """,
                [*params, bounded_limit],
            ).fetchall()
            events = [_row_to_event(row) for row in rows]
        return events, latest_id

    def pending_notifications(self, after_id: int = 0) -> list[dict[str, Any]]:
        # Superseded warnings must not reappear on reconnect, even if a later run blocked again.
        with self._connection() as db:
            rows = db.execute(
                """
                SELECT e.event_id, e.account, e.job_id, e.username, e.event_type
                FROM scheduled_send_events e JOIN scheduled_send_jobs j
                  ON j.job_id = e.job_id AND j.account = e.account AND j.username = e.username
                WHERE e.event_id > ? AND e.acknowledged = 0
                  AND e.event_type IN ('blocked', 'needs_review', 'missed', 'failed')
                  AND j.status = e.event_type
                  AND NOT EXISTS (SELECT 1 FROM scheduled_send_events newer
                                  WHERE newer.job_id = e.job_id AND newer.event_id > e.event_id)
                ORDER BY e.event_id LIMIT 100
                """, (after_id,),
            ).fetchall()
        return [{
            "id": row["event_id"], "account": row["account"], "kind": "notification",
            "unique_key": f"schedule:{row['job_id']}:{row['event_id']}",
            "body": {"stage": row["event_type"], "target": {
                "account": row["account"], "username": row["username"], "scheduled_job_id": row["job_id"],
            }},
        } for row in rows]

    def acknowledge_notification(self, event_id: int, account: str, unique_key: str) -> None:
        with self._connection(write=True) as db:
            updated = db.execute(
                """
                UPDATE scheduled_send_events AS e SET acknowledged = 1
                WHERE event_id = ? AND account = ? AND 'schedule:' || job_id || ':' || event_id = ?
                  AND event_type IN ('blocked', 'needs_review', 'missed', 'failed')
                  AND (acknowledged = 1 OR (
                       EXISTS (SELECT 1 FROM scheduled_send_jobs j
                               WHERE j.job_id = e.job_id AND j.account = e.account AND j.username = e.username
                                 AND j.status = e.event_type)
                       AND NOT EXISTS (SELECT 1 FROM scheduled_send_events newer
                                       WHERE newer.job_id = e.job_id AND newer.event_id > e.event_id)))
                """, (event_id, account, unique_key),
            )
            if updated.rowcount != 1:
                raise ScheduledSendStateError("排程通知已失效或确认信息不匹配", code="WECHAT_SCHED_ACK_CONFLICT")

    def wait_for_events(self, current_seq: int, *, timeout_s: float = 15.0) -> int:
        with self._event_cond:
            if self._event_seq > current_seq:
                return self._event_seq
            self._event_cond.wait(timeout=max(0.05, float(timeout_s)))
            return self._event_seq

    def diagnostics_summary(self) -> dict[str, Any]:
        """Return strictly redacted aggregate counts & codes (ZERO PII / ZERO text)."""
        counts: dict[str, int] = {st: 0 for st in SCHEDULED_JOB_STATUSES}
        recent_error_codes: dict[str, int] = {}
        with self._connection() as db:
            for row in db.execute(
                "SELECT status, COUNT(*) AS cnt FROM scheduled_send_jobs GROUP BY status"
            ).fetchall():
                st = str(row["status"])
                if st in counts:
                    counts[st] = int(row["cnt"])
            for row in db.execute(
                """
                SELECT error_code, COUNT(*) AS cnt
                FROM scheduled_send_events
                WHERE error_code IS NOT NULL AND error_code != ''
                GROUP BY error_code
                ORDER BY cnt DESC
                LIMIT 20
                """
            ).fetchall():
                code = str(row["error_code"])
                recent_error_codes[code] = int(row["cnt"])
        return {
            "total_jobs": sum(counts.values()),
            "counts_by_status": counts,
            "needs_review_count": counts["needs_review"],
            "blocked_count": counts["blocked"],
            "missed_count": counts["missed"],
            "recent_error_codes": recent_error_codes,
        }


__all__ = [
    "DEFAULT_MISSED_GRACE_S",
    "DEFAULT_POLL_INTERVAL_S",
    "ERR_SCHED_INVALID_STATE",
    "ERR_SCHED_MISSED_EXPIRED",
    "ERR_SCHED_NEEDS_REVIEW_LOCKED",
    "ERR_SCHED_NOT_FOUND",
    "ERR_SCHED_PARTIAL_BLOCKED",
    "ERR_SCHED_STORE_CORRUPT",
    "MAX_SEGMENTS_PER_JOB",
    "SCHEDULED_EVENT_TYPES",
    "SCHEDULED_JOB_STATUSES",
    "SCHEDULE_TYPES",
    "ScheduledEventType",
    "ScheduledJobStatus",
    "ScheduledSegment",
    "ScheduledSendError",
    "ScheduledSendEvent",
    "ScheduledSendJob",
    "ScheduledSendNotFoundError",
    "ScheduledSendService",
    "ScheduledSendStateError",
    "ScheduledSendStoreCorruptError",
    "ScheduleType",
    "compute_next_occurrence",
]
