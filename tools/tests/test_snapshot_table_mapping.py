"""Synthetic checks for shared snapshot table resolution and notification cutoffs."""
from contextlib import closing
from hashlib import md5
import sqlite3

from wechat_decrypt_tool import chat_helpers, snapshot_refresh


def test_single_conversation_sql_filter_preserves_legacy_order_and_precedence():
    digest = md5(b'amy').hexdigest().upper()
    with closing(sqlite3.connect(':memory:')) as db:
        db.text_factory = bytes
        db.execute('CREATE TABLE unrelated (n)')
        assert chat_helpers._resolve_msg_table_name(db, 'amy') is None
        names = [f'Other_{digest[:24]}', f'Msg_{digest[:24]}_copy', f'Other_{digest}',
                 f'Chat_copy_{digest}', f'CHAT_{digest}', f'MsG_{digest}']
        for name in names:
            db.execute(f'CREATE TABLE {name} (n)')
            expected = names[0] if name == names[1] else name
            assert chat_helpers._resolve_msg_table_name(db, 'amy') == expected
            assert chat_helpers._resolve_msg_table_name(db, 'another user') is None


def test_snapshot_mapping_keeps_ambiguous_partial_matches_and_exact_precedence(monkeypatch):
    a, b, c = (md5(name.encode()).hexdigest() for name in ('amy', 'bob', 'cam'))
    shared = f'Chat_legacy_{b[:24]}_{a[:24]}'
    exact = f'Msg_{c}'
    names = [shared, f'Msg_prefix_{c}', f'Chat_{c}', exact]
    tables = {name.lower(): name for name in names}
    called = []
    resolve = chat_helpers._resolve_msg_table_name_by_map

    def trace(mapping, user):
        called.append(user)
        return resolve(mapping, user)

    monkeypatch.setattr(chat_helpers, '_resolve_msg_table_name_by_map', trace)
    users = {'cam', 'bob', 'amy', 'not_in_this_shard'}
    assert list(chat_helpers._resolve_snapshot_tables(tables, users)) == [
        (shared, 'amy'), (shared, 'bob'), (exact, 'cam'),
    ]
    assert called == ['amy', 'bob', 'cam']


def test_wal_change_uses_cross_shard_names_but_only_matching_previous_maxima(tmp_path, monkeypatch):
    account = 'wxid_self'
    peer = 'wxid_peer'
    table = f'Msg_{md5(peer.encode()).hexdigest()}'
    before, after = tmp_path / 'before', tmp_path / 'after'
    for generation in (before, after):
        directory = generation / 'databases' / account
        directory.mkdir(parents=True)
        for shard in (0, 1):
            with closing(sqlite3.connect(directory / f'message_{shard}.db')) as db, db:
                db.execute('CREATE TABLE Name2Id (user_name TEXT)')
                if shard == 1:
                    db.execute('INSERT INTO Name2Id VALUES (?)', (peer,))
                db.execute(f'CREATE TABLE {table} (local_id INTEGER, local_type INTEGER, create_time INTEGER, '
                           'is_sender INTEGER, message_content TEXT)')
                db.execute(f'INSERT INTO {table} VALUES (?, 1, 100, 0, ?)', (90 if shard else 1, 'old'))
                if generation == after and not shard:
                    db.execute(f"INSERT INTO {table} VALUES (2, 1, 101, 0, 'new')")
    queries = []
    connect = snapshot_refresh._open_readonly_sqlite

    def traced(path, **kwargs):
        db = connect(path, **kwargs)
        db.set_trace_callback(lambda sql: queries.append((path.name, sql)))
        return db

    monkeypatch.setattr(snapshot_refresh, '_open_readonly_sqlite', traced)
    manifest = {'message_0.db': {}, 'message_1.db': {}}
    result = snapshot_refresh.detect_new_incoming_messages(
        account=account, account_dir=tmp_path / account, previous_generation=before,
        previous_generation_account=account, previous_capture_floor=100, previous_manifest=manifest,
        current_generation=after, current_generation_account=account, revision=2,
        current_manifest={**manifest, 'message_0.db-wal': {'size': 32}},
    )
    assert [m['preview'] for m in result['messages']] == ['new']
    assert [name for name, sql in queries if 'MAX(local_id)' in sql] == ['message_0.db']
    assert sum(sql == 'SELECT user_name FROM Name2Id' for _, sql in queries) == 4
