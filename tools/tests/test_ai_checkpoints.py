"""Cancellation must not leak a checkpoint write into another run or hold SQLite open."""
import asyncio
import sqlite3
from contextlib import closing

import pytest

from wechat_decrypt_tool.ai.deep_checkpoints import CheckpointPool


def write(saver, task_id):
    config = {'configurable': {'thread_id': 'fixture', 'checkpoint_ns': '', 'checkpoint_id': 'one'}}
    return saver.aput_writes(config, [('messages', 'synthetic')], task_id)


@pytest.mark.parametrize('shared', [False, True])
def test_cancel_between_checkpoint_write_and_commit(tmp_path, monkeypatch, shared):
    async def run():
        path = tmp_path / 'agent.sqlite3'
        pool = CheckpointPool(path)
        inserted = asyncio.Event()

        async with pool.session() as saver:
            await write(saver, 'prior')
            commit = saver.conn.commit

            async def interruptible_commit():
                inserted.set()
                await asyncio.Future()

            monkeypatch.setattr(saver.conn, 'commit', interruptible_commit)
            writer = asyncio.create_task(write(saver, 'cancelled'))
            await asyncio.wait_for(inserted.wait(), timeout=5)
            # An outstanding statement can defer sqlite3_close_v2 after the cancelled graph exits.
            cursor = await saver.conn.execute('SELECT task_id FROM writes')
            monkeypatch.setattr(saver.conn, 'commit', commit)
            if shared:
                async with pool.session() as sibling:
                    assert sibling is saver
                    next_write = asyncio.create_task(write(sibling, 'sibling'))
                    await asyncio.sleep(0)
                    writer.cancel()
                    with pytest.raises(asyncio.CancelledError):
                        await writer
                    await next_write
            else:
                writer.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await writer

        assert cursor and not pool.users and pool.saver is None
        with closing(sqlite3.connect(path, timeout=.2)) as reader:
            reader.execute('BEGIN IMMEDIATE')
            rows = reader.execute('SELECT task_id FROM writes ORDER BY task_id').fetchall()
        assert rows == ([('prior',), ('sibling',)] if shared else [('prior',)])

    asyncio.run(run())


def test_last_session_drains_started_checkpoint_before_close(tmp_path, monkeypatch):
    async def run():
        path = tmp_path / 'agent.sqlite3'
        pool = CheckpointPool(path)
        inserted = asyncio.Event()
        resume = asyncio.Event()

        async with pool.session() as saver:
            commit = saver.conn.commit

            async def delayed_commit():
                inserted.set()
                await resume.wait()
                await commit()

            monkeypatch.setattr(saver.conn, 'commit', delayed_commit)
            writer = asyncio.create_task(write(saver, 'started'))
            await asyncio.wait_for(inserted.wait(), timeout=5)
            # The graph can exit while its final background checkpoint still owns the lock.
            asyncio.get_running_loop().call_soon(resume.set)

        await writer
        with closing(sqlite3.connect(path, timeout=.2)) as reader:
            assert reader.execute('SELECT task_id FROM writes').fetchall() == [('started',)]

    asyncio.run(run())
