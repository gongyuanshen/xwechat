"""Tests for Roadmap Item 18: desktop-runtime scheduled incremental chat exports."""
from __future__ import annotations

import asyncio
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
import threading
import time
import uuid

from fastapi import FastAPI
import httpx
import pytest

from test_chat_export_folder_queue import finished_workers
from test_chat_export_formats import ACCOUNT, BASE, PEER, SECOND, SID, rig
from test_chat_export_queue import OTHER, TIMEOUT, _admitted_epoch, _copy_account, _submit
from wechat_decrypt_tool import api as api_module
from wechat_decrypt_tool import chat_export_schedule as sched_mod
from wechat_decrypt_tool import chat_export_service as exports
from wechat_decrypt_tool import chat_native_folder_commit as native
from wechat_decrypt_tool.ai import lifecycle as ai_lifecycle
from wechat_decrypt_tool.app_lock_access import AppLockAccessMiddleware
from wechat_decrypt_tool.chat_incremental_export import STATE_FILE_NAME
from wechat_decrypt_tool.credential_vault import get_credential_vault
from wechat_decrypt_tool.routers import chat_export


class FakeClock:
    def __init__(self, dt: datetime) -> None:
        self._ts = dt.timestamp()

    def now(self) -> float:
        return self._ts

    def set_dt(self, dt: datetime) -> None:
        self._ts = dt.timestamp()

    def advance(self, seconds: float) -> None:
        self._ts += seconds

    @staticmethod
    def local_dt(ts: float) -> datetime:
        return datetime.fromtimestamp(ts, tz=timezone.utc)


def _utc(year: int, month: int, day: int, hour: int, minute: int, second: int = 0) -> datetime:
    return datetime(year, month, day, hour, minute, second, tzinfo=timezone.utc)


def _wait_all_jobs(manager: exports.ChatExportManager, account: str = ACCOUNT, timeout: float = TIMEOUT) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        jobs = manager.list_jobs(account=account, background=True)
        if all(job.status not in {"queued", "running", "pausing", "cancelling", "finalizing"} for job in jobs):
            return
        time.sleep(0.03)
    raise AssertionError("Timed out waiting for background export queue jobs")


def _seed_manual_native_baseline(
    manager: exports.ChatExportManager,
    destination: Path,
    *,
    usernames: list[str] | None = None,
) -> exports.ExportJob:
    destination.mkdir(parents=True, exist_ok=True)
    job = _submit(
        manager,
        usernames=usernames or [PEER],
        output_mode="folder",
        output_dir=str(destination),
        folder_name=destination.name,
        start_time=BASE + 1,
        end_time=BASE + 20,
        message_types=["text"],
        include_media=False,
        media_kinds=[],
    )
    _wait_all_jobs(manager)
    done = manager.get_job(job.export_id, account=ACCOUNT, background=True)
    assert done is not None and done.status == "done", getattr(done, "error", "missing")
    return done


def _make_scheduler(
    manager: exports.ChatExportManager,
    clock: FakeClock,
    db_path: Path,
    *,
    approved: list[bool] | None = None,
) -> sched_mod.ChatExportScheduleService:
    flag = approved if approved is not None else [True]
    svc = sched_mod.ChatExportScheduleService(
        export_manager=manager,
        db_path=db_path,
        clock=clock.now,
        local_dt_fn=clock.local_dt,
        desktop_approved=lambda: bool(flag[0]),
        due_grace_seconds=60.0,
    )
    svc._accepting = True
    svc._startup_reconciled = True
    svc._started_at = clock.now()
    return svc


def _create_default_plan(
    svc: sched_mod.ChatExportScheduleService,
    destination: Path,
    *,
    schedule_time: str = "09:00",
    usernames: list[str] | None = None,
    source_export_id: str | None = None,
) -> dict:
    return svc.create_plan(
        account=ACCOUNT,
        output_dir=str(destination),
        folder_name=destination.name,
        usernames=usernames or [PEER],
        export_format="json",
        start_time=BASE + 1,
        end_time=BASE + 20,
        include_hidden=False,
        include_official=False,
        include_media=False,
        media_kinds=[],
        message_types=["text"],
        privacy_mode=False,
        schedule_time=schedule_time,
        enabled=True,
        source_export_id=source_export_id,
    )


def test_prerequisite_crud_fixed_ids_and_delete_preserves_exported_files(
    rig, tmp_path: Path,
) -> None:
    destination = rig[1]
    destination.mkdir()
    manager = exports.ChatExportManager()
    clock = FakeClock(_utc(2026, 12, 15, 8, 0, 0))
    svc = _make_scheduler(manager, clock, tmp_path / "sched.sqlite3")

    # 1. Cannot save schedule without a verified manual native-folder baseline.
    with pytest.raises(sched_mod.ChatExportScheduleError) as missing_baseline:
        _create_default_plan(svc, destination)
    assert missing_baseline.value.code == "schedule_baseline_required"

    manual = _seed_manual_native_baseline(manager, destination)
    baseline_path = destination / STATE_FILE_NAME
    original_files = {p.relative_to(destination): p.read_bytes() for p in destination.rglob("*") if p.is_file()}

    # 2. Local background folder rules reject remote media / transcription / encryption / reset / scope=all.
    for bad_kwargs in (
        {"download_remote_media": True},
        {"transcribe_voice": True},
        {"allow_process_key_extract": True},
        {"encrypt": True},
        {"reset_baseline": True},
        {"scope": "all"},
    ):
        with pytest.raises(sched_mod.ChatExportScheduleError):
            svc.create_plan(
                account=ACCOUNT,
                output_dir=str(destination),
                folder_name=destination.name,
                usernames=[PEER],
                export_format="json",
                start_time=BASE + 1,
                end_time=BASE + 20,
                include_media=False,
                media_kinds=[],
                message_types=["text"],
                schedule_time="09:00",
                **bad_kwargs,
            )

    # 3. Create succeeds against verified manual baseline.
    plan = _create_default_plan(svc, destination, schedule_time="09:00", source_export_id=manual.export_id)
    assert plan["revision"] == 1
    assert plan["scope"] == "selected"
    assert plan["source"] == "decrypted"
    assert plan["usernames"] == [PEER]
    assert plan["lastVerifiedBaselineSha256"] == hashlib.sha256(baseline_path.read_bytes()).hexdigest()

    # 4. Edit time bumps revision; scope/target edit requires preview_confirmed=True.
    edited = svc.update_plan(plan["planId"], account=ACCOUNT, schedule_time="09:30")
    assert edited["revision"] == 2 and edited["scheduleTime"] == "09:30"

    with pytest.raises(sched_mod.ChatExportScheduleError) as preview_req:
        svc.update_plan(plan["planId"], account=ACCOUNT, usernames=[PEER, SECOND], preview_confirmed=False)
    assert preview_req.value.code == "schedule_preview_required"

    edited_scope = svc.update_plan(plan["planId"], account=ACCOUNT, usernames=[PEER, SECOND], preview_confirmed=True)
    assert edited_scope["revision"] == 3 and edited_scope["usernames"] == [PEER, SECOND]

    # 5. Pause/resume & delete: deleting schedule NEVER deletes exported files.
    paused = svc.set_plan_enabled(plan["planId"], account=ACCOUNT, enabled=False)
    assert paused["enabled"] is False
    resumed = svc.set_plan_enabled(plan["planId"], account=ACCOUNT, enabled=True)
    assert resumed["enabled"] is True

    assert svc.delete_plan(plan["planId"], account=ACCOUNT) is True
    assert svc.list_plans(account=ACCOUNT) == []
    assert {p.relative_to(destination): p.read_bytes() for p in destination.rglob("*") if p.is_file()} == original_files


def test_double_trigger_same_slot_unchanged_preserves_bytes_mtime_and_verified_change(
    rig, tmp_path: Path,
) -> None:
    destination = rig[1]
    manager = exports.ChatExportManager()
    _seed_manual_native_baseline(manager, destination)
    baseline = destination / STATE_FILE_NAME
    # Add distinct trailing whitespace before creating schedule to prove no-op retains exact raw bytes & mtime!
    custom_bytes = baseline.read_bytes() + b"\n\t"
    baseline.write_bytes(custom_bytes)
    before_mtime = baseline.stat().st_mtime_ns

    clock = FakeClock(_utc(2026, 12, 15, 8, 30, 0))
    svc = _make_scheduler(manager, clock, tmp_path / "sched.sqlite3")
    plan = _create_default_plan(svc, destination, schedule_time="09:00")

    # Advance to due slot and fire tick() TWICE -> exact 1 job created!
    clock.set_dt(_utc(2026, 12, 15, 9, 0, 5))
    first_tick = svc.tick()
    second_tick = svc.tick()
    assert len(first_tick) == 1
    assert second_tick == []
    _wait_all_jobs(manager)
    svc.reconcile_active_runs()

    runs = svc.list_runs(plan["planId"], account=ACCOUNT)["runs"]
    assert len(runs) == 1
    assert runs[0]["status"] == "unchanged"
    assert baseline.read_bytes() == custom_bytes
    assert baseline.stat().st_mtime_ns == before_mtime
    scheduled_jobs = [j for j in manager.list_jobs(account=ACCOUNT, background=True) if j.schedule_run_key]
    assert len(scheduled_jobs) == 1

    # Clock rollback back to 08:45 and forward again to 09:00:05 MUST NOT duplicate the 2026-12-15T09:00 slot!
    clock.set_dt(_utc(2026, 12, 15, 8, 45, 0))
    assert svc.tick() == []
    clock.set_dt(_utc(2026, 12, 15, 9, 0, 5))
    assert svc.tick() == []
    assert len(svc.list_runs(plan["planId"], account=ACCOUNT)["runs"]) == 1

    # Now append a real new message and advance to the next day's 09:00 slot -> verified_change!
    table = "Msg_" + hashlib.md5(PEER.encode()).hexdigest()
    new_text = "scheduled incremental new message day 2"
    with closing(sqlite3.connect(rig[0] / "message_0.db")) as conn, conn:
        conn.execute(
            f"INSERT INTO {table} VALUES (?, ?, 1, ?, 2, ?, ?, NULL)",
            (55, SID + 55, 55, BASE + 10, new_text),
        )

    clock.set_dt(_utc(2026, 12, 16, 9, 0, 2))
    day2 = svc.tick()
    assert len(day2) == 1
    _wait_all_jobs(manager)
    svc.reconcile_active_runs()

    runs_after = svc.list_runs(plan["planId"], account=ACCOUNT)["runs"]
    assert len(runs_after) == 2
    assert runs_after[0]["status"] == "verified_change"
    assert runs_after[0]["resultBaselineSha256"] == hashlib.sha256(baseline.read_bytes()).hexdigest()
    updated_plan = svc.list_plans(account=ACCOUNT)[0]
    assert updated_plan["lastVerifiedBaselineSha256"] == runs_after[0]["resultBaselineSha256"]
    payload_file, = destination.glob("conversations/*/messages.json")
    assert new_text in [m["content"] for m in json.loads(payload_file.read_bytes())["messages"]]


def test_locked_closed_sleep_missed_and_explicit_user_decision(
    rig, tmp_path: Path,
) -> None:
    destination = rig[1]
    manager = exports.ChatExportManager()
    _seed_manual_native_baseline(manager, destination)
    db_path = tmp_path / "sched.sqlite3"
    clock = FakeClock(_utc(2026, 12, 15, 8, 30, 0))
    approved = [True]
    svc = _make_scheduler(manager, clock, db_path, approved=approved)
    plan = _create_default_plan(svc, destination, schedule_time="09:00")
    baseline = destination / STATE_FILE_NAME
    before_bytes = baseline.read_bytes()
    before_mtime = baseline.stat().st_mtime_ns
    db_mtime_before_lock = db_path.stat().st_mtime_ns

    # 1. Locked desktop writes NOTHING (0 jobs, 0 baseline writes, 0 DB writes).
    approved[0] = False
    clock.set_dt(_utc(2026, 12, 15, 9, 0, 5))
    assert svc.tick() == []
    assert baseline.read_bytes() == before_bytes
    assert baseline.stat().st_mtime_ns == before_mtime
    assert db_path.stat().st_mtime_ns == db_mtime_before_lock
    assert len([j for j in manager.list_jobs(account=ACCOUNT, background=True) if j.schedule_run_key]) == 0

    # Unlocking marks the lock-blocked slot as missed (NEVER auto catch-up!).
    approved[0] = True
    clock.set_dt(_utc(2026, 12, 15, 9, 0, 20))
    unlocked_events = svc.tick()
    assert len(unlocked_events) == 1
    assert unlocked_events[0]["status"] == "missed"
    assert unlocked_events[0]["needsDecision"] is True
    assert len([j for j in manager.list_jobs(account=ACCOUNT, background=True) if j.schedule_run_key]) == 0

    # Explicit user skip resolves missed slot without writing.
    skipped = svc.resolve_run(plan["planId"], unlocked_events[0]["runId"], account=ACCOUNT, action="skip")
    assert skipped["run"]["missedResolution"] == "skipped"
    assert skipped["run"]["needsDecision"] is False

    # 2. Simulate sleep jump (3 hours past next day's 09:00) -> missed, zero auto catch-up.
    clock.set_dt(_utc(2026, 12, 16, 12, 0, 0))
    sleep_events = svc.tick()
    assert len(sleep_events) == 1
    assert sleep_events[0]["status"] == "missed"
    assert len([j for j in manager.list_jobs(account=ACCOUNT, background=True) if j.schedule_run_key]) == 0

    # Explicit user run_now executes that missed slot once.
    ran = svc.resolve_run(
        plan["planId"],
        sleep_events[0]["runId"],
        account=ACCOUNT,
        action="run_now",
        authorization_epoch=_admitted_epoch(),
    )
    assert ran["run"]["status"] == "queued"
    assert ran["run"]["missedResolution"] == "run_now"
    _wait_all_jobs(manager)
    svc.reconcile_active_runs()
    runs = svc.list_runs(plan["planId"], account=ACCOUNT)["runs"]
    assert runs[0]["status"] == "unchanged"

    # 3. Simulate app closed across Day 3 09:00, then reopened at 09:00:15 -> reconcile_startup marks missed.
    clock.set_dt(_utc(2026, 12, 17, 9, 0, 15))
    restarted = sched_mod.ChatExportScheduleService(
        export_manager=manager,
        db_path=db_path,
        clock=clock.now,
        local_dt_fn=clock.local_dt,
        desktop_approved=lambda: True,
    )
    report = restarted.reconcile_startup()
    assert len(report["missed"]) == 1
    assert report["missed"][0]["slot"] == "2026-12-17T09:00"
    # Only the 1 explicit run_now job exists — 0 startup catch-up jobs!
    assert len([j for j in manager.list_jobs(account=ACCOUNT, background=True) if j.schedule_run_key]) == 1


def test_directory_replacement_and_concurrent_manual_export(
    rig, tmp_path: Path,
) -> None:
    destination = rig[1]
    manager = exports.ChatExportManager()
    _seed_manual_native_baseline(manager, destination)
    clock = FakeClock(_utc(2026, 12, 15, 8, 30, 0))
    svc = _make_scheduler(manager, clock, tmp_path / "sched.sqlite3")
    plan = _create_default_plan(svc, destination, schedule_time="09:00")

    # 1. Replace bound target directory with an identical-looking copy (different directory inode/identity!).
    moved = destination.with_name("detached-original")
    destination.rename(moved)
    shutil.copytree(moved, destination)
    sentinel = destination / "sentinel.txt"
    sentinel.write_bytes(b"new dir content")
    clock.set_dt(_utc(2026, 12, 15, 9, 0, 5))
    events = svc.tick()
    assert len(events) == 1
    assert events[0]["status"] == "failed"
    assert events[0]["errorCode"] == "target_replaced"
    assert sentinel.read_bytes() == b"new dir content"

    # Restore original directory to test concurrent manual export overtaking baseline.
    shutil.rmtree(destination)
    moved.rename(destination)
    table = "Msg_" + hashlib.md5(PEER.encode()).hexdigest()
    with closing(sqlite3.connect(rig[0] / "message_0.db")) as conn, conn:
        conn.execute(
            f"INSERT INTO {table} VALUES (?, ?, 1, ?, 2, ?, ?, NULL)",
            (60, SID + 60, 60, BASE + 11, "manual export update"),
        )
    manual2 = _seed_manual_native_baseline(manager, destination)
    manual2_bytes = (destination / STATE_FILE_NAME).read_bytes()
    assert manual2.status == "done"

    clock.set_dt(_utc(2026, 12, 16, 9, 0, 5))
    events2 = svc.tick()
    assert len(events2) == 1
    assert events2[0]["status"] == "failed"
    assert events2[0]["errorCode"] == "baseline_changed"
    # Manual export baseline was NOT overwritten and plan baseline was NOT blindly advanced.
    assert (destination / STATE_FILE_NAME).read_bytes() == manual2_bytes
    assert svc.list_plans(account=ACCOUNT)[0]["lastVerifiedBaselineSha256"] == plan["lastVerifiedBaselineSha256"]


def test_crash_recovery_before_after_enqueue_and_commit_blocks_uncertain_target(
    rig, tmp_path: Path,
) -> None:
    destination = rig[1]
    manager = exports.ChatExportManager()
    _seed_manual_native_baseline(manager, destination)
    db_path = tmp_path / "sched.sqlite3"
    clock = FakeClock(_utc(2026, 12, 15, 8, 30, 0))
    svc = _make_scheduler(manager, clock, db_path)
    plan = _create_default_plan(svc, destination, schedule_time="09:00")
    initial_sha = plan["lastVerifiedBaselineSha256"]
    binding_json = json.dumps({
        "selected": plan["selectedDir"],
        "target": plan["targetPath"],
        "selectedIdentity": native._directory_identity(Path(plan["selectedDir"])),
        "targetIdentity": plan["targetIdentity"],
    })

    # 1. Crash BEFORE enqueue: durable reservation exists with job_id=NULL and no queue job.
    with closing(sqlite3.connect(db_path)) as conn, conn:
        conn.execute(
            """
            INSERT INTO export_schedule_runs (
                run_id, run_key, plan_id, plan_revision, account, scheduled_local_slot, scheduled_at,
                status, job_id, expected_baseline_sha256, result_baseline_sha256, target_binding_json,
                missed_resolution, error_code, error_message, reconcile_note, created_at, started_at,
                finished_at, updated_at
            ) VALUES ('run_pre', ?, ?, 1, ?, '2026-12-15T08:40', ?, 'reserved', NULL, ?, NULL, ?, NULL, NULL, '', '', ?, NULL, NULL, ?)
            """,
            (f"{plan['planId']}:2026-12-15T08:40", plan["planId"], ACCOUNT, clock.now(), initial_sha, binding_json, clock.now(), clock.now()),
        )
    restarted1 = _make_scheduler(exports.ChatExportManager(), clock, db_path)
    restarted1.reconcile_startup()
    runs1 = {r["runId"]: r for r in restarted1.list_runs(plan["planId"], account=ACCOUNT)["runs"]}
    assert runs1["run_pre"]["status"] == "failed"
    assert runs1["run_pre"]["errorCode"] == "interrupted_before_enqueue"
    assert restarted1.list_plans(account=ACCOUNT)[0]["lastVerifiedBaselineSha256"] == initial_sha

    # 2. Crash AFTER enqueue (queue job persisted with run_key, DB still reserved with job_id=NULL).
    run_key_2 = f"{plan['planId']}:2026-12-15T08:45"
    with closing(sqlite3.connect(db_path)) as conn, conn:
        conn.execute(
            """
            INSERT INTO export_schedule_runs (
                run_id, run_key, plan_id, plan_revision, account, scheduled_local_slot, scheduled_at,
                status, job_id, expected_baseline_sha256, result_baseline_sha256, target_binding_json,
                missed_resolution, error_code, error_message, reconcile_note, created_at, started_at,
                finished_at, updated_at
            ) VALUES ('run_post_enq', ?, ?, 1, ?, '2026-12-15T08:45', ?, 'reserved', NULL, ?, NULL, ?, NULL, NULL, '', '', ?, NULL, NULL, ?)
            """,
            (run_key_2, plan["planId"], ACCOUNT, clock.now(), initial_sha, binding_json, clock.now(), clock.now()),
        )
    job2 = _submit(
        manager,
        usernames=[PEER],
        output_mode="folder",
        output_dir=str(destination),
        folder_name=destination.name,
        start_time=BASE + 1,
        end_time=BASE + 20,
        message_types=["text"],
        include_media=False,
        media_kinds=[],
        schedule_run_key=run_key_2,
        schedule_plan_id=plan["planId"],
        schedule_plan_revision=1,
    )
    _wait_all_jobs(manager)
    # Simulate process crash right after commit before job.json transitioned from finalizing -> done.
    job2_journal = job2.journal
    journal_data = json.loads(job2_journal.read_text(encoding="utf-8"))
    journal_data["status"] = "finalizing"
    job2_journal.write_text(json.dumps(journal_data), encoding="utf-8")

    # Restart reconciles via verify_native_receipt -> verifies existing result, NEVER blindly writes twice!
    fresh_manager = exports.ChatExportManager()
    restarted2 = _make_scheduler(fresh_manager, clock, db_path)
    restarted2.reconcile_startup()
    runs2 = {r["runId"]: r for r in restarted2.list_runs(plan["planId"], account=ACCOUNT)["runs"]}
    assert runs2["run_post_enq"]["jobId"] == job2.export_id
    assert runs2["run_post_enq"]["status"] == "unchanged"

    # 3. Crash DURING commit with corrupted/partial file -> restart reports 'uncertain',
    # NEVER advances baseline, and BLOCKS further scheduled writes to that target until reconciled!
    run_key_3 = f"{plan['planId']}:2026-12-15T09:00"
    table = "Msg_" + hashlib.md5(PEER.encode()).hexdigest()
    with closing(sqlite3.connect(rig[0] / "message_0.db")) as conn, conn:
        conn.execute(
            f"INSERT INTO {table} VALUES (?, ?, 1, ?, 2, ?, ?, NULL)",
            (70, SID + 70, 70, BASE + 12, "commit interrupted msg"),
        )
    clock.set_dt(_utc(2026, 12, 15, 9, 0, 5))
    ev3 = restarted2.tick()
    assert len(ev3) == 1
    _wait_all_jobs(fresh_manager)
    job3 = fresh_manager.get_job(ev3[0]["jobId"], account=ACCOUNT, background=True)
    assert job3 is not None
    # Simulate interrupted/corrupt commit: revert journal to finalizing AND tamper one exported file!
    j3_data = json.loads(job3.journal.read_text(encoding="utf-8"))
    j3_data["status"] = "finalizing"
    job3.journal.write_text(json.dumps(j3_data), encoding="utf-8")
    msg_file, = destination.glob("conversations/*/messages.json")
    orig_msg_bytes = msg_file.read_bytes()
    msg_file.write_bytes(orig_msg_bytes[:-1] + (b"X" if not orig_msg_bytes.endswith(b"X") else b"Y"))

    fresh_manager3 = exports.ChatExportManager()
    restarted3 = _make_scheduler(fresh_manager3, clock, db_path)
    restarted3.reconcile_startup()
    runs3 = {r["runId"]: r for r in restarted3.list_runs(plan["planId"], account=ACCOUNT)["runs"]}
    assert runs3[ev3[0]["runId"]]["status"] == "uncertain"
    plan_after_uncertain = restarted3.list_plans(account=ACCOUNT)[0]
    assert plan_after_uncertain["hasUncertainTarget"] is True
    assert plan_after_uncertain["lastVerifiedBaselineSha256"] == initial_sha

    # Next day's scheduled slot MUST be blocked from writing while target is uncertain!
    clock.set_dt(_utc(2026, 12, 16, 9, 0, 5))
    blocked = restarted3.tick()
    assert len(blocked) == 1
    assert blocked[0]["status"] == "failed"
    assert blocked[0]["errorCode"] == "target_uncertain_blocked"

    # Restoring the exact file and running verify resolves uncertain -> verified_change & advances baseline!
    msg_file.write_bytes(orig_msg_bytes)
    verified = restarted3.resolve_run(plan["planId"], ev3[0]["runId"], account=ACCOUNT, action="verify")
    assert verified["run"]["status"] == "verified_change"
    final_plan = restarted3.list_plans(account=ACCOUNT)[0]
    assert final_plan["hasUncertainTarget"] is False
    assert final_plan["lastVerifiedBaselineSha256"] == verified["run"]["resultBaselineSha256"]


def test_api_lifecycle_ordering_and_http_local_only_account_isolation(
    rig, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 1. Verify _running_services starts export scheduler AFTER open_queue and stops BEFORE shutdown_queue.
    events: list[str] = []

    class FakeExportScheduler:
        def __init__(self, **_kwargs):
            events.append("sched_init")

        async def start(self):
            events.append("sched_start")

        async def stop(self):
            events.append("sched_stop")

    async def fake_start_services():
        events.append("ai_start")

    async def fake_stop_services():
        events.append("ai_stop")

    from wechat_decrypt_tool.native_send.service import get_native_send_service

    monkeypatch.setattr(sched_mod, "ChatExportScheduleService", FakeExportScheduler)
    monkeypatch.setattr(ai_lifecycle, "start_services", fake_start_services)
    monkeypatch.setattr(ai_lifecycle, "stop_services", fake_stop_services)
    monkeypatch.setattr(exports.CHAT_EXPORT_MANAGER, "open_queue", lambda: events.append("queue_open"))
    monkeypatch.setattr(exports.CHAT_EXPORT_MANAGER, "shutdown_queue", lambda: events.append("queue_shutdown"))
    monkeypatch.setattr(api_module.SNAPSHOT_REFRESH, "shutdown", lambda: events.append("snapshot_shutdown"))
    monkeypatch.setattr(get_native_send_service(), "recover_startup", lambda: events.append("native_recover"))

    async def run_lifecycle():
        async with api_module._running_services():
            assert events.index("queue_open") < events.index("sched_start")

    asyncio.run(run_lifecycle())
    assert events.index("sched_stop") < events.index("queue_shutdown")


def test_http_schedules_local_only_and_account_isolation(
    rig, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    _copy_account(rig[0])
    destination = rig[1]
    manager = exports.ChatExportManager()
    _seed_manual_native_baseline(manager, destination)
    clock = FakeClock(_utc(2026, 12, 15, 8, 0, 0))
    svc = _make_scheduler(manager, clock, tmp_path / "http-sched.sqlite3")
    monkeypatch.setattr(chat_export, "CHAT_EXPORT_MANAGER", manager)
    monkeypatch.setattr(chat_export, "get_chat_export_schedule_service", lambda: svc)

    app = FastAPI()
    app.add_middleware(AppLockAccessMiddleware)
    app.include_router(chat_export.router)

    async def exercise_http():
        local_t = httpx.ASGITransport(app=app, client=("127.0.0.1", 5320))
        remote_t = httpx.ASGITransport(app=app, client=("192.0.2.99", 5320))
        async with httpx.AsyncClient(transport=local_t, base_url="http://127.0.0.1:6320") as local, \
                httpx.AsyncClient(transport=remote_t, base_url="http://127.0.0.1:6320") as remote:
            payload = {
                "account": ACCOUNT,
                "output_dir": str(destination),
                "folder_name": destination.name,
                "usernames": [PEER],
                "format": "json",
                "start_time": BASE + 1,
                "end_time": BASE + 20,
                "include_hidden": False,
                "include_official": False,
                "include_media": False,
                "media_kinds": [],
                "message_types": ["text"],
                "schedule_time": "09:15",
            }
            assert (await remote.post("/api/chat/exports/schedules", json=payload)).status_code == 403
            created = await local.post("/api/chat/exports/schedules", json=payload)
            assert created.status_code == 200, created.text
            plan_id = created.json()["schedule"]["planId"]

            # Other account cannot see, pause, or delete Account A's schedule.
            other_list = await local.get("/api/chat/exports/schedules", params={"account": OTHER})
            assert other_list.status_code == 200 and other_list.json()["schedules"] == []
            assert (await local.post(f"/api/chat/exports/schedules/{plan_id}/pause", params={"account": OTHER})).status_code == 404
            assert (await local.delete(f"/api/chat/exports/schedules/{plan_id}", params={"account": OTHER})).status_code == 404

            # Account A can list, pause, resume, view runs, and delete.
            own_list = await local.get("/api/chat/exports/schedules", params={"account": ACCOUNT})
            assert len(own_list.json()["schedules"]) == 1
            assert (await local.post(f"/api/chat/exports/schedules/{plan_id}/pause", params={"account": ACCOUNT})).status_code == 200
            assert (await local.post(f"/api/chat/exports/schedules/{plan_id}/resume", params={"account": ACCOUNT})).status_code == 200
            runs = await local.get(f"/api/chat/exports/schedules/{plan_id}/runs", params={"account": ACCOUNT})
            assert runs.status_code == 200 and runs.json()["runs"] == []
            assert (await local.delete(f"/api/chat/exports/schedules/{plan_id}", params={"account": ACCOUNT})).status_code == 200

    asyncio.run(exercise_http())


def test_delete_update_uncertain_queued_guards_verify_revision_and_stopped_run_now(
    rig, tmp_path: Path,
) -> None:
    destination = rig[1]
    second_dest = tmp_path / "second-dest"
    manager = exports.ChatExportManager()
    _seed_manual_native_baseline(manager, destination)
    _seed_manual_native_baseline(manager, second_dest)
    db_path = tmp_path / "guards.sqlite3"
    clock = FakeClock(_utc(2026, 12, 15, 8, 0, 0))
    svc = _make_scheduler(manager, clock, db_path)
    plan = _create_default_plan(svc, destination, schedule_time="09:00")
    other_plan = _create_default_plan(svc, second_dest, schedule_time="10:00")
    initial_sha = plan["lastVerifiedBaselineSha256"]
    binding_json = json.dumps({
        "selected": plan["selectedDir"],
        "target": plan["targetPath"],
        "selectedIdentity": native._directory_identity(Path(plan["selectedDir"])),
        "targetIdentity": plan["targetIdentity"],
    })

    # 1. delete_plan rejects when a run is 'queued'.
    with closing(sqlite3.connect(db_path)) as conn, conn:
        conn.execute(
            """
            INSERT INTO export_schedule_runs (
                run_id, run_key, plan_id, plan_revision, account, scheduled_local_slot, scheduled_at,
                status, job_id, expected_baseline_sha256, result_baseline_sha256, target_binding_json,
                missed_resolution, error_code, error_message, reconcile_note, created_at, started_at,
                finished_at, updated_at
            ) VALUES ('r_q', ?, ?, 1, ?, '2026-12-15T08:10', ?, 'queued', NULL, ?, NULL, ?, NULL, NULL, '', '', ?, NULL, NULL, ?)
            """,
            (f"{plan['planId']}:2026-12-15T08:10", plan["planId"], ACCOUNT, clock.now(), initial_sha, binding_json, clock.now(), clock.now()),
        )
    # Keep queued status from being reconciled away by temporarily mocking reconcile_active_runs for this check.
    orig_reconcile = svc.reconcile_active_runs
    svc.reconcile_active_runs = lambda **_kw: []
    try:
        with pytest.raises(sched_mod.ChatExportScheduleError) as q_del:
            svc.delete_plan(plan["planId"], account=ACCOUNT)
        assert q_del.value.code == "schedule_run_active"
    finally:
        svc.reconcile_active_runs = orig_reconcile

    # Transition r_q -> 'uncertain' to test uncertain guards on delete_plan & update_plan.
    with closing(sqlite3.connect(db_path)) as conn, conn:
        conn.execute("UPDATE export_schedule_runs SET status = 'uncertain' WHERE run_id = 'r_q'")

    # 2. delete_plan rejects with 409 target_uncertain_blocked when uncertain run exists.
    with pytest.raises(sched_mod.ChatExportScheduleError) as u_del:
        svc.delete_plan(plan["planId"], account=ACCOUNT)
    assert u_del.value.code == "target_uncertain_blocked"

    # 3. update_plan rejects editing the uncertain plan AND rejects retargeting another plan onto that uncertain directory.
    with pytest.raises(sched_mod.ChatExportScheduleError) as u_upd:
        svc.update_plan(plan["planId"], account=ACCOUNT, schedule_time="09:15")
    assert u_upd.value.code == "target_uncertain_blocked"

    with pytest.raises(sched_mod.ChatExportScheduleError) as u_retarget:
        svc.update_plan(
            other_plan["planId"],
            account=ACCOUNT,
            output_dir=str(destination),
            folder_name=destination.name,
            preview_confirmed=True,
        )
    assert u_retarget.value.code == "target_uncertain_blocked"

    # 4. resolve_run(action='verify') checks job.schedule_plan_revision & guards plan baseline advancement by revision.
    run_key_v = f"{plan['planId']}:2026-12-15T08:20"
    table = "Msg_" + hashlib.md5(PEER.encode()).hexdigest()
    with closing(sqlite3.connect(rig[0] / "message_0.db")) as conn, conn:
        conn.execute(
            f"INSERT INTO {table} VALUES (?, ?, 1, ?, 2, ?, ?, NULL)",
            (88, SID + 88, 88, BASE + 15, "verify revision guard msg"),
        )
    job_v = _submit(
        manager,
        usernames=[PEER],
        output_mode="folder",
        output_dir=str(destination),
        folder_name=destination.name,
        start_time=BASE + 1,
        end_time=BASE + 20,
        message_types=["text"],
        include_media=False,
        media_kinds=[],
        schedule_run_key=run_key_v,
        schedule_plan_id=plan["planId"],
        schedule_plan_revision=99,  # mismatched revision vs run.plan_revision=1
    )
    _wait_all_jobs(manager)
    with closing(sqlite3.connect(db_path)) as conn, conn:
        conn.execute("DELETE FROM export_schedule_runs WHERE run_id = 'r_q'")
        conn.execute(
            """
            INSERT INTO export_schedule_runs (
                run_id, run_key, plan_id, plan_revision, account, scheduled_local_slot, scheduled_at,
                status, job_id, expected_baseline_sha256, result_baseline_sha256, target_binding_json,
                missed_resolution, error_code, error_message, reconcile_note, created_at, started_at,
                finished_at, updated_at
            ) VALUES ('r_rev', ?, ?, 1, ?, '2026-12-15T08:20', ?, 'uncertain', ?, ?, NULL, ?, NULL, NULL, '', '', ?, NULL, NULL, ?)
            """,
            (run_key_v, plan["planId"], ACCOUNT, clock.now(), job_v.export_id, initial_sha, binding_json, clock.now(), clock.now()),
        )
    with pytest.raises(sched_mod.ChatExportScheduleError) as rev_err:
        svc.resolve_run(plan["planId"], "r_rev", account=ACCOUNT, action="verify")
    assert rev_err.value.code == "revision_mismatch"
    assert svc.list_plans(account=ACCOUNT)[0]["lastVerifiedBaselineSha256"] == initial_sha

    # Even if job revision matches run (1 == 1), if plan.revision has already advanced (e.g. 2 != 1),
    # verify marks run verified_change WITHOUT clobbering the newer plan revision's baseline.
    job_v.schedule_plan_revision = 1
    j_data = json.loads(job_v.journal.read_text(encoding="utf-8"))
    j_data["schedule"]["planRevision"] = 1
    job_v.journal.write_text(json.dumps(j_data), encoding="utf-8")
    with closing(sqlite3.connect(db_path)) as conn, conn:
        conn.execute("UPDATE export_schedule_plans SET revision = 2 WHERE plan_id = ?", (plan["planId"],))
    resolved_v = svc.resolve_run(plan["planId"], "r_rev", account=ACCOUNT, action="verify")
    assert resolved_v["run"]["status"] == "verified_change"
    assert svc.list_plans(account=ACCOUNT)[0]["lastVerifiedBaselineSha256"] == initial_sha

    # 5. resolve_run(action='run_now') while stopped raises 409 scheduler_stopped WITHOUT consuming missed run!
    with closing(sqlite3.connect(db_path)) as conn, conn:
        conn.execute(
            """
            INSERT INTO export_schedule_runs (
                run_id, run_key, plan_id, plan_revision, account, scheduled_local_slot, scheduled_at,
                status, job_id, expected_baseline_sha256, result_baseline_sha256, target_binding_json,
                missed_resolution, error_code, error_message, reconcile_note, created_at, started_at,
                finished_at, updated_at
            ) VALUES ('r_miss', ?, ?, 2, ?, '2026-12-15T08:30', ?, 'missed', NULL, ?, NULL, ?, NULL, 'app_closed', 'closed', '', ?, NULL, NULL, ?)
            """,
            (f"{plan['planId']}:2026-12-15T08:30", plan["planId"], ACCOUNT, clock.now(), initial_sha, binding_json, clock.now(), clock.now()),
        )
    svc._stopped = True
    with pytest.raises(sched_mod.ChatExportScheduleError) as stop_err:
        svc.resolve_run(plan["planId"], "r_miss", account=ACCOUNT, action="run_now")
    assert stop_err.value.code == "scheduler_stopped"
    runs_map = {r["runId"]: r for r in svc.list_runs(plan["planId"], account=ACCOUNT)["runs"]}
    assert runs_map["r_miss"]["status"] == "missed"
    assert runs_map["r_miss"]["missedResolution"] is None
    assert runs_map["r_miss"]["needsDecision"] is True
