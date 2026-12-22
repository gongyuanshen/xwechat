"""Exercise new chat serializers through the actual ZIP worker with synthetic SQLite."""

import asyncio
from contextlib import closing
import csv
from datetime import datetime
from hashlib import md5
import io
import json
import sqlite3
import time
import zipfile

from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient
from PIL import Image
import pytest

from wechat_decrypt_tool import chat_export_service as exports
from wechat_decrypt_tool.anti_revoke import get_anti_revoke_db_path, init_anti_revoke_db
from wechat_decrypt_tool.archive_checksums import validate_zip_checksums
from wechat_decrypt_tool.chat_export_layout import DIRECTORY_LAYOUTS
from wechat_decrypt_tool.credential_vault import get_credential_vault
from wechat_decrypt_tool.export_crypto import decrypt_export_file
from wechat_decrypt_tool.routers import chat_export


ACCOUNT = 'wxid_export_private_fixture'
PEER = 'wxid_export_private_peer'
SECOND = 'wxid_export_private_second'
ROOM = 'export_fixture@chatroom'
PEER_NAME = 'PRIVATE_CONTACT_SENTINEL'
PRIVATE = 'PRIVATE_CONTENT_SENTINEL'
TEXT = PRIVATE + ', 你好 "quoted"\nline <!--literal--> > <'
REPEAT = 'identical content, distinct messages'
BASE = 1_780_000_000
SID = 9_100_000_000_000_000_003
FIELDS = ['id', 'MsgSvrID', 'type_name', 'is_sender', 'talker', 'room_name', 'msg', 'src', 'CreateTime', 'is_forward']
FORMATS = [('weclone_csv', '.csv'), ('compact_json', 'messages.compact.json'), ('chatlab_jsonl', 'messages.jsonl')]


@pytest.fixture
def rig(tmp_path, monkeypatch):
    output = tmp_path / 'profile' / 'output'
    monkeypatch.setenv('WECHAT_TOOL_DATA_DIR', str(tmp_path / 'profile'))
    monkeypatch.setenv('WECHAT_TOOL_OUTPUT_DIR', str(output))
    account_dir = output / 'databases' / ACCOUNT
    account_dir.mkdir(parents=True)
    (account_dir / 'account.json').write_text(json.dumps({'username': ACCOUNT, 'nickname': 'Fixture Self'}), encoding='utf-8')
    # This makes resource lookups local to the fixture instead of guessing host WeChat paths.
    (account_dir / '_source.json').write_text('{"import_mode":"manual_import"}', encoding='utf-8')
    with closing(sqlite3.connect(account_dir / 'session.db')) as db, db:
        db.execute('CREATE TABLE SessionTable(username TEXT PRIMARY KEY, is_hidden INTEGER, sort_timestamp INTEGER, last_timestamp INTEGER)')
        db.executemany('INSERT INTO SessionTable VALUES (?, 0, ?, ?)', [(PEER, BASE + 8, BASE + 8), (SECOND, BASE + 2, BASE + 2)])
    with closing(sqlite3.connect(account_dir / 'contact.db')) as db, db:
        db.execute(
            'CREATE TABLE contact(username TEXT PRIMARY KEY, remark TEXT, nick_name TEXT, alias TEXT, '
            'big_head_url TEXT, small_head_url TEXT)'
        )
        db.executemany('INSERT INTO contact VALUES (?, ?, ?, "", "", "")', [
            (PEER, PEER_NAME, 'Fixture Peer'), (SECOND, '', 'Fixture Second'), (ACCOUNT, '', 'Fixture Self'),
            (ROOM, '', 'Fixture Group'),
        ])
    with closing(sqlite3.connect(account_dir / 'message_0.db')) as db, db:
        db.execute('CREATE TABLE Name2Id(user_name TEXT)')
        db.executemany('INSERT INTO Name2Id VALUES (?)', [(ACCOUNT,), (PEER,), (SECOND,)])
        for username, rows in ((PEER, [
            (1, SID - 1, 1, 1, 2, BASE, 'outside earlier range', None),
            (2, SID, 1, 2, 2, BASE + 1, TEXT, None),
            (3, SID + 1, 1, 3, 1, BASE + 2, REPEAT, None),
            (4, SID + 2, 1, 4, 1, BASE + 3, REPEAT, None),
            (5, SID + 3, 10000, 5, 2, BASE + 4, 'filtered system message', None),
            (6, SID + 4, 1, 6, 2, BASE + 8, 'outside later range', None),
        ]), (SECOND, [
            (1, SID + 9, 1, 1, 3, BASE + 2, 'independent conversation', None),
        ]), (ROOM, [
            (1, SID + 11, 1, 1, 2, BASE + 1, 'group peer', None),
            (2, SID + 12, 1, 2, 3, BASE + 2, 'group other', None),
            (3, SID + 13, 1, 3, 1, BASE + 3, 'group self', None),
        ])):
            table = 'Msg_' + md5(username.encode()).hexdigest()
            db.execute(
                f'CREATE TABLE {table}(local_id INTEGER, server_id INTEGER, local_type INTEGER, sort_seq INTEGER, '
                'real_sender_id INTEGER, create_time INTEGER, message_content TEXT, compress_content BLOB)'
            )
            db.executemany(f'INSERT INTO {table} VALUES (?, ?, ?, ?, ?, ?, ?, ?)', rows)
    return account_dir, tmp_path / 'archives'


def _job_options(rig, fmt, **overrides):
    _, archive_dir = rig
    return dict(
        account=ACCOUNT, scope='selected', usernames=[PEER], export_format=fmt,
        start_time=BASE + 1, end_time=BASE + 4, include_hidden=False, include_official=False,
        include_media=False, media_kinds=[], message_types=['text'], output_dir=str(archive_dir),
        allow_process_key_extract=False, download_remote_media=False, privacy_mode=False,
        file_name='synthetic-export',
    ) | overrides


def _create_job(rig, fmt, **overrides):
    manager = exports.ChatExportManager()
    job = manager.create_job(**_job_options(rig, fmt, **overrides))
    deadline = time.monotonic() + 8
    while job.finished_at is None or job.content_key is not None:
        assert time.monotonic() < deadline, (job.status, job.error)
        time.sleep(0.01)
    if job.background:
        # The worker replaces the journal after setting finished_at. Join it before reading the receipt.
        manager.shutdown_queue()
    return job


def _zip_path(job):
    assert job.status == 'done', job.error
    assert job.zip_path.is_file()
    return job.zip_path


def _payload_paths(archive, suffix):
    paths = sorted(name for name in archive.namelist() if name.endswith(suffix))
    assert paths and all(len(name.split('/')) == 3 and name.startswith('conversations/') for name in paths)
    assert set(paths) <= validate_zip_checksums(archive).keys()
    return paths


@pytest.mark.parametrize(("filters", "preview", "timestamp"), [
    ({"message_types": []}, "filtered system message", BASE + 4),
    ({"start_time": None, "end_time": None, "message_types": ["system"]}, "filtered system message", BASE + 4),
    ({}, REPEAT, BASE + 3),
    ({"message_types": ["video"]}, "", None),
    ({"privacy_mode": True}, "", None),
    ({"start_time": None, "end_time": None, "message_types": []}, "outside later range", BASE + 8),
])
def test_html_session_preview_uses_only_the_last_exported_row(rig, filters, preview, timestamp):
    with zipfile.ZipFile(_zip_path(_create_job(rig, "html", **filters))) as archive:
        assert "assets/chat-sessions.js" in validate_zip_checksums(archive)
        script = archive.read("assets/chat-sessions.js").decode()
        session, = json.loads(script.split("=", 1)[1].removesuffix(";\n"))["items"]
        assert session["previewText"] == preview
        assert session["lastTimeText"] == (exports._format_session_time(timestamp) if timestamp else "")
        if timestamp != BASE + 8:
            assert all(b"outside later range" not in archive.read(name) for name in archive.namelist())


def test_export_diagnostics_keep_metrics_without_options_paths_or_identifiers(rig, caplog, monkeypatch):
    caplog.set_level("INFO", logger=exports.logger.name)
    monkeypatch.setattr(exports, "_EXPORT_SLOW_STEP_MS", 0)
    job = _create_job(rig, "json", file_name=PRIVATE)
    _zip_path(job)
    job.cancel_requested = True
    with pytest.raises(exports._JobCancelled):
        exports._raise_if_job_cancelled(job, "writer", conversation=PEER, serverId=SID, scanned=3)
    logs = "\n".join(record.getMessage() for record in caplog.records if record.name == exports.logger.name)
    assert "slow step" in logs and "cancel detected" in logs and '"scanned": 3' in logs
    for marker in (ACCOUNT, PEER, PEER_NAME, PRIVATE, str(SID), rig[1].parent.name):
        assert marker not in logs


def test_existing_json_remains_a_separate_full_export_format(rig):
    with zipfile.ZipFile(_zip_path(_create_job(rig, 'json'))) as archive:
        path, = _payload_paths(archive, '/messages.json')
        payload = json.loads(archive.read(path))
    assert payload['schemaVersion'] == 1
    assert [row['senderUsername'] for row in payload['messages']] == [PEER, ACCOUNT, ACCOUNT]
    assert payload['messages'][0]['content'] == TEXT
    assert 'senders' not in payload


def test_weclone_csv_reads_actual_sqlite_rows_and_preserves_precision(rig):
    account_dir, _ = rig
    archive_db = get_anti_revoke_db_path(account_dir)
    init_anti_revoke_db(archive_db)
    with closing(sqlite3.connect(archive_db)) as db, db:
        # Add an archived original, not a synthetic stand-in for the export parser.
        db.execute(
            'INSERT INTO revoked_messages(account, username, server_id, local_id, create_time, revoke_time, '
            'is_revoked, sort_seq, sender_username, is_sent, local_type, content) VALUES (?, ?, ?, 4, ?, ?, 1, 4, ?, 1, 1, ?)',
            (ACCOUNT, PEER, str(SID + 2), BASE + 3, BASE + 4, ACCOUNT, REPEAT),
        )
    job = _create_job(rig, 'weclone_csv', usernames=[PEER, SECOND])
    with zipfile.ZipFile(_zip_path(job)) as archive:
        paths = _payload_paths(archive, '.csv')
        assert {name.split('/')[-1] for name in paths} == {'messages_0_1.csv', 'messages_0_3.csv'}
        assert {name.split('/')[1] for name in paths} == {PEER, SECOND}
        assert json.loads(archive.read(f'conversations/{PEER}/users.json')) == {PEER: {'remark': PEER_NAME}}
        peer_csv = next(name for name in paths if name.endswith('/messages_0_3.csv'))
        reader = csv.DictReader(io.StringIO(archive.read(peer_csv).decode('utf-8-sig'), newline=''))
        rows = list(reader)
        assert reader.fieldnames == FIELDS
        assert [item['id'] for item in rows] == ['1', '2', '3']
        assert [item['MsgSvrID'] for item in rows] == [str(SID + index) for index in range(3)]
        assert [item['is_sender'] for item in rows] == ['0', '1', '1']
        assert [item['talker'] for item in rows] == [PEER, ACCOUNT, ACCOUNT]
        assert [item['type_name'] for item in rows] == ['文本', '文本', '消息撤回']
        assert rows[0]['msg'] == TEXT
        assert rows[1]['msg'] == REPEAT
        assert all(item['src'] == '' for item in rows)
        assert all(item['is_forward'].lower() in {'false', '0'} for item in rows)
        assert [datetime.strptime(item['CreateTime'], '%Y-%m-%d %H:%M:%S') for item in rows] == [
            datetime.fromtimestamp(BASE + index) for index in (1, 2, 3)
        ]


def _add_images(account_dir):
    buffer = io.BytesIO()
    Image.new('RGB', (2, 2), (10, 20, 30)).save(buffer, format='PNG')
    image = buffer.getvalue()
    identifier = md5(image).hexdigest()
    resource = account_dir / 'resource' / identifier[:2] / (identifier + '.png')
    resource.parent.mkdir(parents=True)
    resource.write_bytes(image)
    table = 'Msg_' + md5(PEER.encode()).hexdigest()
    with closing(sqlite3.connect(account_dir / 'message_0.db')) as db, db:
        db.executemany(f'INSERT INTO {table} VALUES (?, ?, 3, ?, 2, ?, ?, NULL)', [
            (7, SID + 20, 7, BASE + 4, f'<msg><img md5="{identifier}" /></msg>'),
            (8, SID + 21, 8, BASE + 4, '<msg><img md5="aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa" /></msg>'),
        ])
    return image, identifier


def test_weclone_csv_src_names_an_actually_archived_local_image_only(rig):
    image, _ = _add_images(rig[0])
    job = _create_job(rig, 'weclone_csv', message_types=['image'], include_media=True, media_kinds=['image'])
    with zipfile.ZipFile(_zip_path(job)) as archive:
        path, = _payload_paths(archive, '.csv')
        rows = list(csv.DictReader(io.StringIO(archive.read(path).decode('utf-8-sig'), newline='')))
        assert [item['type_name'] for item in rows] == ['图片', '图片']
        local, missing = (item['src'] for item in rows)
        assert local.startswith('media/images/')
        assert archive.read(local) == image
        assert missing == ''


def test_compact_json_deduplicates_only_sender_metadata_and_counts_filtered_rows(rig):
    with zipfile.ZipFile(_zip_path(_create_job(rig, 'compact_json'))) as archive:
        path, = _payload_paths(archive, 'messages.compact.json')
        payload = json.loads(archive.read(path))
    assert payload['format'] == 'compact_json'
    assert payload['schemaVersion'] == 1
    messages, senders = payload['messages'], payload['senders']
    assert [row['content'] for row in messages] == [TEXT, REPEAT, REPEAT]
    assert [(row['sender'], row.get('senderUsername')) for row in messages] == [(1, None), (2, None), (2, None)]
    assert senders['1']['username'] == PEER
    assert senders['1']['displayName'] == PEER_NAME
    assert senders['1']['messageCount'] == 1
    assert senders['2']['username'] == ACCOUNT
    assert senders['2']['messageCount'] == 2
    stats = payload['relationshipStats']
    assert {key: stats[key] for key in ('messageCount', 'sentCount', 'receivedCount', 'byType')} == {
        'messageCount': 3, 'sentCount': 2, 'receivedCount': 1, 'byType': {'text': 3},
    }
    assert stats['firstMessageAt'] == BASE + 1
    assert stats['lastMessageAt'] == BASE + 3


def test_compact_json_group_keeps_distinct_sender_entries(rig):
    with zipfile.ZipFile(_zip_path(_create_job(rig, 'compact_json', usernames=[ROOM]))) as archive:
        path, = _payload_paths(archive, 'messages.compact.json')
        payload = json.loads(archive.read(path))
    by_id = payload['senders']
    assert [(by_id[str(message['sender'])]['username'], message['content']) for message in payload['messages']] == [
        (PEER, 'group peer'), (SECOND, 'group other'), (ACCOUNT, 'group self'),
    ]
    assert [payload['relationshipStats'][key] for key in ('messageCount', 'sentCount', 'receivedCount')] == [3, 1, 2]


@pytest.mark.parametrize('fmt', ['html', 'json', 'txt', 'excel'])
def test_private_zip_uses_only_archive_local_conversation_numbers(rig, fmt):
    job = _create_job(rig, fmt, usernames=[PEER, ROOM], privacy_mode=True)
    with zipfile.ZipFile(_zip_path(job)) as archive:
        entries = validate_zip_checksums(archive)
        folders = {name.split('/')[1] for name in entries if name.startswith('conversations/')}
        assert folders == {'chat_0001', 'chat_0002'}
        if fmt == 'html':
            index = archive.read('index.html').decode()
            for folder in folders:
                page = f'conversations/{folder}/messages.html'
                assert page in entries and f'href="{page}"' in index


@pytest.mark.parametrize(('fmt', 'suffix'), FORMATS + [('html', '/messages.html')])
def test_privacy_removes_real_labels_content_and_message_ids_from_whole_zip(rig, fmt, suffix):
    _, image_id = _add_images(rig[0])
    job = _create_job(rig, fmt, privacy_mode=True, message_types=['text', 'image'], include_media=True, media_kinds=['image'])
    with zipfile.ZipFile(_zip_path(job)) as archive:
        names = archive.namelist()
        _payload_paths(archive, suffix)
        files = '\n'.join(names).encode() + b''.join(archive.read(name) for name in names)
    for value in (ACCOUNT, PEER, PEER_NAME, PRIVATE, image_id, str(SID), str(SID + 1), str(SID + 2)):
        assert value.encode() not in files
    assert not any(name.startswith(('media/', 'avatars/')) for name in names)
    assert {name.split('/')[1] for name in names if name.startswith('conversations/')} == {'chat_0001'}


@pytest.mark.parametrize(('fmt', '_'), FORMATS)
def test_router_rejects_incremental_folder_before_manager(monkeypatch, fmt, _):
    def unexpected(**kwargs):
        pytest.fail('unsupported folder export reached the job manager')

    monkeypatch.setattr(chat_export.CHAT_EXPORT_MANAGER, 'create_job', unexpected)
    request = chat_export.ChatExportCreateRequest(account=ACCOUNT, usernames=[PEER], format=fmt, output_mode='folder')
    with pytest.raises(HTTPException) as rejected:
        asyncio.run(chat_export.create_chat_export(request, Request({"type": "http"})))
    assert rejected.value.status_code in {400, 409}


def _local_request(**state):
    return Request({'type': 'http', 'scheme': 'http', 'client': ('127.0.0.1', 10000),
                    'headers': [(b'host', b'127.0.0.1')], 'state': state})


@pytest.mark.parametrize('layout', DIRECTORY_LAYOUTS)
@pytest.mark.parametrize('background', [False, True])
def test_router_rejects_custom_weclone_layout_before_manager(monkeypatch, layout, background):
    def unexpected(**kwargs):
        pytest.fail('unsupported WeClone layout reached the job manager')

    monkeypatch.setattr(chat_export.CHAT_EXPORT_MANAGER, 'create_job', unexpected)
    options = chat_export.ChatExportCreateRequest(account=ACCOUNT, usernames=[PEER], format='weclone_csv',
                                                  directory_layout=layout, background=background)
    with pytest.raises(HTTPException) as rejected:
        asyncio.run(chat_export.create_chat_export(options, _local_request()))
    assert rejected.value.status_code == 400
    assert 'WeClone CSV 使用固定目录布局' in rejected.value.detail


@pytest.mark.parametrize('layout', DIRECTORY_LAYOUTS)
@pytest.mark.parametrize('background', [False, True])
def test_manager_rejects_custom_weclone_layout_before_admission(rig, layout, background):
    queue_options = {}
    if background:
        epoch, error = get_credential_vault().authorize_request()
        assert error is None
        queue_options = dict(output_dir=None, background=True, authorization_epoch=epoch)
    with pytest.raises(ValueError, match='WeClone CSV 使用固定目录布局'):
        _create_job(rig, 'weclone_csv', directory_layout=layout, **queue_options)
    assert not rig[1].exists()
    assert not (rig[0].parents[1] / 'exports').exists()


def test_legacy_paused_weclone_layout_is_rejected_without_changing_journal(rig, monkeypatch):
    epoch, error = get_credential_vault().authorize_request()
    assert error is None
    manager = exports.ChatExportManager()
    monkeypatch.setattr(manager, '_dispatch_locked', lambda _: None)
    job = manager.create_job(**_job_options(rig, 'weclone_csv', output_dir=None, background=True, authorization_epoch=epoch))
    assert manager.pause_job(job.export_id, account=ACCOUNT, authorization_epoch=epoch)
    legacy = json.loads(job.journal.read_bytes())
    legacy['options']['directoryLayout'] = 'root-by-conversation'
    job.journal.write_text(json.dumps(legacy), encoding='utf-8')
    before = job.journal.read_bytes()

    reopened = exports.ChatExportManager()
    monkeypatch.setattr(chat_export, 'CHAT_EXPORT_MANAGER', reopened)
    paused, = reopened.list_jobs(account=ACCOUNT, background=True)
    assert paused.status == 'paused'

    def no_dispatch(_):
        pytest.fail('incompatible historical layout must not start again')

    monkeypatch.setattr(reopened, '_dispatch_locked', no_dispatch)
    with pytest.raises(HTTPException) as rejected:
        chat_export.resume_chat_export(job.export_id, _local_request(app_lock_request_epoch=epoch), ACCOUNT)
    assert rejected.value.status_code == 400
    assert 'WeClone CSV 使用固定目录布局' in rejected.value.detail
    assert paused.status == 'paused'
    assert job.journal.read_bytes() == before
    assert set(job.journal.parent.iterdir()) == {job.journal}
    assert reopened.cancel_job(job.export_id, account=ACCOUNT, background=True, authorization_epoch=epoch)
    assert json.loads(job.journal.read_bytes())['status'] == 'cancelled'


def test_legacy_completed_weclone_layout_zip_remains_downloadable(rig, monkeypatch):
    epoch, error = get_credential_vault().authorize_request()
    assert error is None
    with monkeypatch.context() as legacy:
        # The previous worker admitted this layout. Generate the actual old-shaped ZIP and receipt.
        legacy.setattr(exports, 'validate_chat_export_format', lambda *args, **kwargs: None)
        job = _create_job(rig, 'weclone_csv', directory_layout='by-type', output_dir=None, background=True,
                          authorization_epoch=epoch)
    before = job.journal.read_bytes()
    assert json.loads(before)['status'] == 'done'
    artifact = _zip_path(job)
    with zipfile.ZipFile(artifact) as archive:
        assert f'texts/{PEER}_0_3.csv' in validate_zip_checksums(archive)
    monkeypatch.setattr(chat_export, 'CHAT_EXPORT_MANAGER', exports.ChatExportManager())
    app = FastAPI()
    app.include_router(chat_export.router)
    with TestClient(app, base_url='http://127.0.0.1', client=('127.0.0.1', 10000)) as client:
        response = client.get(f'/api/chat/exports/{job.export_id}/download', params={'account': ACCOUNT})
    assert response.status_code == 200
    assert response.content == artifact.read_bytes()
    assert job.journal.read_bytes() == before


@pytest.mark.parametrize(('fmt', '_'), FORMATS)
def test_c2_formats_refuse_process_key_extraction_before_work(rig, monkeypatch, fmt, _):
    def unexpected(*args, **kwargs):
        pytest.fail('new format requested process-key extraction')

    monkeypatch.setattr(exports, 'prepare_export_image_keys', unexpected)
    with pytest.raises(ValueError):
        _create_job(rig, fmt, message_types=['image'], include_media=True, media_kinds=['image'], allow_process_key_extract=True)
    assert not rig[1].exists()


def test_wec1_compact_export_has_no_plaintext_sibling_and_validates_after_decryption(rig):
    _, archive_dir = rig
    key = b'\x6a' * 32
    job = _create_job(rig, 'compact_json', encrypt=True, content_key=bytearray(key))
    encrypted = _zip_path(job)
    assert encrypted.name.endswith('.zip.wec')
    assert set(archive_dir.iterdir()) == {encrypted}
    assert encrypted.read_bytes()[:4] == b'WEC1'
    decrypted = archive_dir.parent / 'opened.zip'
    decrypt_export_file(encrypted, decrypted, content_key=key)
    with zipfile.ZipFile(decrypted) as archive:
        path, = _payload_paths(archive, 'messages.compact.json')
        assert json.loads(archive.read(path))['messages'][0]['content'] == TEXT


@pytest.mark.parametrize(('error', 'status'), [(OSError, 'error'), (exports._JobCancelled, 'cancelled')])
def test_new_export_does_not_publish_an_incomplete_archive(rig, monkeypatch, error, status, caplog):
    _, archive_dir = rig
    interrupted_exports = []

    def interrupted(*args, **kwargs):
        interrupted_exports.append(True)
        raise error(PRIVATE)

    monkeypatch.setattr(exports, 'write_zip_checksums', interrupted)
    job = _create_job(rig, 'compact_json')
    assert interrupted_exports == [True], job.error
    assert job.status == status, job.error
    if status == 'error':
        assert job.error == PRIVATE
        assert "OSError" in caplog.text and PRIVATE not in caplog.text
    assert job.zip_path is None
    assert not list(archive_dir.iterdir())
