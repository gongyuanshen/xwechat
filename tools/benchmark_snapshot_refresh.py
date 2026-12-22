"""Measure a synthetic NTFS snapshot refresh without opening real account data."""
import argparse
import asyncio
from contextlib import aclosing, closing, nullcontext
import hashlib
import json
import logging
import os
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
from time import perf_counter, time
from types import SimpleNamespace
from unittest.mock import patch


ACCOUNT = 'wxid_c1bench'
PEER = 'wxid_c1bench_peer'
TABLE = f'Msg_{hashlib.md5(PEER.encode()).hexdigest()}'
MIB = 1024 * 1024


def storage_usage(parent):
    import msvcrt
    import win32file

    logical = allocated = 0
    identities = set()
    for path in parent.rglob('*'):
        if not path.is_file():
            continue
        with path.open('rb') as stream:
            info = os.fstat(stream.fileno())
            logical += info.st_size
            identity = info.st_dev, info.st_ino
            if identity not in identities:
                identities.add(identity)
                details = win32file.GetFileInformationByHandleEx(msvcrt.get_osfhandle(stream.fileno()), 1)
                allocated += details['AllocationSize']
    return {'logical_bytes': logical, 'allocated_bytes': allocated, 'unique_files': len(identities)}


def inputs(root, cold_mib, fixtures, *, account=ACCOUNT):
    source = root / account / 'db_storage' / 'message'
    source.mkdir(parents=True)
    hot = root / 'hot-plaintext.db'
    hot.write_bytes(fixtures._plain('synthetic'))
    with closing(sqlite3.connect(hot)) as db, db:
        db.execute('CREATE TABLE Name2Id (user_name TEXT NOT NULL)')
        db.executemany('INSERT INTO Name2Id VALUES (?)', [(account,), (PEER,)])
        db.execute(f'''CREATE TABLE {TABLE} (local_id INTEGER PRIMARY KEY, server_id INTEGER, local_type INTEGER,
            create_time INTEGER, sort_seq INTEGER, is_sender INTEGER, real_sender_id INTEGER,
            message_content TEXT, compress_content BLOB)''')
        db.executemany(f'INSERT INTO {TABLE} VALUES (?, ?, 1, ?, ?, 0, 2, ?, NULL)',
                       ((i, i + 100000, int(time()) - 300, i, 'synthetic text ' * 54) for i in range(1, 601)))
    salt = b'\x51' * 16
    (source / 'message_0.db').write_bytes(b''.join(fixtures._pages(hot.read_bytes(), salt)))
    cold = root / 'cold-plaintext.db'
    cold.write_bytes(fixtures._plain('synthetic ballast'))
    with closing(sqlite3.connect(cold)) as db, db:
        db.execute('CREATE TABLE ballast (payload BLOB)')
        db.executemany('INSERT INTO ballast VALUES (zeroblob(?))', [(MIB,)] * cold_mib)
    raw = cold.read_bytes()
    for number in (1, 2):
        (source / f'message_{number}.db').write_bytes(b''.join(fixtures._pages(raw, bytes([0x51 + number]) * 16)))
    cold.unlink()
    return source.parent, hot, salt


def committed_wal(hot, salt, fixtures, revision, message_time):
    variant = hot.with_name('wal-plaintext.db')
    variant.write_bytes(hot.read_bytes())
    with closing(sqlite3.connect(variant)) as db, db:
        db.executemany(f'INSERT INTO {TABLE} VALUES (?, ?, 1, ?, ?, 0, 2, ?, NULL)',
                       ((i, i + 100000, message_time, i, 'synthetic new message')
                        for i in range(601, 601 + revision)))
    return fixtures._committed_wal(fixtures._pages(variant.read_bytes(), salt))


async def wait_for_watcher(service, revision):
    deadline = perf_counter() + 120
    while perf_counter() < deadline:
        state = service.status(ACCOUNT)
        if state['phase'] == 'waiting' and state['revision'] == revision:
            return state
        if state['phase'] == 'failed' or not state['enabled']:
            raise RuntimeError(f'Watcher stopped before revision {revision}: {state["error"]}')
        await asyncio.sleep(.005)
    raise TimeoutError(f'Watcher did not finish revision {revision}')


def read_event(chunk):
    event, data = chunk.strip().splitlines()
    if event != 'event: snapshot_changed' or not data.startswith('data: '):
        raise RuntimeError(f'Unexpected snapshot stream frame: {event}')
    result = json.loads(data[6:])
    if result['account'] != ACCOUNT:
        raise RuntimeError('Snapshot stream returned an event from another account')
    return result['sequence']


async def watch(service, wal_path, commits, publication_time, clear_samples, generations):
    from wechat_decrypt_tool.snapshot_refresh import snapshot_diagnostic_samples
    from wechat_decrypt_tool.routers import snapshot_refresh as routes

    async def connected():
        return False

    rows = []
    with patch.object(routes, 'SNAPSHOT_REFRESH', service):
        service.start(ACCOUNT, interval_seconds=30)
        try:
            for offset, commit_file in enumerate(commits):
                state = await wait_for_watcher(service, offset + 1)
                clear_samples()
                response = await routes.snapshot_refresh_events(SimpleNamespace(is_disconnected=connected), ACCOUNT)
                async with aclosing(response.body_iterator) as stream:
                    sequence = read_event(await anext(stream))
                    # Sample different phases of one idle poll interval without timing fixture writes.
                    delay = (.04, .29, .52, .74, .89)[offset % 5] * state['probe_interval_seconds']
                    await asyncio.sleep(delay)
                    commit_file.replace(wal_path)
                    committed = perf_counter()
                    changed = read_event(await asyncio.wait_for(anext(stream), timeout=30))
                    emitted = perf_counter()
                final = await wait_for_watcher(service, offset + 2)
                published = publication_time()
                if changed <= sequence or published is None or not committed < published <= emitted:
                    raise RuntimeError('Event was not emitted after this committed WAL became visible')
                if final['last_check_trigger'] != 'change':
                    raise RuntimeError(f'Unexpected watcher trigger: {final["last_check_trigger"]}')
                retained = len(list(generations.glob('generation-*')))
                archived = final['archive_progress']['messages_processed']
                if retained != min(3, final['revision']) or archived != 601 + offset:
                    raise RuntimeError(f'Revision {final["revision"]}: unexpectedly retained {retained} generations '
                                       f'and archived {archived} rows')
                rows.append({'label': 'changed', 'commit_phase_ms': round(delay * 1000, 2),
                             'publish_ms': round((published - committed) * 1000, 2),
                             'sse_ms': round((emitted - committed) * 1000, 2), 'revision': final['revision'],
                             'archived_rows': archived, 'retained_generations': retained, 'storage': storage_usage(generations),
                             'retention': final['retention'], 'stages': snapshot_diagnostic_samples()})
        finally:
            service.stop_and_join(ACCOUNT)
    return rows


def run(output, source, hot, salt, revisions, fixtures, copy_only, message_time, continuous=False):
    from wechat_decrypt_tool import independent_snapshot, snapshot_refresh
    from wechat_decrypt_tool.snapshot_file_protection import snapshot_link_unavailable
    from wechat_decrypt_tool.snapshot_registry import read_current_snapshot

    parent = output / 'verified_snapshots'
    parent.mkdir(parents=True)
    reason = snapshot_link_unavailable(parent)
    if reason is not None:
        raise RuntimeError(reason)
    wal_path = source / 'message' / 'message_0.db-wal'
    wal_path.unlink(missing_ok=True)
    context = SimpleNamespace(name=ACCOUNT, account_dir=output / 'databases' / ACCOUNT,
                              db_storage_path=str(source), source_info={})
    keys = {ACCOUNT: {'db_key': fixtures.KEY.hex(), 'db_key_source_db_storage_path': str(source)}}
    real_publish = snapshot_refresh.publish_snapshot
    published = None

    def publish(*args, **kwargs):
        nonlocal published
        pointer = real_publish(*args, **kwargs)
        published = perf_counter()
        return pointer

    copy_mode = (patch.object(independent_snapshot, 'snapshot_link_unavailable', return_value='benchmark: independent copy')
                 if copy_only else nullcontext())
    with patch.dict(os.environ, {'WECHAT_TOOL_OUTPUT_DIR': str(output)}), copy_mode, \
            patch.object(snapshot_refresh, 'resolve_chat_account_context', return_value=context), \
            patch.object(snapshot_refresh, 'load_account_keys_store', return_value=keys), \
            patch.object(snapshot_refresh, 'publish_snapshot', publish):
        service = snapshot_refresh.SnapshotRefreshService()

        def clear_samples():
            nonlocal published
            published = None
            with snapshot_refresh._STAGE_SAMPLES_LOCK:
                snapshot_refresh._STAGE_SAMPLES.clear()

        def check(label):
            clear_samples()
            start = perf_counter()
            service.once(ACCOUNT)
            service._thread.join(120)
            finish = perf_counter()
            if service._thread.is_alive():
                service.stop_and_join(ACCOUNT)
                raise TimeoutError(label)
            state = service.status(ACCOUNT)
            expected = 'unchanged' if label == 'unchanged' else 'idle'
            if state['phase'] != expected:
                raise RuntimeError(f'{label}: expected {expected}, got {state["phase"]}: {state["error"]}')
            return {'label': label, 'publish_ms': None if published is None else round((published - start) * 1000, 2),
                    'worker_ms': round((finish - start) * 1000, 2), 'revision': state['revision'],
                    'archived_rows': state['archive_progress']['messages_processed'] if published is not None else 0,
                    'retention': state['retention'],
                    'stages': snapshot_refresh.snapshot_diagnostic_samples()}

        rows = [check('initial')]
        if continuous:
            commits = []
            for revision in range(1, revisions + 1):
                pending = hot.with_name(f'wal-fixture-{revision}.bin')
                pending.write_bytes(committed_wal(hot, salt, fixtures, revision, message_time))
                commits.append(pending)
            rows.extend(asyncio.run(watch(service, wal_path, commits, lambda: published, clear_samples, parent)))
        else:
            # Replay identical database revisions from the immutable main on both fresh outputs.
            for revision in range(1, revisions + 1):
                wal_path.write_bytes(committed_wal(hot, salt, fixtures, revision, message_time))
                rows.append(check('changed'))
            rows.extend(check('unchanged') for _ in range(3))
        pointer, manifest = read_current_snapshot(context.account_dir)
        actual = manifest['db_diagnostics']['message_1.db']['reuse_method']
        expected = 'independent_copy' if copy_only else 'hard_link'
        if actual != expected or pointer['revision'] != revisions + 1 or len(list(parent.glob('generation-*'))) != 3:
            raise RuntimeError(f'Unexpected verification: {actual}, revision {pointer["revision"]}')
        assert next(row for row in reversed(rows) if row['label'] == 'changed')['archived_rows'] == 600 + revisions
        published_db = Path(manifest['account_path']) / 'message_0.db'
        with closing(sqlite3.connect(published_db.as_uri() + '?mode=ro', uri=True)) as db:
            assert db.execute(f'SELECT message_content FROM {TABLE} WHERE local_id=?', (600 + revisions,)).fetchone() == (
                'synthetic new message',)
        result = {'copy_only': copy_only, 'continuous': continuous, 'storage': storage_usage(parent), 'rows': rows}
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cold-mib', type=int, default=192, help='payload size per inactive database')
    parser.add_argument('--revisions', type=int, default=5, help='number of changed refreshes (at least 3)')
    parser.add_argument('--continuous', action='store_true', help='measure synthetic commit through the real watcher and SSE iterator')
    parser.add_argument('--temp-parent', type=Path, help='use this volume for the disposable NTFS fixture')
    args = parser.parse_args()
    if os.name != 'nt' or args.cold_mib < 1 or args.revisions < 3:
        parser.error('requires Windows, --cold-mib >= 1 and --revisions >= 3')
    sys.path.insert(0, str(Path(__file__).parent / 'tests'))
    with TemporaryDirectory(prefix='xwechat-c1-bench-', dir=args.temp_parent) as folder:
        root = Path(folder).resolve()
        try:
            with patch.dict(os.environ, {'WECHAT_TOOL_DATA_DIR': str(root / 'appdata'),
                                         'WECHAT_TOOL_OUTPUT_DIR': str(root / 'bootstrap'),
                                         'WECHAT_TOOL_LOG_LEVEL': 'WARNING', 'WECHAT_TOOL_ENABLE_CONSOLE_LOG': '0'}):
                import test_incremental_snapshot as fixtures

                source, hot, salt = inputs(root, args.cold_mib, fixtures)
                source_bytes = sum(path.stat().st_size for path in (source / 'message').glob('*.db'))
                message_time = int(time())
                modes = ('link',) if args.continuous else ('link', 'copy')
                reports = [run(root / mode, source, hot, salt, args.revisions, fixtures, mode == 'copy', message_time,
                               args.continuous) for mode in modes]
                print(json.dumps({'source_bytes': source_bytes, 'reports': reports}, indent=2))
        finally:
            logging.shutdown()


if __name__ == '__main__':
    main()
