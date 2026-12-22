"""Cross-chat review against synthetic SQLite snapshots and the production router."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta
import hashlib
import json
import shutil
import sqlite3
import time

from fastapi.testclient import TestClient
import pytest
import zstandard

from tools.seed_ui_search import A, B, OTHER, PEER, anchor, seed, table
from tools.tests.test_snapshot_storage_history import _build
from wechat_decrypt_tool import snapshot_retention
from wechat_decrypt_tool.api import app
from wechat_decrypt_tool.chat_search_index import start_chat_search_index_build, get_chat_search_index_status
from wechat_decrypt_tool.snapshot_registry import publish_snapshot

ROOM = '601@chatroom'


def add_review_rows(directory):
    today = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)

    def add(user, number, hour, content, *, sender=2, kind=1, source=None, day=0, order=None):
        stamp = int((today + timedelta(days=day, hours=hour)).timestamp())
        db.execute(f'INSERT INTO {table(user)} VALUES (?,?,?,?,?,?,?,?,NULL,NULL,?)',
                   (number, 900000 + number, kind, stamp, number if order is None else order,
                    int(sender == 1), sender, content, source))

    with closing(sqlite3.connect(directory / 'message_0.db')) as db, db:
        for user in (ROOM, 'gh_news', 'wxid_private'):
            db.execute(f'CREATE TABLE {table(user)} AS SELECT * FROM {table(PEER)} WHERE 0')
        for user in (PEER, OTHER, ROOM, 'gh_news', 'wxid_private'):
            db.execute(f'ALTER TABLE {table(user)} ADD COLUMN source BLOB')
        add(PEER, 201, 9, '我先发言', sender=1)
        add(PEER, 202, 15, '下午的清单确认了吗？')
        add(PEER, 203, 16, '系统提示', kind=10000)
        add(OTHER, 204, 12, '上周交接', day=-6)
        add('gh_news', 205, 16, '公众号')
        add('wxid_private', 206, 16, '隐藏对话')
        direct = f'<msgsource><atuserlist><![CDATA[other,{A}]]></atuserlist></msgsource>'.encode()
        add(ROOM, 301, 14, '请核对明天的会议时间', source=zstandard.compress(direct))
        add(ROOM, 302, 14, '@所有人', source='<msgsource><atuserlist>notify@all</atuserlist></msgsource>')
        add(ROOM, 303, 14, '@合成测试 A', source='<msgsource/>')
        add(ROOM, 304, 14, '本人发言', sender=1, source=direct)
        add(ROOM, 305, 14, '系统', kind=10000, source=direct)
        add(ROOM, 306, 14, '未知', source=b'broken')
        add(ROOM, 307, 14, '另一账号', source=f'<msgsource><atuserlist>{B}</atuserlist></msgsource>')
        add(ROOM, 308, 14, '其他文本', source=f'<msgsource><quoted><atuserlist>{A}</atuserlist></quoted></msgsource>')
    with closing(sqlite3.connect(directory / 'session.db')) as sessions, sessions, \
            closing(sqlite3.connect(directory / 'contact.db')) as contacts, contacts:
        stamp = int(today.timestamp())
        for user, label in [(ROOM, '项目协作群'), ('gh_news', '新闻'), ('wxid_private', '隐藏对话')]:
            sessions.execute("INSERT INTO SessionTable VALUES (?,0,?,?,'',?,?,1,0,301,?,?)",
                             (user, int(user == 'wxid_private'), '项目进度', stamp,
                              stamp, PEER, '林舟'))
            contacts.execute("INSERT INTO contact VALUES (?,'',?,'','','',3,1,3)", (user, label))


def build(directory):
    index = start_chat_search_index_build(directory)['index']
    deadline = time.monotonic() + 10
    while index['build']['status'] == 'building':
        assert time.monotonic() < deadline, index['build']
        time.sleep(0.02)
        index = get_chat_search_index_status(directory)['index']
    assert index['build']['status'] == 'ready', index['build']
    assert index['upToDate'], index['build']
    return index['build']


@pytest.fixture
def review(tmp_path, monkeypatch):
    root = tmp_path / 'output'
    monkeypatch.setenv('WECHAT_TOOL_DATA_DIR', str(tmp_path))
    monkeypatch.setenv('WECHAT_TOOL_OUTPUT_DIR', str(root))
    seed(root)
    directory = root / 'databases' / A
    add_review_rows(directory)
    build(directory)
    client = TestClient(app, base_url='http://127.0.0.1', client=('127.0.0.1', 8080))

    def query(account=A, status=200, **params):
        response = client.get('/api/chat/review', params=dict(account=account, **params))
        assert response.status_code == status, response.text
        return response.json()

    yield directory, query
    client.close()


def test_review_and_status_keep_publication_out_while_the_index_is_open(review, monkeypatch):
    directory, query = review
    live = directory / 'chat_search_index.db'
    connect = sqlite3.connect
    unprotected = []

    def can_publish():
        if not snapshot_retention._FILES.acquire(blocking=False):
            return False
        snapshot_retention._FILES.release()
        return True

    def observe(path, *args, **kwargs):
        db = connect(path, *args, **kwargs)
        if str(path) in (str(live), live.as_uri() + '?mode=ro'):
            unprotected.append(writer.submit(can_publish).result(timeout=5))
        return db

    with ThreadPoolExecutor(max_workers=1) as writer:
        monkeypatch.setattr(sqlite3, 'connect', observe)
        assert get_chat_search_index_status(directory)['index']['ready']
        assert unprotected and not any(unprotected)
        unprotected.clear()
        assert query(view='mentions')['items']
        assert unprotected and not any(unprotected)
        assert writer.submit(can_publish).result(timeout=5)


def test_latest_and_structured_mentions(review):
    directory, query = review
    assert [item['anchor'] for item in query()['items']] == [anchor(PEER, 202)]
    group = query(view='mentions')
    assert [item['anchor'] for item in group['items']] == [anchor(ROOM, 301)]
    assert group['items'][0]['conversation_name'] == '项目协作群'
    assert group['coverage']['unknown'] == 1
    assert query(account=B)['items'] == []
    with closing(sqlite3.connect(directory / 'message_0.db')) as db, db:
        db.execute(f"INSERT INTO {table(PEER)} SELECT 211,123,1,create_time+600,211,1,1,'确认',NULL,NULL,NULL "
                   f"FROM {table(PEER)} WHERE local_id=202")
    assert query()['status'] == 'index_stale'
    build(directory)
    assert query()['items'] == []
    assert len(query(view='mentions')['items']) == 1


def test_bound_cursor_direction_and_provenance(review):
    directory, query = review
    page = query(days=7, limit=1)
    cursor = page['nextCursor']
    assert query(days=7, cursor=cursor)['items'][0]['anchor'] == anchor(OTHER, 204)
    for params in ({'days': 1}, {'view': 'mentions', 'days': 7}, {'account': B, 'days': 7}):
        assert query(cursor=cursor, **params)['status'] == 'changed'
    for params in ({'days': 3}, {'view': 'all'}, {'account': ' '}, {'cursor': 'bad'}, {'limit': 101}):
        query(status=422, **params)
    with closing(sqlite3.connect(directory / 'message_0.db')) as db, db:
        db.execute(f"INSERT INTO {table(PEER)} SELECT 200,124,1,create_time,203,1,1,'同秒回复',NULL,NULL,NULL "
                   f"FROM {table(PEER)} WHERE local_id=202")
        db.execute(f'ALTER TABLE {table(ROOM)} RENAME COLUMN source TO msg_source')
    build(directory)
    assert query(days=7, cursor=cursor)['status'] == 'changed'
    assert query()['items'] == []
    assert len(query(view='mentions')['items']) == 1
    with closing(sqlite3.connect(directory / 'chat_search_index.db')) as db, db:
        db.execute("UPDATE message_fts SET payload_json=json_set(payload_json,'$.id','invalid') WHERE local_id=301")
    assert '消息定位' in query(view='mentions', status=500)['detail']


def test_incremental_review_keeps_the_unchanged_shard_and_replaces_the_other(review):
    directory, query = review
    root = directory.parents[1]
    for suffix in ('1', '2'):
        generation, manifest = _build(root, A, suffix)
        sources = generation / 'databases' / A
        for name in ('session.db', 'contact.db', 'message_0.db'):
            shutil.copyfile(directory / name, sources / name)
        with closing(sqlite3.connect(sources / 'message_1.db')) as db, db:
            db.execute('CREATE TABLE Name2Id (user_name TEXT)')
            db.executemany('INSERT INTO Name2Id VALUES (?)', [(A,), (PEER,)])
            db.execute(f'CREATE TABLE {table(PEER)}(local_id, server_id, local_type, create_time, sort_seq, '
                       'real_sender_id, message_content, compress_content)')
            stamp = int(datetime.now().replace(hour=15, minute=10).timestamp())
            db.execute(f"INSERT INTO {table(PEER)} VALUES (411,412,1,?,411,?,'变更分片',NULL)", (stamp, 3-int(suffix)))
        for path in sources.glob('*.db'):
            manifest['manifest'][path.name] = dict(size=path.stat().st_size, sha256=hashlib.sha256(path.read_bytes()).hexdigest())
            with closing(sqlite3.connect(path)) as db:
                assert db.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
            manifest['db_diagnostics'][path.name] = {**manifest['db_diagnostics']['message_0.db'], 'output_path': str(path)}
        manifest['total_databases'] = len(manifest['manifest'])
        (generation / 'manifest.json').write_text(json.dumps(manifest), encoding='utf8')
        publish_snapshot(directory, manifest)
        info = build(directory)
        assert query(view='mentions')['items'][0]['anchor'] == anchor(ROOM, 301)
        if suffix == '1':
            assert query()['items'][0]['anchor'].startswith('message_1:')
            cursor = query(days=7, limit=1)['nextCursor']
        else:
            assert info['buildMode'] == 'incremental' and info['reusedDatabases'] == 1
            assert query()['items'] == []
            assert query(cursor=cursor, days=7)['status'] == 'changed'
