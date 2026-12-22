"""Direct-call history against synthetic account snapshots and the production API."""
from contextlib import closing
import json
import os
import sqlite3
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from tools.seed_ui_search import A, B, EPOCH, OTHER, PEER, POST, anchor, seed, table
from tools.tests.test_chat_review import ROOM, add_review_rows, build
from wechat_decrypt_tool import call_history
from wechat_decrypt_tool.api import app
from wechat_decrypt_tool.call_history import _call_facts, _voip_meta_query
from wechat_decrypt_tool.chat_search_index import _VOIP_INDEX_NAME


@pytest.fixture
def calls(tmp_path, monkeypatch):
    root = tmp_path / 'output'
    monkeypatch.setenv('WECHAT_TOOL_DATA_DIR', str(tmp_path))
    monkeypatch.setenv('WECHAT_TOOL_OUTPUT_DIR', str(root))
    seed(root)
    directory = root / 'databases' / A
    add_review_rows(directory)  # Includes a hidden contact, an official account and a group.
    with closing(sqlite3.connect(directory / 'message_0.db')) as db, db:
        def add(user, number, room, label, sender, *, kind=50, stamp=EPOCH):
            body = (f'<VoIPBubbleMsg><room_type>{room}</room_type><msg>{label}</msg>'
                    '<duration>0</duration></VoIPBubbleMsg>')
            db.execute(f'INSERT INTO {table(user)} VALUES (?,?,?,?,?,?,?,?,NULL,NULL,NULL)',
                       (number, POST + number, kind, stamp, number, int(sender == 1), sender, body))

        # The human-confirmed direction of one call is not a general bubble-side rule.
        add(PEER, 501, 0, '通话时长 12:18', 2, stamp=EPOCH + 1)
        add(PEER, 502, 1, '已取消', 1, stamp=EPOCH - 1)
        add(OTHER, 503, 1, '未应答', 3)
        add(OTHER, 504, 1, '对方无应答', 1)
        add(PEER, 505, 9, '通话', 2)
        add(PEER, 506, 1, '已在其它设备拒绝', 2)
        add(PEER, 507, 0, '已接通', 2)
        add(OTHER, 508, 1, '呼出：通话时长 1:02:03', 1)
        add(PEER, 509, 0, '呼入未接听', 2, kind=34)
        for user in (ROOM, 'gh_news', 'wxid_private'):
            add(user, 510, 0, '呼入未接听', 2)
        add(OTHER, 513, 1, '对方已取消', 3, stamp=EPOCH - 1)
        for number, stamp, label in ((511, EPOCH, '测试员发起了语音通话'),
                                     (512, EPOCH + 26, '语音通话已经结束')):
            db.execute(f'INSERT INTO {table(ROOM)} VALUES (?,?,10000,?,?,0,2,?,NULL,NULL,?)',
                       (number, POST + number, stamp, number, label, '<msgsource><tmp_node/></msgsource>'))
    build(directory)
    client = TestClient(app, base_url='http://127.0.0.1', client=('127.0.0.1', 8080))

    def query(account=A, status=200, **params):
        response = client.get('/api/chat/calls', params=dict(account=account, **params))
        assert response.status_code == status, response.text
        return response.json()

    yield directory, query
    client.close()


def test_summary_and_ambiguous_directions(calls):
    _, query = calls
    data = query()
    assert data['status'] == 'success' and data['account'] == A
    assert data['nextCursor'] is None
    assert data['summary'] == dict(total=9, connected=3, knownSeconds=738 + 3723, unknownDuration=1, unknownResult=1)
    assert data['items'][0] == dict(anchor=anchor(PEER, 501), username=PEER, conversationName='林舟',
                                    serverIdStr=str(POST + 501), timestamp=EPOCH + 1, media='video',
                                    direction='unknown', result='connected', durationSeconds=738)
    assert data['items'][-1] == dict(anchor=anchor(PEER, 502), username=PEER, conversationName='林舟',
                                     serverIdStr=str(POST + 502), timestamp=EPOCH - 1, media='audio',
                                     direction='outgoing', result='cancelled', durationSeconds=None)
    assert query(account=B)['items'] == []


def test_group_notices_do_not_prove_personal_participation(calls):
    directory, query = calls
    with closing(sqlite3.connect(directory / 'chat_search_index.db')) as db:
        notices = db.execute("""SELECT create_time FROM message_meta WHERE username=?
            AND local_type=10000 AND render_type='system' AND local_id IN (511,512) ORDER BY create_time""",
                             (ROOM,)).fetchall()
    assert notices == [(EPOCH,), (EPOCH + 26,)]
    data = query(q=ROOM)
    assert data['status'] == 'success' and data['items'] == [] and data['nextCursor'] is None
    assert data['summary'] == dict(total=0, connected=0, knownSeconds=0, unknownDuration=0, unknownResult=0)


def test_filters_and_same_second_pagination(calls):
    _, query = calls

    def anchors(**params):
        return [item['anchor'] for item in query(**params)['items']]

    missed = query(direction='incoming', result='missed')['items']
    assert [(item['anchor'], item['durationSeconds']) for item in missed] == [(anchor(OTHER, 503), None)]
    assert anchors(direction='outgoing', result='missed') == [anchor(OTHER, 504)]
    assert anchors(direction='outgoing', result='cancelled') == [anchor(PEER, 502)]
    assert anchors(direction='incoming', result='cancelled') == [anchor(OTHER, 513)]
    assert anchors(media='unknown', result='unknown', direction='unknown') == [anchor(PEER, 505)]
    assert anchors(direction='unknown', result='rejected') == [anchor(PEER, 506)]
    assert anchors(q=' 舟 ', media='video') == [anchor(PEER, 501), anchor(PEER, 507)]
    assert anchors(q=OTHER.upper(), result='connected') == [anchor(OTHER, 508)]
    expected = [anchor(user, number) for user, number in (
        (OTHER, 508), (PEER, 507), (PEER, 506), (PEER, 505), (OTHER, 504), (OTHER, 503))]
    bounds = dict(start_time=EPOCH, end_time=EPOCH, limit=3)
    first = query(**bounds)
    second = query(**bounds, cursor=first['nextCursor'])
    assert [item['anchor'] for item in first['items'] + second['items']] == expected
    assert second['nextCursor'] is None
    assert first['summary'] == second['summary'] == dict(total=6, connected=2, knownSeconds=3723,
                                                          unknownDuration=1, unknownResult=1)
    assert first['items'][1]['durationSeconds'] is None


def test_stale_and_invalid_requests_do_not_return_calls(calls):
    directory, query = calls
    cursor = query(limit=1)['nextCursor']
    for changes in ({'q': PEER}, {'media': 'audio'}, {'account': B}, {'start_time': EPOCH},
                    {'result': 'missed'}, {'direction': 'unknown'}):
        assert query(cursor=cursor, **changes)['status'] == 'changed'
    for invalid in ({'cursor': 'bad'}, {'start_time': 2, 'end_time': 1}, {'account': ' '},
                    {'direction': 'left'}, {'result': 'skip'}, {'media': 'voice'}, {'limit': 101}):
        query(status=422, **invalid)
    with closing(sqlite3.connect(directory / 'message_0.db')) as db, db:
        db.execute(f'DELETE FROM {table(PEER)} WHERE local_id=501')
    assert query()['status'] == 'index_stale'
    build(directory)
    assert query(cursor=cursor)['status'] == 'changed'
    assert query()['summary']['total'] == 8
    with closing(sqlite3.connect(directory / 'chat_search_index.db')) as db, db:
        db.execute("UPDATE message_meta SET server_id=42 WHERE local_id=502")
    assert '原消息已变化' in query(status=500)['detail']
    with closing(sqlite3.connect(directory / 'chat_search_index.db')) as db, db:
        db.execute("UPDATE message_meta SET username=? WHERE local_id=502", (OTHER,))
    assert '会话来源错误' in query(status=500)['detail']


def test_more_than_one_source_batch(calls):
    directory, query = calls
    with closing(sqlite3.connect(directory / 'message_0.db')) as db, db:
        db.executemany(f"""INSERT INTO {table(PEER)}
            SELECT ?,?,50,create_time,?,0,2,message_content,NULL,NULL,NULL
            FROM {table(PEER)} WHERE local_id=501""",
            [(i, POST + i, i) for i in range(1000, 1900)])
    build(directory)
    page = query(media='video', start_time=EPOCH + 1, limit=100)
    assert page['summary'] == dict(total=901, connected=901, knownSeconds=738 * 901,
                                   unknownDuration=0, unknownResult=0)
    assert len(page['items']) == 100 and page['nextCursor']


@pytest.mark.parametrize('label,media,direction,outcome', [
    ('未应答', 'video', 'unknown', 'missed'),
    ('已取消', 'video', 'unknown', 'cancelled'),
    ('对方已取消', '', 'unknown', 'cancelled'),
    ('取消', 'audio', 'unknown', 'cancelled'),
    ('已拒绝', 'audio', 'unknown', 'rejected'),
    ('无应答', 'audio', 'unknown', 'missed'),
    ('呼入未接听', 'audio', 'incoming', 'missed'),
    ('呼出已取消', 'audio', 'outgoing', 'cancelled'),
    ('呼入：已取消', 'audio', 'incoming', 'cancelled'),
])
def test_direction_requires_verified_media_and_full_label_or_explicit_prefix(label, media, direction, outcome):
    assert _call_facts(label, media) == (direction, outcome, None)


@pytest.mark.parametrize('bad', ['通话时长 02:76', '通话时长 1:63:55', '已取消 通话时长 01:30', '未知'])
def test_unclassified_call_is_not_missed_or_zero(bad):
    assert _call_facts(bad, 'audio') == ('unknown', 'unknown', None)


def test_voip_query_uses_partial_index_without_full_scan_or_temp_btree(calls):
    directory, _ = calls
    with closing(sqlite3.connect(directory / 'chat_search_index.db')) as db:
        for start_time, end_time in ((None, None), (EPOCH - 10, EPOCH + 10)):
            sql, params = _voip_meta_query(start_time, end_time)
            plan = [row[3] for row in db.execute('EXPLAIN QUERY PLAN ' + sql, params)]
            assert any(f'SEARCH m USING INDEX {_VOIP_INDEX_NAME}' in step for step in plan), plan
            assert not any('SCAN m' in step for step in plan), plan
            assert not any('TEMP B-TREE' in step for step in plan), plan


def test_call_history_losslessly_backfills_voip_index_and_supports_legacy_payload(calls, monkeypatch):
    directory, query = calls
    index_path = directory / 'chat_search_index.db'
    with closing(sqlite3.connect(index_path)) as db, db:
        db.execute(f'DROP INDEX IF EXISTS {_VOIP_INDEX_NAME}')
        # Also simulate pre-upgrade payload_json rows without voipType.
        rows = db.execute("SELECT rowid, payload_json FROM message_fts WHERE render_type='voip'").fetchall()
        for rowid, raw in rows:
            payload = json.loads(raw)
            payload.pop('voipType', None)
            db.execute('UPDATE message_fts SET payload_json=? WHERE rowid=?',
                       (json.dumps(payload, ensure_ascii=False), rowid))
    # Preserve a known mtime so we verify backfill does not advance index_mtime_ns.
    stat_before = index_path.stat()
    pinned_ns = stat_before.st_mtime_ns - 10_000_000
    os.utime(index_path, ns=(stat_before.st_atime_ns, pinned_ns))

    page = query(limit=3)
    assert page['status'] == 'success'
    assert page['summary'] == dict(total=9, connected=3, knownSeconds=738 + 3723, unknownDuration=1, unknownResult=1)
    assert len(page['items']) == 3 and page['nextCursor']
    assert index_path.stat().st_mtime_ns == pinned_ns
    with closing(sqlite3.connect(index_path)) as db:
        assert db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='index' AND name=?",
            (_VOIP_INDEX_NAME,),
        ).fetchone() is not None

    # Filtered queries on legacy payloads without voipType still return accurate results.
    missed_audio = query(media='audio', direction='incoming', result='missed')
    assert [item['anchor'] for item in missed_audio['items']] == [anchor(OTHER, 503)]
    assert missed_audio['summary'] == dict(total=1, connected=0, knownSeconds=0, unknownDuration=0, unknownResult=0)


def test_call_history_opens_only_shards_needed_for_current_page(calls, monkeypatch):
    directory, query = calls
    # Add a second shard holding newer VoIP calls while message_0.db holds older calls.
    with closing(sqlite3.connect(directory / 'message_1.db')) as db, db:
        db.execute('CREATE TABLE Name2Id (user_name TEXT NOT NULL)')
        db.executemany('INSERT INTO Name2Id VALUES (?)', [(A,), (PEER,)])
        db.execute(f'''CREATE TABLE {table(PEER)} (local_id INTEGER PRIMARY KEY, server_id INTEGER,
            local_type INTEGER, create_time INTEGER, sort_seq INTEGER, status INTEGER,
            real_sender_id INTEGER, message_content TEXT, compress_content BLOB)''')
        for offset_idx, (lid, room, label) in enumerate((
            (901, 0, '通话时长 02:00'),
            (902, 1, '呼出：通话时长 03:00'),
        ), start=10):
            xml = f'<VoIPBubbleMsg><room_type>{room}</room_type><msg>{label}</msg><duration>0</duration></VoIPBubbleMsg>'
            db.execute(
                f'INSERT INTO {table(PEER)} VALUES (?,?,50,?,?,0,2,?,NULL)',
                (lid, POST + lid, EPOCH + offset_idx, lid, xml),
            )
    build(directory)

    opened_shards = []
    real_open = call_history.open_sqlite_readonly

    def spy_open(path, *args, **kwargs):
        name = Path(path).name
        if name.startswith('message_'):
            opened_shards.append(name)
        return real_open(path, *args, **kwargs)

    monkeypatch.setattr(call_history, 'open_sqlite_readonly', spy_open)

    # Page 1 (newest 2 calls) lives exclusively in message_1.db.
    page1 = query(limit=2)
    assert page1['status'] == 'success'
    assert [item['anchor'] for item in page1['items']] == [
        f'message_1:{table(PEER)}:902',
        f'message_1:{table(PEER)}:901',
    ]
    assert page1['summary'] == dict(
        total=11, connected=5, knownSeconds=738 + 3723 + 120 + 180, unknownDuration=1, unknownResult=1
    )
    assert opened_shards == ['message_1.db']

    # Page 2 (next 2 calls) lives exclusively in message_0.db; message_1.db must not be reopened.
    opened_shards.clear()
    page2 = query(limit=2, cursor=page1['nextCursor'])
    assert page2['status'] == 'success'
    assert len(page2['items']) == 2
    assert page2['summary'] == page1['summary']
    assert opened_shards == ['message_0.db']

    # Filtered page (media='video', limit=1) also opens only the shard containing that page.
    opened_shards.clear()
    video_p1 = query(media='video', limit=1)
    assert video_p1['status'] == 'success'
    assert [item['anchor'] for item in video_p1['items']] == [f'message_1:{table(PEER)}:901']
    assert video_p1['summary']['total'] == 3
    assert opened_shards == ['message_1.db']
