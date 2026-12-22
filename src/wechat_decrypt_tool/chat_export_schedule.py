"""Desktop-runtime scheduled incremental chat export service (Roadmap Item 18).

Safety invariants:
- Requires an already-verified manual native-folder incremental export baseline before
  creating a plan or changing scope/target.
- Always stores fixed confirmed conversation IDs (``scope="selected"``); NEVER
  re-expands a WeChat contact label automatically.
- Local background folder restrictions only: no remote media download, no voice
  transcription, no image key memory scan, no encryption, no automatic baseline reset,
  and no OS background service.
- Rechecks desktop lock approval, credential vault authorization epoch, account, source,
  eligible fixed conversation IDs, target directory identity, and baseline SHA-256
  before every due run.
- Reserves ONE durable run uniquely keyed by ``(plan_id, scheduled_local_slot)`` BEFORE
  calling ``CHAT_EXPORT_MANAGER.create_job(..., background=True, output_mode="folder")``,
  recording ``plan_revision`` and sharing ``run_key`` with the export queue journal.
- Startup/restart reconciles unfinished reservations + queue jobs + ``verify_native_receipt``
  before admitting any new write. Missed slots require explicit user decision (run now
  or skip), never automatic catch-up.
- Locked or closed app writes nothing.
- Never advances ``last_verified_baseline_sha256`` on queued, failed, or uncertain runs,
  and blocks further scheduled writes to an unresolved uncertain target until reconciled.
"""
from __future__ import annotations

import asyncio
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, time as dt_time, timedelta
import json
import os
from pathlib import Path
import re
import sqlite3
import threading
import time
from typing import Any, Callable, Iterator, Literal, Optional
import uuid

from .app_paths import get_output_dir
from .chat_export_formats import validate_chat_export_format
from .chat_export_layout import DIRECTORY_LAYOUTS
from .chat_export_queue import ChatExportQueueConflict, is_sha256
from .chat_export_service import (
    CHAT_EXPORT_MANAGER,
    ChatExportManager,
    _normalize_render_type_key,
    _resolve_effective_media_kinds,
    build_chat_export_targets_preview,
)
from .chat_incremental_export import (
    ChatIncrementalError,
    build_config as build_incremental_config,
    prepare_folder_context,
)
from .chat_native_folder_commit import (
    _baseline_sha,
    _directory_identity,
    _read_baseline,
    _target,
    _valid_identity,
    verify_native_baseline,
    verify_native_receipt,
)
from .credential_vault import get_credential_vault
from .logging_config import get_logger
from .snapshot_registry import SnapshotRegistryError, account_work
from .sqlite_diagnostics import open_sqlite_readonly

logger = get_logger(__name__)

_TIME_RE = re.compile(r"^(?P<hour>[01]\d|2[0-3]):(?P<minute>[0-5]\d)$")
_SLOT_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$")

RunStatus = Literal[
    "reserved",
    "queued",
    "running",
    "verified_change",
    "unchanged",
    "missed",
    "failed",
    "uncertain",
]

PUBLIC_RUN_STATUSES: frozenset[str] = frozenset({
    "queued",
    "running",
    "verified_change",
    "unchanged",
    "missed",
    "failed",
    "uncertain",
})
ALL_RUN_STATUSES: frozenset[str] = PUBLIC_RUN_STATUSES | {"reserved"}
ACTIVE_RUN_STATUSES: frozenset[str] = frozenset({"reserved", "queued", "running"})

DEFAULT_DUE_GRACE_SECONDS = 60.0
DEFAULT_POLL_INTERVAL_SECONDS = 2.0


class ChatExportScheduleError(RuntimeError):
    """Structured error for scheduled incremental chat export operations."""

    def __init__(self, code: str, status_code: int, message: str) -> None:
        super().__init__(message)
        self.code = str(code or "schedule_error")
        self.status_code = int(status_code)
        self.message = str(message)

    def to_http_detail(self) -> dict[str, str]:
        return {"code": self.code, "message": self.message}


_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS export_schedule_plans (
    plan_id TEXT PRIMARY KEY,
    revision INTEGER NOT NULL,
    account TEXT NOT NULL,
    source TEXT NOT NULL,
    scope TEXT NOT NULL,
    usernames_json TEXT NOT NULL,
    options_json TEXT NOT NULL,
    target_binding_json TEXT NOT NULL,
    last_verified_baseline_sha256 TEXT NOT NULL,
    schedule_time TEXT NOT NULL,
    enabled INTEGER NOT NULL,
    last_evaluated_wall_ts REAL NOT NULL,
    last_evaluated_slot TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_export_sched_plans_account
    ON export_schedule_plans(account, enabled);

CREATE TABLE IF NOT EXISTS export_schedule_runs (
    run_id TEXT PRIMARY KEY,
    run_key TEXT NOT NULL UNIQUE,
    plan_id TEXT NOT NULL,
    plan_revision INTEGER NOT NULL,
    account TEXT NOT NULL,
    scheduled_local_slot TEXT NOT NULL,
    scheduled_at REAL NOT NULL,
    status TEXT NOT NULL,
    job_id TEXT,
    expected_baseline_sha256 TEXT NOT NULL,
    result_baseline_sha256 TEXT,
    target_binding_json TEXT NOT NULL,
    missed_resolution TEXT,
    error_code TEXT,
    error_message TEXT NOT NULL DEFAULT '',
    reconcile_note TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    started_at REAL,
    finished_at REAL,
    updated_at REAL NOT NULL,
    UNIQUE(plan_id, scheduled_local_slot)
);

CREATE INDEX IF NOT EXISTS idx_export_sched_runs_plan
    ON export_schedule_runs(plan_id, scheduled_at DESC);
CREATE INDEX IF NOT EXISTS idx_export_sched_runs_status
    ON export_schedule_runs(status, account);
"""


def _parse_hhmm(value: str) -> tuple[int, int, str]:
    text = str(value or "").strip()
    match = _TIME_RE.fullmatch(text)
    if not match:
        raise ChatExportScheduleError(
            "invalid_schedule_time",
            400,
            "定时时间格式无效，请使用 24 小时制 HH:MM（例如 09:30）。",
        )
    hour = int(match.group("hour"))
    minute = int(match.group("minute"))
    return hour, minute, f"{hour:02d}:{minute:02d}"


def _normalize_path_key(raw: str) -> str:
    try:
        return os.path.normcase(os.path.normpath(str(Path(raw))))
    except Exception:
        return str(raw or "").strip().lower()


def _parse_json_field(raw: Any, *, field_name: str, expected_type: type) -> Any:
    if not isinstance(raw, str):
        raise ChatExportScheduleError(
            "schedule_store_corrupt",
            500,
            f"定时导出存储字段 {field_name} 类型损坏。",
        )
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ChatExportScheduleError(
            "schedule_store_corrupt",
            500,
            f"定时导出存储字段 {field_name} JSON 损坏。",
        ) from exc
    if not isinstance(data, expected_type):
        raise ChatExportScheduleError(
            "schedule_store_corrupt",
            500,
            f"定时导出存储字段 {field_name} 结构无效。",
        )
    return data


def _validate_target_binding(binding: Any) -> dict[str, Any]:
    if not isinstance(binding, dict):
        raise ChatExportScheduleError("schedule_store_corrupt", 500, "定时导出目录绑定记录损坏。")
    selected = binding.get("selected")
    target = binding.get("target")
    selected_id = binding.get("selectedIdentity")
    target_id = binding.get("targetIdentity")
    if (
        not isinstance(selected, str) or not selected.strip()
        or not isinstance(target, str) or not target.strip()
        or not _valid_identity(selected_id)
        or not _valid_identity(target_id)
    ):
        raise ChatExportScheduleError("schedule_store_corrupt", 500, "定时导出目录身份记录损坏。")
    return {
        "selected": selected,
        "target": target,
        "selectedIdentity": list(selected_id),
        "targetIdentity": list(target_id),
    }


@dataclass(frozen=True)
class ExportSchedulePlan:
    plan_id: str
    revision: int
    account: str
    source: str
    scope: str
    usernames: tuple[str, ...]
    options: dict[str, Any]
    target_binding: dict[str, Any]
    last_verified_baseline_sha256: str
    schedule_time: str
    enabled: bool
    last_evaluated_wall_ts: float
    last_evaluated_slot: str
    created_at: float
    updated_at: float

    @property
    def include_hidden(self) -> bool:
        return bool(self.options.get("includeHidden", True))

    @property
    def include_official(self) -> bool:
        return bool(self.options.get("includeOfficial", False))

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> "ExportSchedulePlan":
        plan_id = row["plan_id"]
        revision = row["revision"]
        account = row["account"]
        source = row["source"]
        scope = row["scope"]
        baseline_sha = row["last_verified_baseline_sha256"]
        schedule_time = row["schedule_time"]
        enabled = row["enabled"]
        if (
            not isinstance(plan_id, str) or not plan_id.strip()
            or type(revision) is not int or revision < 1
            or not isinstance(account, str) or not account.strip()
            or source != "decrypted"
            or scope != "selected"
            or not is_sha256(baseline_sha)
            or enabled not in (0, 1)
        ):
            raise ChatExportScheduleError("schedule_store_corrupt", 500, "定时导出计划主记录已损坏。")
        _parse_hhmm(schedule_time)
        usernames_raw = _parse_json_field(row["usernames_json"], field_name="usernames_json", expected_type=list)
        if not usernames_raw or any(not isinstance(u, str) or not u.strip() for u in usernames_raw):
            raise ChatExportScheduleError("schedule_store_corrupt", 500, "定时导出计划会话名单已损坏。")
        options = _parse_json_field(row["options_json"], field_name="options_json", expected_type=dict)
        binding = _validate_target_binding(
            _parse_json_field(row["target_binding_json"], field_name="target_binding_json", expected_type=dict)
        )
        return cls(
            plan_id=plan_id,
            revision=revision,
            account=account,
            source=source,
            scope=scope,
            usernames=tuple(usernames_raw),
            options=options,
            target_binding=binding,
            last_verified_baseline_sha256=baseline_sha,
            schedule_time=schedule_time,
            enabled=bool(enabled),
            last_evaluated_wall_ts=float(row["last_evaluated_wall_ts"]),
            last_evaluated_slot=str(row["last_evaluated_slot"] or ""),
            created_at=float(row["created_at"]),
            updated_at=float(row["updated_at"]),
        )

    def to_public_dict(
        self,
        *,
        next_due_slot: Optional[str] = None,
        next_due_at: Optional[float] = None,
        last_run: Optional[dict[str, Any]] = None,
        has_uncertain_target: bool = False,
        uncertain_run_id: Optional[str] = None,
        pending_missed_count: int = 0,
        recent_runs: Optional[list[dict[str, Any]]] = None,
    ) -> dict[str, Any]:
        return {
            "planId": self.plan_id,
            "revision": self.revision,
            "account": self.account,
            "source": self.source,
            "scope": self.scope,
            "usernames": list(self.usernames),
            "conversationCount": len(self.usernames),
            "options": dict(self.options),
            "targetPath": self.target_binding["target"],
            "selectedDir": self.target_binding["selected"],
            "targetIdentity": list(self.target_binding["targetIdentity"]),
            "lastVerifiedBaselineSha256": self.last_verified_baseline_sha256,
            "scheduleTime": self.schedule_time,
            "enabled": self.enabled,
            "nextDueSlot": next_due_slot,
            "nextDueAt": next_due_at,
            "lastRun": last_run,
            "hasUncertainTarget": bool(has_uncertain_target),
            "uncertainRunId": uncertain_run_id,
            "pendingMissedCount": int(pending_missed_count),
            "recentRuns": recent_runs if recent_runs is not None else [],
            "createdAt": self.created_at,
            "updatedAt": self.updated_at,
        }


@dataclass(frozen=True)
class ExportScheduleRun:
    run_id: str
    run_key: str
    plan_id: str
    plan_revision: int
    account: str
    scheduled_local_slot: str
    scheduled_at: float
    status: RunStatus
    job_id: Optional[str]
    expected_baseline_sha256: str
    result_baseline_sha256: Optional[str]
    target_binding: dict[str, Any]
    missed_resolution: Optional[str]
    error_code: Optional[str]
    error_message: str
    reconcile_note: str
    created_at: float
    started_at: Optional[float]
    finished_at: Optional[float]
    updated_at: float

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> "ExportScheduleRun":
        status = row["status"]
        if status not in ALL_RUN_STATUSES:
            raise ChatExportScheduleError("schedule_store_corrupt", 500, f"定时导出运行状态损坏：{status!r}")
        expected_sha = row["expected_baseline_sha256"]
        result_sha = row["result_baseline_sha256"]
        if not is_sha256(expected_sha) or (result_sha is not None and not is_sha256(result_sha)):
            raise ChatExportScheduleError("schedule_store_corrupt", 500, "定时导出运行记录基线摘要损坏。")
        binding = _validate_target_binding(
            _parse_json_field(row["target_binding_json"], field_name="target_binding_json", expected_type=dict)
        )
        return cls(
            run_id=str(row["run_id"]),
            run_key=str(row["run_key"]),
            plan_id=str(row["plan_id"]),
            plan_revision=int(row["plan_revision"]),
            account=str(row["account"]),
            scheduled_local_slot=str(row["scheduled_local_slot"]),
            scheduled_at=float(row["scheduled_at"]),
            status=status,
            job_id=str(row["job_id"]) if row["job_id"] else None,
            expected_baseline_sha256=expected_sha,
            result_baseline_sha256=result_sha,
            target_binding=binding,
            missed_resolution=str(row["missed_resolution"]) if row["missed_resolution"] else None,
            error_code=str(row["error_code"]) if row["error_code"] else None,
            error_message=str(row["error_message"] or ""),
            reconcile_note=str(row["reconcile_note"] or ""),
            created_at=float(row["created_at"]),
            started_at=float(row["started_at"]) if row["started_at"] is not None else None,
            finished_at=float(row["finished_at"]) if row["finished_at"] is not None else None,
            updated_at=float(row["updated_at"]),
        )

    def to_public_dict(self) -> dict[str, Any]:
        public_status = "queued" if self.status == "reserved" else self.status
        return {
            "runId": self.run_id,
            "runKey": self.run_key,
            "planId": self.plan_id,
            "planRevision": self.plan_revision,
            "account": self.account,
            "scheduledLocalSlot": self.scheduled_local_slot,
            "scheduledAt": self.scheduled_at,
            "status": public_status,
            "jobId": self.job_id,
            "expectedBaselineSha256": self.expected_baseline_sha256,
            "resultBaselineSha256": self.result_baseline_sha256,
            "targetPath": self.target_binding["target"],
            "missedResolution": self.missed_resolution,
            "needsDecision": self.status == "missed" and self.missed_resolution is None,
            "needsReconcile": self.status == "uncertain",
            "errorCode": self.error_code,
            "errorMessage": self.error_message,
            "reconcileNote": self.reconcile_note,
            "createdAt": self.created_at,
            "startedAt": self.started_at,
            "finishedAt": self.finished_at,
            "updatedAt": self.updated_at,
        }


class ChatExportScheduleService:
    """Durable desktop-only scheduler for verified native-folder incremental exports."""

    def __init__(
        self,
        *,
        export_manager: Optional[ChatExportManager] = None,
        db_path: Optional[Path] = None,
        clock: Callable[[], float] = time.time,
        local_dt_fn: Optional[Callable[[float], datetime]] = None,
        desktop_approved: Callable[[], bool] = lambda: True,
        due_grace_seconds: float = DEFAULT_DUE_GRACE_SECONDS,
        poll_interval_seconds: float = DEFAULT_POLL_INTERVAL_SECONDS,
    ) -> None:
        self._export_manager = export_manager or CHAT_EXPORT_MANAGER
        self._explicit_db_path = Path(db_path) if db_path is not None else None
        self._clock = clock
        self._local_dt_fn = local_dt_fn or (lambda ts: datetime.fromtimestamp(ts).astimezone())
        self._desktop_approved = desktop_approved
        self._due_grace_seconds = max(1.0, float(due_grace_seconds))
        self._poll_interval_seconds = max(0.05, float(poll_interval_seconds))
        self._lock = threading.RLock()
        self._accepting = False
        self._stopped = False
        self._startup_reconciled = False
        self._started_at: Optional[float] = None
        self._poll_task: Optional[asyncio.Task[None]] = None
        self._stop_event: Optional[asyncio.Event] = None
        # In-memory memory of slots that became due while locked (no disk writes while locked).
        self._locked_missed_slots: set[tuple[str, str]] = set()

    def _db_path(self) -> Path:
        if self._explicit_db_path is not None:
            return self._explicit_db_path
        return get_output_dir() / "exports" / ".chat-export-schedules.sqlite3"

    def _db_exists(self) -> bool:
        return self._db_path().is_file()

    @contextmanager
    def _connect(self, *, create: bool = True) -> Iterator[sqlite3.Connection]:
        path = self._db_path()
        if create:
            path.parent.mkdir(parents=True, exist_ok=True)
        try:
            conn = sqlite3.connect(str(path), timeout=10.0)
            conn.row_factory = sqlite3.Row
            if create:
                conn.execute("PRAGMA journal_mode=WAL")
                conn.execute("PRAGMA synchronous=FULL")
                conn.executescript(_SCHEMA_SQL)
                conn.commit()
            else:
                # Verify schema integrity on existing database.
                check = conn.execute("PRAGMA quick_check").fetchone()
                if not check or str(check[0]).lower() != "ok":
                    raise ChatExportScheduleError(
                        "schedule_store_corrupt",
                        500,
                        "定时增量导出数据库损坏，无法安全读取。",
                    )
        except ChatExportScheduleError:
            raise
        except sqlite3.Error as exc:
            raise ChatExportScheduleError(
                "schedule_store_corrupt",
                500,
                f"无法打开或读取定时增量导出数据库：{exc}",
            ) from exc
        try:
            yield conn
        finally:
            conn.close()

    def _local_dt(self, ts: float) -> datetime:
        return self._local_dt_fn(float(ts))

    def _slot_timestamp(self, day: date, hour: int, minute: int, tzinfo: Any) -> tuple[str, float]:
        dt = datetime(day.year, day.month, day.day, hour, minute, 0, tzinfo=tzinfo)
        slot_key = f"{day.year:04d}-{day.month:02d}-{day.day:02d}T{hour:02d}:{minute:02d}"
        return slot_key, dt.timestamp()

    def _occurrences_between(
        self,
        schedule_time: str,
        *,
        after_ts: float,
        up_to_ts: float,
    ) -> list[tuple[str, float]]:
        if up_to_ts <= after_ts:
            return []
        hour, minute, _ = _parse_hhmm(schedule_time)
        start_dt = self._local_dt(after_ts)
        end_dt = self._local_dt(up_to_ts)
        tzinfo = end_dt.tzinfo
        cur_day = start_dt.date() - timedelta(days=1)
        last_day = end_dt.date() + timedelta(days=1)
        results: list[tuple[str, float]] = []
        while cur_day <= last_day:
            slot_key, slot_ts = self._slot_timestamp(cur_day, hour, minute, tzinfo)
            if after_ts < slot_ts <= up_to_ts:
                results.append((slot_key, slot_ts))
            cur_day += timedelta(days=1)
        results.sort(key=lambda item: item[1])
        return results

    def _compute_next_due(
        self,
        plan: ExportSchedulePlan,
        *,
        now_ts: float,
        existing_slots: set[str],
    ) -> tuple[Optional[str], Optional[float]]:
        if not plan.enabled:
            return None, None
        hour, minute, _ = _parse_hhmm(plan.schedule_time)
        now_dt = self._local_dt(now_ts)
        tzinfo = now_dt.tzinfo
        for delta_days in range(0, 4):
            day = now_dt.date() + timedelta(days=delta_days)
            slot_key, slot_ts = self._slot_timestamp(day, hour, minute, tzinfo)
            if slot_key in existing_slots:
                continue
            if slot_ts >= now_ts - 1e-6:
                return slot_key, slot_ts
        return None, None

    def _is_authorized_for_background(self) -> tuple[bool, Optional[int], Optional[str]]:
        if not self._desktop_approved():
            return False, None, "APP_LOCK_STARTUP_PENDING"
        epoch, err = get_credential_vault().authorize_request()
        if err is not None:
            return False, None, err
        return True, epoch, None

    def _record_locked_due_slots_in_memory(self) -> None:
        """Observe due slots while locked strictly in memory (zero disk writes)."""
        if not self._db_exists():
            return
        now_ts = self._clock()
        try:
            conn = open_sqlite_readonly(self._db_path())
            conn.row_factory = sqlite3.Row
        except sqlite3.Error:
            return
        try:
            rows = conn.execute(
                "SELECT plan_id, schedule_time, last_evaluated_wall_ts FROM export_schedule_plans WHERE enabled = 1"
            ).fetchall()
            for row in rows:
                try:
                    due = self._occurrences_between(
                        str(row["schedule_time"]),
                        after_ts=float(row["last_evaluated_wall_ts"]),
                        up_to_ts=now_ts,
                    )
                    for slot_key, _slot_ts in due:
                        self._locked_missed_slots.add((str(row["plan_id"]), slot_key))
                except Exception:
                    continue
        except sqlite3.Error:
            return
        finally:
            conn.close()

    def _validate_and_build_plan_spec(
        self,
        *,
        account: str,
        output_dir: str,
        folder_name: Optional[str],
        usernames: list[str],
        export_format: str,
        start_time: Optional[int],
        end_time: Optional[int],
        include_hidden: bool,
        include_official: bool,
        include_media: bool,
        media_kinds: list[str],
        message_types: list[str],
        html_page_size: int,
        privacy_mode: bool,
        directory_layout: Optional[str],
        download_remote_media: bool = False,
        transcribe_voice: bool = False,
        allow_process_key_extract: bool = False,
        encrypt: bool = False,
        reset_baseline: bool = False,
        source: str = "decrypted",
        scope: str = "selected",
        source_export_id: Optional[str] = None,
    ) -> dict[str, Any]:
        if source not in {"decrypted", "auto"}:
            raise ChatExportScheduleError("invalid_source", 400, "定时增量导出仅支持已解密本地数据源（decrypted）。")
        if scope != "selected":
            raise ChatExportScheduleError(
                "invalid_scope",
                400,
                "定时增量导出必须固定已确认的会话名单（scope=selected），不支持全部范围或自动展开标签。",
            )
        if download_remote_media or transcribe_voice or allow_process_key_extract or encrypt or reset_baseline:
            raise ChatExportScheduleError(
                "unsupported_schedule_options",
                400,
                "定时增量导出仅遵守本地后台目录规则：不支持远程媒体下载、语音转写、图片密钥扫描、加密或自动重置基线。",
            )
        if directory_layout is not None and directory_layout not in DIRECTORY_LAYOUTS:
            raise ChatExportScheduleError("invalid_layout", 400, "未知的目录布局。")
        try:
            validate_chat_export_format(
                export_format,
                "folder",
                allow_process_key_extract=False,
                directory_layout=directory_layout,
            )
        except ValueError as exc:
            raise ChatExportScheduleError("invalid_format", 400, str(exc)) from exc

        cleaned_usernames = list(
            dict.fromkeys(str(u or "").strip() for u in (usernames or []) if str(u or "").strip())
        )
        if not cleaned_usernames:
            raise ChatExportScheduleError(
                "empty_schedule_selection",
                400,
                "定时增量导出必须包含至少一个已确认会话。",
            )

        try:
            account_dir = self._export_manager._queue_account(account)
        except ValueError as exc:
            raise ChatExportScheduleError("invalid_account", 400, str(exc)) from exc

        with account_work(account_dir):
            targets_preview = build_chat_export_targets_preview(
                account_dir=account_dir,
                source="decrypted",
                include_hidden=bool(include_hidden),
                include_official=bool(include_official),
            )
        valid_targets = {
            str(item["username"])
            for item in (targets_preview.get("targets") or [])
            if item.get("username")
        }
        ineligible = [u for u in cleaned_usernames if u not in valid_targets]
        if ineligible:
            raise ChatExportScheduleError(
                "ineligible_schedule_targets",
                409,
                "定时计划包含当前账号不存在或不可导出的会话，请重新预览会话名单。",
            )

        clean_output_dir = str(output_dir or "").strip()
        if not clean_output_dir:
            raise ChatExportScheduleError(
                "missing_output_dir",
                400,
                "定时增量导出必须绑定已验证的本地目录路径。",
            )

        normalized_message_types = list(
            dict.fromkeys(str(v or "").strip() for v in (message_types or []) if str(v or "").strip())
        )
        normalized_want = {
            key
            for value in normalized_message_types
            if (key := _normalize_render_type_key(value))
        }
        effective_include_media, effective_media_kinds = _resolve_effective_media_kinds(
            include_media=bool(include_media),
            media_kinds=list(media_kinds or []),
            selected_render_types=normalized_want or None,
            privacy_mode=bool(privacy_mode),
        )
        page_size = max(0, int(html_page_size if html_page_size is not None else 1000))
        inc_config = build_incremental_config(
            export_format=str(export_format),
            start_time=int(start_time) if start_time else None,
            end_time=int(end_time) if end_time else None,
            message_types=sorted(normalized_want),
            include_media=effective_include_media,
            media_kinds=list(effective_media_kinds),
            download_remote_media=False,
            html_page_size=page_size,
            privacy_mode=bool(privacy_mode),
            transcribe_voice=False,
            directory_layout=directory_layout,
        )

        try:
            folder_ctx = prepare_folder_context(
                account=account_dir.name,
                exports_root=Path(clean_output_dir).expanduser(),
                requested_folder_name=str(folder_name or ""),
                config=inc_config,
                privacy_mode=bool(privacy_mode),
                desktop_output=True,
                supplied_baseline={},
                missing_files=[],
                reset_baseline=False,
            )
        except (ChatIncrementalError, ChatExportQueueConflict, SnapshotRegistryError, ValueError, OSError) as exc:
            raise ChatExportScheduleError(
                "schedule_baseline_unverified",
                409,
                f"无法验证增量导出基线：{exc}",
            ) from exc

        if not folder_ctx.old_state or folder_ctx.native_target is None or not folder_ctx.native_target.get("previousBaselineSha256"):
            raise ChatExportScheduleError(
                "schedule_baseline_required",
                409,
                "创建定时增量导出前，必须先完成一次手动本地增量导出并生成已验证基线。",
            )

        try:
            verified = verify_native_baseline(
                folder_ctx.native_target,
                expected_sha256=folder_ctx.native_target["previousBaselineSha256"],
            )
        except (ChatExportQueueConflict, SnapshotRegistryError, ValueError, OSError) as exc:
            raise ChatExportScheduleError(
                "schedule_baseline_unverified",
                409,
                f"增量目录基线或受管理文件未通过完整性校验：{exc}",
            ) from exc

        if source_export_id:
            source_job = self._export_manager.get_job(str(source_export_id).strip(), account=account_dir.name)
            if source_job is None or source_job.account != account_dir.name or source_job.status != "done":
                raise ChatExportScheduleError(
                    "schedule_source_job_unverified",
                    409,
                    "指定的手动增量导出任务不存在或尚未完成，无法作为定时基线。",
                )
            if source_job.native_target is not None and source_job.native_receipt is not None:
                try:
                    verified_path = verify_native_receipt(source_job.native_target, source_job.native_receipt)
                except (ChatExportQueueConflict, SnapshotRegistryError, ValueError, OSError) as exc:
                    raise ChatExportScheduleError(
                        "schedule_receipt_unverified",
                        409,
                        f"手动增量导出的提交回执未通过验证：{exc}",
                    ) from exc
                if _normalize_path_key(str(verified_path)) != _normalize_path_key(verified["target"]):
                    raise ChatExportScheduleError(
                        "schedule_target_mismatch",
                        409,
                        "定时目标目录与已验证的手动导出目录不一致。",
                    )

        resolved_layout = folder_ctx.config.get("directoryLayout")
        options = {
            "format": str(export_format),
            "startTime": int(start_time) if start_time else None,
            "endTime": int(end_time) if end_time else None,
            "includeHidden": bool(include_hidden),
            "includeOfficial": bool(include_official),
            "includeMedia": bool(effective_include_media),
            "mediaKinds": list(effective_media_kinds),
            "messageTypes": normalized_message_types,
            "htmlPageSize": page_size,
            "privacyMode": bool(privacy_mode),
            "folderName": folder_ctx.folder_name,
            "outputMode": "folder",
            **({"directoryLayout": resolved_layout} if resolved_layout is not None else {}),
        }
        target_binding = {
            "selected": verified["selected"],
            "target": verified["target"],
            "selectedIdentity": verified["selectedIdentity"],
            "targetIdentity": verified["targetIdentity"],
        }
        return {
            "account": account_dir.name,
            "usernames": cleaned_usernames,
            "options": options,
            "target_binding": target_binding,
            "baseline_sha256": verified["baselineSha256"],
        }

    def _find_unresolved_uncertain_locked(
        self,
        conn: sqlite3.Connection,
        *,
        plan_id: str,
        target_binding: dict[str, Any],
    ) -> Optional[ExportScheduleRun]:
        target_key = _normalize_path_key(target_binding["target"])
        target_id = list(target_binding["targetIdentity"])
        rows = conn.execute(
            "SELECT * FROM export_schedule_runs WHERE status = 'uncertain' ORDER BY created_at DESC"
        ).fetchall()
        for row in rows:
            run = ExportScheduleRun.from_row(row)
            if (
                run.plan_id == plan_id
                or _normalize_path_key(run.target_binding["target"]) == target_key
                or list(run.target_binding["targetIdentity"]) == target_id
            ):
                return run
        return None

    def create_plan(
        self,
        *,
        account: str,
        output_dir: str,
        folder_name: Optional[str] = None,
        usernames: list[str],
        export_format: str = "json",
        start_time: Optional[int] = None,
        end_time: Optional[int] = None,
        include_hidden: bool = True,
        include_official: bool = False,
        include_media: bool = True,
        media_kinds: Optional[list[str]] = None,
        message_types: Optional[list[str]] = None,
        html_page_size: int = 1000,
        privacy_mode: bool = False,
        directory_layout: Optional[str] = None,
        schedule_time: str = "09:00",
        enabled: bool = True,
        download_remote_media: bool = False,
        transcribe_voice: bool = False,
        allow_process_key_extract: bool = False,
        encrypt: bool = False,
        reset_baseline: bool = False,
        source: str = "decrypted",
        scope: str = "selected",
        source_export_id: Optional[str] = None,
    ) -> dict[str, Any]:
        _, _, normalized_time = _parse_hhmm(schedule_time)
        spec = self._validate_and_build_plan_spec(
            account=account,
            output_dir=output_dir,
            folder_name=folder_name,
            usernames=usernames,
            export_format=export_format,
            start_time=start_time,
            end_time=end_time,
            include_hidden=include_hidden,
            include_official=include_official,
            include_media=include_media,
            media_kinds=list(media_kinds if media_kinds is not None else ["image", "emoji", "video", "video_thumb", "voice", "file"]),
            message_types=list(message_types or []),
            html_page_size=html_page_size,
            privacy_mode=privacy_mode,
            directory_layout=directory_layout,
            download_remote_media=download_remote_media,
            transcribe_voice=transcribe_voice,
            allow_process_key_extract=allow_process_key_extract,
            encrypt=encrypt,
            reset_baseline=reset_baseline,
            source=source,
            scope=scope,
            source_export_id=source_export_id,
        )
        now_ts = self._clock()
        plan_id = uuid.uuid4().hex[:16]
        with self._lock:
            with self._connect(create=True) as conn:
                uncertain = self._find_unresolved_uncertain_locked(
                    conn,
                    plan_id=plan_id,
                    target_binding=spec["target_binding"],
                )
                if uncertain is not None:
                    raise ChatExportScheduleError(
                        "target_uncertain_blocked",
                        409,
                        "该目标目录存在尚未核实的定时导出记录，请先核对后再创建新计划。",
                    )
                conn.execute(
                    """
                    INSERT INTO export_schedule_plans (
                        plan_id, revision, account, source, scope, usernames_json, options_json,
                        target_binding_json, last_verified_baseline_sha256, schedule_time,
                        enabled, last_evaluated_wall_ts, last_evaluated_slot, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', ?, ?)
                    """,
                    (
                        plan_id,
                        1,
                        spec["account"],
                        "decrypted",
                        "selected",
                        json.dumps(spec["usernames"], ensure_ascii=False),
                        json.dumps(spec["options"], ensure_ascii=False),
                        json.dumps(spec["target_binding"], ensure_ascii=False),
                        spec["baseline_sha256"],
                        normalized_time,
                        1 if enabled else 0,
                        now_ts,
                        now_ts,
                        now_ts,
                    ),
                )
                conn.commit()
                plan = ExportSchedulePlan.from_row(
                    conn.execute("SELECT * FROM export_schedule_plans WHERE plan_id = ?", (plan_id,)).fetchone()
                )
                return self._build_plan_view_locked(conn, plan, now_ts=now_ts)

    def _get_plan_locked(self, conn: sqlite3.Connection, plan_id: str, account: str) -> ExportSchedulePlan:
        row = conn.execute(
            "SELECT * FROM export_schedule_plans WHERE plan_id = ? AND account = ?",
            (str(plan_id or "").strip(), str(account or "").strip()),
        ).fetchone()
        if row is None:
            raise ChatExportScheduleError("schedule_not_found", 404, "未找到对应的定时增量导出计划。")
        return ExportSchedulePlan.from_row(row)

    def _build_plan_view_locked(
        self,
        conn: sqlite3.Connection,
        plan: ExportSchedulePlan,
        *,
        now_ts: float,
    ) -> dict[str, Any]:
        run_rows = conn.execute(
            "SELECT * FROM export_schedule_runs WHERE plan_id = ? ORDER BY scheduled_at DESC, created_at DESC LIMIT 20",
            (plan.plan_id,),
        ).fetchall()
        runs = [ExportScheduleRun.from_row(r) for r in run_rows]
        existing_slots = {
            str(r["scheduled_local_slot"])
            for r in conn.execute(
                "SELECT scheduled_local_slot FROM export_schedule_runs WHERE plan_id = ?",
                (plan.plan_id,),
            ).fetchall()
        }
        next_slot, next_at = self._compute_next_due(plan, now_ts=now_ts, existing_slots=existing_slots)
        uncertain = self._find_unresolved_uncertain_locked(
            conn,
            plan_id=plan.plan_id,
            target_binding=plan.target_binding,
        )
        pending_missed = conn.execute(
            "SELECT COUNT(1) FROM export_schedule_runs WHERE plan_id = ? AND status = 'missed' AND missed_resolution IS NULL",
            (plan.plan_id,),
        ).fetchone()[0]
        return plan.to_public_dict(
            next_due_slot=next_slot,
            next_due_at=next_at,
            last_run=runs[0].to_public_dict() if runs else None,
            has_uncertain_target=uncertain is not None,
            uncertain_run_id=uncertain.run_id if uncertain else None,
            pending_missed_count=int(pending_missed or 0),
            recent_runs=[r.to_public_dict() for r in runs[:5]],
        )

    def list_plans(self, *, account: str) -> list[dict[str, Any]]:
        clean_account = str(account or "").strip()
        if not clean_account:
            raise ChatExportScheduleError("invalid_account", 400, "缺少账号参数。")
        with self._lock:
            if not self._db_exists():
                return []
            self.reconcile_active_runs()
            now_ts = self._clock()
            with self._connect(create=False) as conn:
                rows = conn.execute(
                    "SELECT * FROM export_schedule_plans WHERE account = ? ORDER BY created_at DESC",
                    (clean_account,),
                ).fetchall()
                plans = [ExportSchedulePlan.from_row(r) for r in rows]
                return [self._build_plan_view_locked(conn, plan, now_ts=now_ts) for plan in plans]

    def update_plan(
        self,
        plan_id: str,
        *,
        account: str,
        schedule_time: Optional[str] = None,
        enabled: Optional[bool] = None,
        usernames: Optional[list[str]] = None,
        output_dir: Optional[str] = None,
        folder_name: Optional[str] = None,
        export_format: Optional[str] = None,
        start_time: Optional[int] = None,
        end_time: Optional[int] = None,
        include_hidden: Optional[bool] = None,
        include_official: Optional[bool] = None,
        include_media: Optional[bool] = None,
        media_kinds: Optional[list[str]] = None,
        message_types: Optional[list[str]] = None,
        html_page_size: Optional[int] = None,
        privacy_mode: Optional[bool] = None,
        directory_layout: Optional[str] = None,
        preview_confirmed: bool = False,
        source_export_id: Optional[str] = None,
    ) -> dict[str, Any]:
        with self._lock:
            if not self._db_exists():
                raise ChatExportScheduleError("schedule_not_found", 404, "未找到对应的定时增量导出计划。")
            self.reconcile_active_runs()
            now_ts = self._clock()
            with self._connect(create=True) as conn:
                plan = self._get_plan_locked(conn, plan_id, account)
                existing_uncertain = self._find_unresolved_uncertain_locked(
                    conn,
                    plan_id=plan.plan_id,
                    target_binding=plan.target_binding,
                )
                if existing_uncertain is not None:
                    raise ChatExportScheduleError(
                        "target_uncertain_blocked",
                        409,
                        "当前定时计划或目标目录存在尚未核实的“结果未知”记录，请先核对后再修改计划。",
                    )
                next_time = plan.schedule_time
                if schedule_time is not None:
                    _, _, next_time = _parse_hhmm(schedule_time)
                next_enabled = plan.enabled if enabled is None else bool(enabled)

                scope_or_target_changed = any(
                    val is not None
                    for val in (
                        usernames,
                        output_dir,
                        folder_name,
                        export_format,
                        start_time,
                        end_time,
                        include_hidden,
                        include_official,
                        include_media,
                        media_kinds,
                        message_types,
                        html_page_size,
                        privacy_mode,
                        directory_layout,
                    )
                )

                next_usernames = list(plan.usernames)
                next_options = dict(plan.options)
                next_binding = dict(plan.target_binding)
                next_baseline_sha = plan.last_verified_baseline_sha256

                if scope_or_target_changed:
                    if not preview_confirmed:
                        raise ChatExportScheduleError(
                            "schedule_preview_required",
                            409,
                            "修改定时导出的会话范围、目录或选项前，必须先重新预览并核实目标基线。",
                        )
                    spec = self._validate_and_build_plan_spec(
                        account=plan.account,
                        output_dir=output_dir if output_dir is not None else plan.target_binding["selected"],
                        folder_name=folder_name if folder_name is not None else plan.options.get("folderName"),
                        usernames=usernames if usernames is not None else list(plan.usernames),
                        export_format=export_format if export_format is not None else plan.options.get("format", "json"),
                        start_time=start_time if start_time is not None else plan.options.get("startTime"),
                        end_time=end_time if end_time is not None else plan.options.get("endTime"),
                        include_hidden=include_hidden if include_hidden is not None else plan.include_hidden,
                        include_official=include_official if include_official is not None else plan.include_official,
                        include_media=include_media if include_media is not None else bool(plan.options.get("includeMedia", True)),
                        media_kinds=media_kinds if media_kinds is not None else list(plan.options.get("mediaKinds") or []),
                        message_types=message_types if message_types is not None else list(plan.options.get("messageTypes") or []),
                        html_page_size=html_page_size if html_page_size is not None else int(plan.options.get("htmlPageSize") or 1000),
                        privacy_mode=privacy_mode if privacy_mode is not None else bool(plan.options.get("privacyMode")),
                        directory_layout=directory_layout if directory_layout is not None else plan.options.get("directoryLayout"),
                        source_export_id=source_export_id,
                    )
                    next_usernames = spec["usernames"]
                    next_options = spec["options"]
                    next_binding = spec["target_binding"]
                    next_baseline_sha = spec["baseline_sha256"]
                    target_uncertain = self._find_unresolved_uncertain_locked(
                        conn,
                        plan_id=plan.plan_id,
                        target_binding=next_binding,
                    )
                    if target_uncertain is not None:
                        raise ChatExportScheduleError(
                            "target_uncertain_blocked",
                            409,
                            "目标目录存在尚未核实的“结果未知”定时导出记录，请先核对后再绑定该目录。",
                        )

                next_revision = plan.revision + 1
                next_eval_ts = now_ts if (next_time != plan.schedule_time or (next_enabled and not plan.enabled)) else plan.last_evaluated_wall_ts
                conn.execute(
                    """
                    UPDATE export_schedule_plans
                    SET revision = ?, usernames_json = ?, options_json = ?, target_binding_json = ?,
                        last_verified_baseline_sha256 = ?, schedule_time = ?, enabled = ?,
                        last_evaluated_wall_ts = ?, updated_at = ?
                    WHERE plan_id = ? AND account = ?
                    """,
                    (
                        next_revision,
                        json.dumps(next_usernames, ensure_ascii=False),
                        json.dumps(next_options, ensure_ascii=False),
                        json.dumps(next_binding, ensure_ascii=False),
                        next_baseline_sha,
                        next_time,
                        1 if next_enabled else 0,
                        next_eval_ts,
                        now_ts,
                        plan.plan_id,
                        plan.account,
                    ),
                )
                conn.commit()
                updated = self._get_plan_locked(conn, plan.plan_id, plan.account)
                return self._build_plan_view_locked(conn, updated, now_ts=now_ts)

    def set_plan_enabled(self, plan_id: str, *, account: str, enabled: bool) -> dict[str, Any]:
        return self.update_plan(plan_id, account=account, enabled=enabled)

    def delete_plan(self, plan_id: str, *, account: str) -> bool:
        """Delete a schedule plan record. NEVER deletes or modifies exported files."""
        with self._lock:
            if not self._db_exists():
                raise ChatExportScheduleError("schedule_not_found", 404, "未找到对应的定时增量导出计划。")
            self.reconcile_active_runs()
            with self._connect(create=True) as conn:
                plan = self._get_plan_locked(conn, plan_id, account)
                active = conn.execute(
                    "SELECT COUNT(1) FROM export_schedule_runs WHERE plan_id = ? AND status IN ('reserved', 'queued', 'running')",
                    (plan.plan_id,),
                ).fetchone()[0]
                if active:
                    raise ChatExportScheduleError(
                        "schedule_run_active",
                        409,
                        "当前定时计划有正在排队或执行的导出任务，请等待其结束后再删除计划。",
                    )
                uncertain_count = conn.execute(
                    "SELECT COUNT(1) FROM export_schedule_runs WHERE plan_id = ? AND status = 'uncertain'",
                    (plan.plan_id,),
                ).fetchone()[0]
                if uncertain_count:
                    raise ChatExportScheduleError(
                        "target_uncertain_blocked",
                        409,
                        "当前定时计划存在尚未核实的“结果未知”记录，请先核对提交回执或重新绑定基线后再删除计划。",
                    )
                conn.execute("DELETE FROM export_schedule_plans WHERE plan_id = ? AND account = ?", (plan.plan_id, plan.account))
                conn.commit()
                return True

    def list_runs(
        self,
        plan_id: str,
        *,
        account: str,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        limit_clamped = max(1, min(int(limit or 50), 200))
        offset_clamped = max(0, int(offset or 0))
        with self._lock:
            if not self._db_exists():
                raise ChatExportScheduleError("schedule_not_found", 404, "未找到对应的定时增量导出计划。")
            self.reconcile_active_runs()
            with self._connect(create=False) as conn:
                plan = self._get_plan_locked(conn, plan_id, account)
                total = conn.execute(
                    "SELECT COUNT(1) FROM export_schedule_runs WHERE plan_id = ? AND account = ?",
                    (plan.plan_id, plan.account),
                ).fetchone()[0]
                rows = conn.execute(
                    """
                    SELECT * FROM export_schedule_runs
                    WHERE plan_id = ? AND account = ?
                    ORDER BY scheduled_at DESC, created_at DESC
                    LIMIT ? OFFSET ?
                    """,
                    (plan.plan_id, plan.account, limit_clamped, offset_clamped),
                ).fetchall()
                items = [ExportScheduleRun.from_row(r).to_public_dict() for r in rows]
                return {
                    "status": "success",
                    "account": plan.account,
                    "planId": plan.plan_id,
                    "total": int(total or 0),
                    "offset": offset_clamped,
                    "limit": limit_clamped,
                    "runs": items,
                }

    def _reconcile_single_run_locked(
        self,
        conn: sqlite3.Connection,
        run: ExportScheduleRun,
        *,
        now_ts: float,
        reconciling_startup: bool,
        authorization_epoch: Optional[int],
    ) -> ExportScheduleRun:
        job = None
        if run.job_id:
            try:
                job = self._export_manager.get_job(run.job_id, account=run.account, background=True)
            except Exception:
                job = None
        if job is None:
            try:
                job = self._export_manager.find_job_by_schedule_run_key(run.account, run.run_key)
            except Exception:
                job = None

        if job is None:
            # Crashed before create_job persisted job.json (or job record missing).
            # Check on-disk directory identity and baseline before deciding failed vs uncertain.
            next_status: RunStatus
            error_code: str
            error_message: str
            try:
                target = _target(run.target_binding)
                actual_identity = _directory_identity(target)
                actual_sha = _baseline_sha(_read_baseline(target))
                if actual_identity == run.target_binding["targetIdentity"] and actual_sha == run.expected_baseline_sha256:
                    next_status = "failed"
                    error_code = "interrupted_before_enqueue"
                    error_message = "任务入队前应用中断，目录基线未变更。"
                else:
                    next_status = "uncertain"
                    error_code = "interrupted_state_mismatch"
                    error_message = "任务入队前中断且目录基线与预期不符，已阻止后续写入，请核对目录。"
            except Exception as exc:
                next_status = "uncertain"
                error_code = "interrupted_state_unverifiable"
                error_message = f"任务入队前中断且无法验证目标目录：{exc}"
            conn.execute(
                """
                UPDATE export_schedule_runs
                SET status = ?, error_code = ?, error_message = ?, finished_at = ?, updated_at = ?
                WHERE run_id = ?
                """,
                (next_status, error_code, error_message, now_ts, now_ts, run.run_id),
            )
            return ExportScheduleRun.from_row(
                conn.execute("SELECT * FROM export_schedule_runs WHERE run_id = ?", (run.run_id,)).fetchone()
            )

        # Attach recovered job_id if crash happened after create_job wrote job.json but before DB update.
        job_id = job.export_id
        if job.schedule_plan_revision is not None and job.schedule_plan_revision != run.plan_revision:
            conn.execute(
                """
                UPDATE export_schedule_runs
                SET job_id = ?, status = 'uncertain', error_code = 'revision_mismatch',
                    error_message = '队列任务记录的计划版本与调度记录不一致，已阻止后续写入。',
                    finished_at = ?, updated_at = ?
                WHERE run_id = ?
                """,
                (job_id, now_ts, now_ts, run.run_id),
            )
            return ExportScheduleRun.from_row(
                conn.execute("SELECT * FROM export_schedule_runs WHERE run_id = ?", (run.run_id,)).fetchone()
            )

        if job.status == "queued":
            if run.status != "queued" or run.job_id != job_id:
                conn.execute(
                    "UPDATE export_schedule_runs SET job_id = ?, status = 'queued', updated_at = ? WHERE run_id = ?",
                    (job_id, now_ts, run.run_id),
                )
            return ExportScheduleRun.from_row(
                conn.execute("SELECT * FROM export_schedule_runs WHERE run_id = ?", (run.run_id,)).fetchone()
            )

        if job.status in {"running", "finalizing", "pausing", "cancelling"}:
            started_at = run.started_at or job.started_at or now_ts
            conn.execute(
                """
                UPDATE export_schedule_runs
                SET job_id = ?, status = 'running', started_at = ?, updated_at = ?
                WHERE run_id = ?
                """,
                (job_id, started_at, now_ts, run.run_id),
            )
            return ExportScheduleRun.from_row(
                conn.execute("SELECT * FROM export_schedule_runs WHERE run_id = ?", (run.run_id,)).fetchone()
            )

        if job.status == "done":
            if job.native_target is None or job.native_receipt is None:
                conn.execute(
                    """
                    UPDATE export_schedule_runs
                    SET job_id = ?, status = 'uncertain', error_code = 'missing_native_receipt',
                        error_message = '导出任务缺少原生目录提交回执，无法核实写入结果。',
                        finished_at = ?, updated_at = ?
                    WHERE run_id = ?
                    """,
                    (job_id, job.finished_at or now_ts, now_ts, run.run_id),
                )
            else:
                try:
                    verify_native_receipt(job.native_target, job.native_receipt)
                    result_sha = str(job.native_receipt["resultBaselineSha256"])
                    is_unchanged = (
                        not job.native_receipt.get("files")
                        and not job.native_receipt.get("stale")
                        and result_sha == run.expected_baseline_sha256
                    )
                    final_status: RunStatus = "unchanged" if is_unchanged else "verified_change"
                    finished_at = job.finished_at or now_ts
                    conn.execute(
                        """
                        UPDATE export_schedule_runs
                        SET job_id = ?, status = ?, result_baseline_sha256 = ?,
                            error_code = NULL, error_message = '',
                            started_at = COALESCE(started_at, ?), finished_at = ?, updated_at = ?
                        WHERE run_id = ?
                        """,
                        (job_id, final_status, result_sha, job.started_at or now_ts, finished_at, now_ts, run.run_id),
                    )
                    if final_status == "verified_change":
                        # Advance plan baseline ONLY on verified_change when plan revision & previous baseline still match.
                        plan_row = conn.execute(
                            "SELECT * FROM export_schedule_plans WHERE plan_id = ? AND account = ?",
                            (run.plan_id, run.account),
                        ).fetchone()
                        if plan_row is not None:
                            plan = ExportSchedulePlan.from_row(plan_row)
                            if (
                                plan.revision == run.plan_revision
                                and plan.last_verified_baseline_sha256 == run.expected_baseline_sha256
                            ):
                                updated_binding = dict(plan.target_binding)
                                updated_binding["targetIdentity"] = list(job.native_receipt["targetIdentity"])
                                conn.execute(
                                    """
                                    UPDATE export_schedule_plans
                                    SET last_verified_baseline_sha256 = ?, target_binding_json = ?, updated_at = ?
                                    WHERE plan_id = ? AND revision = ?
                                    """,
                                    (
                                        result_sha,
                                        json.dumps(updated_binding, ensure_ascii=False),
                                        now_ts,
                                        plan.plan_id,
                                        plan.revision,
                                    ),
                                )
                except (ChatExportQueueConflict, SnapshotRegistryError, ValueError, KeyError, TypeError, OSError) as exc:
                    conn.execute(
                        """
                        UPDATE export_schedule_runs
                        SET job_id = ?, status = 'uncertain', error_code = 'receipt_verification_failed',
                            error_message = ?, finished_at = ?, updated_at = ?
                        WHERE run_id = ?
                        """,
                        (job_id, f"原生目录提交回执核对失败：{exc}", job.finished_at or now_ts, now_ts, run.run_id),
                    )
            return ExportScheduleRun.from_row(
                conn.execute("SELECT * FROM export_schedule_runs WHERE run_id = ?", (run.run_id,)).fetchone()
            )

        if job.status == "error":
            if job.native_receipt is not None and job.native_target is not None:
                # Error occurred after entering native commit phase: verify receipt or mark uncertain.
                try:
                    verify_native_receipt(job.native_target, job.native_receipt)
                    result_sha = str(job.native_receipt["resultBaselineSha256"])
                    is_unchanged = (
                        not job.native_receipt.get("files")
                        and not job.native_receipt.get("stale")
                        and result_sha == run.expected_baseline_sha256
                    )
                    final_status = "unchanged" if is_unchanged else "verified_change"
                    conn.execute(
                        """
                        UPDATE export_schedule_runs
                        SET job_id = ?, status = ?, result_baseline_sha256 = ?,
                            error_code = NULL, error_message = '', finished_at = ?, updated_at = ?
                        WHERE run_id = ?
                        """,
                        (job_id, final_status, result_sha, job.finished_at or now_ts, now_ts, run.run_id),
                    )
                    if final_status == "verified_change":
                        plan_row = conn.execute(
                            "SELECT * FROM export_schedule_plans WHERE plan_id = ? AND account = ?",
                            (run.plan_id, run.account),
                        ).fetchone()
                        if plan_row is not None:
                            plan = ExportSchedulePlan.from_row(plan_row)
                            if (
                                plan.revision == run.plan_revision
                                and plan.last_verified_baseline_sha256 == run.expected_baseline_sha256
                            ):
                                updated_binding = dict(plan.target_binding)
                                updated_binding["targetIdentity"] = list(job.native_receipt["targetIdentity"])
                                conn.execute(
                                    """
                                    UPDATE export_schedule_plans
                                    SET last_verified_baseline_sha256 = ?, target_binding_json = ?, updated_at = ?
                                    WHERE plan_id = ? AND revision = ?
                                    """,
                                    (
                                        result_sha,
                                        json.dumps(updated_binding, ensure_ascii=False),
                                        now_ts,
                                        plan.plan_id,
                                        plan.revision,
                                    ),
                                )
                except Exception as exc:
                    conn.execute(
                        """
                        UPDATE export_schedule_runs
                        SET job_id = ?, status = 'uncertain', error_code = 'commit_interrupted',
                            error_message = ?, finished_at = ?, updated_at = ?
                        WHERE run_id = ?
                        """,
                        (
                            job_id,
                            job.error or f"增量目录在提交阶段中断，结果未核实：{exc}",
                            job.finished_at or now_ts,
                            now_ts,
                            run.run_id,
                        ),
                    )
            else:
                # Failed before native commit started. Verify target wasn't corrupted.
                next_status = "failed"
                err_code = "export_job_failed"
                err_msg = job.error or "后台增量导出任务执行失败。"
                try:
                    target = _target(run.target_binding)
                    actual_id = _directory_identity(target)
                    actual_sha = _baseline_sha(_read_baseline(target))
                    if actual_id != run.target_binding["targetIdentity"]:
                        err_code = "target_replaced"
                    elif actual_sha != run.expected_baseline_sha256:
                        # Check whether another clean export (e.g. concurrent manual export) updated baseline cleanly.
                        try:
                            verify_native_baseline(run.target_binding)
                            err_code = "baseline_overtaken"
                        except Exception:
                            next_status = "uncertain"
                            err_code = "target_state_uncertain"
                except Exception:
                    next_status = "uncertain"
                    err_code = "target_state_uncertain"
                conn.execute(
                    """
                    UPDATE export_schedule_runs
                    SET job_id = ?, status = ?, error_code = ?, error_message = ?,
                        finished_at = ?, updated_at = ?
                    WHERE run_id = ?
                    """,
                    (job_id, next_status, err_code, err_msg, job.finished_at or now_ts, now_ts, run.run_id),
                )
            return ExportScheduleRun.from_row(
                conn.execute("SELECT * FROM export_schedule_runs WHERE run_id = ?", (run.run_id,)).fetchone()
            )

        # job.status in {"paused", "cancelled"}
        if job.native_receipt is not None:
            conn.execute(
                """
                UPDATE export_schedule_runs
                SET job_id = ?, status = 'uncertain', error_code = 'paused_after_commit_intent',
                    error_message = '任务已进入提交阶段后停止，需要核对目录状态。',
                    finished_at = ?, updated_at = ?
                WHERE run_id = ?
                """,
                (job_id, now_ts, now_ts, run.run_id),
            )
        else:
            if job.status == "paused" and authorization_epoch is not None:
                try:
                    self._export_manager.cancel_job(
                        job.export_id,
                        account=run.account,
                        background=True,
                        authorization_epoch=authorization_epoch,
                    )
                except Exception as exc:
                    logger.warning(
                        "Failed to cancel paused scheduled export job %s for account=%s: %s",
                        job.export_id,
                        run.account,
                        exc,
                    )
            try:
                target = _target(run.target_binding)
                actual_id = _directory_identity(target)
                actual_sha = _baseline_sha(_read_baseline(target))
                if actual_id == run.target_binding["targetIdentity"] and actual_sha == run.expected_baseline_sha256:
                    next_status = "failed"
                    err_code = "interrupted_before_commit" if reconciling_startup else "job_cancelled_or_paused"
                    err_msg = (
                        "应用重启前导出尚未进入提交阶段，目录基线未变更。"
                        if reconciling_startup
                        else "定时导出任务已被暂停、取消或因应用锁定中止，目录基线未变更。"
                    )
                else:
                    next_status = "uncertain"
                    err_code = "interrupted_state_mismatch"
                    err_msg = "任务中断后目录基线与预期不一致，已阻止后续写入，请核对。"
            except Exception as exc:
                next_status = "uncertain"
                err_code = "interrupted_state_unverifiable"
                err_msg = f"任务中断后无法验证目标目录：{exc}"
            conn.execute(
                """
                UPDATE export_schedule_runs
                SET job_id = ?, status = ?, error_code = ?, error_message = ?,
                    finished_at = ?, updated_at = ?
                WHERE run_id = ?
                """,
                (job_id, next_status, err_code, err_msg, now_ts, now_ts, run.run_id),
            )
        return ExportScheduleRun.from_row(
            conn.execute("SELECT * FROM export_schedule_runs WHERE run_id = ?", (run.run_id,)).fetchone()
        )

    def reconcile_active_runs(self, *, reconciling_startup: bool = False) -> list[dict[str, Any]]:
        """Reconcile all reserved/queued/running scheduled runs against queue jobs & receipts."""
        with self._lock:
            if not self._db_exists():
                return []
            authorized, epoch, _ = self._is_authorized_for_background()
            if not authorized:
                return []
            now_ts = self._clock()
            reconciled: list[dict[str, Any]] = []
            with self._connect(create=False) as conn:
                rows = conn.execute(
                    "SELECT * FROM export_schedule_runs WHERE status IN ('reserved', 'queued', 'running') ORDER BY created_at ASC"
                ).fetchall()
                for row in rows:
                    run = ExportScheduleRun.from_row(row)
                    updated = self._reconcile_single_run_locked(
                        conn,
                        run,
                        now_ts=now_ts,
                        reconciling_startup=reconciling_startup,
                        authorization_epoch=epoch,
                    )
                    reconciled.append(updated.to_public_dict())
                conn.commit()
            return reconciled

    def reconcile_startup(self) -> dict[str, Any]:
        """Reconcile unfinished runs AND mark offline missed slots before admitting new writes."""
        with self._lock:
            authorized, _epoch, _ = self._is_authorized_for_background()
            if not authorized:
                self._startup_reconciled = False
                return {"reconciled": [], "missed": []}
            if not self._db_exists():
                self._startup_reconciled = True
                self._started_at = self._clock()
                return {"reconciled": [], "missed": []}

            reconciled = self.reconcile_active_runs(reconciling_startup=True)
            now_ts = self._clock()
            self._started_at = now_ts
            missed_recorded: list[dict[str, Any]] = []
            with self._connect(create=False) as conn:
                plan_rows = conn.execute(
                    "SELECT * FROM export_schedule_plans WHERE enabled = 1"
                ).fetchall()
                for row in plan_rows:
                    plan = ExportSchedulePlan.from_row(row)
                    # Any scheduled slot strictly after last_evaluated_wall_ts up to startup now_ts
                    # happened while the app was closed/offline -> mark missed (never auto catch-up).
                    slots = self._occurrences_between(
                        plan.schedule_time,
                        after_ts=plan.last_evaluated_wall_ts,
                        up_to_ts=now_ts,
                    )
                    for slot_key, slot_ts in slots:
                        run_id = uuid.uuid4().hex[:16]
                        run_key = f"{plan.plan_id}:{slot_key}"
                        try:
                            conn.execute(
                                """
                                INSERT INTO export_schedule_runs (
                                    run_id, run_key, plan_id, plan_revision, account,
                                    scheduled_local_slot, scheduled_at, status, job_id,
                                    expected_baseline_sha256, result_baseline_sha256,
                                    target_binding_json, missed_resolution, error_code,
                                    error_message, reconcile_note, created_at, started_at,
                                    finished_at, updated_at
                                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'missed', NULL, ?, NULL, ?, NULL, 'app_closed', ?, '', ?, NULL, NULL, ?)
                                """,
                                (
                                    run_id,
                                    run_key,
                                    plan.plan_id,
                                    plan.revision,
                                    plan.account,
                                    slot_key,
                                    slot_ts,
                                    plan.last_verified_baseline_sha256,
                                    json.dumps(plan.target_binding, ensure_ascii=False),
                                    "计划时点到达时桌面应用未运行，已记为错过；请选择是否立即补跑或跳过。",
                                    now_ts,
                                    now_ts,
                                ),
                            )
                            missed_recorded.append({"planId": plan.plan_id, "runId": run_id, "slot": slot_key})
                        except sqlite3.IntegrityError:
                            # Slot already recorded.
                            continue
                    if now_ts > plan.last_evaluated_wall_ts:
                        conn.execute(
                            "UPDATE export_schedule_plans SET last_evaluated_wall_ts = ?, updated_at = ? WHERE plan_id = ?",
                            (now_ts, now_ts, plan.plan_id),
                        )
                conn.commit()
            self._startup_reconciled = True
            return {"reconciled": reconciled, "missed": missed_recorded}

    def _preflight_plan_run_locked(
        self,
        conn: sqlite3.Connection,
        plan: ExportSchedulePlan,
    ) -> tuple[bool, str, str]:
        """Recheck uncertain lock, account, source, eligible fixed IDs, target identity, and baseline."""
        uncertain = self._find_unresolved_uncertain_locked(
            conn,
            plan_id=plan.plan_id,
            target_binding=plan.target_binding,
        )
        if uncertain is not None:
            return (
                False,
                "target_uncertain_blocked",
                "该目标目录存在尚未核实的导出结果，已阻止后续定时写入，请先完成核对。",
            )
        if plan.source != "decrypted" or plan.scope != "selected" or not plan.usernames:
            return False, "invalid_plan_scope", "定时计划的范围或数据源配置无效。"
        try:
            account_dir = self._export_manager._queue_account(plan.account)
        except ValueError as exc:
            return False, "account_unavailable", f"目标账号当前不可用：{exc}"
        try:
            with account_work(account_dir):
                preview = build_chat_export_targets_preview(
                    account_dir=account_dir,
                    source="decrypted",
                    include_hidden=plan.include_hidden,
                    include_official=plan.include_official,
                )
        except Exception as exc:
            return False, "account_read_failed", f"无法读取目标账号会话列表：{exc}"
        valid_targets = {
            str(item["username"])
            for item in (preview.get("targets") or [])
            if item.get("username")
        }
        missing_targets = [u for u in plan.usernames if u not in valid_targets]
        if missing_targets:
            return (
                False,
                "targets_ineligible",
                "部分固定会话在当前账号下已不可导出，请重新预览并更新定时计划。",
            )
        try:
            target = _target(plan.target_binding)
            actual_identity = _directory_identity(target)
        except (ChatExportQueueConflict, SnapshotRegistryError, ValueError, OSError) as exc:
            return False, "target_replaced", f"目标增量目录已移除、被替换或不可用：{exc}"
        if actual_identity is None or actual_identity != plan.target_binding["targetIdentity"]:
            return False, "target_replaced", "目标增量目录已移除或被其他目录替换，已中止定时写入。"
        try:
            actual_baseline = _read_baseline(target)
        except (ChatExportQueueConflict, SnapshotRegistryError, OSError) as exc:
            return False, "baseline_unreadable", f"无法读取增量目录基线：{exc}"
        actual_sha = _baseline_sha(actual_baseline)
        if actual_sha != plan.last_verified_baseline_sha256:
            return (
                False,
                "baseline_changed",
                "目标目录基线与上次已验证结果不一致（可能已被手动导出修改），请先核对后再继续定时更新。",
            )
        return True, "", ""

    def _enqueue_reserved_run_locked(
        self,
        conn: sqlite3.Connection,
        plan: ExportSchedulePlan,
        run: ExportScheduleRun,
        *,
        authorization_epoch: int,
        now_ts: float,
    ) -> ExportScheduleRun:
        """Invoke CHAT_EXPORT_MANAGER.create_job for an already-reserved durable run."""
        opts = plan.options
        try:
            job = self._export_manager.create_job(
                account=plan.account,
                source="decrypted",
                scope="selected",
                usernames=list(plan.usernames),
                export_format=str(opts.get("format") or "json"),
                start_time=opts.get("startTime"),
                end_time=opts.get("endTime"),
                include_hidden=plan.include_hidden,
                include_official=plan.include_official,
                include_media=bool(opts.get("includeMedia", True)),
                media_kinds=list(opts.get("mediaKinds") or []),
                message_types=list(opts.get("messageTypes") or []),
                output_dir=plan.target_binding["selected"],
                allow_process_key_extract=False,
                download_remote_media=False,
                html_page_size=int(opts.get("htmlPageSize") or 1000),
                privacy_mode=bool(opts.get("privacyMode")),
                file_name=None,
                encrypt=False,
                content_key=None,
                transcribe_voice=False,
                output_mode="folder",
                folder_name=str(opts.get("folderName") or ""),
                baseline=None,
                missing_files=[],
                reset_baseline=False,
                repair_usernames=[],
                recheck_media=False,
                background=True,
                authorization_epoch=authorization_epoch,
                baseline_sha256=None,
                directory_layout=opts.get("directoryLayout"),
                schedule_run_key=run.run_key,
                schedule_plan_id=plan.plan_id,
                schedule_plan_revision=plan.revision,
            )
        except Exception as exc:
            conn.execute(
                """
                UPDATE export_schedule_runs
                SET status = 'failed', error_code = 'enqueue_rejected', error_message = ?,
                    finished_at = ?, updated_at = ?
                WHERE run_id = ?
                """,
                (str(exc), now_ts, now_ts, run.run_id),
            )
            conn.commit()
            return ExportScheduleRun.from_row(
                conn.execute("SELECT * FROM export_schedule_runs WHERE run_id = ?", (run.run_id,)).fetchone()
            )

        conn.execute(
            """
            UPDATE export_schedule_runs
            SET job_id = ?, status = 'queued', error_code = NULL, error_message = '', updated_at = ?
            WHERE run_id = ?
            """,
            (job.export_id, now_ts, run.run_id),
        )
        conn.commit()
        return ExportScheduleRun.from_row(
            conn.execute("SELECT * FROM export_schedule_runs WHERE run_id = ?", (run.run_id,)).fetchone()
        )

    def tick(self) -> list[dict[str, Any]]:
        """Evaluate due scheduled slots once using the controllable clock."""
        with self._lock:
            if self._stopped or not self._accepting:
                return []
            authorized, epoch, _ = self._is_authorized_for_background()
            if not authorized or epoch is None:
                # Locked / unapproved: NEVER write anything to disk.
                self._record_locked_due_slots_in_memory()
                return []

            if not self._startup_reconciled:
                self.reconcile_startup()

            if not self._db_exists():
                return []

            self.reconcile_active_runs()
            now_ts = self._clock()
            created_or_updated: list[dict[str, Any]] = []

            with self._connect(create=False) as conn:
                plan_rows = conn.execute(
                    "SELECT * FROM export_schedule_plans WHERE enabled = 1 ORDER BY created_at ASC"
                ).fetchall()
                for row in plan_rows:
                    plan = ExportSchedulePlan.from_row(row)
                    # Clock rollback guard: never move evaluation anchor backwards and never
                    # re-trigger slots already recorded in export_schedule_runs.
                    if now_ts < plan.last_evaluated_wall_ts - 5.0:
                        continue
                    slots = self._occurrences_between(
                        plan.schedule_time,
                        after_ts=plan.last_evaluated_wall_ts,
                        up_to_ts=now_ts,
                    )
                    for slot_key, slot_ts in slots:
                        run_key = f"{plan.plan_id}:{slot_key}"
                        was_locked_missed = (plan.plan_id, slot_key) in self._locked_missed_slots
                        self._locked_missed_slots.discard((plan.plan_id, slot_key))
                        is_missed = (
                            was_locked_missed
                            or (now_ts - slot_ts) > self._due_grace_seconds
                            or (self._started_at is not None and slot_ts < self._started_at - 1e-6)
                        )
                        if is_missed:
                            run_id = uuid.uuid4().hex[:16]
                            reason_code = "app_locked" if was_locked_missed else "sleep_or_missed"
                            reason_msg = (
                                "计划到达时应用处于锁定状态，已记为错过；请选择是否立即补跑或跳过。"
                                if was_locked_missed
                                else "设备休眠或错过了计划执行时点，已记为错过；请选择是否立即补跑或跳过。"
                            )
                            try:
                                conn.execute(
                                    """
                                    INSERT INTO export_schedule_runs (
                                        run_id, run_key, plan_id, plan_revision, account,
                                        scheduled_local_slot, scheduled_at, status, job_id,
                                        expected_baseline_sha256, result_baseline_sha256,
                                        target_binding_json, missed_resolution, error_code,
                                        error_message, reconcile_note, created_at, started_at,
                                        finished_at, updated_at
                                    ) VALUES (?, ?, ?, ?, ?, ?, ?, 'missed', NULL, ?, NULL, ?, NULL, ?, ?, '', ?, NULL, NULL, ?)
                                    """,
                                    (
                                        run_id,
                                        run_key,
                                        plan.plan_id,
                                        plan.revision,
                                        plan.account,
                                        slot_key,
                                        slot_ts,
                                        plan.last_verified_baseline_sha256,
                                        json.dumps(plan.target_binding, ensure_ascii=False),
                                        reason_code,
                                        reason_msg,
                                        now_ts,
                                        now_ts,
                                    ),
                                )
                                conn.commit()
                                created_or_updated.append(
                                    ExportScheduleRun.from_row(
                                        conn.execute("SELECT * FROM export_schedule_runs WHERE run_id = ?", (run_id,)).fetchone()
                                    ).to_public_dict()
                                )
                            except sqlite3.IntegrityError:
                                continue
                            continue

                        # Recheck authorization right before reserving and admitting.
                        still_ok, fresh_epoch, _ = self._is_authorized_for_background()
                        if not still_ok or fresh_epoch is None:
                            self._locked_missed_slots.add((plan.plan_id, slot_key))
                            return created_or_updated

                        # Preflight checks before creating queue job.
                        preflight_ok, err_code, err_msg = self._preflight_plan_run_locked(conn, plan)
                        run_id = uuid.uuid4().hex[:16]
                        initial_status: RunStatus = "reserved" if preflight_ok else "failed"
                        try:
                            conn.execute(
                                """
                                INSERT INTO export_schedule_runs (
                                    run_id, run_key, plan_id, plan_revision, account,
                                    scheduled_local_slot, scheduled_at, status, job_id,
                                    expected_baseline_sha256, result_baseline_sha256,
                                    target_binding_json, missed_resolution, error_code,
                                    error_message, reconcile_note, created_at, started_at,
                                    finished_at, updated_at
                                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, NULL, ?, NULL, ?, ?, '', ?, NULL, ?, ?)
                                """,
                                (
                                    run_id,
                                    run_key,
                                    plan.plan_id,
                                    plan.revision,
                                    plan.account,
                                    slot_key,
                                    slot_ts,
                                    initial_status,
                                    plan.last_verified_baseline_sha256,
                                    json.dumps(plan.target_binding, ensure_ascii=False),
                                    None if preflight_ok else err_code,
                                    "" if preflight_ok else err_msg,
                                    now_ts,
                                    None if preflight_ok else now_ts,
                                    now_ts,
                                ),
                            )
                            conn.commit()
                        except sqlite3.IntegrityError:
                            # Already reserved/executed for this (plan_id, scheduled_local_slot).
                            continue

                        reserved_run = ExportScheduleRun.from_row(
                            conn.execute("SELECT * FROM export_schedule_runs WHERE run_id = ?", (run_id,)).fetchone()
                        )
                        if not preflight_ok:
                            created_or_updated.append(reserved_run.to_public_dict())
                            continue

                        final_run = self._enqueue_reserved_run_locked(
                            conn,
                            plan,
                            reserved_run,
                            authorization_epoch=fresh_epoch,
                            now_ts=now_ts,
                        )
                        created_or_updated.append(final_run.to_public_dict())

                    if now_ts > plan.last_evaluated_wall_ts:
                        last_slot = slots[-1][0] if slots else plan.last_evaluated_slot
                        conn.execute(
                            """
                            UPDATE export_schedule_plans
                            SET last_evaluated_wall_ts = ?, last_evaluated_slot = ?, updated_at = ?
                            WHERE plan_id = ?
                            """,
                            (now_ts, last_slot, now_ts, plan.plan_id),
                        )
                        conn.commit()
            return created_or_updated

    def resolve_run(
        self,
        plan_id: str,
        run_id: str,
        *,
        account: str,
        action: Literal["run_now", "skip", "verify", "rebind"],
        authorization_epoch: Optional[int] = None,
    ) -> dict[str, Any]:
        """Explicit user action on a missed slot (run_now/skip) or uncertain run (verify/rebind)."""
        with self._lock:
            if not self._db_exists():
                raise ChatExportScheduleError("schedule_not_found", 404, "未找到对应的定时增量导出计划。")
            self.reconcile_active_runs()
            now_ts = self._clock()
            with self._connect(create=True) as conn:
                plan = self._get_plan_locked(conn, plan_id, account)
                row = conn.execute(
                    "SELECT * FROM export_schedule_runs WHERE run_id = ? AND plan_id = ? AND account = ?",
                    (str(run_id or "").strip(), plan.plan_id, plan.account),
                ).fetchone()
                if row is None:
                    raise ChatExportScheduleError("schedule_run_not_found", 404, "未找到对应的定时运行记录。")
                run = ExportScheduleRun.from_row(row)

                if action in {"run_now", "skip"}:
                    if run.status != "missed" or run.missed_resolution is not None:
                        raise ChatExportScheduleError(
                            "schedule_run_invalid_state",
                            409,
                            "仅处于“已错过”且尚未处理的运行记录支持补跑或跳过。",
                        )
                    if action == "skip":
                        conn.execute(
                            """
                            UPDATE export_schedule_runs
                            SET missed_resolution = 'skipped', reconcile_note = '用户已选择跳过本次错过时点',
                                finished_at = ?, updated_at = ?
                            WHERE run_id = ?
                            """,
                            (now_ts, now_ts, run.run_id),
                        )
                        conn.commit()
                        updated = ExportScheduleRun.from_row(
                            conn.execute("SELECT * FROM export_schedule_runs WHERE run_id = ?", (run.run_id,)).fetchone()
                        )
                        return {"status": "success", "run": updated.to_public_dict()}

                    # action == "run_now"
                    if self._stopped or getattr(self._export_manager, "_draining", False):
                        raise ChatExportScheduleError(
                            "scheduler_stopped",
                            409,
                            "定时增量导出调度器已停止或后台导出队列正在关闭，未消耗本次错过时点。",
                        )
                    if not self._desktop_approved():
                        raise ChatExportScheduleError("app_locked", 423, "应用尚未解锁，无法补跑定时导出。")
                    epoch = authorization_epoch
                    if epoch is None:
                        epoch, err = get_credential_vault().authorize_request()
                        if err is not None:
                            raise ChatExportScheduleError("app_locked", 423, "应用已锁定，请先解锁。")
                    preflight_ok, err_code, err_msg = self._preflight_plan_run_locked(conn, plan)
                    if not preflight_ok:
                        raise ChatExportScheduleError(err_code, 409, err_msg)
                    conn.execute(
                        """
                        UPDATE export_schedule_runs
                        SET status = 'reserved', plan_revision = ?, expected_baseline_sha256 = ?,
                            target_binding_json = ?, missed_resolution = 'run_now',
                            error_code = NULL, error_message = '', updated_at = ?
                        WHERE run_id = ? AND status = 'missed' AND missed_resolution IS NULL
                        """,
                        (
                            plan.revision,
                            plan.last_verified_baseline_sha256,
                            json.dumps(plan.target_binding, ensure_ascii=False),
                            now_ts,
                            run.run_id,
                        ),
                    )
                    conn.commit()
                    reserved = ExportScheduleRun.from_row(
                        conn.execute("SELECT * FROM export_schedule_runs WHERE run_id = ?", (run.run_id,)).fetchone()
                    )
                    enqueued = self._enqueue_reserved_run_locked(
                        conn,
                        plan,
                        reserved,
                        authorization_epoch=epoch,
                        now_ts=now_ts,
                    )
                    return {"status": "success", "run": enqueued.to_public_dict()}

                if action in {"verify", "rebind"}:
                    if run.status != "uncertain":
                        raise ChatExportScheduleError(
                            "schedule_run_invalid_state",
                            409,
                            "仅“结果未知”的运行记录需要核对或重新绑定基线。",
                        )
                    if action == "verify":
                        job = None
                        if run.job_id:
                            job = self._export_manager.get_job(run.job_id, account=run.account, background=True)
                        if job is None:
                            job = self._export_manager.find_job_by_schedule_run_key(run.account, run.run_key)
                        if job is None or job.native_target is None or job.native_receipt is None:
                            raise ChatExportScheduleError(
                                "receipt_unavailable",
                                409,
                                "原任务缺少可验证的提交回执，请先检查目录后使用“按当前已验证基线恢复”。",
                            )
                        if job.schedule_plan_revision is not None and job.schedule_plan_revision != run.plan_revision:
                            raise ChatExportScheduleError(
                                "revision_mismatch",
                                409,
                                "队列任务记录的计划版本与运行记录不一致，不能通过回执核对推进基线。",
                            )
                        try:
                            verify_native_receipt(job.native_target, job.native_receipt)
                        except (ChatExportQueueConflict, SnapshotRegistryError, ValueError, OSError) as exc:
                            raise ChatExportScheduleError(
                                "receipt_verification_failed",
                                409,
                                f"目录回执核对仍未通过：{exc}",
                            ) from exc
                        result_sha = str(job.native_receipt["resultBaselineSha256"])
                        is_unchanged = (
                            not job.native_receipt.get("files")
                            and not job.native_receipt.get("stale")
                            and result_sha == run.expected_baseline_sha256
                        )
                        final_status: RunStatus = "unchanged" if is_unchanged else "verified_change"
                        conn.execute(
                            """
                            UPDATE export_schedule_runs
                            SET status = ?, result_baseline_sha256 = ?, error_code = NULL, error_message = '',
                                reconcile_note = '已通过原生目录提交回执核对', finished_at = COALESCE(finished_at, ?),
                                updated_at = ?
                            WHERE run_id = ?
                            """,
                            (final_status, result_sha, now_ts, now_ts, run.run_id),
                        )
                        if (
                            final_status == "verified_change"
                            and plan.revision == run.plan_revision
                            and plan.last_verified_baseline_sha256 == run.expected_baseline_sha256
                        ):
                            updated_binding = dict(plan.target_binding)
                            updated_binding["targetIdentity"] = list(job.native_receipt["targetIdentity"])
                            conn.execute(
                                """
                                UPDATE export_schedule_plans
                                SET last_verified_baseline_sha256 = ?, target_binding_json = ?, updated_at = ?
                                WHERE plan_id = ? AND revision = ?
                                """,
                                (result_sha, json.dumps(updated_binding, ensure_ascii=False), now_ts, plan.plan_id, plan.revision),
                            )
                        conn.commit()
                        updated = ExportScheduleRun.from_row(
                            conn.execute("SELECT * FROM export_schedule_runs WHERE run_id = ?", (run.run_id,)).fetchone()
                        )
                        return {"status": "success", "run": updated.to_public_dict()}

                    # action == "rebind": strictly verify full current baseline on disk before unblocking!
                    try:
                        verified = verify_native_baseline(plan.target_binding)
                    except (ChatExportQueueConflict, SnapshotRegistryError, ValueError, OSError) as exc:
                        raise ChatExportScheduleError(
                            "rebind_baseline_unverified",
                            409,
                            f"当前目录未通过完整基线与文件完整性校验，不能解除阻塞：{exc}",
                        ) from exc
                    updated_binding = {
                        "selected": verified["selected"],
                        "target": verified["target"],
                        "selectedIdentity": verified["selectedIdentity"],
                        "targetIdentity": verified["targetIdentity"],
                    }
                    conn.execute(
                        """
                        UPDATE export_schedule_plans
                        SET last_verified_baseline_sha256 = ?, target_binding_json = ?,
                            revision = revision + 1, updated_at = ?
                        WHERE plan_id = ?
                        """,
                        (verified["baselineSha256"], json.dumps(updated_binding, ensure_ascii=False), now_ts, plan.plan_id),
                    )
                    conn.execute(
                        """
                        UPDATE export_schedule_runs
                        SET status = 'failed', reconcile_note = '已核对当前磁盘目录完整基线并重新绑定，解除写入阻塞',
                            finished_at = COALESCE(finished_at, ?), updated_at = ?
                        WHERE run_id = ?
                        """,
                        (now_ts, now_ts, run.run_id),
                    )
                    conn.commit()
                    updated = ExportScheduleRun.from_row(
                        conn.execute("SELECT * FROM export_schedule_runs WHERE run_id = ?", (run.run_id,)).fetchone()
                    )
                    return {"status": "success", "run": updated.to_public_dict()}

                raise ChatExportScheduleError("invalid_action", 400, f"不支持的处理操作：{action}")

    def reconcile_plan(self, plan_id: str, *, account: str) -> dict[str, Any]:
        """Reconcile active runs and re-check baseline/uncertain state for a plan."""
        with self._lock:
            if not self._db_exists():
                raise ChatExportScheduleError("schedule_not_found", 404, "未找到对应的定时增量导出计划。")
            self.reconcile_active_runs()
            now_ts = self._clock()
            with self._connect(create=False) as conn:
                plan = self._get_plan_locked(conn, plan_id, account)
                return self._build_plan_view_locked(conn, plan, now_ts=now_ts)

    async def start(self) -> None:
        """Start the desktop-runtime scheduler AFTER CHAT_EXPORT_MANAGER.open_queue()."""
        with self._lock:
            self._stopped = False
            self._accepting = True
        await asyncio.to_thread(self.reconcile_startup)
        self._stop_event = asyncio.Event()
        self._poll_task = asyncio.create_task(self._poll_loop(), name="chat-export-scheduler")

    async def _poll_loop(self) -> None:
        assert self._stop_event is not None
        while not self._stop_event.is_set():
            try:
                await asyncio.to_thread(self.tick)
            except Exception:
                logger.exception("Scheduled chat export poll tick failed")
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=self._poll_interval_seconds)
            except asyncio.TimeoutError:
                continue

    async def stop(self) -> None:
        """Stop admitting new scheduled runs BEFORE CHAT_EXPORT_MANAGER.shutdown_queue()."""
        with self._lock:
            self._accepting = False
            self._stopped = True
        if self._stop_event is not None:
            self._stop_event.set()
        task = self._poll_task
        self._poll_task = None
        if task is not None:
            try:
                await task
            except asyncio.CancelledError:
                pass


_SCHEDULE_SERVICE_LOCK = threading.Lock()
_SCHEDULE_SERVICE: Optional[ChatExportScheduleService] = None


def set_chat_export_schedule_service(service: Optional[ChatExportScheduleService]) -> None:
    global _SCHEDULE_SERVICE
    with _SCHEDULE_SERVICE_LOCK:
        _SCHEDULE_SERVICE = service


def get_chat_export_schedule_service() -> ChatExportScheduleService:
    global _SCHEDULE_SERVICE
    with _SCHEDULE_SERVICE_LOCK:
        if _SCHEDULE_SERVICE is None:
            _SCHEDULE_SERVICE = ChatExportScheduleService(export_manager=CHAT_EXPORT_MANAGER)
        return _SCHEDULE_SERVICE
