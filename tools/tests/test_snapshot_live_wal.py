"""Exercise Windows snapshot capture against real, disposable SQLite writers."""

from contextlib import ExitStack, closing
import hashlib
import os
from pathlib import Path
import sqlite3
import threading
import time
from types import SimpleNamespace

import pytest

from tools.tests.test_incremental_snapshot import ACCOUNT, KEY, _committed_wal, _pages, _plain
from wechat_decrypt_tool import snapshot_refresh
from wechat_decrypt_tool.independent_snapshot import (
    _capture_scope,
    _source_inventory,
    _source_manifest_locked,
    build_verified_snapshot,
)
from wechat_decrypt_tool.snapshot_refresh import _source_change_token
from wechat_decrypt_tool.snapshot_registry import get_current_snapshot, publish_snapshot


@pytest.mark.skipif(os.name != 'nt', reason='requires native Windows SQLite WAL locking')
def test_session_hint_only_shortens_the_wait_for_a_full_probe(tmp_path):
    database = tmp_path / 'session.db'
    wake = threading.Event()
    with closing(sqlite3.connect(database, timeout=0)) as writer:
        assert writer.execute('pragma journal_mode=wal').fetchone() == ('wal',)
        writer.execute('pragma wal_autocheckpoint=0')
        writer.execute('pragma cache_size=5')
        writer.execute('create table session (body blob)')
        baseline = _source_change_token(tmp_path)
        hint = snapshot_refresh._session_probe_hint(tmp_path, baseline)
        assert hint is not None
        writer.execute('begin immediate')
        writer.executemany('insert into session values (zeroblob(16000))', [()] * 36)
        assert not snapshot_refresh.session_hint_changed(*hint)
        assert _source_change_token(tmp_path) == baseline
        writer.commit()
        assert snapshot_refresh.session_hint_changed(*hint)
        started = time.monotonic()
        assert not snapshot_refresh._wait_for_probe(wake, 2, hint)
        assert time.monotonic() - started < 1
        assert _source_change_token(tmp_path) != baseline
        wake.set()
        assert snapshot_refresh._wait_for_probe(wake, 2, hint)
        assert writer.execute('pragma wal_checkpoint(truncate)').fetchone()[0] == 0
    assert snapshot_refresh.session_hint_changed(*hint)
    assert snapshot_refresh._session_probe_hint(tmp_path, _source_change_token(tmp_path)) is None


@pytest.mark.skipif(os.name != 'nt', reason='requires native Windows SQLite WAL locking')
def test_change_probe_ignores_uncommitted_wal_spill_until_commit(tmp_path):
    database = tmp_path / 'message.db'
    wal = tmp_path / 'message.db-wal'
    with closing(sqlite3.connect(database, timeout=0)) as writer:
        assert writer.execute('PRAGMA journal_mode=WAL').fetchone() == ('wal',)
        writer.execute('PRAGMA wal_autocheckpoint=0')
        writer.execute('PRAGMA cache_size=5')
        writer.execute('CREATE TABLE messages (value BLOB)')
        writer.execute("INSERT INTO messages VALUES (x'AB')")
        writer.commit()
        baseline = _source_change_token(tmp_path)
        committed_wal = wal.read_bytes()

        writer.execute('BEGIN IMMEDIATE')
        writer.executemany('INSERT INTO messages VALUES (zeroblob(16000))', [()] * 120)
        main_bytes, spilled_wal = database.read_bytes(), wal.read_bytes()
        assert len(spilled_wal) > len(committed_wal) and spilled_wal.startswith(committed_wal)
        assert _source_change_token(tmp_path) == baseline
        assert (database.read_bytes(), wal.read_bytes()) == (main_bytes, spilled_wal)

        writer.commit()
        assert _source_change_token(tmp_path) != baseline
        assert writer.execute('SELECT count(*), sum(length(value)) FROM messages').fetchone() == (121, 1 + 120 * 16000)


@pytest.mark.skipif(os.name != 'nt', reason='requires native Windows SQLite WAL locking')
def test_change_probe_detects_a_reused_wal_of_the_same_length(tmp_path):
    database = tmp_path / 'message.db'
    wal = tmp_path / 'message.db-wal'
    with closing(sqlite3.connect(database, timeout=0)) as writer:
        assert writer.execute('PRAGMA journal_mode=WAL').fetchone() == ('wal',)
        writer.execute('PRAGMA wal_autocheckpoint=0')
        writer.execute('CREATE TABLE messages (value INTEGER)')
        assert writer.execute('PRAGMA wal_checkpoint(TRUNCATE)').fetchone() == (0, 0, 0)
        writer.execute('INSERT INTO messages VALUES (1)')
        writer.commit()
        assert writer.execute('PRAGMA wal_checkpoint(RESTART)').fetchone() == (0, 1, 1)
        previous_wal = wal.read_bytes()
        previous = _source_change_token(tmp_path)

        writer.execute('INSERT INTO messages VALUES (2)')
        writer.commit()
        current_wal = wal.read_bytes()
        current = _source_change_token(tmp_path)
        assert len(previous_wal) == len(current_wal) and previous_wal[16:24] != current_wal[16:24]
        assert current[-1] == previous[-1]  # Both commits use the same SHM boundary.
        assert current != previous
        assert writer.execute('SELECT value FROM messages ORDER BY value').fetchall() == [(1,), (2,)]


def _watch_status(service, phases):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        status = service.status(ACCOUNT)
        if status['phase'] in phases:
            return status
        time.sleep(.01)
    pytest.fail(f'Watcher never reached {phases}: {service.status(ACCOUNT)}')


@pytest.mark.skipif(os.name != 'nt', reason='requires native Windows SQLite WAL locking')
@pytest.mark.parametrize('mode', ['initial-probe', 'idle-probe', 'one-shot'])
def test_watcher_handles_a_real_checkpoint_lock(tmp_path, monkeypatch, mode):
    import msvcrt

    from wechat_decrypt_tool.windows_wal_capture import _lock

    output = tmp_path / 'output'
    source = tmp_path / ACCOUNT / 'db_storage'
    source.mkdir(parents=True)
    monkeypatch.setenv('WECHAT_TOOL_DATA_DIR', str(tmp_path / 'data'))
    monkeypatch.setenv('WECHAT_TOOL_OUTPUT_DIR', str(output))
    # Keep the next real probe far enough away to close and remove the test-only SQLite sibling.
    monkeypatch.setattr(snapshot_refresh, '_SOURCE_PROBE_INTERVAL_SECONDS', 2.0)
    salt = bytes((20,)) * 16
    (source / 'message_0.db').write_bytes(b''.join(_pages(_plain('preserved'), salt)))
    account_dir = output / 'databases' / ACCOUNT
    previous = build_verified_snapshot(source, KEY.hex(), output / 'verified_snapshots')
    pointer = publish_snapshot(account_dir, previous)
    context = SimpleNamespace(name=ACCOUNT, account_dir=account_dir, db_storage_path=str(source), source_info={})
    monkeypatch.setattr(snapshot_refresh, 'resolve_chat_account_context', lambda _: context)
    monkeypatch.setattr(snapshot_refresh, 'load_account_keys_store', lambda **_: {ACCOUNT: {
        'db_key': KEY.hex(), 'db_key_source_db_storage_path': str(source),
    }})
    service = snapshot_refresh.SnapshotRefreshService()
    continuous = mode != 'one-shot'
    database = source / 'checkpoint-fixture.db'
    try:
        if mode == 'idle-probe':
            launch = service.start(ACCOUNT)
            ready = _watch_status(service, {'waiting', 'failed'})
            assert ready['phase'] == 'waiting' and ready['completed_request_id'] == launch['request_id'], ready
        completed = service.status(ACCOUNT)['completed_request_id']
        with closing(sqlite3.connect(database, timeout=0)) as writer:
            assert writer.execute('PRAGMA journal_mode=WAL').fetchone() == ('wal',)
            writer.execute('CREATE TABLE messages (value INTEGER)')
            writer.execute('INSERT INTO messages VALUES (1)')
            writer.commit()
            with database.with_name(database.name + '-shm').open('r+b') as shm:
                with _lock(msvcrt.get_osfhandle(shm.fileno()), 121, exclusive=True):
                    if mode != 'idle-probe':
                        launch = service.start(ACCOUNT) if continuous else service.once(ACCOUNT)
                    state = _watch_status(service, {'source_busy', 'failed'})
                    assert state['phase'] == ('source_busy' if continuous else 'failed'), state
                    assert state['enabled'] is continuous and state['running'] is False
                    assert state['revision'] == pointer['revision']
                    assert state['generation'] == Path(previous['generation_path']).name
                    assert state['completed_request_id'] == completed
                    assert get_current_snapshot(account_dir) == pointer
                    if continuous:
                        assert state['error'] is None
                        assert state['source_busy']['stage'] == 'source_probe'
                        assert 'byte 121' in state['source_busy']['message']
                    else:
                        assert state['error']['stage'] == 'source_busy'
        database.unlink()
        if mode == 'idle-probe':
            (source / 'message_0.db-wal').write_bytes(_committed_wal(_pages(_plain('committed after unlock'), salt)))
        if continuous:
            resumed = _watch_status(service, {'waiting', 'failed'})
            assert resumed['phase'] == 'waiting' and resumed['enabled'] is True, resumed
            assert resumed['completed_request_id'] == launch['request_id']
            if mode == 'idle-probe':
                current = get_current_snapshot(account_dir)
                assert current['revision'] == resumed['revision'] == pointer['revision'] + 1
                published = output / current['generation_path'] / 'databases' / ACCOUNT / 'message_0.db'
                with closing(sqlite3.connect(published.as_uri() + '?mode=ro', uri=True)) as reader:
                    assert reader.execute('SELECT value FROM proof').fetchone() == ('committed after unlock',)
            else:
                assert resumed['revision'] == pointer['revision']
                assert get_current_snapshot(account_dir) == pointer
                assert list((output / 'verified_snapshots').glob('generation-*')) == [Path(previous['generation_path'])]
        else:
            service._thread.join(timeout=10)
            assert not service._thread.is_alive()
            assert service.status(ACCOUNT)['phase'] == 'failed'
    finally:
        service.stop_and_join(ACCOUNT)


@pytest.mark.skipif(os.name != 'nt', reason='requires native Windows SQLite WAL locking')
def test_parallel_capture_keeps_each_live_wal_prefix_until_release(tmp_path):
    with ExitStack() as stack:
        writers = {}
        for name, first_value in (('message.db', 10), ('session.db', 20)):
            writer = stack.enter_context(closing(sqlite3.connect(tmp_path / name, timeout=0)))
            assert writer.execute('PRAGMA journal_mode=WAL').fetchone() == ('wal',)
            writer.execute('PRAGMA wal_autocheckpoint=0')
            writer.execute('CREATE TABLE messages (value INTEGER)')
            writer.execute('INSERT INTO messages VALUES (?)', (first_value,))
            writer.commit()
            writers[name] = writer, first_value

        names = _source_inventory(tmp_path)
        assert names == ['message.db', 'message.db-wal', 'session.db', 'session.db-wal']
        grown_wals = {}
        with _capture_scope(tmp_path, names) as (pinned, boundaries):
            assert set(pinned) == {tmp_path / name for name in names}
            assert set(boundaries) == set(writers)
            initial = _source_manifest_locked(tmp_path, names, pinned, parallel=True)
            assert list(initial) == names
            assert initial == _source_manifest_locked(tmp_path, names, pinned)

            for name, (writer, first_value) in writers.items():
                wal_name = name + '-wal'
                wal = tmp_path / wal_name
                boundary, captured = boundaries[name], initial[wal_name]
                original = wal.read_bytes()
                assert boundary['mx_frame'] > 0
                assert len(original) == 32 + boundary['mx_frame'] * (24 + boundary['page_size'])
                assert captured['scope'] == 'committed_prefix'
                assert captured['size'] == len(original)
                assert captured['sha256'] == hashlib.sha256(original).hexdigest()

                writer.execute('INSERT INTO messages VALUES (?)', (first_value + 1,))
                writer.commit()
                assert writer.execute('SELECT value FROM messages ORDER BY value').fetchall() == [
                    (first_value,), (first_value + 1,),
                ]
                # A checkpoint may report different counters across SQLite versions; busy is the contract.
                assert writer.execute('PRAGMA wal_checkpoint(TRUNCATE)').fetchone()[0] == 1
                grown = wal.read_bytes()
                assert len(grown) > len(original) and grown.startswith(original)
                grown_wals[wal_name] = grown

            assert _source_manifest_locked(tmp_path, names, pinned, parallel=True) == initial

        with _capture_scope(tmp_path, names) as (pinned, later_boundaries):
            later = _source_manifest_locked(tmp_path, names, pinned, parallel=True)
            for name in writers:
                assert later_boundaries[name]['mx_frame'] > boundaries[name]['mx_frame']
                wal_name = name + '-wal'
                grown = grown_wals[wal_name]
                assert later[wal_name]['size'] == len(grown)
                assert later[wal_name]['sha256'] == hashlib.sha256(grown).hexdigest()

        for name, (writer, _) in writers.items():
            assert writer.execute('PRAGMA wal_checkpoint(TRUNCATE)').fetchone() == (0, 0, 0)
            assert (tmp_path / (name + '-wal')).stat().st_size == 0
