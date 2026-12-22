"""Ensure chat refresh never scans all archived messages to find confirmed originals."""
from contextlib import closing

from wechat_decrypt_tool import anti_revoke as archive


def test_existing_archive_indexes_confirmed_originals_for_both_chat_reads(tmp_path, monkeypatch):
    account = tmp_path / 'wxid_fixture'
    connect = archive.get_anti_revoke_connection
    with closing(connect(account)) as db, db:
        db.execute('DROP INDEX idx_revoked_confirmed')
        db.executemany(
            'INSERT INTO revoked_messages(username, server_id, create_time, is_revoked, local_type) '
            'VALUES (?, ?, ?, ?, 1)',
            [('peer', '1', 10, 1), ('', '2', 20, 1), ('peer', '3', 30, 0), ('other', '4', 40, 1)],
        )
    monkeypatch.setattr(archive, '_INITED_PATHS', set())
    statements = []

    def traced(directory):
        db = connect(directory)
        db.set_trace_callback(statements.append)
        return db

    monkeypatch.setattr(archive, 'get_anti_revoke_connection', traced)
    assert set(archive.get_revoked_messages_map(account, 'peer')) == {'server:1', 'server:2'}
    assert [r['server_id'] for r in archive.get_revoked_messages_list(account, 'peer')] == ['2', '1']
    with closing(connect(account)) as db:
        assert len(statements) == 2
        for query in statements:
            plan = db.execute('EXPLAIN QUERY PLAN ' + query).fetchall()
            assert any('idx_revoked_confirmed' in row['detail'] for row in plan)
