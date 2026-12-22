"""A watcher may skip replay only for a previously committed, identical conversation."""
from contextlib import closing
from hashlib import md5
from pathlib import Path
import sqlite3
import threading

import pytest

from tools.tests.test_incremental_snapshot import (
    ACCOUNT, KEY, _pages, _plain, _seed, _service, _wait_status, _wal_change, rig,
)
from wechat_decrypt_tool import snapshot_archive, snapshot_refresh
from wechat_decrypt_tool.independent_snapshot import build_verified_snapshot
from wechat_decrypt_tool.snapshot_registry import get_current_snapshot, publish_snapshot, require_account_idle


def test_exact_table_replay_and_commit_boundary(rig, tmp_path, monkeypatch):
    peers = ['one', 'two']
    tables = [f"Msg_{md5(peer.encode()).hexdigest()}" for peer in peers]
    plain = tmp_path / 'rows.db'
    plain.write_bytes(_plain('original'))
    with closing(sqlite3.connect(plain)) as db, db:
        db.execute('CREATE TABLE Name2Id(user_name TEXT)')
        db.executemany('INSERT INTO Name2Id VALUES(?)', [(ACCOUNT,), ('one',), ('two',)])
        for i, table in enumerate(tables):
            db.execute(f'CREATE TABLE {table}(local_id INTEGER PRIMARY KEY, server_id INTEGER, local_type INTEGER, '
                       'sort_seq INTEGER, real_sender_id TEXT, create_time INTEGER, message_content TEXT, compress_content BLOB)')
            db.execute(f"INSERT INTO {table} VALUES(1,?,1,1,?,100,'original',NULL)", (501 + i, 2 + i))

    batches, progress = [], []
    save = snapshot_archive.save_messages_to_archive

    def track(directory, account, peer, rows):
        batches.append(peer)
        return save(directory, account, peer, rows)

    monkeypatch.setattr(snapshot_archive, 'save_messages_to_archive', track)
    previous = None

    def publish(statement=None):
        nonlocal previous
        if statement:
            with closing(sqlite3.connect(plain)) as db, db:
                db.execute(statement)
        name = 'message_0.db'
        rig.paths[name].write_bytes(b''.join(_pages(plain.read_bytes(), rig.salts[name])))
        previous = build_verified_snapshot(rig.source, KEY.hex(), rig.generations, previous=previous)
        publish_snapshot(rig.account, previous)
        return Path(previous['generation_path'])

    def archive(generation, stopped=lambda: False):
        batches.clear()
        return snapshot_archive.archive_published_snapshot(
            rig.account, generation, progress=progress.append, stopped=stopped)

    def committed():
        with closing(sqlite3.connect(rig.account / 'anti_revoke.db')) as db:
            rows = db.execute("SELECT generation,shard,digest FROM snapshot_archive_proofs").fetchall()
            assert len(rows) == 2 and all(shard == 'message_0.db' and len(digest) == 32
                                          for _, shard, digest in rows)
            generation = snapshot_archive.read_archive_state(rig.account)['generation']
            assert {row[0] for row in rows} == {generation}
            return generation

    initial = publish()
    assert archive(initial) and batches == peers
    assert progress[-1]['messages_processed'] == 2
    late = publish(f"INSERT INTO {tables[1]} VALUES(2,503,1,2,3,50,'older arrival',NULL)")
    assert archive(late, stopped=lambda: True) is None
    assert archive(late, stopped=lambda: bool(batches)) is None
    assert batches == ['two']
    assert committed() == initial.name
    with closing(sqlite3.connect(rig.account / 'anti_revoke.db')) as db:
        db.execute("""CREATE TRIGGER interrupt_state BEFORE UPDATE ON snapshot_archive_state
                      BEGIN SELECT RAISE(ABORT,'state commit blocked'); END""")
    with pytest.raises(sqlite3.IntegrityError, match='state commit blocked'):
        archive(late)
    assert committed() == initial.name
    with closing(sqlite3.connect(rig.account / 'anti_revoke.db')) as db:
        db.execute('DROP TRIGGER interrupt_state')
    assert archive(late) and batches == ['two']
    assert progress[-1]['messages_processed'] == 3

    event = '<sysmsg type="revokemsg"><revokemsg><session>one</session><newmsgid>501</newmsgid></revokemsg></sysmsg>'
    revoked = publish(f"UPDATE {tables[0]} SET local_type=10000,message_content='{event}' WHERE local_id=1")
    with monkeypatch.context() as patch:
        def fail(*args):
            raise sqlite3.OperationalError('incomplete batch')
        patch.setattr(snapshot_archive, 'save_messages_to_archive', fail)
        with pytest.raises(sqlite3.OperationalError, match='incomplete batch'):
            archive(revoked)
    assert committed() == late.name
    assert archive(revoked) and batches == ['one']
    with closing(sqlite3.connect(rig.account / 'anti_revoke.db')) as db:
        assert db.execute('SELECT server_id, is_revoked, content FROM revoked_messages ORDER BY server_id').fetchall() == [
            ('501', 1, 'original'), ('502', 0, 'original'), ('503', 0, 'older arrival')]

    assert archive(publish("INSERT INTO Name2Id VALUES('new-sender')")) and batches == peers
    (rig.source / 'message_resource.db').write_bytes(b''.join(_pages(_plain('resources'), b'r' * 16)))
    assert archive(publish()) and batches == peers
    # A publication from an older build may have advanced state without updating proofs.
    with closing(sqlite3.connect(rig.account / 'anti_revoke.db')) as db, db:
        db.execute("UPDATE snapshot_archive_proofs SET generation=?", (initial.name,))
    assert archive(publish(f"UPDATE {tables[1]} SET sort_seq=4 WHERE local_id=2")) and batches == peers
    last = committed()
    invalid = publish(f"UPDATE {tables[1]} SET real_sender_id=X'33' WHERE local_id=1")
    with pytest.raises(sqlite3.DatabaseError, match='Missing Name2Id sender mapping'):
        archive(invalid)
    assert committed() == last


@pytest.mark.parametrize('outcome', ['success', 'archive', 'retention', 'stop', 'stop_retention'])
def test_following_build_overlaps_but_cannot_publish_past_unfinished_work(rig, monkeypatch, outcome):
    _seed(rig)
    service = _service(rig, monkeypatch, lambda: KEY)
    _wal_change(rig, 'first')
    ready, release, built = threading.Event(), threading.Event(), threading.Event()
    operation = '_retain' if outcome.endswith('retention') else '_archive'
    original = getattr(service, operation)

    def blocked(*args, **kwargs):
        if not ready.is_set():
            ready.set()
            assert release.wait(8)
            if outcome in ('archive', 'retention'):
                raise OSError('failed post-publication work')
        return original(*args, **kwargs)

    def build(*args, **kwargs):
        remember = kwargs.pop('on_candidate_ready')

        def candidate(*details):
            if ready.is_set():
                built.set()
            remember(*details)

        return build_verified_snapshot(*args, on_candidate_ready=candidate, **kwargs)

    monkeypatch.setattr(service, operation, blocked)
    monkeypatch.setattr(snapshot_refresh, 'build_verified_snapshot', build)
    try:
        service.start(ACCOUNT)
        assert ready.wait(5)
        _wal_change(rig, 'second')
        assert built.wait(5)
        assert get_current_snapshot(rig.account)['revision'] == 2
        if outcome.startswith('stop'):
            service.stop(ACCOUNT)
        release.set()
        if not outcome.startswith('stop'):
            state = _wait_status(service, lambda s: s['phase'] == 'waiting' and s['revision'] == 3)
            if outcome == 'success':
                assert state['archive_generation'] == state['generation'] and not state['running']
                assert state['retained_bytes'] == snapshot_refresh._retained_bytes(rig.generations)
            else:
                assert state['phase'] == 'failed' and state['error']['stage'] == outcome
                assert 'failed post-publication work' in state['error']['message']
    finally:
        release.set()
        service.stop_and_join(ACCOUNT)
    require_account_idle(rig.account)
    expected = 3 if outcome == 'success' else 2
    assert get_current_snapshot(rig.account)['revision'] == expected
    assert len(list(rig.generations.iterdir())) == expected
    if outcome == 'stop_retention':
        assert service.status(ACCOUNT)['retained_bytes'] == snapshot_refresh._retained_bytes(rig.generations)


def test_both_background_failures_are_reported(rig, monkeypatch):
    _seed(rig)
    service = _service(rig, monkeypatch, lambda: KEY)
    _wal_change(rig, 'published')

    def archive_error(*args, **kwargs):
        raise sqlite3.OperationalError('archive unavailable')

    def inventory_error(*args):
        raise PermissionError('inventory denied')

    monkeypatch.setattr(service, '_archive', archive_error)
    monkeypatch.setattr(service, '_retain', inventory_error)
    try:
        service.start(ACCOUNT)
        state = _wait_status(service, lambda s: s['phase'] == 'failed')
        assert state['error']['stage'] == 'archive'
        assert 'archive unavailable' in state['error']['message']
        assert 'retention: inventory denied' in state['error']['message']
    finally:
        service.stop_and_join(ACCOUNT)
    require_account_idle(rig.account)
