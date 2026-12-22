"""Verify desktop incremental jobs against an isolated SQLite account and destination."""

from __future__ import annotations

import asyncio
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
from queue import Queue
import shutil
import sqlite3
import subprocess
import threading

import pytest

from test_chat_export_folder_queue import API, _app, _client, finished_workers
from test_chat_export_formats import ACCOUNT, BASE, PEER, SID, TEXT, _add_images, rig
from test_chat_export_queue import OTHER, TIMEOUT, _admitted_epoch, _copy_account, _crash_profile_child, _submit
from wechat_decrypt_tool import chat_export_service as exports
from wechat_decrypt_tool.chat_incremental_export import STATE_FILE_NAME
from wechat_decrypt_tool.routers import chat_export


@pytest.fixture
def destination(rig):
    target = rig[1]
    target.mkdir()
    return target


def _native(manager, destination, **overrides):
    return _submit(
        manager,
        **({"output_mode": "folder", "output_dir": str(destination), "folder_name": destination.name} | overrides),
    )


def _verified_folder(job, destination):
    assert job.status == "done", job.error
    public = job.to_public_dict()
    assert public["background"] is True
    assert public["folderReady"] is True and Path(public["folderPath"]) == destination
    assert not public["filesReady"] and not public["zipReady"]
    assert job.zip_path is None and not job.staged_files
    state = (destination / STATE_FILE_NAME).read_bytes()
    for relative, metadata in json.loads(state)["files"].items():
        output = (destination / relative).read_bytes()
        assert len(output) == metadata["size"]
        assert hashlib.sha256(output).hexdigest() == metadata["sha256"]
    return state


def _link_directory(link, target):
    if os.name != "nt":
        return link.symlink_to(target, target_is_directory=True)
    subprocess.run(
        [
            "powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
            "New-Item -ItemType Junction -Path $env:XWECHAT_FIXTURE_LINK "
            "-Target $env:XWECHAT_FIXTURE_TARGET -ErrorAction Stop | Out-Null",
        ],
        env=os.environ | {"XWECHAT_FIXTURE_LINK": str(link), "XWECHAT_FIXTURE_TARGET": str(target)},
        check=True,
        capture_output=True,
        timeout=TIMEOUT,
    )


def test_native_folder_reuses_media_and_preserves_the_noop_baseline_bytes_and_mtime(
    rig, destination, finished_workers,
):
    image, _ = _add_images(rig[0])
    table = "Msg_" + hashlib.md5(PEER.encode()).hexdigest()
    with closing(sqlite3.connect(rig[0] / "message_0.db")) as connection, connection:
        connection.execute(f"DELETE FROM {table} WHERE local_id = 8")
    manager = exports.ChatExportManager()
    options = {
        "include_media": True, "media_kinds": ["image"],
        "message_types": ["text", "image"], "end_time": BASE + 4,
    }
    first = _native(manager, destination, **options)
    finished_workers()
    state = _verified_folder(first, destination)
    baseline = destination / STATE_FILE_NAME
    media, = destination.glob("media/images/*.png")
    assert media.read_bytes() == image
    payload, = destination.glob("conversations/*/messages.json")
    assert TEXT in [message["content"] for message in json.loads(payload.read_bytes())["messages"]]

    # A no-op must retain the admitted raw bytes as well as the managed resources.
    state += b"\n\t"
    baseline.write_bytes(state)
    before = baseline.stat().st_mtime_ns, media.stat().st_mtime_ns
    user_file = destination / "my-export-notes.txt"
    user_file.write_bytes(b"outside the incremental baseline")
    second = _native(manager, destination, **options)
    finished_workers()
    assert _verified_folder(second, destination) == state
    assert (baseline.stat().st_mtime_ns, media.stat().st_mtime_ns) == before
    assert user_file.read_bytes() == b"outside the incremental baseline"
    assert second.to_public_dict()["incremental"]["filesReused"] >= 1

    fresh = exports.ChatExportManager().get_job(second.export_id, account=ACCOUNT, background=True)
    assert _verified_folder(fresh, destination) == state


def test_selected_parent_adds_one_child_and_old_immediate_export_updates_that_same_child(
    destination, finished_workers,
):
    untouched = destination / "organizer.txt"
    untouched.write_bytes(b"file outside the selected archive child")
    target = destination / "desk-incremental"
    manager = exports.ChatExportManager()
    background = _native(manager, destination, folder_name=target.name)
    finished_workers()
    state = _verified_folder(background, target)
    immediate = _native(manager, target, background=False)
    finished_workers()
    assert immediate.status == "done", immediate.error
    assert Path(immediate.to_public_dict()["folderPath"]) == target
    assert (target / STATE_FILE_NAME).read_bytes() == state
    assert untouched.read_bytes() == b"file outside the selected archive child"
    assert not (destination / STATE_FILE_NAME).exists()


def test_immediate_reset_cannot_rebind_to_another_baseline_after_admission(
    destination, finished_workers, monkeypatch,
):
    manager = exports.ChatExportManager()
    initial = _native(manager, destination)
    finished_workers()
    state = _verified_folder(initial, destination)
    started, continue_work = threading.Event(), threading.Event()
    real_run = manager._run_job_safe

    def delayed_run(*args, **kwargs):
        started.set()
        assert continue_work.wait(TIMEOUT)
        real_run(*args, **kwargs)

    monkeypatch.setattr(manager, "_run_job_safe", delayed_run)
    job = _native(manager, destination, background=False, reset_baseline=True)
    try:
        assert started.wait(TIMEOUT)
        (destination / STATE_FILE_NAME).write_bytes(state + b"\n\t")
    finally:
        continue_work.set()
    finished_workers()
    assert job.status == "error" and "基线已变更" in job.error
    assert (destination / STATE_FILE_NAME).read_bytes() == state + b"\n\t"


def test_completed_history_does_not_advertise_a_replaced_folder(destination, finished_workers):
    manager = exports.ChatExportManager()
    job = _native(manager, destination)
    finished_workers()
    _verified_folder(job, destination)
    assert job.to_public_dict()["folderUnavailable"] is False
    destination.rename(destination.with_name("previous-export"))
    destination.mkdir()
    reopened = exports.ChatExportManager().get_job(job.export_id, account=ACCOUNT, background=True)
    assert reopened.status == "done"
    assert reopened.to_public_dict()["folderReady"] is False
    assert reopened.to_public_dict()["folderPath"] == ""
    assert reopened.to_public_dict()["folderUnavailable"] is True


@pytest.mark.parametrize("conflict", ["none", "baseline-bytes", "directory-identity"])
def test_resumed_native_job_rejects_a_changed_admitted_destination(
    destination, finished_workers, monkeypatch, conflict,
):
    manager = exports.ChatExportManager()
    first = _native(manager, destination)
    finished_workers()
    state = _verified_folder(first, destination)
    renderer = exports.materialize_folder_archive
    hold = threading.Event()
    staged = threading.Event()

    def wait(*args, **kwargs):
        result = renderer(*args, **kwargs)
        staged.set()
        assert hold.wait(TIMEOUT), "test did not release the staged native export"
        return result

    monkeypatch.setattr(exports, "materialize_folder_archive", wait)
    paused = _native(manager, destination)
    try:
        assert staged.wait(TIMEOUT), (paused.status, paused.error)
        assert manager.pause_job(paused.export_id, account=ACCOUNT)
    finally:
        hold.set()
    finished_workers()
    assert paused.status == "paused", paused.error
    assert (destination / STATE_FILE_NAME).read_bytes() == state
    monkeypatch.setattr(exports, "materialize_folder_archive", renderer)

    if conflict == "baseline-bytes":
        state += b"\n\n"
        (destination / STATE_FILE_NAME).write_bytes(state)
    elif conflict == "directory-identity":
        moved = destination.with_name("detached-desktop-destination")
        destination.rename(moved)
        shutil.copytree(moved, destination)
        assert (destination / STATE_FILE_NAME).read_bytes() == state
    user_file = destination / "current-directory.txt"
    user_file.write_bytes(b"do not touch the current destination")
    fresh = exports.ChatExportManager()
    assert fresh.resume_job(paused.export_id, account=ACCOUNT, authorization_epoch=_admitted_epoch())
    finished_workers()
    result = fresh.get_job(paused.export_id, account=ACCOUNT, background=True)
    if conflict == "none":
        assert _verified_folder(result, destination) == state
    else:
        assert result.status == "error" and result.error
        assert not result.to_public_dict()["folderReady"]
    assert (destination / STATE_FILE_NAME).read_bytes() == state
    assert user_file.read_bytes() == b"do not touch the current destination"


@pytest.mark.parametrize("kind", ["unmanaged-file", "directory-link"])
def test_preflight_protects_a_new_unmanaged_destination_before_any_desktop_update(
    rig, destination, finished_workers, monkeypatch, kind,
):
    options = {
        "include_media": True, "media_kinds": ["image"],
        "message_types": ["text", "image"], "end_time": BASE + 4,
    }
    manager = exports.ChatExportManager()
    first = _native(manager, destination, **options)
    finished_workers()
    baseline = _verified_folder(first, destination)
    original_files = {path: (destination / path).read_bytes() for path in json.loads(baseline)["files"]}
    _add_images(rig[0])
    renderer = exports.materialize_folder_archive
    occupied = []
    unselected = destination.with_name("not-selected")
    unselected.mkdir()
    sentinel = unselected / "my-doc.txt"
    sentinel.write_bytes(b"outside the selected destination")

    def introduce_unowned_file(*args, **kwargs):
        result = renderer(*args, **kwargs)
        native_job = kwargs["job"]
        resource, = [
            item["path"] for item in native_job.change_manifest["files"] if item["path"].startswith("media/images/")
        ]
        conflict = destination / resource
        assert conflict.is_relative_to(destination) and not conflict.exists()
        if kind == "directory-link":
            conflict.parent.parent.mkdir(parents=True, exist_ok=True)
            _link_directory(conflict.parent, unselected)
        else:
            conflict.parent.mkdir(parents=True, exist_ok=True)
            conflict.write_bytes(b"unmanaged destination file")
        occupied.append(conflict)
        return result

    monkeypatch.setattr(exports, "materialize_folder_archive", introduce_unowned_file)
    second = _native(manager, destination, **options)
    finished_workers()
    assert second.status == "error" and second.error
    assert not second.to_public_dict()["folderReady"]
    conflict, = occupied
    if kind == "directory-link":
        assert not conflict.exists()
        assert set(unselected.iterdir()) == {sentinel}
    else:
        assert conflict.read_bytes() == b"unmanaged destination file"
    assert (destination / STATE_FILE_NAME).read_bytes() == baseline
    assert {path: (destination / path).read_bytes() for path in original_files} == original_files


def test_native_queue_does_not_admit_an_unavailable_or_linked_selection(destination):
    manager = exports.ChatExportManager()
    linked = destination / "linked-destination"
    unselected = destination.with_name("real-directory")
    unselected.mkdir()
    sentinel = unselected / "unselected.txt"
    sentinel.write_bytes(b"user file")
    _link_directory(linked, unselected)
    missing = destination / "not-present"
    for candidate in (missing, linked):
        with pytest.raises((ValueError, OSError, RuntimeError)):
            _native(manager, candidate)
    assert not manager.list_jobs(account=ACCOUNT, background=True)
    assert not missing.exists()
    assert set(unselected.iterdir()) == {sentinel}


def test_two_jobs_cannot_both_commit_from_the_same_overtaken_baseline(
    rig, destination, finished_workers, monkeypatch,
):
    manager = exports.ChatExportManager()
    manager.set_queue_concurrency(2)
    initial = _native(manager, destination)
    finished_workers()
    original = _verified_folder(initial, destination)
    table = "Msg_" + hashlib.md5(PEER.encode()).hexdigest()
    new_text = "queued delta from an isolated SQLite update"
    with closing(sqlite3.connect(rig[0] / "message_0.db")) as connection, connection:
        connection.execute(
            f"INSERT INTO {table} VALUES (?, ?, 1, ?, 2, ?, ?, NULL)",
            (41, SID + 40, 41, BASE + 2, new_text),
        )
    renderer = exports.materialize_folder_archive
    ready = Queue()
    releases = {}

    def wait(*args, **kwargs):
        result = renderer(*args, **kwargs)
        resume = threading.Event()
        ready.put((kwargs["job"].export_id, resume))
        assert resume.wait(TIMEOUT), "test did not release the queued commit"
        return result

    monkeypatch.setattr(exports, "materialize_folder_archive", wait)
    first = _native(manager, destination)
    second = _native(manager, destination)
    try:
        for _ in (first, second):
            export_id, resume = ready.get(timeout=TIMEOUT)
            releases[export_id] = resume
        assert (destination / STATE_FILE_NAME).read_bytes() == original
        releases[first.export_id].set()
        finished_workers()
        committed = _verified_folder(first, destination)
        assert committed != original
        releases[second.export_id].set()
        finished_workers()
    finally:
        for resume in releases.values():
            resume.set()
    assert second.status == "error" and second.error
    assert not second.to_public_dict()["folderReady"]
    assert (destination / STATE_FILE_NAME).read_bytes() == committed
    payload, = destination.glob("conversations/*/messages.json")
    assert [message["content"] for message in json.loads(payload.read_bytes())["messages"]].count(new_text) == 1
    historical = exports.ChatExportManager().get_job(initial.export_id, account=ACCOUNT, background=True)
    assert historical.status == "done", historical.error


def test_native_http_admission_is_local_and_its_completed_folder_is_account_scoped(
    rig, destination, finished_workers, monkeypatch,
):
    _copy_account(rig[0])
    manager = exports.ChatExportManager()
    monkeypatch.setattr(chat_export, "CHAT_EXPORT_MANAGER", manager)
    app = _app()

    async def exercise():
        params = {"account": ACCOUNT}
        request = {
            "account": ACCOUNT, "background": True, "scope": "selected", "usernames": [PEER],
            "format": "json", "output_mode": "folder", "output_dir": str(destination),
            "folder_name": destination.name, "start_time": BASE + 1, "end_time": BASE + 2,
            "message_types": ["text"], "include_media": False,
        }
        async with _client(app) as local, _client(app, "192.0.2.14") as remote:
            assert (await remote.post(API, json=request)).status_code == 403
            obsolete = await local.post(API, json=request, headers={"x-fixture-expire-authorization": "1"})
            assert obsolete.status_code == 423, obsolete.text
            assert not list(destination.iterdir())
            created = await local.post(API, json=request)
            assert created.status_code == 200, created.text
            export_id = created.json()["job"]["exportId"]
            await asyncio.to_thread(finished_workers)
            endpoint = f"{API}/{export_id}"
            assert (await local.get(endpoint)).status_code == 404
            assert (await local.get(endpoint, params={"account": OTHER})).status_code == 404
            assert (await remote.get(endpoint, params=params)).status_code == 403
            response = await local.get(endpoint, params=params)
            assert response.status_code == 200, response.text
            assert response.json()["job"]["folderReady"] is True
            _verified_folder(manager.get_job(export_id, account=ACCOUNT), destination)

    asyncio.run(exercise())


@pytest.mark.parametrize("interruption", ["before", "partial", "after", "after-modified-file"])
def test_hard_exit_recovers_only_complete_native_publication_receipts(
    destination, monkeypatch, interruption,
):
    monkeypatch.setenv("XWECHAT_TEST_NATIVE_TARGET", str(destination))
    job_id, = _crash_profile_child("""
import os, sys, threading
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from test_chat_export_native_queue import _native
from test_chat_export_queue import TIMEOUT
from wechat_decrypt_tool import chat_export_service as exports, chat_native_folder_commit as native
manager = exports.ChatExportManager()
save = manager._save_queue_locked
target = Path(os.environ["XWECHAT_TEST_NATIVE_TARGET"])
pending = []
def terminate():
    print(pending[0], flush=True)
    os._exit(23)
def interrupt(job, *args, **kwargs):
    if sys.argv[2] in {"before", "partial"}:
        save(job, *args, **kwargs)
        if job.status != "finalizing":
            return
        pending.append(job.export_id)
        if sys.argv[2] == "partial":
            return
    elif job.status != "done":
        return save(job, *args, **kwargs)
    else:
        pending.append(job.export_id)
    terminate()
manager._save_queue_locked = interrupt
if sys.argv[2] == "partial":
    publish = native._publish_temp_file
    def stop_after_one_native_file(*args, **kwargs):
        publish(*args, **kwargs)
        terminate()
    native._publish_temp_file = stop_after_one_native_file
export = _native(manager, target)
threading.Event().wait(TIMEOUT)
raise AssertionError((export.status, export.error))
""", interruption)

    if interruption == "after-modified-file":
        message, = destination.glob("conversations/*/messages.json")
        original = message.read_bytes()
        message.write_bytes(original[:-1] + (b"z" if original.endswith(b"x") else b"x"))
        assert message.stat().st_size == len(original)

    tracked_before = {path.relative_to(destination): path.read_bytes() for path in destination.rglob("*") if path.is_file()}
    manager = exports.ChatExportManager()
    result = manager.get_job(job_id, account=ACCOUNT, background=True)
    if interruption == "after":
        _verified_folder(result, destination)
    else:
        assert result.status == "error" and result.error
        assert not result.to_public_dict()["folderReady"]
        if interruption in {"before", "partial"}:
            assert not (destination / STATE_FILE_NAME).exists()
        if interruption == "partial":
            assert any(not path.name.startswith(".") for path in tracked_before)
    assert {path.relative_to(destination): path.read_bytes() for path in destination.rglob("*") if path.is_file()} == tracked_before
