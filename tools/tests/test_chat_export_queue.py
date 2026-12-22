"""Run the durable queue against an isolated, manually imported SQLite profile."""

from __future__ import annotations

import asyncio
import io
import json
import shutil
import subprocess
import sys
import threading
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from queue import Queue

from fastapi import FastAPI
import httpx
import pytest

from test_chat_export_formats import ACCOUNT, BASE, PEER, TEXT, rig
from wechat_decrypt_tool import chat_export_service as exports
from wechat_decrypt_tool.app_lock_access import AppLockAccessMiddleware
from wechat_decrypt_tool.archive_checksums import validate_zip_checksums
from wechat_decrypt_tool.credential_vault import get_credential_vault
from wechat_decrypt_tool.routers import chat_export


OTHER = "wxid_export_queue_other"
TIMEOUT = 12


def _admitted_epoch():
    epoch, error = get_credential_vault().authorize_request()
    assert error is None
    return epoch


def _submit(manager, **overrides):
    return manager.create_job(**({
        "account": ACCOUNT,
        "source": "decrypted",
        "scope": "selected",
        "usernames": [PEER],
        "export_format": "json",
        "start_time": BASE + 1,
        "end_time": BASE + 2,
        "include_hidden": False,
        "include_official": False,
        "include_media": False,
        "media_kinds": [],
        "message_types": ["text"],
        "output_dir": None,
        "allow_process_key_extract": False,
        "download_remote_media": False,
        "privacy_mode": False,
        "file_name": "queue-export",
        "background": True,
        "authorization_epoch": _admitted_epoch(),
    } | overrides))


def _join(thread):
    thread.join(TIMEOUT)
    assert not thread.is_alive(), thread.name


@pytest.fixture
def checksums_gate(rig, monkeypatch):
    """Block each real worker immediately before final checksum/publication."""
    entered = Queue()
    blocked = []
    opening = threading.Lock()
    closed = False
    write = exports.write_zip_checksums

    def pause_before_checksums(*args, **kwargs):
        with opening:
            if not closed:
                thread = threading.current_thread()
                release = threading.Event()
                blocked.append((thread, release))
                entered.put((thread, release))
            else:
                release = None
        if release is not None:
            assert release.wait(TIMEOUT), "test did not release export checkpoint"
        return write(*args, **kwargs)

    monkeypatch.setattr(exports, "write_zip_checksums", pause_before_checksums)
    try:
        yield entered
    finally:
        with opening:
            closed = True
            for _, release in blocked:
                release.set()
        for thread, _ in blocked:
            _join(thread)


def _release_next(entered):
    worker, release = entered.get(timeout=TIMEOUT)
    release.set()
    _join(worker)


def _assert_complete(job):
    assert job.status == "done", job.error
    assert job.zip_path is not None and job.zip_path.is_file()
    with zipfile.ZipFile(job.zip_path) as archive:
        verified = validate_zip_checksums(archive)
        message_path, = (name for name in verified if name.endswith("/messages.json"))
        message = json.loads(archive.read(message_path))["messages"][0]
        assert message["content"] == TEXT
        assert json.loads(archive.read("manifest.json"))["exportId"] == job.export_id


def _copy_account(account):
    second = account.with_name(OTHER)
    shutil.copytree(account, second)
    (second / "account.json").write_text(json.dumps({"username": OTHER}), encoding="utf-8")


def test_background_zip_survives_manager_restart_and_is_account_scoped(rig, checksums_gate, monkeypatch):
    account = rig[0]
    _copy_account(account)
    manager = exports.ChatExportManager()
    job = _submit(manager)
    _release_next(checksums_gate)
    _assert_complete(job)
    with zipfile.ZipFile(job.zip_path) as archive:
        assert json.loads(archive.read("manifest.json"))["account"] == ACCOUNT
        assert all(OTHER.encode() not in archive.read(name) for name in archive.namelist())
    assert job.zip_path.is_relative_to(account.parents[1] / "exports" / ACCOUNT)
    assert job.to_public_dict()["background"] is True

    reopened = exports.ChatExportManager()
    persisted = reopened.get_job(job.export_id, account=ACCOUNT, background=True)
    _assert_complete(persisted)
    assert persisted.zip_path == job.zip_path
    assert reopened.list_jobs(account=OTHER, background=True) == []
    assert reopened.get_job(job.export_id, account=OTHER, background=True) is None
    assert not reopened.pause_job(job.export_id, account=OTHER)
    assert not reopened.resume_job(job.export_id, account=OTHER, authorization_epoch=_admitted_epoch())
    assert not reopened.cancel_job(job.export_id, account=OTHER, background=True)
    with pytest.raises(exports.ChatExportQueueConflict):
        reopened.pause_job(job.export_id, account=ACCOUNT)

    output = account.parents[1]
    moved = output.with_name("relocated-output")
    shutil.copytree(output, moved)
    monkeypatch.setenv("WECHAT_TOOL_OUTPUT_DIR", str(moved))
    relocated = exports.ChatExportManager().get_job(job.export_id, account=ACCOUNT, background=True)
    _assert_complete(relocated)
    assert relocated.zip_path == moved / job.zip_path.relative_to(output)


def test_running_pause_preserves_intent_and_resume_executes_after_restart(rig, checksums_gate):
    manager = exports.ChatExportManager()
    job = _submit(manager)
    worker, release = checksums_gate.get(timeout=TIMEOUT)
    try:
        assert manager.pause_job(job.export_id, account=ACCOUNT)
        assert job.status == "pausing"
    finally:
        release.set()
    _join(worker)
    assert job.status == "paused"
    assert job.zip_path is None
    assert not list((rig[0].parents[1] / "exports" / ACCOUNT).rglob("*.part"))

    reopened = exports.ChatExportManager()
    paused = reopened.get_job(job.export_id, account=ACCOUNT, background=True)
    assert paused.status == "paused"
    assert not paused.to_public_dict()["zipReady"]
    assert checksums_gate.empty()
    assert reopened.resume_job(job.export_id, account=ACCOUNT, authorization_epoch=_admitted_epoch())
    _release_next(checksums_gate)
    _assert_complete(reopened.get_job(job.export_id, account=ACCOUNT, background=True))


def test_shutdown_waits_for_writer_and_restart_requires_explicit_resume(rig, checksums_gate):
    manager = exports.ChatExportManager()
    manager.set_queue_concurrency(1)
    running = _submit(manager)
    worker, release = checksums_gate.get(timeout=TIMEOUT)
    waiting = _submit(manager)
    with ThreadPoolExecutor(max_workers=1) as executor:
        shutdown = executor.submit(manager.shutdown_queue)
        try:
            assert running.cancel_event.wait(TIMEOUT)
            assert not shutdown.done()
            with pytest.raises(exports.ChatExportQueueConflict):
                _submit(manager)
        finally:
            release.set()
        shutdown.result(timeout=TIMEOUT)
    assert not worker.is_alive()
    reopened = exports.ChatExportManager()
    for job in (running, waiting):
        assert json.loads(job.journal.read_text(encoding="utf-8"))["status"] == "paused"
        paused = reopened.get_job(job.export_id, account=ACCOUNT, background=True)
        assert paused.status == "paused" and paused.zip_path is None
    assert checksums_gate.empty()
    assert reopened.resume_job(running.export_id, account=ACCOUNT, authorization_epoch=_admitted_epoch())
    _release_next(checksums_gate)
    _assert_complete(reopened.get_job(running.export_id, account=ACCOUNT, background=True))
    assert reopened.get_job(waiting.export_id, account=ACCOUNT, background=True).status == "paused"


def test_concurrency_caps_active_jobs_and_queued_cancel_never_dispatches(rig, checksums_gate):
    manager = exports.ChatExportManager()
    manager.set_queue_concurrency(1)
    first = _submit(manager)
    worker_a, release_a = checksums_gate.get(timeout=TIMEOUT)
    second = _submit(manager)
    third = _submit(manager)
    try:
        assert (first.status, second.status, third.status) == ("running", "queued", "queued")
        manager.set_queue_concurrency(2)
        worker_b, release_b = checksums_gate.get(timeout=TIMEOUT)
        try:
            assert worker_a is not worker_b and worker_a.is_alive() and worker_b.is_alive()
            assert third.status == "queued"
            assert manager.pause_job(third.export_id, account=ACCOUNT)
            assert third.status == "paused"
            assert manager.cancel_job(third.export_id, account=ACCOUNT, background=True)
            assert third.status == "cancelled"
        finally:
            release_b.set()
        _join(worker_b)
    finally:
        release_a.set()
    _join(worker_a)
    _assert_complete(first)
    _assert_complete(second)
    assert first.zip_path != second.zip_path
    assert checksums_gate.empty()
    reopened = exports.ChatExportManager()
    assert reopened.get_queue_concurrency() == 2
    cancelled = reopened.get_job(third.export_id, account=ACCOUNT, background=True)
    assert cancelled.status == "cancelled" and cancelled.zip_path is None
    with pytest.raises(exports.ChatExportQueueConflict):
        reopened.resume_job(third.export_id, account=ACCOUNT, authorization_epoch=_admitted_epoch())


def test_failed_resume_stays_paused_when_another_worker_frees_a_slot(rig, checksums_gate, monkeypatch, caplog):
    manager = exports.ChatExportManager()
    manager.set_queue_concurrency(1)
    first = _submit(manager)
    paused = _submit(manager)
    assert manager.pause_job(paused.export_id, account=ACCOUNT)
    journal = paused.journal.read_bytes()

    def denied(*args, **kwargs):
        raise PermissionError("fixture denied the resume journal write at private-path-sentinel")

    app = FastAPI()
    app.add_middleware(AppLockAccessMiddleware)
    app.include_router(chat_export.router)
    monkeypatch.setattr(chat_export, "CHAT_EXPORT_MANAGER", manager)

    async def request():
        transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 5300))
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:6300") as client:
            return await client.post(f"/api/chat/exports/{paused.export_id}/resume", params={"account": ACCOUNT})

    with monkeypatch.context() as patch:
        patch.setattr(exports, "write_record", denied)
        response = asyncio.run(request())
    assert response.status_code == 500
    assert "无法读写后台导出任务记录" in response.json()["detail"]
    assert "private-path-sentinel" not in response.text
    assert "fixture denied the resume journal write" in caplog.text

    _release_next(checksums_gate)
    _assert_complete(first)
    assert paused.journal.read_bytes() == journal
    assert paused.status == "paused"
    assert paused.export_id not in manager._queue_active
    assert checksums_gate.empty()
    assert manager.resume_job(paused.export_id, account=ACCOUNT, authorization_epoch=_admitted_epoch())
    _release_next(checksums_gate)
    _assert_complete(paused)


@pytest.mark.parametrize("operation", ["pause", "cancel"])
@pytest.mark.parametrize("current", ["queued", "running"])
def test_failed_pause_or_cancel_does_not_stop_a_worker(rig, checksums_gate, monkeypatch, operation, current):
    manager = exports.ChatExportManager()
    manager.set_queue_concurrency(1)
    first = _submit(manager)
    job = _submit(manager) if current == "queued" else first
    assert job.status == current
    journal = job.journal.read_bytes()

    def denied(*args, **kwargs):
        raise PermissionError("fixture denied the control journal write")

    with monkeypatch.context() as patch:
        patch.setattr(exports, "write_record", denied)
        with pytest.raises(PermissionError, match="control journal write"):
            control = manager.pause_job if operation == "pause" else manager.cancel_job
            control(job.export_id, account=ACCOUNT)

    assert job.journal.read_bytes() == journal
    assert job.status == current
    assert not job.cancel_event.is_set()
    assert not job.cancel_requested and not job.pause_requested
    _release_next(checksums_gate)
    _assert_complete(first)
    if current == "queued":
        _release_next(checksums_gate)
    _assert_complete(job)


@pytest.mark.parametrize("operation", ["create", "resume"])
def test_invalid_concurrency_does_not_admit_work(rig, checksums_gate, operation):
    manager = exports.ChatExportManager()
    manager.set_queue_concurrency(1)
    first = _submit(manager)
    paused = _submit(manager)
    assert manager.pause_job(paused.export_id, account=ACCOUNT)
    old_record = paused.journal.read_bytes()
    settings = manager._queue_limit_path()
    settings.write_bytes(b'{"concurrency": 6}')
    try:
        with pytest.raises((ValueError, RuntimeError), match="(?i)concurrency|并发"):
            if operation == "create":
                _submit(manager)
            else:
                manager.resume_job(paused.export_id, account=ACCOUNT, authorization_epoch=_admitted_epoch())
        assert set(paused.journal.parent.parent.glob("*/job.json")) == {first.journal, paused.journal}
        assert paused.journal.read_bytes() == old_record
        assert paused.status == "paused"
        assert settings.read_bytes() == b'{"concurrency": 6}'
    finally:
        manager.set_queue_concurrency(1)
    _release_next(checksums_gate)
    _assert_complete(first)
    assert paused.export_id not in manager._queue_active


def test_failed_stale_job_write_does_not_fail_limit_change_or_block_next_job(rig, checksums_gate, monkeypatch, caplog):
    manager = exports.ChatExportManager()
    manager.set_queue_concurrency(1)
    first = _submit(manager)
    worker_a, release_a = checksums_gate.get(timeout=TIMEOUT)
    stale = _submit(manager)
    later = _submit(manager)
    stale.authorization_epoch = -1
    stale_journal = stale.journal.read_bytes()
    save = exports.write_record

    def refuse_stale(path, record, **kwargs):
        if path == stale.journal and record["status"] == "paused":
            raise PermissionError("fixture denied the stale job journal write")
        return save(path, record, **kwargs)

    monkeypatch.setattr(exports, "write_record", refuse_stale)
    try:
        assert manager.set_queue_concurrency(2) == 2
        assert manager.get_queue_concurrency() == 2
        _release_next(checksums_gate)
        _assert_complete(later)
        assert stale.status == "queued" and stale.journal.read_bytes() == stale_journal
        assert stale.export_id not in manager._queue_active
    finally:
        release_a.set()
        _join(worker_a)
    _assert_complete(first)
    assert "fixture denied the stale job journal write" in caplog.text


def test_corrupt_settings_stop_dispatch_until_explicit_http_repair(rig, checksums_gate, monkeypatch, caplog):
    manager = exports.ChatExportManager()
    first = _submit(manager)
    waiting = _submit(manager)
    paused = _submit(manager)
    assert manager.pause_job(paused.export_id, account=ACCOUNT)
    settings = manager._queue_limit_path()
    settings.write_bytes(b'{broken')

    app = FastAPI()
    app.add_middleware(AppLockAccessMiddleware)
    app.include_router(chat_export.router)
    monkeypatch.setattr(chat_export, "CHAT_EXPORT_MANAGER", manager)
    expected = "chat_export_queue_settings_invalid"
    endpoint = "/api/chat/exports"

    async def request():
        local = httpx.ASGITransport(app=app, client=("127.0.0.1", 5300))
        async with httpx.AsyncClient(transport=local, base_url="http://127.0.0.1:6300") as client:
            options = {"account": ACCOUNT, "background": "true"}
            listed = await client.get(endpoint, params=options)
            created = await client.post(endpoint, json={"account": ACCOUNT, "usernames": [PEER], "background": True})
            resumed = await client.post(f"{endpoint}/{paused.export_id}/resume", params={"account": ACCOUNT})
            for response in (listed, created, resumed):
                assert response.status_code == 409, response.text
                assert response.json()["detail"]["code"] == expected
                assert str(settings) not in response.json()["detail"]["message"]
            await asyncio.to_thread(_release_next, checksums_gate)
            _assert_complete(first)
            assert waiting.status == "queued" and paused.status == "paused"
            assert checksums_gate.empty()
            assert settings.read_bytes() == b'{broken'
            assert (await client.patch(f"{endpoint}/queue", json={"concurrency": 0})).status_code == 422
            assert settings.read_bytes() == b'{broken'

            repaired = await client.patch(f"{endpoint}/queue", json={"concurrency": 2})
            assert repaired.status_code == 200 and repaired.json() == {"concurrency": 2}
            await asyncio.to_thread(_release_next, checksums_gate)
            _assert_complete(waiting)
            response = await client.get(endpoint, params=options)
            assert response.status_code == 200 and response.json()["concurrency"] == 2
            assert {job["exportId"]: job["status"] for job in response.json()["jobs"]} == {
                first.export_id: "done", waiting.export_id: "done", paused.export_id: "paused",
            }

    asyncio.run(request())
    assert "dispatch stopped: cannot read valid queue settings" in caplog.text
    assert json.loads(settings.read_bytes()) == {"concurrency": 2}


def test_unreadable_queue_settings_are_not_replaced(rig, monkeypatch, caplog):
    manager = exports.ChatExportManager()
    manager.set_queue_concurrency(2)
    settings = manager._queue_limit_path()
    original = settings.read_bytes()
    read = Path.read_text

    def deny_settings_read(path, *args, **kwargs):
        if path == settings:
            raise PermissionError("fixture denied the settings read")
        return read(path, *args, **kwargs)

    app = FastAPI()
    app.add_middleware(AppLockAccessMiddleware)
    app.include_router(chat_export.router)
    monkeypatch.setattr(chat_export, "CHAT_EXPORT_MANAGER", manager)
    monkeypatch.setattr(Path, "read_text", deny_settings_read)

    async def request():
        local = httpx.ASGITransport(app=app, client=("127.0.0.1", 5300))
        async with httpx.AsyncClient(transport=local, base_url="http://127.0.0.1:6300") as client:
            endpoint = "/api/chat/exports"
            for response in (
                await client.get(endpoint, params={"account": ACCOUNT, "background": "true"}),
                await client.patch(f"{endpoint}/queue", json={"concurrency": 5}),
            ):
                assert response.status_code == 500
                assert response.json()["detail"]["code"] == "chat_export_queue_settings_unreadable"

    asyncio.run(request())
    assert settings.read_bytes() == original
    assert "fixture denied the settings read" in caplog.text


def test_epoch_change_before_publication_never_produces_ready_output(rig, checksums_gate):
    manager = exports.ChatExportManager()
    admitted_epoch = _admitted_epoch()
    job = _submit(manager, authorization_epoch=admitted_epoch)
    worker, release = checksums_gate.get(timeout=TIMEOUT)
    try:
        # A lock followed by another authorized request does not revive the old epoch.
        get_credential_vault().lock_session()
        assert _admitted_epoch() != admitted_epoch
    finally:
        release.set()
    _join(worker)
    assert job.status == "paused", (job.status, job.error)
    assert job.zip_path is None
    assert not list((rig[0].parents[1] / "exports" / ACCOUNT).rglob("*.zip"))
    with pytest.raises(exports.ChatExportQueueConflict):
        _submit(manager, authorization_epoch=admitted_epoch)
    with pytest.raises(exports.ChatExportQueueConflict):
        manager.resume_job(job.export_id, account=ACCOUNT, authorization_epoch=admitted_epoch)
    assert manager.resume_job(job.export_id, account=ACCOUNT, authorization_epoch=_admitted_epoch())
    _release_next(checksums_gate)
    _assert_complete(job)


def _crash_profile_child(command, flag):
    result = subprocess.run(
        [sys.executable, "-c", command, str(Path(__file__).parent), flag],
        capture_output=True, encoding="utf-8", errors="replace", timeout=TIMEOUT * 2, check=False,
    )
    assert result.returncode == 23, result.stderr
    return result.stdout.strip().splitlines()[-1].split()


@pytest.mark.parametrize("cancel_running", [False, True])
def test_abrupt_exit_recovers_waiting_and_respects_acknowledged_cancel(rig, cancel_running):
    running_id, waiting_id = _crash_profile_child("""
import os, sys, threading
sys.path.insert(0, sys.argv[1])
import test_chat_export_queue as test
from wechat_decrypt_tool import chat_export_service as exports
entered = threading.Event()
publish = threading.Event()
def wait(*args, **kwargs):
    entered.set()
    publish.wait()
exports.write_zip_checksums = wait
manager = exports.ChatExportManager()
manager.set_queue_concurrency(1)
running = test._submit(manager)
assert entered.wait(test.TIMEOUT)
waiting = test._submit(manager)
assert (running.status, waiting.status) == ('running', 'queued')
if sys.argv[2] == 'cancelled':
    assert manager.cancel_job(running.export_id, account=test.ACCOUNT, background=True)
print(running.export_id, waiting.export_id, flush=True)
os._exit(23)
""", "cancelled" if cancel_running else "paused")
    reopened = exports.ChatExportManager()
    recovered = {
        job.export_id: job for job in reopened.list_jobs(account=ACCOUNT, background=True)
    }
    assert recovered.keys() == {running_id, waiting_id}
    assert recovered[running_id].status == ("cancelled" if cancel_running else "paused")
    assert recovered[waiting_id].status == "paused"
    assert all(job.zip_path is None for job in recovered.values())
    assert not list((rig[0].parents[1] / "exports" / ACCOUNT).rglob("*.zip"))
    assert not list((rig[0].parents[1] / "exports" / ACCOUNT).rglob("*.part"))


@pytest.mark.parametrize("published", [False, True])
def test_crash_around_atomic_publication_only_recovers_published_archive(rig, published):
    export_id, = _crash_profile_child("""
import os, sys, threading
sys.path.insert(0, sys.argv[1])
import test_chat_export_queue as test
from wechat_decrypt_tool import chat_export_service as exports
entered = threading.Event()
finish = threading.Event()
publish = exports._publish_temp_file
def interrupt(*args, **kwargs):
    if sys.argv[2] == 'published':
        publish(*args, **kwargs)
    entered.set()
    finish.wait()
exports._publish_temp_file = interrupt
manager = exports.ChatExportManager()
job = test._submit(manager)
assert entered.wait(test.TIMEOUT)
assert job.status == 'finalizing'
print(job.export_id, flush=True)
os._exit(23)
""", "published" if published else "missing")
    reopened = exports.ChatExportManager()
    recovered = reopened.get_job(export_id, account=ACCOUNT, background=True)
    assert not list((rig[0].parents[1] / "exports" / ACCOUNT).rglob("*.part"))
    if published:
        _assert_complete(recovered)
    else:
        assert recovered.status == "error" and recovered.error
        assert recovered.zip_path is None
        assert not recovered.to_public_dict()["zipReady"]


def test_finalizing_receipt_refuses_another_jobs_checksum_valid_zip(rig, checksums_gate):
    manager = exports.ChatExportManager()
    job = _submit(manager)
    _release_next(checksums_gate)
    _assert_complete(job)
    receipt = job.zip_path.with_name("job.json")
    journal = json.loads(receipt.read_text(encoding="utf-8"))
    assert journal["status"] == "done"
    journal.update(status="finalizing", finishedAt=None)
    receipt.write_text(json.dumps(journal), encoding="utf-8")
    another = _submit(manager)
    _release_next(checksums_gate)
    _assert_complete(another)
    shutil.copyfile(another.zip_path, job.zip_path)

    reopened = exports.ChatExportManager()
    recovered = reopened.get_job(job.export_id, account=ACCOUNT, background=True)
    assert recovered.status == "error" and recovered.error
    assert recovered.zip_path is None
    assert not recovered.to_public_dict()["zipReady"]


def test_background_http_requires_local_and_exact_account(rig, checksums_gate, monkeypatch):
    _copy_account(rig[0])
    app = FastAPI()
    app.add_middleware(AppLockAccessMiddleware)
    app.include_router(chat_export.router)
    monkeypatch.setattr(chat_export, "CHAT_EXPORT_MANAGER", exports.ChatExportManager())
    base = "http://127.0.0.1:6300"
    endpoint = "/api/chat/exports"

    async def request():
        local = httpx.ASGITransport(app=app, client=("127.0.0.1", 5300))
        remote = httpx.ASGITransport(app=app, client=("192.0.2.14", 5300))
        params = {"account": ACCOUNT, "background": "true"}
        async with httpx.AsyncClient(transport=remote, base_url=base) as client:
            assert (await client.get(endpoint, params=params)).status_code == 403
        async with httpx.AsyncClient(transport=local, base_url=base) as client:
            response = await client.post(endpoint, json={
                "account": ACCOUNT, "background": True, "usernames": [PEER],
                "include_media": False, "file_name": "queue-http-fixture",
            })
            assert response.status_code == 200, response.text
            export_id = response.json()["job"]["exportId"]
            await asyncio.to_thread(_release_next, checksums_gate)
            jobs = await client.get(endpoint, params=params)
            assert jobs.status_code == 200, jobs.text
            assert [item["exportId"] for item in jobs.json()["jobs"]] == [export_id]
            download = f"{endpoint}/{export_id}/download"
            assert (await client.get(download)).status_code == 404
            assert (await client.post(f"{endpoint}/{export_id}/commit")).status_code == 404
            assert (await client.get(download, params={"account": OTHER})).status_code == 404
            ready = await client.get(download, params={"account": ACCOUNT})
            assert ready.status_code == 200, ready.text
            assert "queue-http-fixture.zip" in ready.headers["content-disposition"]
            with zipfile.ZipFile(io.BytesIO(ready.content)) as archive:
                assert "manifest.json" in validate_zip_checksums(archive)

    asyncio.run(request())


def test_running_journal_failure_never_reports_a_worker_and_does_not_block_next_job(rig, checksums_gate, monkeypatch):
    save = exports.write_record

    def refuse_running(path, record, **kwargs):
        if record.get("status") == "running" and record["options"]["fileName"] == "no-journal.zip":
            raise PermissionError("fixture denied the running journal write")
        return save(path, record, **kwargs)

    monkeypatch.setattr(exports, "write_record", refuse_running)
    manager = exports.ChatExportManager()
    broken = _submit(manager, file_name="no-journal")
    assert broken.status == "error" and "denied the running journal" in broken.error
    assert not manager._queue_active
    fresh = _submit(manager)
    _release_next(checksums_gate)
    _assert_complete(fresh)


def test_background_temporary_archive_never_overwrites_an_existing_file(rig, monkeypatch):
    save = exports.write_record
    started = Queue()
    launch = exports.start_snapshot_thread

    def place_existing(path, record, **kwargs):
        if record.get("status") == "running":
            path.with_name("result.part").write_bytes(b"do not overwrite an existing temporary archive")
        return save(path, record, **kwargs)

    def record_worker(*args, **kwargs):
        worker = launch(*args, **kwargs)
        started.put(worker)
        return worker

    monkeypatch.setattr(exports, "write_record", place_existing)
    monkeypatch.setattr(exports, "start_snapshot_thread", record_worker)
    manager = exports.ChatExportManager()
    job = _submit(manager)
    _join(started.get(timeout=TIMEOUT))
    assert job.status == "error"
    assert job.journal.with_name("result.part").read_bytes() == b"do not overwrite an existing temporary archive"
    assert not job.journal.with_name("result.zip").exists()


def test_http_does_not_admit_an_old_request_after_epoch_changes(rig, monkeypatch):
    manager = exports.ChatExportManager()
    monkeypatch.setattr(chat_export, "CHAT_EXPORT_MANAGER", manager)

    class AdvanceEpochAfterAdmission:
        def __init__(self, app):
            self.app = app

        async def __call__(self, scope, receive, send):
            get_credential_vault().lock_session()
            await self.app(scope, receive, send)

    app = FastAPI()
    app.add_middleware(AdvanceEpochAfterAdmission)
    app.add_middleware(AppLockAccessMiddleware)
    app.include_router(chat_export.router)

    async def request():
        local = httpx.ASGITransport(app=app, client=("127.0.0.1", 5300))
        async with httpx.AsyncClient(transport=local, base_url="http://127.0.0.1:6300") as client:
            return await client.post("/api/chat/exports", json={
                "account": ACCOUNT, "background": True, "usernames": [PEER], "include_media": False,
            })

    response = asyncio.run(request())
    assert response.status_code == 423, response.text
    assert manager.list_jobs(account=ACCOUNT, background=True) == []


@pytest.mark.parametrize("overrides", [
    {"account": None},
    {"output_mode": "folder", "output_dir": "native-destination"},
    {"allow_process_key_extract": True},
    {"download_remote_media": True},
    {"transcribe_voice": True},
    {"encrypt": True, "content_key": bytearray(b"K" * 32)},
])
def test_background_refuses_transient_only_or_implicit_options_before_dispatch(rig, monkeypatch, overrides):
    def unexpected(*args, **kwargs):
        pytest.fail("an unsupported durable job acquired a worker")

    monkeypatch.setattr(exports, "start_snapshot_thread", unexpected)
    manager = exports.ChatExportManager()
    with pytest.raises(ValueError):
        _submit(manager, **overrides)
    assert manager.list_jobs(account=ACCOUNT, background=True) == []
