"""Measure settled NTFS profile growth during real refresh, archival, and FTS builds."""

import argparse
import asyncio
from contextlib import closing
import json
import logging
import os
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
from time import monotonic, time
from unittest.mock import patch

if __package__:
    from .benchmark_snapshot_refresh import ACCOUNT, PEER, TABLE, committed_wal, inputs, storage_usage, wait_for_watcher
    from .serve_snapshot_chat_acceptance import publish_fixture_commit
else:
    from benchmark_snapshot_refresh import ACCOUNT, PEER, TABLE, committed_wal, inputs, storage_usage, wait_for_watcher
    from serve_snapshot_chat_acceptance import publish_fixture_commit


async def build_current_index(account, expected):
    from wechat_decrypt_tool.chat_search_index import get_chat_search_index_status, start_chat_search_index_build

    start_chat_search_index_build(account)
    deadline = monotonic() + 90
    while monotonic() < deadline:
        index = get_chat_search_index_status(account)['index']
        build = index['build']
        if build.get('status') == 'error':
            raise RuntimeError(f'Real search index build failed: {build["error"]}')
        if build.get('status') == 'ready':
            if not index['ready'] or int(index['meta']['message_count']) != expected:
                raise RuntimeError(f'Expected a complete index for {expected} messages: {index}')
            return Path(index['path'])
        await asyncio.sleep(.025)
    raise TimeoutError(f'Index with {expected} messages did not finish')


def add_account_metadata(root, source, fixtures):
    for stem, ddl, insert, values in (
        ('session', 'CREATE TABLE SessionTable(username TEXT, is_hidden INTEGER, last_timestamp INTEGER)',
         'INSERT INTO SessionTable VALUES (?, 0, ?)', (PEER, int(time()))),
        ('contact', 'CREATE TABLE contact(username TEXT, remark TEXT, nick_name TEXT, alias TEXT, '
                    'big_head_url TEXT, small_head_url TEXT, type INTEGER)',
         "INSERT INTO contact VALUES (?, '', ?, '', '', '', 3)", (PEER, 'Synthetic C1 peer')),
    ):
        plain = root / f'{stem}-plain.db'
        plain.write_bytes(fixtures._plain('synthetic metadata'))
        with closing(sqlite3.connect(plain)) as db, db:
            db.execute(ddl)
            db.execute(insert, values)
        directory = source / stem
        directory.mkdir()
        (directory / f'{stem}.db').write_bytes(b''.join(fixtures._pages(plain.read_bytes(), bytes([len(stem)]) * 16)))


async def run(root, profile, cold_mib, revisions, fixtures, *, burst_size):
    from wechat_decrypt_tool.independent_snapshot import build_verified_snapshot
    from wechat_decrypt_tool.key_store import upsert_account_keys_in_store
    from wechat_decrypt_tool.snapshot_refresh import SnapshotRefreshService, snapshot_diagnostic_samples
    from wechat_decrypt_tool.snapshot_registry import publish_snapshot, read_current_snapshot

    output = profile / 'output'
    account = output / 'databases' / ACCOUNT
    snapshots = output / 'verified_snapshots'
    source, hot, salt = inputs(root, cold_mib, fixtures)
    add_account_metadata(root, source, fixtures)
    source_bytes = sum(path.stat().st_size for path in source.rglob('*.db'))
    archive = account / 'anti_revoke.db'
    wal = source / 'message' / 'message_0.db-wal'
    account.mkdir(parents=True)
    (account / 'account.json').write_text(json.dumps({'username': ACCOUNT, 'nickname': 'Synthetic C1 account'}), encoding='utf-8')
    upsert_account_keys_in_store(ACCOUNT, db_key=fixtures.KEY.hex(), db_key_source_wxid_dir=str(source.parent),
                                 db_key_source_db_storage_path=str(source), raise_on_write_error=True)
    seed = build_verified_snapshot(source, fixtures.KEY.hex(), snapshots)
    assert publish_snapshot(account, seed)['revision'] == 1

    service = SnapshotRefreshService()
    service.start(ACCOUNT, interval_seconds=30)
    history = []
    try:
        publications = []
        timestamp = int(time())
        for revision in range(1, revisions + 2):
            state = await wait_for_watcher(service, revision)
            publish_ms = None
            if publications:
                sample = next(s for s in reversed(snapshot_diagnostic_samples()) if s['stage'] == 'publish')
                if not sample['ok'] or sample['finishedAtMs'] < publications[-1]['epoch_ms']:
                    raise RuntimeError(f'Revision {revision}: no successful publication after the last WAL commit')
                # Include the entire burst; an early commit must not disappear from the latency measure.
                publish_ms = sample['finishedAtMs'] - publications[0]['epoch_ms']
            commits = (revision - 1) * burst_size
            expected = 600 + commits
            indexed = await build_current_index(account, expected)
            generations = {path.name for path in snapshots.glob('generation-*')}
            caches = {path.parent.name for path in (account / '_snapshot_cache').glob('generation-*/chat_search_index.db')}
            if (len(generations) != min(3, revision) or caches != generations or indexed.parent.name != state['generation']
                    or state['archive_generation'] != state['generation'] or state['retention']['deferred_generations']
                    or state['archive_progress']['messages_processed'] != expected):
                raise RuntimeError(f'Revision {revision}: bad settled inventory; snapshots={generations}, indexes={caches}, '
                                   f'archive={state["archive_progress"]}')
            history.append({
                'revision': revision, 'retained_generations': len(generations), 'complete_indexes': len(caches),
                'archive_rows_scanned': expected, 'profile': storage_usage(profile),
                'snapshots': storage_usage(snapshots), 'search_indexes': storage_usage(account / '_snapshot_cache'),
                'archive_logical_bytes': archive.stat().st_size, 'logs': storage_usage(output / 'logs'),
                'retention_ledger': storage_usage(output / '.snapshot-retention'),
                'publication': publications[-1] if publications else None, 'source_commits': publications,
                'first_commit_to_publish_ms': publish_ms,
            })
            if revision % 10 == 0 or revision == revisions + 1:
                print(f'Revision {revision}: {len(caches)} indexes, {expected} archived messages, '
                      f'{history[-1]["profile"]["allocated_bytes"]:,} allocated bytes', file=sys.stderr, flush=True)
            if revision <= revisions:
                # Stage the whole burst first, then publish without waiting for refresh between writes.
                sequence = range(commits + 1, commits + burst_size + 1)
                for number in sequence:
                    (root / f'next-{number}.wal').write_bytes(committed_wal(hot, salt, fixtures, number, timestamp))
                publications = []
                for number in sequence:
                    receipt = await publish_fixture_commit(root / f'next-{number}.wal', wal,
                                                           f'whole-profile revision {number + 1}', number + 1)
                    publications.append(receipt)
    finally:
        service.stop_and_join(ACCOUNT)

    pointer, manifest = read_current_snapshot(account)
    assert pointer['revision'] == revisions + 1
    last_db = Path(manifest['account_path']) / 'message_0.db'
    with closing(sqlite3.connect(last_db.as_uri() + '?mode=ro', uri=True)) as db:
        assert db.execute('PRAGMA integrity_check').fetchone() == ('ok',)
        assert db.execute(f'SELECT count(*), count(DISTINCT server_id) FROM {TABLE}').fetchone() == (expected, expected)
    with closing(sqlite3.connect(archive.as_uri() + '?mode=ro', uri=True)) as db:
        assert db.execute('PRAGMA integrity_check').fetchone() == ('ok',)
        archive_generation, = db.execute('SELECT generation FROM snapshot_archive_state WHERE account=?', (ACCOUNT,)).fetchone()
        assert archive_generation == state['generation']
        archived, unique_ids = db.execute(
            'SELECT count(*), count(DISTINCT server_id) FROM revoked_messages WHERE account=? AND username=?',
            (ACCOUNT, PEER),
        ).fetchone()
        assert archived == unique_ids == expected
    return {'source_bytes': source_bytes, 'changed_revisions': revisions, 'current_generation': state['generation'],
            'burst_size': burst_size, 'source_commits': revisions * burst_size,
            'source_kind': 'synthetic_authenticated_wal', 'profile_scope': 'backend_data_and_output_excluding_fixture_source',
            'archived_messages_verified': archived, 'history': history, 'after_watcher_stop': storage_usage(profile)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cold-mib', type=int, default=96)
    parser.add_argument('--revisions', type=int, default=60)
    parser.add_argument('--burst-size', type=int, default=1, help='number of real fixture commits expected to coalesce per revision')
    parser.add_argument('--temp-parent', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if os.name != 'nt' or args.cold_mib < 1 or args.revisions < 3 or args.burst_size < 1:
        parser.error('requires Windows, positive burst and inactive shard sizes and at least three revisions')
    output = args.output.resolve()
    if output.exists():
        parser.error('report path must be new')
    sys.path.insert(0, str(Path(__file__).parent / 'tests'))
    with TemporaryDirectory(prefix='xwechat-c1-whole-', dir=args.temp_parent.resolve()) as directory:
        root = Path(directory)
        profile = root / 'profile'
        try:
            with patch.dict(os.environ, {'WECHAT_TOOL_DATA_DIR': str(profile / 'data'),
                                         'WECHAT_TOOL_OUTPUT_DIR': str(profile / 'output'),
                                         'WECHAT_TOOL_ENV_FILE': str(profile / 'backend.env'),
                                         'WECHAT_TOOL_LOG_LEVEL': 'INFO', 'WECHAT_TOOL_ENABLE_CONSOLE_LOG': '0'}):
                import test_incremental_snapshot as fixtures

                result = asyncio.run(run(root, profile, args.cold_mib, args.revisions, fixtures, burst_size=args.burst_size))
                with output.open('x', encoding='utf-8') as stream:
                    json.dump(result, stream, indent=2)
        finally:
            logging.shutdown()


if __name__ == '__main__':
    main()
