"""Exercise acceptance-fixture publication against real Windows file sharing."""

import asyncio
import os
import socket
import stat
from time import time_ns

import pytest

from tools.serve_snapshot_chat_acceptance import fixture_listener, publish_fixture_commit


pytestmark = pytest.mark.skipif(os.name != 'nt', reason='requires Windows file sharing')


def test_fixture_skips_fetch_blocked_allocation_and_closes_sockets(monkeypatch):
    sockets = []

    class FirstPortBlocked(socket.socket):
        def bind(self, address):
            super().bind(address)
            sockets.append(self)

        def getsockname(self):
            # Reproduce the assigned port without depending on 6679 being free on this host.
            return ('127.0.0.1', 6679) if self is sockets[0] else super().getsockname()

    monkeypatch.setattr(socket, 'socket', FirstPortBlocked)
    with fixture_listener() as listener:
        assert listener is not sockets[0]
        assert sockets[0].fileno() != -1
        assert listener.getsockname()[1] != 6679
        listener.listen()
        with socket.create_connection(listener.getsockname(), timeout=2):
            connection, _ = listener.accept()
            connection.close()
    assert all(s.fileno() == -1 for s in sockets)


def test_first_fixture_commit_creates_missing_wal(tmp_path):
    pending = tmp_path / 'committed-1.wal'
    pending.write_bytes(b'fixture WAL')
    wal = tmp_path / 'message_0.db-wal'

    receipt = asyncio.run(publish_fixture_commit(pending, wal, 'fixture row 1', 2))

    assert receipt['message'] == 'fixture row 1'
    assert receipt['revision'] == 2
    assert receipt['sharing_conflicts'] == 0
    assert wal.read_bytes() == b'fixture WAL' and not pending.exists()


def test_first_fixture_commit_does_not_replace_unexpected_wal(tmp_path):
    pending = tmp_path / 'committed-1.wal'
    pending.write_bytes(b'new fixture WAL')
    wal = tmp_path / 'message_0.db-wal'
    wal.write_bytes(b'unexpected fixture WAL')

    with pytest.raises(FileExistsError):
        asyncio.run(publish_fixture_commit(pending, wal, 'fixture row 1', 2))

    assert wal.read_bytes() == b'unexpected fixture WAL' and pending.read_bytes() == b'new fixture WAL'


def test_fixture_commit_waits_for_native_reader_without_changing_either_file(tmp_path):
    pending = tmp_path / 'committed-2.wal'
    pending.write_bytes(b'new fixture WAL')
    wal = tmp_path / 'message_0.db-wal'
    wal.write_bytes(b'old fixture WAL')

    async def exercise():
        with wal.open('rb') as reader:
            commit = asyncio.create_task(publish_fixture_commit(pending, wal, 'fixture row 2', 3))
            await asyncio.sleep(0)
            assert not commit.done()
            assert reader.read() == b'old fixture WAL'
            assert pending.read_bytes() == b'new fixture WAL'
            release_floor = time_ns() // 1_000_000
        receipt = await asyncio.wait_for(commit, timeout=2)
        assert release_floor <= receipt['epoch_ms'] <= time_ns() // 1_000_000
        assert receipt['sharing_conflicts'] > 0 and receipt['revision'] == 3

    asyncio.run(exercise())
    assert wal.read_bytes() == b'new fixture WAL' and not pending.exists()


def test_fixture_commit_does_not_wait_on_readonly_wal(tmp_path):
    import pywintypes

    pending = tmp_path / 'committed-2.wal'
    pending.write_bytes(b'new fixture WAL')
    wal = tmp_path / 'message_0.db-wal'
    wal.write_bytes(b'old fixture WAL')
    wal.chmod(stat.S_IREAD)
    try:
        with pytest.raises(pywintypes.error) as failure:
            asyncio.run(publish_fixture_commit(pending, wal, 'fixture row 2', 3, wait_seconds=.05))
        assert failure.value.winerror == 5
        assert wal.read_bytes() == b'old fixture WAL' and pending.read_bytes() == b'new fixture WAL'
    finally:
        wal.chmod(stat.S_IREAD | stat.S_IWRITE)


def test_fixture_commit_times_out_without_consuming_either_file(tmp_path):
    pending = tmp_path / 'committed-2.wal'
    pending.write_bytes(b'new fixture WAL')
    wal = tmp_path / 'message_0.db-wal'
    wal.write_bytes(b'old fixture WAL')

    async def exercise():
        with wal.open('rb') as reader:
            commit = asyncio.create_task(publish_fixture_commit(pending, wal, 'fixture row 2', 3, wait_seconds=.05))
            with pytest.raises(TimeoutError):
                await asyncio.wait_for(asyncio.shield(commit), timeout=2)
            assert commit.done(), 'fixture helper did not enforce its own bounded wait'
            assert reader.read() == b'old fixture WAL'
            assert pending.read_bytes() == b'new fixture WAL'

    asyncio.run(exercise())
    assert wal.read_bytes() == b'old fixture WAL'
