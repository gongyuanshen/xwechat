"""Check durable incremental preparation and receipts with an isolated SQLite profile."""

from __future__ import annotations

import asyncio
from contextlib import closing
from hashlib import md5, sha256
import json
from queue import Queue
import sqlite3

from fastapi import FastAPI
import httpx
import pytest

from test_chat_export_formats import ACCOUNT, BASE, PEER, PEER_NAME, ROOM, SID, TEXT, _add_images, rig
from test_chat_export_queue import OTHER, TIMEOUT, _admitted_epoch, _copy_account, _crash_profile_child, _join, _submit
from wechat_decrypt_tool import chat_export_service as exports
from wechat_decrypt_tool.app_lock_access import AppLockAccessMiddleware
from wechat_decrypt_tool.chat_incremental_export import ChatIncrementalError, STATE_FILE_NAME
from wechat_decrypt_tool.credential_vault import get_credential_vault
from wechat_decrypt_tool.routers import chat_export


API = "/api/chat/exports"
LOCAL = "http://127.0.0.1:6300"


@pytest.fixture
def finished_workers(monkeypatch):
    """Wait for the persisted state, not the first observable in-memory status."""
    started = Queue()
    launch = exports.start_snapshot_thread

    def record_thread(*args, **kwargs):
        thread = launch(*args, **kwargs)
        started.put(thread)
        return thread

    monkeypatch.setattr(exports, "start_snapshot_thread", record_thread)

    def wait():
        _join(started.get(timeout=TIMEOUT))

    return wait


def _app():
    app = FastAPI()

    class ExpireAfterAuthorization:
        def __init__(self, app):
            self.app = app

        async def __call__(self, scope, receive, send):
            if (b"x-fixture-expire-authorization", b"1") in scope["headers"]:
                get_credential_vault().lock_session()
            await self.app(scope, receive, send)

    app.add_middleware(ExpireAfterAuthorization)
    app.add_middleware(AppLockAccessMiddleware)
    app.include_router(chat_export.router)
    return app


def _client(app, ip="127.0.0.1"):
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=(ip, 5300)), base_url=LOCAL,
    )


def _sha(payload):
    return sha256(payload).hexdigest()


def _verify_staged(job):
    assert job.status == "awaiting_save", job.error
    public = job.to_public_dict()
    assert public["filesReady"] and not public["zipReady"] and not public["folderPath"]
    assert job.zip_path is None
    manifest = job.change_manifest
    for entry in [*manifest["files"], manifest["state"]]:
        blob = job.staged_files[entry["fileId"]].read_bytes()
        assert len(blob) == entry["size"]
        assert _sha(blob) == entry["sha256"]
    return manifest


def test_restart_keeps_browser_files_waiting_for_an_account_scoped_receipt(rig, finished_workers, monkeypatch):
    _copy_account(rig[0])
    app = _app()
    monkeypatch.setattr(chat_export, "CHAT_EXPORT_MANAGER", exports.ChatExportManager())

    async def exercise():
        params = {"account": ACCOUNT}
        wrong_account = {"account": OTHER}
        async with _client(app) as client, _client(app, "192.0.2.18") as remote:
            created = await client.post(API, json={
                "account": ACCOUNT, "background": True, "scope": "selected", "usernames": [PEER],
                "format": "json", "output_mode": "folder", "start_time": BASE + 1, "end_time": BASE + 2,
                "message_types": ["text"], "include_media": False,
            })
            assert created.status_code == 200, created.text
            export_id = created.json()["job"]["exportId"]
            await asyncio.to_thread(finished_workers)

            fresh_manager = exports.ChatExportManager()
            monkeypatch.setattr(chat_export, "CHAT_EXPORT_MANAGER", fresh_manager)
            folder_job = fresh_manager.get_job(export_id, account=ACCOUNT, background=True)
            manifest = _verify_staged(folder_job)
            assert manifest["previousBaselineSha256"] is None
            assert manifest["state"]["path"] == STATE_FILE_NAME
            assert manifest["resultBaselineSha256"] == manifest["state"]["sha256"]
            endpoint = f"{API}/{export_id}"
            files = f"{endpoint}/files"
            receipt_endpoint = f"{endpoint}/commit"
            body = {"state_sha256": manifest["resultBaselineSha256"]}

            assert (await client.get(files)).status_code == 404
            assert (await client.get(files, params=wrong_account)).status_code == 404
            assert (await remote.get(files, params=params)).status_code == 403
            assert (await client.post(receipt_endpoint, json=body)).status_code == 404
            assert (await client.post(receipt_endpoint, params=wrong_account, json=body)).status_code == 404
            assert (await remote.post(receipt_endpoint, params=params, json=body)).status_code == 403
            assert (await client.get(f"{endpoint}/download", params=params)).status_code == 409

            response = await client.get(files, params=params)
            assert response.status_code == 200, response.text
            assert response.json()["manifest"] == manifest
            message, = (entry for entry in manifest["files"] if entry["path"].endswith("/messages.json"))
            file_url = f"{files}/{message['fileId']}"
            assert (await client.get(file_url)).status_code == 404
            assert (await client.get(file_url, params=wrong_account)).status_code == 404
            assert (await remote.get(file_url, params=params)).status_code == 403
            staged = await client.get(file_url, params=params)
            assert staged.status_code == 200, staged.text
            assert _sha(staged.content) == message["sha256"]
            assert staged.json()["messages"][0]["content"] == TEXT

            wrong = await client.post(receipt_endpoint, params=params, json={"state_sha256": "f" * 64})
            assert wrong.status_code == 409, wrong.text
            superseded = await client.post(
                receipt_endpoint, params=params, json=body, headers={"x-fixture-expire-authorization": "1"},
            )
            assert superseded.status_code == 423, superseded.text
            assert (await client.get(endpoint, params=params)).json()["job"]["status"] == "awaiting_save"

            accepted = await client.post(receipt_endpoint, params=params, json=body)
            assert accepted.status_code == 200, accepted.text
            completed = (await client.get(endpoint, params=params)).json()["job"]
            assert completed["status"] == "done" and not completed["filesReady"] and not completed["zipReady"]
            assert completed["folderUnavailable"] is False
            assert (await client.get(file_url, params=params)).status_code == 404

            final_manager = exports.ChatExportManager()
            monkeypatch.setattr(chat_export, "CHAT_EXPORT_MANAGER", final_manager)
            assert (await client.get(endpoint, params=params)).json()["job"]["status"] == "done"
            assert (await client.post(receipt_endpoint, params=params, json=body)).status_code == 200
            assert (await client.post(receipt_endpoint, params=params, json={"state_sha256": "f" * 64})).status_code == 409

    asyncio.run(exercise())


def test_second_job_reuses_local_image_and_keeps_exact_noop_baseline_bytes(rig, finished_workers):
    image, _ = _add_images(rig[0])
    table = "Msg_" + md5(PEER.encode()).hexdigest()
    with closing(sqlite3.connect(rig[0] / "message_0.db")) as connection, connection:
        connection.execute(f"DELETE FROM {table} WHERE local_id = 8")

    manager = exports.ChatExportManager()
    options = {
        "output_mode": "folder", "include_media": True, "media_kinds": ["image"],
        "message_types": ["text", "image"], "end_time": BASE + 4,
    }
    first = _submit(manager, **options)
    finished_workers()
    manifest = _verify_staged(first)
    resource, = (entry for entry in manifest["files"] if entry["path"].startswith("media/images/"))
    assert first.staged_files[resource["fileId"]].read_bytes() == image
    # A browser may select a valid baseline whose JSON was reformatted. A no-op must
    # certify the bytes kept on disk, not a newly serialized representation.
    raw_previous = first.staged_files[manifest["state"]["fileId"]].read_bytes() + b"\n\t"
    original = json.loads(raw_previous)
    second = _submit(
        manager, **options, baseline=original, baseline_sha256=_sha(raw_previous),
    )
    finished_workers()
    unchanged = _verify_staged(second)
    assert unchanged["state"]["unchanged"] is True
    assert unchanged["previousBaselineSha256"] == _sha(raw_previous)
    assert unchanged["resultBaselineSha256"] == _sha(raw_previous)
    assert not unchanged["files"] and not unchanged["stale"]
    assert unchanged["stats"]["filesReused"] > 0

    new_message = "added after the original browser baseline"
    with closing(sqlite3.connect(rig[0] / "message_0.db")) as connection, connection:
        connection.execute(
            f"INSERT INTO {table} VALUES (?, ?, 1, ?, 2, ?, ?, NULL)",
            (41, SID + 40, 41, BASE + 4, new_message),
        )
    third = _submit(manager, **options, baseline=original, baseline_sha256=_sha(raw_previous))
    finished_workers()
    changed = _verify_staged(third)
    assert changed["state"]["unchanged"] is False
    assert changed["resultBaselineSha256"] == changed["state"]["sha256"]
    report, = (entry for entry in changed["files"] if entry["path"].endswith("/messages.json"))
    exported = json.loads(third.staged_files[report["fileId"]].read_bytes())
    assert new_message in [message["content"] for message in exported["messages"]]
    assert not any(entry["path"] == resource["path"] for entry in changed["files"])
    assert resource["path"] not in changed["stale"]
    new_baseline = json.loads(third.staged_files[changed["state"]["fileId"]].read_bytes())
    assert new_baseline["files"][resource["path"]]["sha256"] == _sha(image)


def test_partial_staging_crash_pauses_before_exposing_any_browser_files(rig, finished_workers):
    export_id, = _crash_profile_child("""
import os, sys, threading
sys.path.insert(0, sys.argv[1])
from test_chat_export_queue import TIMEOUT, _submit
from wechat_decrypt_tool import chat_export_service as exports
renderer = exports.materialize_folder_archive
staged = threading.Event()
release = threading.Event()
def hold_after_staging(*args, **kwargs):
    target = renderer(*args, **kwargs)
    assert target.is_dir()
    staged.set()
    release.wait()
    return target
exports.materialize_folder_archive = hold_after_staging
manager = exports.ChatExportManager()
job = _submit(manager, output_mode='folder')
assert staged.wait(TIMEOUT), (job.status, job.error)
assert job.status not in ('awaiting_save', 'done')
print(job.export_id, flush=True)
os._exit(23)
""", "during-staging")

    reopened = exports.ChatExportManager()
    job = reopened.get_job(export_id, account=ACCOUNT, background=True)
    assert job.status == "paused"
    assert not job.staged_files and not job.to_public_dict()["filesReady"]
    assert not list(job.journal.parent.rglob("*.part"))
    assert reopened.resume_job(export_id, account=ACCOUNT, authorization_epoch=_admitted_epoch())
    finished_workers()
    _verify_staged(reopened.get_job(export_id, account=ACCOUNT, background=True))


def test_unqueued_browser_folder_retains_its_original_bodyless_commit(rig, finished_workers, monkeypatch):
    manager = exports.ChatExportManager()
    monkeypatch.setattr(chat_export, "CHAT_EXPORT_MANAGER", manager)
    job = _submit(manager, background=False, output_mode="folder")
    finished_workers()
    assert job.status == "done", job.error
    assert job.to_public_dict()["filesReady"]
    staging = job.staging_dir
    assert staging is not None and staging.is_dir()
    endpoint = f"{API}/{job.export_id}"

    async def exercise():
        async with _client(_app()) as client:
            prepared = await client.get(f"{endpoint}/files")
            assert prepared.status_code == 200, prepared.text
            state = prepared.json()["manifest"]["state"]
            stage = await client.get(f"{endpoint}/files/{state['fileId']}")
            assert stage.status_code == 200 and _sha(stage.content) == state["sha256"]
            committed = await client.post(f"{endpoint}/commit")
            assert committed.status_code == 200, committed.text
            assert not job.to_public_dict()["filesReady"]
            assert not staging.exists()
            assert (await client.get(f"{endpoint}/files")).status_code == 409
            assert (await client.get(f"{endpoint}/files/{state['fileId']}")).status_code == 404
            retried = await client.post(f"{endpoint}/commit")
            assert retried.status_code == 200 and retried.json() == committed.json()

    asyncio.run(exercise())


@pytest.mark.parametrize("overrides", [
    {"output_dir": "not-a-managed-browser-output"},
    {"baseline_sha256": "0" * 64},
    {"baseline": {"schemaVersion": 1}},
    {"baseline": {"schemaVersion": 1}, "baseline_sha256": "invalid-sha"},
])
def test_browser_folder_rejects_native_path_and_unpaired_baseline_receipt(rig, monkeypatch, overrides):
    def unexpected(*args, **kwargs):
        pytest.fail("an invalid browser job reserved a worker")

    monkeypatch.setattr(exports, "start_snapshot_thread", unexpected)
    manager = exports.ChatExportManager()
    with pytest.raises(ValueError):
        _submit(manager, output_mode="folder", **overrides)
    assert manager.list_jobs(account=ACCOUNT, background=True) == []


@pytest.mark.parametrize("layout", [None, "by-type", "root-by-conversation", "by-conversation"])
def test_missing_media_reasons_scoped_locations_restart_and_repair(rig, finished_workers, monkeypatch, layout):
    from io import BytesIO
    from PIL import Image

    _copy_account(rig[0])
    _, first_id = _add_images(rig[0])
    second = BytesIO()
    Image.new('RGB', (4, 2), (10, 20, 31)).save(second, format='PNG')
    second_id = md5(second.getvalue()).hexdigest()
    second_path = rig[0] / 'resource' / second_id[:2] / f'{second_id}.png'
    table = 'Msg_' + md5(PEER.encode()).hexdigest()
    with closing(sqlite3.connect(rig[0] / 'message_0.db')) as db, db:
        db.execute(f'UPDATE {table} SET message_content=? WHERE local_id=8', (f'<msg><img md5="{second_id}"/></msg>',))
    manager = exports.ChatExportManager()
    opts = dict(output_mode='folder', directory_layout=layout, include_media=True, media_kinds=['image'],
                message_types=['image'], end_time=BASE + 4)
    initial = _submit(manager, **opts)
    finished_workers()
    manifest = _verify_staged(initial)
    image, = [e for e in manifest['files'] if e['path'].endswith(f'/{first_id}.png')]
    previous = initial.staged_files[manifest['state']['fileId']].read_bytes()
    state = json.loads(previous)
    pending, = next(iter(state['conversations'].values()))['pendingMedia']
    assert pending['reasonCode'] == 'SOURCE_NOT_FOUND'
    assert pending['references'][0]['createTime'] == BASE + 4
    assert initial.to_public_dict()['missingDetailCount'] == 1
    invalid = json.loads(previous)
    invalid['files'][image['path']]['owners'] = ['other']
    with pytest.raises(ChatIncrementalError, match="不属于当前会话"):
        _submit(manager, **opts, baseline=invalid, baseline_sha256=_sha(json.dumps(invalid).encode()), recheck_media=True)
    invalid = json.loads(previous)
    links = next(iter(invalid['conversations'].values()))['mediaLinks']
    links[next(iter(links))] = next(path for path in invalid['files'] if path.endswith('meta.json'))
    with pytest.raises(ChatIncrementalError, match="媒体引用无效"):
        _submit(manager, **opts, baseline=invalid, baseline_sha256=_sha(json.dumps(invalid).encode()), recheck_media=True)
    app = _app()
    monkeypatch.setattr(chat_export, 'CHAT_EXPORT_MANAGER', exports.ChatExportManager())

    async def exercise():
        url = f'{API}/{initial.export_id}/missing'
        query = dict(account=ACCOUNT, write_file_id=image['fileId'])
        async with _client(app) as client, _client(app, '192.0.2.18') as remote:
            response = await client.get(url, params=query)
            assert response.status_code == 200, response.text
            counts = response.json()['counts']
            assert counts == dict(all=2, missing=1, read=0, write=1, other=0)
            for reason, local_id in [('missing', 8), ('write', 7)]:
                row, = (await client.get(url, params=dict(query, reason=reason))).json()['items']
                assert row['category'] == reason
                assert row['conversation'] == PEER
                assert row['conversationName'] == PEER_NAME
                target = f"{url}/{row['index']}"
                located = await client.get(target, params=query)
                assert located.status_code == 200, located.text
                assert located.json()['anchor'] == f'message_0:{table}:{local_id}'
                assert (await client.get(target, params=dict(query, account=OTHER))).status_code == 404
                assert (await remote.get(target, params=query)).status_code == 403
    asyncio.run(exercise())

    second_path.parent.mkdir(parents=True, exist_ok=True)
    second_path.write_bytes(second.getvalue())
    # Reading the first source again would fail: its good managed copy must survive.
    (rig[0] / 'resource' / first_id[:2] / (first_id + '.png')).unlink()
    updated = _submit(manager, **opts, baseline=state, baseline_sha256=_sha(previous), recheck_media=True)
    finished_workers()
    delta = _verify_staged(updated)
    assert not updated.media_issues and updated.progress.media_copied == 1, updated.media_issues
    assert updated.unresolved_media['uniqueCount'] == 0
    assert image['path'] not in delta['stale']
    changed, = [e for e in delta['files'] if e['path'].endswith('.png')]
    assert second_id in changed['path']
    revised = json.loads(updated.staged_files[delta['state']['fileId']].read_bytes())
    (owner, conversation), = revised['conversations'].items()
    for path in (image['path'], changed['path']):
        assert path in conversation['mediaLinks'].values()
        assert revised['files'][path]['owners'] == [owner]
        assert (path in conversation['managedFiles']) is (layout == 'by-conversation')
    assert updated.staged_files[changed['fileId']].read_bytes() == second.getvalue()
    updated.record_output_failure(changed['path'], PermissionError(13, 'Permission denied'))
    only, = updated.media_issues
    assert (only['stage'], only['reasonCode'], only['errorCode']) == ('write', 'WRITE_FAILED', '13')
    with closing(sqlite3.connect(rig[0] / 'message_0.db')) as db, db:
        db.execute(f'DELETE FROM {table} WHERE local_id=8')

    async def deleted():
        async with _client(app) as client:
            missing = await client.get(f'{API}/{initial.export_id}/missing/0', params=dict(account=ACCOUNT))
            assert missing.status_code == 404, missing.text
    asyncio.run(deleted())


def test_failed_media_output_is_not_a_successful_job(rig, finished_workers, monkeypatch):
    from wechat_decrypt_tool import chat_incremental_export as inc
    _add_images(rig[0])
    original = inc._write_staged_file
    def readonly(stage, relative, data):
        if relative.startswith('media/images/'):
            # Real filesystem conflict, not a successful test double.
            destination = stage / relative
            destination.mkdir(parents=True)
        return original(stage, relative, data)
    monkeypatch.setattr(inc, '_write_staged_file', readonly)
    manager = exports.ChatExportManager()
    job = _submit(manager, output_mode='folder', include_media=True, media_kinds=['image'], message_types=['image'], end_time=BASE + 4)
    finished_workers()
    assert job.status == 'error', job.status
    assert {entry['reasonCode'] for entry in job.media_issues} == {'SOURCE_NOT_FOUND', 'WRITE_FAILED'}
    failed, = [entry for entry in job.media_issues if entry['stage'] == 'write']
    assert failed['messageId'].endswith(':7') and failed['errorCode']
    fresh = exports.ChatExportManager().get_job(job.export_id, account=ACCOUNT)
    assert fresh.media_issues == job.media_issues


def test_missing_media_resolves_contact_and_group_display_names_strictly(rig, finished_workers, monkeypatch):
    from wechat_decrypt_tool.snapshot_registry import require_account_idle

    _add_images(rig[0])
    manager = exports.ChatExportManager()
    job = _submit(manager, output_mode='folder', include_media=True, media_kinds=['image'],
                  message_types=['image'], end_time=BASE + 4)
    finished_workers()
    job.media_issues.extend([
        {'conversation': ROOM, 'kind': 'image', 'createTime': BASE + 1, 'stage': 'resolve',
         'reasonCode': 'SOURCE_NOT_FOUND', 'errorCode': '', 'errorText': ''},
        {'conversation': 'wxid_missing_contact', 'kind': 'file', 'createTime': BASE + 2, 'stage': 'read',
         'reasonCode': 'READ_FAILED', 'errorCode': '5', 'errorText': 'io'},
    ])
    app = _app()
    monkeypatch.setattr(chat_export, 'CHAT_EXPORT_MANAGER', manager)

    async def exercise():
        async with _client(app) as client:
            resp = await client.get(f'{API}/{job.export_id}/missing', params=dict(account=ACCOUNT))
            assert resp.status_code == 200, resp.text
            by_conv = {row['conversation']: row for row in resp.json()['items']}
            assert by_conv[PEER]['conversationName'] == PEER_NAME
            assert by_conv[ROOM]['conversationName'] == 'Fixture Group'
            assert 'conversationName' not in by_conv['wxid_missing_contact']

            with closing(sqlite3.connect(rig[0] / 'contact.db')) as cdb, cdb:
                cdb.execute('DROP TABLE contact')
                cdb.execute('CREATE TABLE other_table(id INTEGER)')
            broken = await client.get(f'{API}/{job.export_id}/missing', params=dict(account=ACCOUNT))
            assert broken.status_code == 500

    asyncio.run(exercise())
    require_account_idle(rig[0])


def test_chatlab_jsonl_background_zip_missing_media_alignment_and_app_lock(rig, finished_workers, monkeypatch):
    import zipfile
    from wechat_decrypt_tool.archive_checksums import validate_zip_checksums

    _copy_account(rig[0])
    image_bytes, image_md5 = _add_images(rig[0])
    app = _app()
    monkeypatch.setattr(chat_export, "CHAT_EXPORT_MANAGER", exports.ChatExportManager())

    async def exercise():
        params = {"account": ACCOUNT}
        wrong_account = {"account": OTHER}
        async with _client(app) as client, _client(app, "192.0.2.18") as remote:
            # Invalid format and unsupported folder mode are explicitly rejected.
            bad_format = await client.post(API, json={
                "account": ACCOUNT, "scope": "selected", "usernames": [PEER],
                "format": "not_a_real_format", "output_mode": "zip",
            })
            assert bad_format.status_code == 422, bad_format.text

            bad_folder = await client.post(API, json={
                "account": ACCOUNT, "background": True, "scope": "selected", "usernames": [PEER],
                "format": "chatlab_jsonl", "output_mode": "folder",
                "message_types": ["text"], "include_media": False,
            })
            assert bad_folder.status_code == 400, bad_folder.text

            # HTTP 423 app lock blocks creating a JSONL export while locked.
            locked = await client.post(
                API,
                json={
                    "account": ACCOUNT, "background": True, "scope": "selected", "usernames": [PEER],
                    "format": "chatlab_jsonl", "output_mode": "zip",
                    "start_time": BASE + 1, "end_time": BASE + 4,
                    "message_types": ["text", "image"], "include_media": True, "media_kinds": ["image"],
                },
                headers={"x-fixture-expire-authorization": "1"},
            )
            assert locked.status_code == 423, locked.text

            # Unlocking allows the queued JSONL export to succeed.
            created = await client.post(API, json={
                "account": ACCOUNT, "background": True, "scope": "selected", "usernames": [PEER],
                "format": "chatlab_jsonl", "output_mode": "zip",
                "start_time": BASE + 1, "end_time": BASE + 4,
                "message_types": ["text", "image"], "include_media": True, "media_kinds": ["image"],
            })
            assert created.status_code == 200, created.text
            export_id = created.json()["job"]["exportId"]
            await asyncio.to_thread(finished_workers)

            # Reopen from disk to prove persisted media_issues survive restart.
            reopened = exports.ChatExportManager()
            monkeypatch.setattr(chat_export, "CHAT_EXPORT_MANAGER", reopened)

            status_resp = await client.get(f"{API}/{export_id}", params=params)
            assert status_resp.status_code == 200, status_resp.text
            job_public = status_resp.json()["job"]
            assert job_public["status"] == "done"
            assert job_public["options"]["format"] == "chatlab_jsonl"
            assert job_public["missingDetailCount"] == 1

            # Account isolation and local-only boundary checks.
            assert (await client.get(f"{API}/{export_id}/download", params=wrong_account)).status_code == 404
            assert (await remote.get(f"{API}/{export_id}/download", params=params)).status_code == 403
            assert (await client.get(f"{API}/{export_id}/missing", params=wrong_account)).status_code == 404
            assert (await remote.get(f"{API}/{export_id}/missing", params=params)).status_code == 403

            dl = await client.get(f"{API}/{export_id}/download", params=params)
            assert dl.status_code == 200
            from io import BytesIO
            with zipfile.ZipFile(BytesIO(dl.content)) as archive:
                validate_zip_checksums(archive)
                jsonl_path, = [n for n in archive.namelist() if n.endswith("/messages.jsonl")]
                lines = [json.loads(raw) for raw in archive.read(jsonl_path).decode("utf-8").splitlines()]
                report = json.loads(archive.read("report.json"))
                manifest = json.loads(archive.read("manifest.json"))

                assert manifest["format"] == "chatlab_jsonl"
                assert manifest["stats"]["messagesExported"] == 5
                assert manifest["stats"]["mediaCopied"] == 1
                assert manifest["stats"]["mediaMissing"] == 1
                assert lines[0]["recordType"] == "header"
                assert lines[0]["format"] == "chatlab_jsonl"
                msgs = lines[1:]
                assert [m["seq"] for m in msgs] == [1, 2, 3, 4, 5]
                assert msgs[0]["serverId"] == str(SID)

                archived_att, = msgs[3]["attachments"]
                assert archived_att["status"] == "archived"
                assert archived_att["refSeq"] == 1
                assert archive.read(archived_att["path"]) == image_bytes
                assert archived_att["md5"] == image_md5

                missing_att, = msgs[4]["attachments"]
                assert missing_att["status"] == "missing"
                assert missing_att["refSeq"] == 2
                assert missing_att["missingIndex"] == 0
                assert missing_att["path"] is None
                assert missing_att["reasonCode"] == "SOURCE_NOT_FOUND"

                issue, = report["missingMedia"]
                assert issue["messageId"] == msgs[4]["id"]
                assert issue["serverId"] == msgs[4]["serverId"]
                assert issue["messageSeq"] == msgs[4]["seq"] == 5
                assert issue["mediaRefSeq"] == missing_att["refSeq"] == 2

            # Phase 1 Item 12 missing-media list & locate endpoints align 1-to-1 with JSONL seq/refSeq.
            missing_resp = await client.get(f"{API}/{export_id}/missing", params=params)
            assert missing_resp.status_code == 200, missing_resp.text
            missing_payload = missing_resp.json()
            assert missing_payload["counts"] == {"all": 1, "missing": 1, "read": 0, "write": 0, "other": 0}
            row, = missing_payload["items"]
            assert row["index"] == 0
            assert row["conversationName"] == PEER_NAME
            assert row["messageSeq"] == 5
            assert row["mediaRefSeq"] == 2

            located = await client.get(f"{API}/{export_id}/missing/0", params=params)
            assert located.status_code == 200, located.text
            table = "Msg_" + md5(PEER.encode()).hexdigest()
            assert located.json()["anchor"] == f"message_0:{table}:8"

            # Privacy-mode JSONL export forbids missing-media listing (HTTP 403).
            priv_created = await client.post(API, json={
                "account": ACCOUNT, "background": True, "scope": "selected", "usernames": [PEER],
                "format": "chatlab_jsonl", "output_mode": "zip", "privacy_mode": True,
                "start_time": BASE + 1, "end_time": BASE + 4,
                "message_types": ["text", "image"], "include_media": True, "media_kinds": ["image"],
            })
            assert priv_created.status_code == 200, priv_created.text
            priv_id = priv_created.json()["job"]["exportId"]
            await asyncio.to_thread(finished_workers)
            assert (await client.get(f"{API}/{priv_id}/missing", params=params)).status_code == 403

    asyncio.run(exercise())
