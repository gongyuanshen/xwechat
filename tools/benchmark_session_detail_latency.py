"""Measure B3 detail endpoints over real loopback HTTP against a verified synthetic snapshot."""

import argparse
import asyncio
from contextlib import closing
from hashlib import md5
import json
import logging
import math
import os
from pathlib import Path
import platform
import socket
import sqlite3
import statistics
import sys
from tempfile import TemporaryDirectory
from time import perf_counter


ACCOUNT = 'wxid_b3_benchmark'
PEER = 'wxid_b3_peer'
ROOM = 'b3-benchmark@chatroom'
OTHER_ROOM = 'other-b3-benchmark@chatroom'
ANNOUNCEMENT = 'Synthetic B3 group announcement'
TARGET_SHARDS = 4
LIMIT_MS = 100
BASE_TIME = 1_700_000_000
STEP_SECONDS = 97
PAYLOAD = 'Synthetic local snapshot message. ' * 6


def require_fields(received, expected, label):
    for key, value in expected.items():
        if received[key] != value:
            raise RuntimeError(f'{label}.{key}: expected {value!r}; got {received[key]!r}')


def message_table(username):
    return f'Msg_{md5(username.encode()).hexdigest()}'


def sqlite_fixture(root, rows):
    # Share the repository's synthetic encrypted-page fixture; do not invent a verified manifest.
    sys.path.insert(0, str(Path(__file__).with_name('tests')))
    from test_incremental_snapshot import KEY, _pages, _plain
    from wechat_decrypt_tool.independent_snapshot import build_verified_snapshot
    from wechat_decrypt_tool.snapshot_registry import publish_snapshot

    output = root / 'output'
    account = output / 'databases' / ACCOUNT
    account.mkdir(parents=True)
    (account / 'account.json').write_text(json.dumps({'username': ACCOUNT}), encoding='utf-8')
    source = root / f'{ACCOUNT}_b001' / 'db_storage'
    (account / '_source.json').write_text(json.dumps({'db_storage_path': str(source), 'wxid_dir': str(source.parent)}),
                                         encoding='utf-8')
    work = root / 'fixture.db'

    def encrypted_database(relative, salt_value, populate):
        path = source / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        work.write_bytes(_plain('synthetic B3'))
        with closing(sqlite3.connect(work)) as conn, conn:
            populate(conn)
        with path.open('wb') as stream:
            stream.writelines(_pages(work.read_bytes(), bytes([salt_value]) * 16))
        work.unlink()

    def contacts(conn):
        conn.executescript('''
            CREATE TABLE contact (username TEXT PRIMARY KEY, remark TEXT, nick_name TEXT,
                                  alias TEXT DEFAULT '', big_head_url TEXT DEFAULT '', small_head_url TEXT DEFAULT '');
            CREATE TABLE chat_room (id INTEGER PRIMARY KEY, username TEXT UNIQUE, ext_buffer BLOB);
            CREATE TABLE name2id (username TEXT);
            CREATE TABLE chatroom_member (room_id INTEGER, member_id INTEGER, PRIMARY KEY(room_id, member_id));
            CREATE TABLE chat_room_info_detail (username TEXT PRIMARY KEY, announcement TEXT);
        ''')
        conn.executemany('INSERT INTO contact (username, remark, nick_name) VALUES (?, ?, ?)',
                         [(ACCOUNT, '', 'Synthetic self'), (PEER, '', 'Synthetic peer'), (ROOM, '', 'Synthetic B3 room')])
        conn.execute('INSERT INTO chat_room (id, username) VALUES (1, ?)', (ROOM,))
        conn.executemany('INSERT INTO name2id VALUES (?)', [(ACCOUNT,), (PEER,)])
        conn.execute('INSERT INTO chatroom_member VALUES (1, 1), (1, 2)')
        conn.execute('INSERT INTO chat_room_info_detail VALUES (?, ?)', (ROOM, ANNOUNCEMENT))

    encrypted_database('contact/contact.db', 0x41, contacts)
    expected_shards = []
    for shard in range(TARGET_SHARDS + 1):
        first = BASE_TIME + shard * rows * STEP_SECONDS
        table = message_table(ROOM if shard < TARGET_SHARDS else OTHER_ROOM)
        filename = f'message_{shard}.db'

        def messages(conn):
            conn.execute('CREATE TABLE Name2Id (user_name TEXT NOT NULL)')
            conn.executemany('INSERT INTO Name2Id VALUES (?)', [(ACCOUNT,), (PEER,)])
            conn.execute(f'''CREATE TABLE {table} (local_id INTEGER PRIMARY KEY, server_id INTEGER, local_type INTEGER,
                create_time INTEGER, sort_seq INTEGER, is_sender INTEGER, real_sender_id INTEGER,
                message_content TEXT, compress_content BLOB)''')
            conn.execute(f'''WITH RECURSIVE numbers(i) AS (SELECT 0 UNION ALL SELECT i + 1 FROM numbers WHERE i + 1 < ?)
                INSERT INTO {table}
                SELECT i + 1, ? + i, CASE i % 4 WHEN 0 THEN 1 WHEN 1 THEN 3 WHEN 2 THEN 34 ELSE 47 END,
                       ? + i * ?, i + 1, 1 - i % 2, 1 + i % 2, ? || printf('%08d', i), NULL FROM numbers''',
                         (rows, 1 + shard * rows, first, STEP_SECONDS, PAYLOAD))
            conn.execute(f'CREATE INDEX by_create_time ON {table}(create_time)')

        encrypted_database(f'message/{filename}', 0x51 + shard, messages)
        if shard < TARGET_SHARDS:
            expected_shards.append({'dbName': filename, 'tableName': table, 'messageCount': rows,
                                    'firstAnchorId': f'message_{shard}:{table}:1',
                                    'firstMessageTime': first, 'lastMessageTime': first + (rows - 1) * STEP_SECONDS})

    def sessions(conn):
        conn.execute('CREATE TABLE SessionTable (username TEXT PRIMARY KEY, last_timestamp INTEGER)')
        conn.execute('INSERT INTO SessionTable VALUES (?, ?)', (ROOM, expected_shards[-1]['lastMessageTime']))

    encrypted_database('session/session.db', 0x61, sessions)
    verified = build_verified_snapshot(source, KEY.hex(), output / 'verified_snapshots')
    pointer = publish_snapshot(account, verified)
    if pointer['revision'] != 1:
        raise RuntimeError('Fixture must publish a new single-account snapshot')
    database_dir = Path(verified['account_path'])
    for shard in expected_shards:
        shard['fileSizeBytes'] = (database_dir / shard['dbName']).stat().st_size
    return {
        'account': ACCOUNT, 'room': ROOM, 'snapshotGeneration': Path(verified['generation_path']).name,
        'capture_guarantee': verified['guarantee'], 'sqlite_bytes': sum(p.stat().st_size for p in database_dir.glob('*.db')),
        'sqlite_files': verified['total_databases'], 'message_shards': TARGET_SHARDS + 1,
        'all_rows_including_unrelated': rows * (TARGET_SHARDS + 1), 'target_rows': rows * TARGET_SHARDS,
        'sqlite_indexes': 'INTEGER create_time index built in every message table before publication',
        'firstMessageTime': expected_shards[0]['firstMessageTime'], 'lastMessageTime': expected_shards[-1]['lastMessageTime'],
        'expected_shards': expected_shards,
    }


async def measure_http(samples, fixture):
    import httpx
    import uvicorn

    import_started = perf_counter()
    from wechat_decrypt_tool.api import app
    app_import_ms = (perf_counter() - import_started) * 1000

    loopback = '127.0.0.1'
    startup_started = perf_counter()
    with socket.socket() as listener:
        listener.bind((loopback, 0))
        port = listener.getsockname()[1]
        # Leave native recovery, workers and watchers off; keep all actual request middleware enabled.
        config = uvicorn.Config(app, host=loopback, port=port, lifespan='off', access_log=False, log_config=None,
                                timeout_graceful_shutdown=5)
        server = uvicorn.Server(config)
        running = asyncio.create_task(server.serve(sockets=[listener]))
        try:
            deadline = startup_started + 15
            while not server.started:
                if running.done():
                    await running
                    raise RuntimeError('Benchmark server exited without accepting connections')
                if perf_counter() >= deadline:
                    raise TimeoutError('Benchmark server did not bind within 15 seconds')
                await asyncio.sleep(.005)
            startup_ms = (perf_counter() - startup_started) * 1000
            async with httpx.AsyncClient(base_url=f'http://{loopback}:{port}', trust_env=False,
                                         timeout=60, limits=httpx.Limits(max_connections=1)) as client:
                async def request(phase):
                    started = perf_counter()
                    response = await client.get(f'/api/chat/sessions/{ROOM}/detail-{phase}', params={'account': ACCOUNT})
                    elapsed_ms = (perf_counter() - started) * 1000  # Includes the full HTTP response body, not client JSON work.
                    if response.status_code != 200:
                        raise RuntimeError(f'detail-{phase} returned HTTP {response.status_code}: {response.text}')
                    data = response.json()
                    require_fields(data, {'status': 'success', 'account': ACCOUNT, 'username': ROOM, 'isGroup': True,
                                          'snapshotGeneration': fixture['snapshotGeneration']}, phase)
                    return data, elapsed_ms

                fast = []
                for _ in range(samples + 1):
                    data, elapsed_ms = await request('fast')
                    require_fields(data, {'wxid': ROOM, 'displayName': 'Synthetic B3 room', 'announcementSummary': ANNOUNCEMENT,
                                          'memberCount': 2, 'hasMessages': True, 'found': True,
                                          'firstMessageTime': fixture['firstMessageTime'],
                                          'lastMessageTime': fixture['lastMessageTime']}, 'fast')
                    if 'totalMessages' in data:
                        raise RuntimeError('The fast route included deferred message statistics')
                    fast.append({'http_ms': elapsed_ms, 'handler_ms': data['elapsedMs']})

                expected_rows = fixture['target_rows']
                extra, extra_ms = await request('extra')
                require_fields(extra, {'cached': False, 'totalMessages': expected_rows, 'myMessageCount': expected_rows // 2,
                                       'myMessageRatio': 0.5, 'selfUsername': ACCOUNT}, 'extra')
                require_fields(extra['kindCounts'], dict.fromkeys(('text', 'image', 'voice', 'emoji'), expected_rows // 4),
                               'extra.kindCounts')
                if sum(extra['kindCounts'].values()) != expected_rows:
                    raise RuntimeError(f"Wrong classified message total: {extra['kindCounts']!r}")
                ranked = [(item['username'], item['count'], item['isSelf']) for item in extra['topSenders']]
                if ranked != [(ACCOUNT, expected_rows // 2, True), (PEER, expected_rows // 2, False)]:
                    raise RuntimeError(f'Wrong group sender ranking: {ranked!r}')
                reported_shards = extra['shardDistribution']
                if len(reported_shards) != len(fixture['expected_shards']):
                    raise RuntimeError(f'Wrong target shard inventory: {reported_shards!r}')
                for shard, expected in zip(reported_shards, fixture['expected_shards'], strict=True):
                    require_fields(shard, expected, expected['dbName'])
                cached, cached_ms = await request('extra')
                require_fields(cached, {**extra, 'cached': True}, 'cached extra')
        finally:
            server.should_exit = True
            await running

    return app_import_ms, startup_ms, fast, {'uncached_http_ms': extra_ms, 'cached_http_ms': cached_ms,
                                             'total_messages': extra['totalMessages'], 'self_messages': extra['myMessageCount'],
                                             'kinds': extra['kindCounts'], 'top_senders': ranked,
                                             'verified_shard_ranges': reported_shards}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--rows-per-shard', type=int, default=200_000)
    parser.add_argument('--samples', type=int, default=50, help='serial keep-alive requests after the first request')
    parser.add_argument('--temp-parent', type=Path, help='put the disposable fixture on this drive')
    parser.add_argument('--output', type=Path, help='optional JSON report; must not already exist')
    args = parser.parse_args()
    if args.rows_per_shard < 4 or args.rows_per_shard % 4 or args.samples < 1:
        parser.error('--rows-per-shard must be a positive multiple of 4 and --samples must be positive')
    if args.output is not None and args.output.exists():
        parser.error('--output must not already exist')

    with TemporaryDirectory(prefix='xwechat-b3-loopback-', dir=args.temp_parent) as directory:
        root = Path(directory).resolve()
        ui = root / 'ui'
        ui.mkdir()
        (ui / 'index.html').write_text('<title>B3 API benchmark fixture</title>', encoding='utf-8')
        for key in list(os.environ):
            if key.startswith('WECHAT_TOOL_'):
                del os.environ[key]
        os.environ.update(WECHAT_TOOL_DATA_DIR=str(root / 'data'), WECHAT_TOOL_OUTPUT_DIR=str(root / 'output'),
                          WECHAT_TOOL_ENV_FILE=str(root / 'backend.env'), WECHAT_TOOL_UI_DIR=str(ui),
                          WECHAT_TOOL_ENABLE_CONSOLE_LOG='0')
        try:
            ready_started = perf_counter()
            fixture = sqlite_fixture(root, args.rows_per_shard)
            readiness_ms = (perf_counter() - ready_started) * 1000
            app_import_ms, startup_ms, fast, extra = asyncio.run(measure_http(args.samples, fixture))
        finally:
            logging.shutdown()

    warm = sorted(item['http_ms'] for item in fast[1:])
    violations = [{'request': n, **item} for n, item in enumerate(fast, 1) if item['http_ms'] >= LIMIT_MS]
    report = {
        'host': platform.platform(), 'fixture': fixture, 'profile_index_and_snapshot_setup_ms': readiness_ms,
        'app_import_ms': app_import_ms, 'server_listener_ready_ms': startup_ms,
        'request_scope': 'Real loopback HTTP and normal app middleware; lifespan services off; one serial connection.',
        'first_request_scope': 'First app request and first TCP connection; fixture creation already accessed disk pages.',
        'first_request': fast[0], 'keep_alive': {'samples': len(warm), 'p50_ms': statistics.median(warm),
                                                 'p95_ms': warm[math.ceil(.95 * len(warm)) - 1], 'p95_method': 'nearest rank',
                                                 'max_ms': warm[-1]},
        'strict_limit_ms': LIMIT_MS, 'passed': not violations, 'violations': violations, 'fast_requests': fast,
        'extra': extra,
    }
    result = json.dumps(report, indent=2)
    if args.output is not None:
        with args.output.open('x', encoding='utf-8') as stream:
            stream.write(result + '\n')
    print(result)
    return 1 if violations else 0


if __name__ == '__main__':
    raise SystemExit(main())
