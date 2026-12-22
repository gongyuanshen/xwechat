"""Exercise pending matter reminders across real backend exits on a synthetic profile."""
import argparse
import asyncio
import json
import logging
import os
import socket
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx
import uvicorn

from serve_snapshot_chat_acceptance import ACCOUNT, BASELINE, PEER, seed


async def worker(ready):
    root = ready.parent
    if (not root.name.startswith('xwechat-b4-restart-') or not (root / 'output' / 'databases' / ACCOUNT / 'account.json').is_file()
            or os.environ.get('WECHAT_TOOL_OUTPUT_DIR') != str(root / 'output')
            or os.environ.get('WECHAT_TOOL_DATA_DIR') != str(root / 'data')
            or os.environ.get('WECHAT_TOOL_ENV_FILE') != str(root / 'backend.env')):
        raise RuntimeError('Backend worker requires the isolated synthetic restart profile')
    from wechat_decrypt_tool.api import app

    with socket.socket() as listener:
        listener.bind(('127.0.0.1', 0))
        port = listener.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(app, host='127.0.0.1', port=port, log_config=None,
                                               lifespan='on', access_log=False, timeout_graceful_shutdown=5))
        running = asyncio.create_task(server.serve(sockets=[listener]))
        try:
            while not server.started:
                if running.done():
                    await running
                    raise RuntimeError('Backend exited before completing startup')
                await asyncio.sleep(.05)
            staging = ready.with_suffix('.tmp')
            staging.write_text(json.dumps({'pid': os.getpid(), 'port': port}), encoding='ascii')
            staging.replace(ready)
            print(f'Backend {os.getpid()} listening on 127.0.0.1:{port}', flush=True)
            # Closing the private pipe requests an orderly shutdown on Windows too.
            assert await asyncio.to_thread(sys.stdin.buffer.read, 1) == b''
            assert not running.done(), 'Backend exited before shutdown was requested'
        finally:
            server.should_exit = True
            await running
        assert not server.lifespan.shutdown_failed and not server.lifespan.error_occured, 'ASGI shutdown failed'
        print(f'Backend {os.getpid()} completed ASGI shutdown', flush=True)


@contextmanager
def backend(root, output, phase, processes, frozen=None):
    ready = root / f'{phase}.json'
    command = ([sys.executable, str(Path(__file__).resolve()), '--worker', str(ready)] if frozen is None else
               ['node', str(Path(__file__).with_name('run_isolated_frozen_fixture.cjs')), str(frozen), str(root)])
    with (output / f'{phase}.log').open('xb') as log:
        launched = time.time()
        child = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=log, stderr=subprocess.STDOUT)
        record = {'phase': phase, 'launcher_pid': child.pid, 'spawned_at': launched}
        processes.append(record)
        try:
            limit = time.monotonic() + (210 if frozen else 30)
            while not ready.is_file():
                assert child.poll() is None, f'{phase} exited during startup; see {log.name}'
                assert time.monotonic() < limit, f'{phase} startup timed out; see {log.name}'
                time.sleep(.05)
            serving = json.loads(ready.read_text(encoding='ascii'))
            record['pid'] = serving['pid']
            with httpx.Client(base_url=f"http://127.0.0.1:{serving['port']}", params={'account': ACCOUNT},
                              trust_env=False, timeout=10) as client:
                yield client
        finally:
            child.stdin.close()
            try:
                code = child.wait(timeout=95 if frozen else 20)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait(timeout=10)
                raise
            record.update(exit_code=code, exited_at=time.time())
            assert code == 0, f'{phase} backend exit code {code}; see {log.name}'
            if frozen:
                record['frozen'] = json.loads((root / 'frozen-lifecycle.json').read_text(encoding='utf-8'))
                assert record['frozen']['pid'] == record['pid']


def call(client, method, path, **kwargs):
    response = client.request(method, path, **kwargs)
    assert response.is_success, (method, path, response.status_code, response.text)
    return response.json()


def queue(client):
    events = []
    with client.stream('GET', '/api/ai/events', params={'notifications': 'true'}) as response:
        response.raise_for_status()
        assert response.headers['content-type'].startswith('text/event-stream')
        for line in response.iter_lines():
            if line == ': heartbeat':
                return events
            if line.startswith('data: '):
                events.append(json.loads(line[6:]))
    raise AssertionError('Notification stream ended before the first heartbeat')


def wait_event(client, expected, allowed_before):
    limit = time.monotonic() + 12
    while True:
        events = queue(client)
        keys = [event['unique_key'] for event in events]
        if keys == [expected]:
            event, = events
            assert (event['kind'], event['account'], event['delivered']) == ('notification', ACCOUNT, 0), event
            return event
        assert keys == allowed_before, f'Unexpected pending queue: {events}'
        assert time.monotonic() < limit, f'Timed out waiting for {expected}: {events}'
        time.sleep(.2)


def create_fixture_matter(client, title, seconds):
    messages = call(client, 'GET', '/api/chat/messages', params={'username': PEER})['messages']
    baseline, = (row for row in messages if row['content'] == BASELINE)
    source = call(client, 'POST', '/api/matters/source', json={'username': PEER, 'anchor': baseline['id']})
    assert (source['username'], source['anchor'], source['text']) == (PEER, baseline['id'], BASELINE)
    deadline = int(time.time()) + seconds
    created = call(client, 'POST', '/api/matters', json={'title': title, 'source': source,
                                                         'due_at': deadline, 'reminder_enabled': True})
    assert (created['account'], created['source'], created['due_at'], created['reminder_revision']) == (ACCOUNT, source, deadline, 1)
    return created


def verify(root, output):
    processes = []
    with backend(root, output, 'initial', processes) as client:
        created = create_fixture_matter(client, 'Synthetic B4 restart matter', 35)
        deadline = created['due_at']
        key = f"matter:{created['id']}:1"
        advance_key = key + ':advance'
        target = {'account': ACCOUNT, 'matter_id': created['id']}
        body = {'body': '打开事项面板查看并更新状态', 'target': target}
        advance = wait_event(client, advance_key, [])
        assert advance['body'] == {**body, 'title': '事项即将到期', 'stage': 'advance', 'expires_at': deadline}, advance
        assert deadline - 900 <= advance['created'] < deadline, advance
        pending = {**created, 'advance_notified_revision': 1}
        assert call(client, 'GET', '/api/matters') == [pending]

    with backend(root, output, 'reopen', processes) as client:
        assert queue(client) == [advance], 'Cold restart changed the unacknowledged queue entry'
        assert call(client, 'GET', '/api/matters') == [pending], 'Cold restart changed the stored matter state'

    offline_since = processes[-1]['exited_at']
    assert offline_since < deadline, 'Both backends must have exited before the deadline'
    print('The same advance event survived cold restart; both processes exited before the deadline.', flush=True)
    time.sleep(max(0, deadline + .2 - time.time()))
    assert time.time() > deadline, 'The deadline must elapse while the backend is stopped'

    with backend(root, output, 'catch-up', processes) as client:
        first_queue = queue(client)
        assert [event['unique_key'] for event in first_queue] in ([advance_key], [key])
        due = wait_event(client, key, [advance_key])
        assert due['id'] > advance['id'] and due['created'] >= processes[-1]['spawned_at'] >= deadline, due
        assert due['body'] == {**body, 'title': '事项已到期'}, due
        assert call(client, 'GET', '/api/matters') == [{**pending, 'notified_revision': 1}]
        # Read from cursor zero again after another scheduler cycle to catch duplicates.
        time.sleep(2.2)
        assert queue(client) == [due], 'The old advance or a duplicate due event remained in the queue'

    assert len({record['pid'] for record in processes}) == 3, processes
    return {'account': ACCOUNT, 'matter_id': created['id'], 'deadline': deadline, 'offline_since': offline_since,
            'first_catch_up_queue': [event['unique_key'] for event in first_queue], 'processes': processes,
            'advance_before_and_after_restart': advance, 'due_after_catch_up_and_next_tick': due}


def verify_native_receipts(root, output, frozen=None):
    processes = []
    with backend(root, output, 'native-receipts', processes, frozen=frozen) as client:
        created = create_fixture_matter(client, 'Synthetic B4 native receipt matter', 18)
        subprocess.run(['node', str(Path(__file__).with_name('verify_matter_notification_receipts.cjs')),
                        str(root), str(client.base_url.port), created['id'], str(output)], check=True, timeout=45)
        assert queue(client) == [], 'Accepted native receipts did not retire the two reminders'
    return {'processes': processes, 'matter_id': created['id'], 'pending_at_exit': 0}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True, help='new directory for the evidence and backend logs')
    parser.add_argument('--native-receipts', action='store_true', help='test the real backend and desktop consumer with a fake OS notification presenter')
    parser.add_argument('--frozen-backend', type=Path, help='absolute path to a locally built wechat-backend.exe under repository tmp')
    args = parser.parse_args()
    if os.name != 'nt':
        parser.error('The encrypted snapshot acceptance fixture requires Windows')
    repo = Path(__file__).resolve().parents[1]
    if args.frozen_backend is not None:
        if not args.native_receipts:
            parser.error('--frozen-backend requires --native-receipts')
        candidate = args.frozen_backend
        if (not candidate.is_absolute() or not candidate.is_relative_to(repo / 'tmp') or not candidate.is_file()
                or candidate.resolve() != candidate or candidate.name.lower() != 'wechat-backend.exe'):
            parser.error('--frozen-backend must be a canonical absolute local wechat-backend.exe under repository tmp')
    args.output = args.output.resolve()
    args.output.mkdir(parents=True, exist_ok=False)
    args.ui = repo / 'frontend' / '.output' / 'public'
    args.cold_mib = 1
    args.notifications = args.popouts = args.details = False
    args.matters = True
    with TemporaryDirectory(prefix='xwechat-b4-restart-', dir=repo / 'tmp' if args.frozen_backend else None) as folder:
        root = Path(folder)
        try:
            seed(root, args)
            report = (verify_native_receipts(root, args.output, args.frozen_backend) if args.native_receipts else verify(root, args.output))
        finally:
            logging.shutdown()
    evidence = args.output / ('receipt-backend.json' if args.native_receipts else 'restart.json')
    evidence.write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(f'Verified reminder lifecycle: {evidence}')


if __name__ == '__main__':
    if not __debug__:
        raise RuntimeError('Restart acceptance requires assertions to be enabled')
    if len(sys.argv) == 3 and sys.argv[1] == '--worker':
        asyncio.run(worker(Path(sys.argv[2])))
    else:
        main()
