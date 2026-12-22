"""Dedicated streaming, 10k-scale, privacy, missing-media alignment, and error tests for ChatLab JSONL."""
from __future__ import annotations

from contextlib import closing
from hashlib import md5
import io
import json
import sqlite3
import time
import tracemalloc
import zipfile

from PIL import Image
import pytest

from test_chat_export_formats import (
    ACCOUNT, BASE, PEER, PEER_NAME, PRIVATE, REPEAT, ROOM, SECOND, SID, TEXT,
    _add_images, _create_job, _job_options, _zip_path, rig,
)
from wechat_decrypt_tool import chat_export_service as exports
from wechat_decrypt_tool.anti_revoke import get_anti_revoke_db_path, init_anti_revoke_db
from wechat_decrypt_tool.archive_checksums import validate_zip_checksums
from wechat_decrypt_tool.chat_export_formats import ChatLabJsonlWriter, validate_chat_export_format
from wechat_decrypt_tool.chat_export_layout import DIRECTORY_LAYOUTS
from wechat_decrypt_tool.chat_export_schedule import ChatExportScheduleError, ChatExportScheduleService
from wechat_decrypt_tool.export_crypto import decrypt_export_file


class _StreamingLineSink:
    """Write-only sink that validates every emitted line immediately without retaining all lines in RAM."""

    def __init__(self) -> None:
        self.line_count = 0
        self.bytes_written = 0
        self.header: dict | None = None
        self.last_row: dict | None = None
        self.max_line_len = 0

    def write(self, chunk: str) -> int:
        assert isinstance(chunk, str)
        assert chunk.endswith('\n')
        assert '\n' not in chunk[:-1]
        assert '\r' not in chunk[:-1]
        assert '\u2028' not in chunk
        assert '\u2029' not in chunk
        parsed = json.loads(chunk)
        if self.line_count == 0:
            self.header = parsed
        else:
            self.last_row = parsed
        self.line_count += 1
        encoded_len = len(chunk.encode('utf-8'))
        self.bytes_written += encoded_len
        if encoded_len > self.max_line_len:
            self.max_line_len = encoded_len
        return len(chunk)


def _sample_metadata(is_group: bool = False) -> dict:
    return {
        'schemaVersion': 1,
        'exportedAt': '2026-12-16T00:00:00Z',
        'account': ACCOUNT,
        'conversation': {
            'username': ROOM if is_group else PEER,
            'displayName': 'Fixture Group' if is_group else PEER_NAME,
            'avatarPath': '',
            'isGroup': is_group,
        },
        'filters': {'startTime': BASE, 'endTime': BASE + 20_000, 'messageTypes': None},
    }


def test_chatlab_jsonl_writer_streams_10000_lines_with_constant_memory():
    def run_stream(total: int) -> tuple[int, _StreamingLineSink]:
        sink = _StreamingLineSink()
        tracemalloc.start()
        try:
            writer = ChatLabJsonlWriter(sink, metadata=_sample_metadata(), privacy=False)
            assert sink.line_count == 1
            for i in range(1, total + 1):
                is_sent = (i % 2 == 0)
                has_att = (i % 5 == 0)
                msg = {
                    'id': f'message_0:Msg_test:{i}',
                    'localId': i,
                    'serverId': SID + i,
                    'sortSeq': (BASE + i) * 1000 + i,
                    'createTime': BASE + i,
                    'createTimeText': '2026-05-27 12:00:00',
                    'type': 3 if has_att else 1,
                    'renderType': 'image' if has_att else 'text',
                    'isSent': is_sent,
                    'senderUsername': ACCOUNT if is_sent else PEER,
                    'senderDisplayName': 'Fixture Self' if is_sent else PEER_NAME,
                    'content': f'line {i} "quoted"\n\u2028\u2029中文🚀 ' + ('x' * 120),
                    '_mediaRefs': (
                        [{'refSeq': i // 5, 'kind': 'image', 'status': 'archived', 'path': f'media/images/img_{i}.png'}]
                        if has_att else []
                    ),
                }
                writer.append(msg)
                assert sink.line_count == i + 1
            assert writer.finish() == 'messages.jsonl'
            _, peak = tracemalloc.get_traced_memory()
            return peak, sink
        finally:
            tracemalloc.stop()

    peak_2k, sink_2k = run_stream(2_000)
    peak_10k, sink_10k = run_stream(10_000)

    assert sink_2k.line_count == 2_001
    assert sink_10k.line_count == 10_001
    assert sink_10k.bytes_written > 3_500_000  # > 3.5 MB streamed out
    # Constant/streaming memory: peak RAM stays tiny (< 256 KiB) and does not scale 5x with output size.
    assert peak_10k < 256 * 1024
    assert peak_10k < max(peak_2k * 2, 128 * 1024)
    assert sink_10k.header['recordType'] == 'header'
    assert sink_10k.header['format'] == 'chatlab_jsonl'
    assert sink_10k.last_row['seq'] == 10_000
    assert sink_10k.last_row['serverId'] == str(SID + 10_000)
    assert sink_10k.last_row['sortSeq'] == str((BASE + 10_000) * 1000 + 10_000)
    assert sink_10k.last_row['attachments'][0]['refSeq'] == 2_000


def test_chatlab_jsonl_writer_rejects_unsafe_attachment_paths_and_propagates_io_errors():
    buf = io.StringIO()
    writer = ChatLabJsonlWriter(buf, metadata=_sample_metadata(), privacy=False)
    for bad_path in (r'C:\Users\alice\pic.png', '/etc/passwd', '../escape.png', 'media/../../escape.png', ''):
        with pytest.raises(ValueError, match='Attachment path'):
            writer.append({
                'id': 'm:t:1', 'localId': 1, 'serverId': SID, 'createTime': BASE, 'type': 3, 'renderType': 'image',
                'isSent': False, 'senderUsername': PEER, 'senderDisplayName': PEER_NAME, 'content': '[图片]',
                'offlineMedia': [{'kind': 'image', 'path': bad_path}],
            })

    class _FailingStream:
        def __init__(self) -> None:
            self.writes = 0

        def write(self, _data: str) -> int:
            self.writes += 1
            if self.writes >= 2:
                raise OSError('disk full')
            return len(_data)

    failing = ChatLabJsonlWriter(_FailingStream(), metadata=_sample_metadata(), privacy=False)
    with pytest.raises(OSError, match='disk full'):
        failing.append({
            'id': 'm:t:1', 'localId': 1, 'serverId': SID, 'createTime': BASE, 'type': 1, 'renderType': 'text',
            'isSent': True, 'senderUsername': ACCOUNT, 'senderDisplayName': 'Self', 'content': 'hello',
        })


def _populate_10000_mixed_messages(account_dir):
    """Populate 10,000 mixed text + archived image + missing image + mixed video messages in SQLite."""
    # Create 2 distinct valid PNG images on disk.
    img_payloads: list[tuple[bytes, str]] = []
    for idx, color in enumerate([(12, 34, 56), (90, 120, 150)]):
        buf = io.BytesIO()
        Image.new('RGB', (2, 2), color).save(buf, format='PNG')
        raw = buf.getvalue()
        digest = md5(raw).hexdigest()
        target = account_dir / 'resource' / digest[:2] / f'{digest}.png'
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(raw)
        img_payloads.append((raw, digest))

    # Create 1 valid video thumb on disk; video file itself will be missing (tests multi-attachment per message).
    thumb_buf = io.BytesIO()
    Image.new('RGB', (3, 3), (200, 50, 50)).save(thumb_buf, format='PNG')
    thumb_bytes = thumb_buf.getvalue()
    thumb_md5 = md5(thumb_bytes).hexdigest()
    thumb_path = account_dir / 'resource' / thumb_md5[:2] / f'{thumb_md5}.png'
    thumb_path.parent.mkdir(parents=True, exist_ok=True)
    thumb_path.write_bytes(thumb_bytes)

    table = 'Msg_' + md5(PEER.encode()).hexdigest()
    rows = []
    expected_archived_refs = 0
    expected_missing_refs = 0
    for i in range(1, 10_001):
        sender_id = 1 if (i % 2 == 0) else 2  # 1 = ACCOUNT (sent), 2 = PEER (received)
        server_id = SID + i
        sort_seq = (BASE + i) * 1000 + i
        ts = BASE + i
        if i % 50 == 0:
            # Video message: video_thumb archived + video missing (2 attachment refs on 1 message!)
            missing_vid_md5 = f'{i:032x}'
            xml = (
                f'<msg><videomsg md5="{missing_vid_md5}" cdnthumbmd5="{thumb_md5}" '
                f'playlength="5" length="12345" /></msg>'
            )
            rows.append((i, server_id, 43, sort_seq, sender_id, ts, xml, None))
            expected_archived_refs += 1
            expected_missing_refs += 1
        elif i % 20 == 0:
            # Missing image
            missing_img_md5 = f'{(0x100000 + i):032x}'
            rows.append((i, server_id, 3, sort_seq, sender_id, ts, f'<msg><img md5="{missing_img_md5}" /></msg>', None))
            expected_missing_refs += 1
        elif i % 10 == 0:
            # Archived image (alternates between the 2 distinct PNGs)
            _, img_md5 = img_payloads[(i // 20) % len(img_payloads)]
            rows.append((i, server_id, 3, sort_seq, sender_id, ts, f'<msg><img md5="{img_md5}" /></msg>', None))
            expected_archived_refs += 1
        else:
            # Text message with tricky characters (quotes, newlines, unicode separators, HTML)
            extra = '\nline2 "q" <!--tag-->\u2028\u2029' if (i % 101 == 0) else ''
            rows.append((i, server_id, 1, sort_seq, sender_id, ts, f'msg-{i}{extra}', None))

    with closing(sqlite3.connect(account_dir / 'message_0.db')) as db, db:
        db.execute(f'DELETE FROM {table}')
        db.executemany(f'INSERT INTO {table} VALUES (?, ?, ?, ?, ?, ?, ?, ?)', rows)

    return img_payloads, thumb_bytes, expected_archived_refs, expected_missing_refs


def test_chatlab_jsonl_10000_mixed_messages_end_to_end_streaming_and_missing_alignment(rig):
    account_dir, _ = rig
    img_payloads, thumb_bytes, expected_archived_refs, expected_missing_refs = _populate_10000_mixed_messages(account_dir)
    valid_blobs = {raw for raw, _ in img_payloads} | {thumb_bytes}

    # Measure memory across the full end-to-end 10,000-message export.
    tracemalloc.start()
    try:
        manager = exports.ChatExportManager()
        job = manager.create_job(
            **_job_options(
                rig,
                'chatlab_jsonl',
                start_time=None,
                end_time=None,
                message_types=['text', 'image', 'video'],
                include_media=True,
                media_kinds=['image', 'video', 'video_thumb'],
                file_name='jsonl-10k',
            )
        )
        deadline = time.monotonic() + 60
        while job.finished_at is None or job.content_key is not None:
            assert time.monotonic() < deadline, (job.status, job.error)
            time.sleep(0.02)
        _, peak_bytes = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()

    zip_path = _zip_path(job)
    assert job.progress.messages_exported == 10_000
    assert job.progress.media_copied == 3
    assert job.progress.media_missing == expected_missing_refs
    assert job.to_public_dict()['missingDetailCount'] == expected_missing_refs

    with zipfile.ZipFile(zip_path) as archive:
        entries = validate_zip_checksums(archive)
        jsonl_path, = [name for name in entries if name.endswith('/messages.jsonl')]
        jsonl_info = archive.getinfo(jsonl_path)
        assert jsonl_info.file_size > 2_500_000
        # Ensure we didn't bloat memory massively relative to the streamed payload.
        assert peak_bytes < 25 * 1024 * 1024

        manifest = json.loads(archive.read('manifest.json'))
        report = json.loads(archive.read('report.json'))
        assert manifest['format'] == 'chatlab_jsonl'
        assert manifest['stats']['messagesExported'] == 10_000
        assert manifest['stats']['mediaMissing'] == expected_missing_refs

        missing_issues = report['missingMedia']
        assert len(missing_issues) == expected_missing_refs
        assert len(job.media_issues) == expected_missing_refs

        # Stream-read every line from the ZIP and validate 100% json.loads + 1-to-1 media/missing mapping.
        total_lines = 0
        expected_seq = 0
        expected_ref_seq = 0
        seen_missing_indices: set[int] = set()
        archived_count = 0
        missing_count = 0
        archived_cache: dict[str, bytes] = {}

        with archive.open(jsonl_path, 'r') as raw_stream:
            text_stream = io.TextIOWrapper(raw_stream, encoding='utf-8', newline='')
            for raw_line in text_stream:
                assert raw_line.endswith('\n')
                obj = json.loads(raw_line)
                total_lines += 1
                if total_lines == 1:
                    assert obj['recordType'] == 'header'
                    assert obj['format'] == 'chatlab_jsonl'
                    assert obj['schemaVersion'] == 1
                    assert obj['privacyMode'] is False
                    assert obj['account'] == ACCOUNT
                    assert obj['conversation']['username'] == PEER
                    assert obj['conversation']['displayName'] == PEER_NAME
                    continue

                expected_seq += 1
                assert obj['recordType'] == 'message'
                assert obj['seq'] == expected_seq
                assert obj['serverId'] == str(SID + expected_seq)
                assert obj['sortSeq'] == str((BASE + expected_seq) * 1000 + expected_seq)
                assert obj['timestamp'] == obj['createTime'] == BASE + expected_seq
                assert obj['isSent'] is (expected_seq % 2 == 0)
                assert obj['direction'] == ('out' if obj['isSent'] else 'in')
                assert obj['sender']['username'] == (ACCOUNT if obj['isSent'] else PEER)
                assert obj['sender']['displayName'] == ('Fixture Self' if obj['isSent'] else PEER_NAME)

                for att in obj.get('attachments', ()):
                    expected_ref_seq += 1
                    assert att['refSeq'] == expected_ref_seq
                    if att['status'] == 'archived':
                        archived_count += 1
                        rel_path = att['path']
                        assert rel_path and not rel_path.startswith('/') and ':' not in rel_path.split('/', 1)[0]
                        if rel_path not in archived_cache:
                            archived_cache[rel_path] = archive.read(rel_path)
                        assert archived_cache[rel_path] in valid_blobs
                    else:
                        assert att['status'] == 'missing'
                        assert att['path'] is None
                        missing_count += 1
                        m_idx = att['missingIndex']
                        assert m_idx not in seen_missing_indices
                        seen_missing_indices.add(m_idx)
                        issue = missing_issues[m_idx]
                        assert issue['conversation'] == PEER
                        assert issue['messageId'] == obj['id']
                        assert issue['serverId'] == obj['serverId']
                        assert issue['messageSeq'] == obj['seq']
                        assert issue['mediaRefSeq'] == att['refSeq']
                        assert issue['kind'] == att['kind']
                        assert issue['id'] == att['id']
                        assert issue['stage'] == att['stage']
                        assert issue['reasonCode'] == att['reasonCode']

        assert total_lines == 10_001
        assert expected_seq == 10_000
        assert archived_count == expected_archived_refs
        assert missing_count == expected_missing_refs
        assert expected_ref_seq == expected_archived_refs + expected_missing_refs
        assert seen_missing_indices == set(range(expected_missing_refs))


@pytest.mark.parametrize('layout', [None, *DIRECTORY_LAYOUTS])
def test_chatlab_jsonl_supports_all_directory_layouts_and_relative_attachments(rig, layout):
    image_bytes, image_md5 = _add_images(rig[0])
    job = _create_job(
        rig,
        'chatlab_jsonl',
        directory_layout=layout,
        message_types=['text', 'image'],
        include_media=True,
        media_kinds=['image'],
    )
    with zipfile.ZipFile(_zip_path(job)) as archive:
        entries = validate_zip_checksums(archive)
        jsonl_path, = [name for name in entries if name.endswith('.jsonl')]
        if layout == 'by-type':
            assert jsonl_path.startswith('texts/')
        elif layout == 'root-by-conversation':
            assert jsonl_path.startswith('chat-') and '/' not in jsonl_path
        else:
            assert jsonl_path.startswith('conversations/') and jsonl_path.endswith('/messages.jsonl')

        lines = [json.loads(line) for line in archive.read(jsonl_path).decode('utf-8').splitlines()]
        assert lines[0]['format'] == 'chatlab_jsonl'
        img_msgs = [row for row in lines[1:] if row['renderType'] == 'image']
        assert len(img_msgs) == 2
        archived, missing = img_msgs[0]['attachments'][0], img_msgs[1]['attachments'][0]
        assert archived['status'] == 'archived' and archived['md5'] == image_md5
        assert archive.read(archived['path']) == image_bytes
        assert missing['status'] == 'missing' and missing['missingIndex'] == 0
        report = json.loads(archive.read('report.json'))
        assert report['missingMedia'][0]['messageSeq'] == img_msgs[1]['seq']
        assert report['missingMedia'][0]['mediaRefSeq'] == missing['refSeq']


def test_chatlab_jsonl_group_revoked_privacy_and_wec1(rig):
    account_dir, archive_dir = rig
    archive_db = get_anti_revoke_db_path(account_dir)
    init_anti_revoke_db(archive_db)
    with closing(sqlite3.connect(archive_db)) as db, db:
        db.execute(
            'INSERT INTO revoked_messages(account, username, server_id, local_id, create_time, revoke_time, '
            'is_revoked, sort_seq, sender_username, is_sent, local_type, content) VALUES (?, ?, ?, 3, ?, ?, 1, 3, ?, 1, 1, ?)',
            (ACCOUNT, ROOM, str(SID + 13), BASE + 3, BASE + 5, ACCOUNT, 'group self'),
        )

    # Group chat (non-privacy): distinct senders + revoked metadata + 64-bit stringified serverId.
    group_job = _create_job(rig, 'chatlab_jsonl', usernames=[ROOM])
    with zipfile.ZipFile(_zip_path(group_job)) as archive:
        jsonl_path, = [n for n in archive.namelist() if n.endswith('/messages.jsonl')]
        lines = [json.loads(line) for line in archive.read(jsonl_path).decode('utf-8').splitlines()]
    assert lines[0]['conversation']['isGroup'] is True
    assert [(m['sender']['username'], m['direction'], m['content']) for m in lines[1:]] == [
        (PEER, 'in', 'group peer'),
        (SECOND, 'in', 'group other'),
        (ACCOUNT, 'out', '【已撤回】group self'),
    ]
    assert lines[3]['isRevoked'] is True
    assert lines[3]['revokeTime'] == BASE + 5
    assert lines[3]['serverId'] == str(SID + 13)

    # Group chat (privacy): pseudonymized member_1 / member_2 / me, zero real IDs or labels.
    priv_job = _create_job(rig, 'chatlab_jsonl', usernames=[ROOM], privacy_mode=True, file_name='group-priv')
    with zipfile.ZipFile(_zip_path(priv_job)) as archive:
        names = archive.namelist()
        jsonl_path, = [n for n in names if n.endswith('/messages.jsonl')]
        priv_lines = [json.loads(line) for line in archive.read(jsonl_path).decode('utf-8').splitlines()]
        blob = '\n'.join(names).encode() + b''.join(archive.read(n) for n in names)
    assert priv_lines[0]['privacyMode'] is True
    assert priv_lines[0]['account'] == 'hidden'
    assert priv_lines[0]['conversation']['displayName'] == '已隐藏'
    assert [(m['sender']['username'], m['sender']['displayName'], m['id']) for m in priv_lines[1:]] == [
        ('member_1', '成员#1', '1'),
        ('member_2', '成员#2', '2'),
        ('me', '我', '3'),
    ]
    assert all('serverId' not in m and 'localId' not in m and 'attachments' not in m for m in priv_lines[1:])
    for sentinel in (ACCOUNT, PEER, SECOND, ROOM, PEER_NAME, 'Fixture Group', 'group peer', str(SID + 11)):
        assert sentinel.encode() not in blob

    # WEC1 encrypted JSONL export has no plaintext sibling and validates after decryption.
    enc_dir = archive_dir / 'enc'
    key = b'\x5c' * 32
    enc_job = _create_job(rig, 'chatlab_jsonl', output_dir=str(enc_dir), encrypt=True, content_key=bytearray(key))
    encrypted = _zip_path(enc_job)
    assert encrypted.name.endswith('.zip.wec')
    assert set(enc_dir.iterdir()) == {encrypted}
    decrypted = archive_dir / 'decrypted-jsonl.zip'
    decrypt_export_file(encrypted, decrypted, content_key=key)
    with zipfile.ZipFile(decrypted) as archive:
        validate_zip_checksums(archive)
        jsonl_path, = [n for n in archive.namelist() if n.endswith('/messages.jsonl')]
        rows = [json.loads(line) for line in archive.read(jsonl_path).decode('utf-8').splitlines()]
        assert rows[0]['format'] == 'chatlab_jsonl'
        assert rows[1]['content'] == TEXT


def test_chatlab_jsonl_cancellation_io_error_invalid_format_and_schedule_rejection(rig, monkeypatch):
    _, archive_dir = rig

    # Invalid format rejected explicitly.
    for bad in ('jsonl', 'chatlab-jsonl', 'xml'):
        with pytest.raises(ValueError, match='Unsupported export format'):
            validate_chat_export_format(bad, 'zip', allow_process_key_extract=False, directory_layout=None)
        with pytest.raises(ValueError, match='Unsupported export format'):
            _create_job(rig, bad)

    # Scheduled incremental export rejects chatlab_jsonl (ZIP-only format).
    schedule_service = ChatExportScheduleService(export_manager=exports.ChatExportManager())
    with pytest.raises(ChatExportScheduleError) as sched_err:
        schedule_service.create_plan(
            account=ACCOUNT,
            output_dir=str(archive_dir),
            usernames=[PEER],
            export_format='chatlab_jsonl',
            schedule_time='09:00',
        )
    assert sched_err.value.code == 'invalid_format'
    assert sched_err.value.status_code == 400

    # Cancellation during JSONL streaming publishes no incomplete ZIP.
    orig_append = ChatLabJsonlWriter.append

    def cancel_on_second(self, message):
        if self.count == 1:
            raise exports._JobCancelled()
        return orig_append(self, message)

    monkeypatch.setattr(ChatLabJsonlWriter, 'append', cancel_on_second)
    cancelled_dir = archive_dir / 'cancelled'
    cancelled_job = _create_job(rig, 'chatlab_jsonl', output_dir=str(cancelled_dir))
    assert cancelled_job.status == 'cancelled'
    assert cancelled_job.zip_path is None
    assert not list(cancelled_dir.iterdir())

    # I/O failure during JSONL streaming sets explicit error and publishes no ZIP.
    def fail_io(self, _message):
        raise OSError('simulated jsonl write failure')

    monkeypatch.setattr(ChatLabJsonlWriter, 'append', fail_io)
    io_dir = archive_dir / 'iofail'
    failed_job = _create_job(rig, 'chatlab_jsonl', output_dir=str(io_dir))
    assert failed_job.status == 'error'
    assert 'simulated jsonl write failure' in failed_job.error
    assert failed_job.zip_path is None
    assert not list(io_dir.iterdir())
