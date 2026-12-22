"""Scoped SQLite and publication regressions using only temporary output."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from contextvars import copy_context
import os
import sqlite3
import threading

import pytest

from tools.tests.test_snapshot_storage_history import _build
from wechat_decrypt_tool import account_workers, session_last_message, snapshot_registry
from wechat_decrypt_tool.snapshot_registry import (
    SnapshotReadMiddleware, SnapshotRegistryError, capture_snapshot_work, create_account_task,
    get_current_snapshot, hold_snapshot_generation, hold_snapshot_generation_pair, legacy_database_connection,
    publish_snapshot, require_account_idle, require_snapshot_generation_idle, resolve_account_database_dir,
    snapshot_read_scope,
)
from wechat_decrypt_tool.sqlite_diagnostics import open_sqlite_readonly


ACCOUNT = 'wxid_leasetest'
ALIAS = ACCOUNT + '_7e4a'


@pytest.fixture
def roots(tmp_path, monkeypatch):
    monkeypatch.setenv('WECHAT_TOOL_DATA_DIR', str(tmp_path / 'data'))
    monkeypatch.setenv('WECHAT_TOOL_OUTPUT_DIR', str(tmp_path))
    return tmp_path, tmp_path / 'databases' / ACCOUNT


def _busy(generation):
    with pytest.raises(SnapshotRegistryError, match='active readers'):
        require_snapshot_generation_idle(generation)


def test_nested_scope_pins_each_generation_even_for_aliases(roots):
    root, account = roots
    alias = root / 'databases' / ALIAS
    old, one = _build(root, ACCOUNT, '1')
    aliased, two = _build(root, ALIAS, '2')
    successor, three = _build(root, ACCOUNT, '3')
    publish_snapshot(account, one)
    publish_snapshot(alias, two)
    with snapshot_read_scope():
        assert resolve_account_database_dir(account) == old / 'databases' / ACCOUNT
        assert resolve_account_database_dir(alias) == aliased / 'databases' / ALIAS
        with snapshot_read_scope():
            publish_snapshot(account, three)
            assert resolve_account_database_dir(account) == old / 'databases' / ACCOUNT
            _busy(old)
            _busy(aliased)
            require_snapshot_generation_idle(successor)
        _busy(old)
        with pytest.raises(SnapshotRegistryError, match='active'):
            require_account_idle(alias)
    require_snapshot_generation_idle(old)
    require_snapshot_generation_idle(aliased)
    require_account_idle(account)


def test_independent_copied_scope_adopts_generation_before_parent_closes(roots):
    root, account = roots
    old, one = _build(root, ACCOUNT, '1')
    new, two = _build(root, ACCOUNT, '2')
    publish_snapshot(account, one)
    adopted = threading.Event()
    check = threading.Event()

    def inherit_then_wait():
        with snapshot_read_scope(independent=True):
            adopted.set()
            assert check.wait(5)
            assert resolve_account_database_dir(account) == old / 'databases' / ACCOUNT

    with ThreadPoolExecutor(max_workers=1) as workers:
        try:
            with snapshot_read_scope():
                resolve_account_database_dir(account)
                before_close = copy_context()
                job = workers.submit(before_close.copy().run, inherit_then_wait)
                assert adopted.wait(5)
            publish_snapshot(account, two)
            _busy(old)
            with pytest.raises(SnapshotRegistryError, match='active'):
                require_account_idle(account)
        finally:
            check.set()
        job.result(timeout=5)
    require_snapshot_generation_idle(old)

    with pytest.raises(SnapshotRegistryError, match='read scope has ended'):
        before_close.run(resolve_account_database_dir, account)

    def fresh():
        with snapshot_read_scope(independent=True):
            assert resolve_account_database_dir(account) == new / 'databases' / ACCOUNT

    before_close.run(fresh)


def test_queued_worker_owns_previous_pin_without_request_scope(roots):
    root, account = roots
    other_account = root / 'databases' / 'wxid_other'
    old, one = _build(root, ACCOUNT, '1')
    _, two = _build(root, ACCOUNT, '2')
    obsolete_other, other_one = _build(root, 'wxid_other', '3')
    new_other, other_two = _build(root, 'wxid_other', '4')
    publish_snapshot(account, one)
    publish_snapshot(other_account, other_one)
    with snapshot_read_scope():
        resolve_account_database_dir(account)
        resolve_account_database_dir(other_account)
        work = capture_snapshot_work(account)
    publish_snapshot(account, two)
    publish_snapshot(other_account, other_two)
    _busy(old)
    require_snapshot_generation_idle(obsolete_other)
    assert work.run(lambda: (resolve_account_database_dir(account), resolve_account_database_dir(other_account))) == (
        old / 'databases' / ACCOUNT, new_other / 'databases' / 'wxid_other',
    )
    require_snapshot_generation_idle(old)
    require_account_idle(account)


def test_waiter_cancellation_does_not_release_executing_worker(roots):
    root, account = roots
    old, one = _build(root, ACCOUNT, '1')
    _, two = _build(root, ACCOUNT, '2')
    publish_snapshot(account, one)
    entered = threading.Event()
    finish = threading.Event()

    def worker():
        entered.set()
        assert finish.wait(5)
        return resolve_account_database_dir(account)

    async def run():
        task = asyncio.create_task(account_workers.account_to_thread(account, worker))
        try:
            assert await asyncio.to_thread(entered.wait, 5)
            future, = account_workers._ACTIVE_ACCOUNT_WORKERS
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            publish_snapshot(account, two)
            _busy(old)
        finally:
            finish.set()
        assert await asyncio.wait_for(asyncio.shield(future), 5) == old / 'databases' / ACCOUNT
        require_snapshot_generation_idle(old)
        require_account_idle(account)

    asyncio.run(run())


def test_cancel_before_account_task_start_releases_pin(roots):
    root, account = roots
    old, one = _build(root, ACCOUNT, '1')
    publish_snapshot(account, one)

    async def never_called():
        pytest.fail('cancelled work should not start')

    async def run():
        task = create_account_task(account, never_called)
        _busy(old)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        require_snapshot_generation_idle(old)
        require_account_idle(account)

    asyncio.run(run())


def test_worker_start_failure_releases_account_and_generation(roots, monkeypatch):
    root, account = roots
    old, one = _build(root, ACCOUNT, '1')
    publish_snapshot(account, one)

    def fail_start(_thread):
        _busy(old)
        raise RuntimeError('synthetic thread start failure')

    monkeypatch.setattr(snapshot_registry.threading.Thread, 'start', fail_start)
    with pytest.raises(RuntimeError, match='synthetic thread start failure'):
        snapshot_registry.start_snapshot_thread(account, lambda: None, name='never-started')
    require_snapshot_generation_idle(old)
    require_account_idle(account)


def test_explicit_archive_hold_reserves_account_and_generation(roots):
    root, account = roots
    old, _ = _build(root, ACCOUNT, '1')
    with hold_snapshot_generation(account, old):
        _busy(old)
        with pytest.raises(SnapshotRegistryError, match='active'):
            require_account_idle(account)
    require_snapshot_generation_idle(old)
    require_account_idle(account)


def test_dual_generation_hold_releases_publish_lock_and_unwinds_on_error(roots):
    root, account = roots
    first, one = _build(root, ACCOUNT, '1')
    second, two = _build(root, ACCOUNT, '2')
    third, three = _build(root, ACCOUNT, '3')
    publish_snapshot(account, one)
    publish_snapshot(account, two)

    with hold_snapshot_generation_pair(account, second, first):
        _busy(first)
        _busy(second)
        with pytest.raises(SnapshotRegistryError, match='active'):
            require_account_idle(account)
        # _PUBLISH_LOCK is released before yielding so concurrent publication on another thread succeeds.
        with ThreadPoolExecutor(max_workers=1) as pool:
            pointer = pool.submit(publish_snapshot, account, three).result(timeout=5)
        assert pointer['revision'] == 3
    require_snapshot_generation_idle(first)
    require_snapshot_generation_idle(second)
    require_snapshot_generation_idle(third)
    require_account_idle(account)

    # Failure acquiring the second generation unwinds the first lease cleanly.
    missing = root / 'verified_snapshots' / ('generation-' + 'f' * 32)
    with pytest.raises(SnapshotRegistryError, match='unavailable'):
        with hold_snapshot_generation_pair(account, second, missing):
            pytest.fail('should not enter pair context when second generation is missing')
    require_snapshot_generation_idle(second)
    require_account_idle(account)

    # Exception inside the body releases both leases.
    with pytest.raises(RuntimeError, match='boom'):
        with hold_snapshot_generation_pair(account, second, first):
            _busy(first)
            _busy(second)
            raise RuntimeError('boom')
    require_snapshot_generation_idle(first)
    require_snapshot_generation_idle(second)
    require_account_idle(account)


def test_account_removal_checks_generation_before_touching_data(roots, monkeypatch):
    from wechat_decrypt_tool.routers import chat

    root, account = roots
    old, one = _build(root, ACCOUNT, '1')
    publish_snapshot(account, one)
    before = {path: path.read_bytes() for path in root.rglob('*') if path.is_file()}
    monkeypatch.setattr(chat, '_persist_account_delete_plan', lambda *_: pytest.fail('deletion started'))
    with hold_snapshot_generation(account, old):
        with pytest.raises(SnapshotRegistryError, match='active readers'):
            chat._delete_chat_account_data(account, ACCOUNT)
    assert {path: path.read_bytes() for path in root.rglob('*') if path.is_file()} == before


def test_stream_holds_generation_until_last_body(roots):
    root, account = roots
    old, one = _build(root, ACCOUNT, '1')
    _, two = _build(root, ACCOUNT, '2')
    publish_snapshot(account, one)

    async def run():
        bodies = []
        first = asyncio.Event()
        finish = asyncio.Event()

        async def stream(scope, receive, send):
            directory = resolve_account_database_dir(account)
            await send({'type': 'http.response.body', 'body': b'first', 'more_body': True})
            await finish.wait()
            assert resolve_account_database_dir(account) == directory
            await send({'type': 'http.response.body', 'body': b'last'})

        async def send(message):
            _busy(old)
            bodies.append(message['body'])
            first.set()

        task = asyncio.create_task(SnapshotReadMiddleware(stream)({'type': 'http'}, None, send))
        try:
            await asyncio.wait_for(first.wait(), 5)
            publish_snapshot(account, two)
            _busy(old)
        finally:
            finish.set()
        await asyncio.wait_for(task, 5)
        assert bodies == [b'first', b'last']
        require_snapshot_generation_idle(old)

    asyncio.run(run())


def test_legacy_last_message_builder_excludes_publication_and_refuses_published_root(roots, monkeypatch):
    root, account = roots
    generation, result = _build(root, ACCOUNT, '1')
    account.mkdir(parents=True)
    session_db = account / 'session.db'
    with closing(sqlite3.connect(session_db)) as db:
        db.execute('CREATE TABLE SessionTable (username TEXT, is_hidden INT, summary TEXT, draft TEXT, '
                   'last_msg_type INT, last_msg_sub_type INT, sort_timestamp INT, last_timestamp INT)')
        db.execute("INSERT INTO SessionTable VALUES ('wxid_peer', 0, 'synthetic preview', '', 1, 0, 1, 1)")
        db.commit()
    messages = account / 'message_0.db'
    with closing(sqlite3.connect(messages)) as db:
        db.execute('CREATE TABLE evidence (value TEXT)')
    started = threading.Event()
    finish = threading.Event()
    original_paths = session_last_message._iter_message_db_paths

    def paths(directory):
        started.set()
        assert finish.wait(5)
        return original_paths(directory)

    monkeypatch.setattr(session_last_message, '_iter_message_db_paths', paths)
    with ThreadPoolExecutor(max_workers=1) as executor:
        pending = executor.submit(session_last_message.build_session_last_message_table, account, rebuild=True)
        try:
            assert started.wait(5)
            with pytest.raises(SnapshotRegistryError, match='Legacy database write is active'):
                publish_snapshot(account, result)
            assert get_current_snapshot(account) is None
        finally:
            finish.set()
        assert pending.result(timeout=5)['status'] == 'success'
    with closing(open_sqlite_readonly(session_db)) as reader:
        assert reader.execute('SELECT preview FROM session_last_message').fetchone() == ('synthetic preview',)

    with snapshot_read_scope():
        assert resolve_account_database_dir(account) == account
        publish_snapshot(account, result)
        with pytest.raises(SnapshotRegistryError, match='verified snapshot is immutable'):
            session_last_message.build_session_last_message_table(account)
    with pytest.raises(SnapshotRegistryError, match='stable output account directory'):
        session_last_message.build_session_last_message_table(generation / 'databases' / ACCOUNT)


def test_writers_reject_shared_or_missing_db_without_changing_files(roots):
    root, account = roots
    generation, _ = _build(root, ACCOUNT, '1')
    original = generation / 'databases' / ACCOUNT / 'message_0.db'
    account.mkdir(parents=True)
    alias = account / 'sns.db'
    os.link(original, alias)
    before = original.read_bytes()
    with pytest.raises(SnapshotRegistryError, match='private regular file'):
        with legacy_database_connection(alias):
            pytest.fail('linked file unexpectedly writable')
    assert original.read_bytes() == before
    missing = account / 'missing.db'
    with pytest.raises(FileNotFoundError):
        with legacy_database_connection(missing):
            pytest.fail('missing database unexpectedly opened')
    assert not missing.exists()
    require_account_idle(account)


def test_readonly_connection_observes_wal_but_cannot_write_or_create(tmp_path):
    missing = tmp_path / 'missing.db'
    with pytest.raises(sqlite3.OperationalError):
        open_sqlite_readonly(missing)
    assert not missing.exists()
    database = tmp_path / 'legacy #.db'
    with closing(sqlite3.connect(database)) as writer:
        assert writer.execute('PRAGMA journal_mode=WAL').fetchone() == ('wal',)
        writer.execute('PRAGMA wal_autocheckpoint=0')
        writer.execute('CREATE TABLE evidence (value INT)')
        writer.commit()
        main = database.read_bytes()
        writer.execute('INSERT INTO evidence VALUES (1)')
        writer.commit()
        assert database.read_bytes() == main
        with closing(open_sqlite_readonly(database)) as reader:
            assert reader.execute('SELECT value FROM evidence').fetchone() == (1,)
            with pytest.raises(sqlite3.OperationalError, match='readonly'):
                reader.execute('DELETE FROM evidence')
