"""Build real verified generations using disposable, locally generated data."""
from base64 import b64encode
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing, contextmanager
import errno
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import stat
import struct
import threading
import time
from types import SimpleNamespace

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
import pytest

from wechat_decrypt_tool import credential_vault, independent_snapshot, key_store, snapshot_refresh, snapshot_retention, wechat_decrypt
from wechat_decrypt_tool.independent_snapshot import SnapshotBuildError, build_verified_snapshot
from wechat_decrypt_tool.snapshot_file_protection import readonly_snapshot_file, snapshot_link_unavailable
from wechat_decrypt_tool.snapshot_retention import reclaim_snapshot_history
from wechat_decrypt_tool.snapshot_registry import (
    SnapshotRegistryError, get_current_snapshot, hold_snapshot_generation, publish_snapshot, read_current_snapshot,
    require_account_idle, require_snapshot_generation_idle,
)
from wechat_decrypt_tool.sqlite_wal import _checksum
from wechat_decrypt_tool.storage_service import storage_summary
from wechat_decrypt_tool.windows_wal_capture import WalCaptureError


ACCOUNT = 'wxid_c1fixture'
KEY = bytes((7,)) * 32
WRONG_KEY = bytes((8,)) * 32
PAGE = 4096
RESERVE = 80


def _plain(value):
    with closing(sqlite3.connect(':memory:')) as db:
        db.execute('PRAGMA page_size=4096')
        db.execute('PRAGMA user_version=1')
        blank = bytearray(db.serialize())
        blank[20] = RESERVE
        blank[105:107] = (PAGE - RESERVE).to_bytes(2, 'big')
        db.deserialize(bytes(blank))
        db.execute('CREATE TABLE proof (value TEXT NOT NULL)')
        db.execute('INSERT INTO proof VALUES (?)', (value,))
        db.commit()
        return db.serialize()


def _pages(raw, salt, enc_key=KEY):
    pages = []
    mac_key = wechat_decrypt._derive_mac_key(enc_key, salt)
    for pos in range(0, len(raw), PAGE):
        number = pos // PAGE + 1
        offset = 16 if number == 1 else 0
        iv = number.to_bytes(16, 'big')
        cipher = Cipher(algorithms.AES(enc_key), modes.CBC(iv)).encryptor()
        payload = cipher.update(raw[pos + offset:pos + PAGE - RESERVE]) + cipher.finalize()
        page = (salt if offset else b'') + payload + iv + bytes(64)
        pages.append(page[:-64] + wechat_decrypt._compute_page_hmac(mac_key, page, number))
    return pages


def _committed_wal(pages, *, base_pages=()):
    header = struct.pack('>6I', 0x377F0682, 3007000, PAGE, 0, 17, 23)
    state = _checksum(header, '<')
    wal = bytearray(header + struct.pack('>2I', *state))
    salt = header[-8:]
    for page_no, page in enumerate(pages, start=1):
        # Always keep the commit frame even when the last page is unchanged.
        if page_no < len(pages) and page_no <= len(base_pages) and page == base_pages[page_no - 1]:
            continue
        frame = struct.pack('>2I', page_no, len(pages) if page_no == len(pages) else 0)
        state = _checksum(page, '<', _checksum(frame, '<', state))
        wal.extend(frame + salt + struct.pack('>2I', *state) + page)
    return bytes(wal)


def _read(generation, filename):
    file = Path(generation['account_path']) / filename
    with closing(sqlite3.connect(file.as_uri() + '?mode=ro', uri=True)) as db:
        assert db.execute('PRAGMA integrity_check').fetchone() == ('ok',)
        return db.execute('SELECT value FROM proof').fetchone()[0]


@pytest.fixture
def rig(tmp_path, monkeypatch):
    output = tmp_path / 'output'
    monkeypatch.setenv('WECHAT_TOOL_DATA_DIR', str(tmp_path / 'data'))
    monkeypatch.setenv('WECHAT_TOOL_OUTPUT_DIR', str(output))
    source = tmp_path / ACCOUNT / 'db_storage'
    paths = {name: source / folder / name for folder, name in (
        ('session', 'session.db'), ('message', 'message_0.db'),
    )}
    salts = {name: bytes((n,)) * 16 for n, name in enumerate(paths, start=20)}
    for name, path in paths.items():
        path.parent.mkdir(parents=True)
        path.write_bytes(b''.join(_pages(_plain('original ' + name), salts[name])))
    decrypts = []
    original = wechat_decrypt.WeChatDatabaseDecryptor.decrypt_database

    def spy(self, input_file, output_file):
        decrypts.append(Path(input_file).name)
        return original(self, input_file, output_file)

    monkeypatch.setattr(wechat_decrypt.WeChatDatabaseDecryptor, 'decrypt_database', spy)
    return SimpleNamespace(source=source, paths=paths, salts=salts, decrypts=decrypts, output=output,
                           generations=output / 'verified_snapshots', account=output / 'databases' / ACCOUNT)


def _seed(rig):
    result = build_verified_snapshot(rig.source, KEY.hex(), rig.generations)
    publish_snapshot(rig.account, result)
    return result


def _wal_change(rig, value):
    path = rig.paths['message_0.db']
    wal = path.with_name(path.name + '-wal')
    wal.write_bytes(_committed_wal(_pages(_plain(value), rig.salts[path.name])))
    return wal


def _service(rig, monkeypatch, key_supplier):
    context = SimpleNamespace(name=ACCOUNT, account_dir=rig.account, db_storage_path=str(rig.source), source_info={})
    monkeypatch.setattr(snapshot_refresh, 'resolve_chat_account_context', lambda _: context)
    monkeypatch.setattr(snapshot_refresh, 'load_account_keys_store', lambda **_: {ACCOUNT: {
        'db_key': key_supplier().hex(), 'db_key_source_db_storage_path': str(rig.source),
    }})
    service = snapshot_refresh.SnapshotRefreshService()
    state = service._state(ACCOUNT)
    state['archive_generation'] = state['generation']
    return service


def _run_once(service):
    service.once(ACCOUNT)
    service._thread.join(timeout=10)
    assert not service._thread.is_alive()
    return service.status(ACCOUNT)


def _wait_status(service, predicate):
    deadline = time.monotonic() + 5
    while True:
        state = service.status(ACCOUNT)
        if predicate(state) or state['phase'] == 'failed':
            return state
        assert time.monotonic() < deadline, state
        time.sleep(.01)


def test_identical_simultaneous_start_requests_share_one_watcher(rig, monkeypatch):
    _seed(rig)
    service = _service(rig, monkeypatch, lambda: KEY)
    before_start = threading.Barrier(2)

    def start():
        before_start.wait(timeout=10)
        return service.start(ACCOUNT, interval_seconds=7)

    try:
        with ThreadPoolExecutor(max_workers=2) as requests:
            pending = [requests.submit(start) for _ in range(2)]
            states = [request.result(timeout=10) for request in pending]
        assert [state['request_id'] for state in states] == [1, 1]
        assert all(state['enabled'] and state['active_account'] == ACCOUNT for state in states)
        with pytest.raises(snapshot_refresh.SnapshotRefreshError) as conflict:
            service.start(ACCOUNT, interval_seconds=8)
        assert conflict.value.status_code == 409
        assert service.status(ACCOUNT)['interval_seconds'] == 7
    finally:
        service.shutdown()
    require_account_idle(rig.account)


def test_handoff_waits_for_real_lease_release_but_not_the_retired_thread_return(rig, monkeypatch, tmp_path):
    _seed(rig)
    second = f'{ACCOUNT}second'
    second_source = tmp_path / second / 'db_storage'
    second_output = rig.account.parent / second
    for file in rig.paths.values():
        destination = second_source / file.relative_to(rig.source)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(b''.join(_pages(_plain('second account ' + file.name), rig.salts[file.name])))
    publish_snapshot(second_output, build_verified_snapshot(second_source, KEY.hex(), rig.generations))
    service = _service(rig, monkeypatch, lambda: KEY)
    resolve = snapshot_refresh.resolve_chat_account_context
    load = snapshot_refresh.load_account_keys_store
    context = SimpleNamespace(name=second, account_dir=second_output, db_storage_path=str(second_source), source_info={})
    monkeypatch.setattr(snapshot_refresh, 'resolve_chat_account_context', lambda name: context if name == second else resolve(name))
    monkeypatch.setattr(snapshot_refresh, 'load_account_keys_store', lambda **kwargs: {**load(**kwargs), second: {
        'db_key': KEY.hex(), 'db_key_source_db_storage_path': str(second_source),
    }})

    in_release = threading.Event()
    allow_release = threading.Event()
    work_finished = threading.Event()
    allow_return = threading.Event()
    acquire = snapshot_refresh.begin_account_work
    run = service._run

    def acquire_with_gate(path):
        lease = acquire(path)
        if path != rig.account:
            return lease

        def release():
            in_release.set()
            assert allow_release.wait(10), 'test did not release the lease barrier'
            lease.release()

        return SimpleNamespace(release=release)

    def hold_thread_return(account, lease):
        run(account, lease)
        if account == ACCOUNT:
            work_finished.set()
            assert allow_return.wait(10), 'test did not release the return barrier'

    monkeypatch.setattr(snapshot_refresh, 'begin_account_work', acquire_with_gate)
    monkeypatch.setattr(service, '_run', hold_thread_return)
    first = None
    try:
        service.start(ACCOUNT)
        first = service._thread
        waiting = _wait_status(service, lambda state: state['phase'] == 'waiting')
        assert waiting['phase'] == 'waiting'
        assert service.stop(ACCOUNT)['active_account'] == ACCOUNT
        assert in_release.wait(10), 'worker did not reach its lease release'
        assert service.status(second)['active_account'] == ACCOUNT
        assert service.status(ACCOUNT)['phase'] == 'stopping'
        with pytest.raises(SnapshotRegistryError):
            require_account_idle(rig.account)
        with pytest.raises(snapshot_refresh.SnapshotRefreshError) as conflict:
            service.start(second)
        assert conflict.value.status_code == 409

        allow_release.set()
        assert work_finished.wait(10), 'worker did not finish its work'
        require_account_idle(rig.account)
        assert first.is_alive()
        assert service.status(second)['active_account'] is None
        assert service.status(ACCOUNT)['phase'] == 'stopped'
        accepted = service.start(second)
        assert accepted['active_account'] == second
        assert service._thread is not first
        assert _read(read_current_snapshot(second_output)[1], 'message_0.db') == 'second account message_0.db'
    finally:
        allow_release.set()
        allow_return.set()
        if first is not None:
            first.join(timeout=10)
        service.shutdown()


@pytest.fixture
def sealed_watcher(rig, monkeypatch):
    _seed(rig)
    keys_file = rig.output / 'account_keys.json'
    keys_file.write_text(json.dumps({ACCOUNT: {
        'db_key': KEY.hex(), 'db_key_source_db_storage_path': str(rig.source),
    }}), encoding='utf-8')
    monkeypatch.setattr(key_store, '_KEY_STORE_PATH', keys_file)
    vault = credential_vault.CredentialVaultRuntime()
    monkeypatch.setattr(credential_vault, '_VAULT_RUNTIME', vault)
    dek = b64encode(b'v' * 32).decode('ascii')
    key_id = 'fixture-lock-key'
    vault.migrate_vault(mode='seal', new_key_b64=dek, new_key_id=key_id)
    context = SimpleNamespace(name=ACCOUNT, account_dir=rig.account, db_storage_path=str(rig.source), source_info={})

    def resolve(_):
        # The production account resolver independently reads the account store.
        key_store.load_account_keys_store()
        return context

    monkeypatch.setattr(snapshot_refresh, 'resolve_chat_account_context', resolve)
    service = snapshot_refresh.SnapshotRefreshService()
    state = service._state(ACCOUNT)
    state['archive_generation'] = state['generation']
    try:
        yield service, vault, dek, key_id
    finally:
        service.shutdown()


def test_vault_lock_stops_idle_watcher_and_verified_unlock_allows_new_start(rig, sealed_watcher):
    service, vault, dek, key_id = sealed_watcher
    pointer = get_current_snapshot(rig.account)
    accepted = service.start(ACCOUNT)
    waiting = _wait_status(service, lambda state: state['phase'] == 'waiting')
    assert waiting['completed_request_id'] == accepted['request_id']

    vault.lock_session()
    service._thread.join(timeout=10)
    assert not service._thread.is_alive()
    require_account_idle(rig.account)
    require_snapshot_generation_idle(Path(rig.output) / pointer['generation_path'])
    vault.unlock_session(dek, key_id)
    stopped = service.status(ACCOUNT)
    assert stopped['phase'] == 'stopped' and stopped['error'] is None
    assert not stopped['enabled'] and not stopped['running'] and not stopped['user_paused']
    assert stopped['active_account'] is None and stopped['completed_request_id'] == waiting['completed_request_id']
    assert get_current_snapshot(rig.account) == pointer

    _wal_change(rig, 'committed after verified unlock')
    restarted = service.start(ACCOUNT)
    resumed = _wait_status(service, lambda state: state['phase'] == 'waiting')
    assert resumed['revision'] == pointer['revision'] + 1
    assert resumed['completed_request_id'] == restarted['request_id'] > accepted['request_id']
    _, verified = read_current_snapshot(rig.account)
    assert _read(verified, 'message_0.db') == 'committed after verified unlock'


@pytest.mark.parametrize(('continuous', 'lock_on'), [(True, 'key_store'), (True, 'resolver'), (False, 'key_store')])
def test_vault_lock_at_publication_does_not_ack_or_publish_candidate(rig, sealed_watcher, monkeypatch, continuous, lock_on):
    service, vault, dek, key_id = sealed_watcher
    pointer = get_current_snapshot(rig.account)
    _wal_change(rig, 'candidate must not publish while locked')
    resolve = snapshot_refresh.resolve_chat_account_context
    built = False

    def build_then_lock(*args, **kwargs):
        nonlocal built
        candidate = build_verified_snapshot(*args, **kwargs)
        assert candidate is not None
        built = True
        if lock_on == 'key_store':
            vault.lock_session()
        return candidate

    def resolve_then_lock(account):
        if built and lock_on == 'resolver':
            vault.lock_session()
        return resolve(account)

    monkeypatch.setattr(snapshot_refresh, 'build_verified_snapshot', build_then_lock)
    monkeypatch.setattr(snapshot_refresh, 'resolve_chat_account_context', resolve_then_lock)
    accepted = service.start(ACCOUNT) if continuous else service.once(ACCOUNT)
    service._thread.join(timeout=10)
    assert not service._thread.is_alive()
    require_account_idle(rig.account)
    built = False
    vault.unlock_session(dek, key_id)
    status = service.status(ACCOUNT)
    if continuous:
        assert status['phase'] == 'stopped' and status['error'] is None
    else:
        assert status['phase'] == 'failed' and status['error']['stage'] == 'app_locked'
    assert status['completed_request_id'] == accepted['completed_request_id'] < accepted['request_id']
    assert status['revision'] == pointer['revision'] and get_current_snapshot(rig.account) == pointer
    assert not status['enabled'] and not status['running'] and status['active_account'] is None
    assert list(rig.generations.iterdir()) == [rig.output / pointer['generation_path']]


def test_vault_fault_is_not_treated_as_an_intentional_stop(rig, sealed_watcher, monkeypatch):
    service, _, _, _ = sealed_watcher
    service.start(ACCOUNT)
    waiting = _wait_status(service, lambda state: state['phase'] == 'waiting')
    assert waiting['phase'] == 'waiting'

    def corrupt_key_store(*, strict=False):
        raise credential_vault.CredentialVaultCorruptError('corrupt fixture key store')

    monkeypatch.setattr(snapshot_refresh, 'load_account_keys_store', corrupt_key_store)
    service._thread.join(timeout=10)
    assert not service._thread.is_alive()
    failed = service.status(ACCOUNT)
    assert failed['phase'] == 'failed' and failed['error']['stage'] == 'key'
    assert 'corrupt fixture key store' in failed['error']['message']
    assert not failed['enabled']
    require_account_idle(rig.account)


def test_continuous_build_releases_capture_and_acks_only_after_verified_retry(rig, monkeypatch):
    base = _seed(rig)
    initial = get_current_snapshot(rig.account)
    _wal_change(rig, 'committed before lock contention')
    service = _service(rig, monkeypatch, lambda: KEY)
    blocked = threading.Event()
    blocked.set()
    manifest = independent_snapshot._source_manifest_locked

    def check_source(*args, **kwargs):
        if blocked.is_set():
            raise WalCaptureError('source_busy', 'fixture checkpoint owns the capture lock')
        return manifest(*args, **kwargs)

    monkeypatch.setattr(independent_snapshot, '_source_manifest_locked', check_source)
    try:
        started = service.start(ACCOUNT)
        busy = _wait_status(service, lambda state: state['phase'] == 'source_busy')
        assert busy['source_busy']['stage'] == 'build' and busy['error'] is None
        assert busy['enabled'] and not busy['running']
        assert busy['completed_request_id'] < started['request_id']
        assert get_current_snapshot(rig.account) == initial
        assert list(rig.generations.iterdir()) == [Path(base['generation_path'])]
        require_snapshot_generation_idle(Path(base['generation_path']))

        queued = service.once(ACCOUNT)
        assert queued['phase'] == 'source_busy' and queued['request_id'] == started['request_id'] + 1
        assert queued['completed_request_id'] == busy['completed_request_id']
        blocked.clear()
        settled = _wait_status(service, lambda state: state['phase'] == 'waiting')
        assert settled['completed_request_id'] == queued['request_id'] and settled['source_busy'] is None
        pointer, verified = read_current_snapshot(rig.account)
        assert pointer['revision'] == settled['revision'] == 2 and _read(verified, 'message_0.db') == 'committed before lock contention'
    finally:
        service.stop_and_join(ACCOUNT)


@pytest.mark.parametrize('outcome', ['recovered', 'stopped', 'format_error'])
def test_idle_probe_keeps_previous_publication_while_source_lock_is_busy(rig, monkeypatch, outcome):
    _seed(rig)
    service = _service(rig, monkeypatch, lambda: KEY)
    pointer = get_current_snapshot(rig.account)
    probe = snapshot_refresh._source_change_token
    fault = None

    def probe_with_lock(path):
        if fault is not None:
            raise WalCaptureError(fault, 'fixture source lock or malformed header')
        return probe(path)

    monkeypatch.setattr(snapshot_refresh, '_source_change_token', probe_with_lock)
    try:
        service.start(ACCOUNT)
        ready = _wait_status(service, lambda state: state['phase'] == 'waiting')
        assert ready['phase'] == 'waiting'
        fault = 'source_busy'
        busy = _wait_status(service, lambda state: state['phase'] == 'source_busy')
        assert busy['source_busy']['stage'] == 'source_probe' and busy['error'] is None
        assert busy['completed_request_id'] == ready['completed_request_id']
        if outcome == 'stopped':
            stopping = service.stop(ACCOUNT, user_paused=True)
            assert stopping['phase'] == 'stopping' and stopping['active_account'] == ACCOUNT
            service._thread.join(2)
            assert not service._thread.is_alive()
            stopped = service.status(ACCOUNT)
            assert stopped['phase'] == 'stopped' and stopped['source_busy'] is None and stopped['user_paused']
        elif outcome == 'format_error':
            fault = 'source_format'
            failed = _wait_status(service, lambda state: state['phase'] == 'failed')
            assert failed['error']['stage'] == 'source_format' and not failed['enabled']
        else:
            fault = None
            recovered = _wait_status(service, lambda state: state['phase'] == 'waiting')
            assert recovered['enabled'] and recovered['source_busy'] is None
            assert recovered['last_checked_at'] == ready['last_checked_at']  # No full build for an unchanged probe.
        assert get_current_snapshot(rig.account) == pointer
    finally:
        service.stop_and_join(ACCOUNT)


@pytest.mark.skipif(os.name != 'nt', reason='requires Windows file sharing rules')
def test_probe_handles_wal_replacement_without_acknowledging_a_blocked_reader(rig, monkeypatch):
    import win32con
    import win32file

    base = _seed(rig)
    service = _service(rig, monkeypatch, lambda: KEY)
    try:
        service.start(ACCOUNT)
        ready = _wait_status(service, lambda state: state['phase'] == 'waiting')
        assert ready['phase'] == 'waiting'
        wal = _wal_change(rig, 'after WAL replacement')
        # ReplaceFile holds DELETE access while replacing the old WAL.
        handle = win32file.CreateFile(str(wal), win32con.DELETE, 7, None, win32con.OPEN_EXISTING, 0, None)
        try:
            busy = _wait_status(service, lambda state: state['phase'] == 'source_busy')
            assert busy['phase'] == 'source_busy', busy['error']
            assert busy['source_busy']['stage'] == 'source_probe' and busy['error'] is None
            assert 'WinError 32' in busy['source_busy']['message']
            assert busy['completed_request_id'] == ready['completed_request_id']
            assert get_current_snapshot(rig.account)['revision'] == 1
            with pytest.raises(SnapshotBuildError) as error:
                build_verified_snapshot(rig.source, KEY.hex(), rig.generations, previous=base)
            assert error.value.stage == 'source_busy'
        finally:
            handle.Close()
        done = _wait_status(service, lambda state: state['phase'] == 'waiting' and state['revision'] == 2)
        assert done['phase'] == 'waiting' and done['source_busy'] is None
        _, manifest = read_current_snapshot(rig.account)
        assert _read(manifest, 'message_0.db') == 'after WAL replacement'
    finally:
        service.stop_and_join(ACCOUNT)


@pytest.mark.skipif(os.name != 'nt', reason='requires Windows file sharing rules')
def test_wal_access_denied_is_not_a_transient_sharing_conflict(rig, monkeypatch):
    import pywintypes
    import win32file

    _seed(rig)
    wal = _wal_change(rig, 'blocked')
    create_file = win32file.CreateFile

    def deny(path, *args):
        if Path(path) == wal:
            raise pywintypes.error(5, 'CreateFile', 'test read access denied')
        return create_file(path, *args)

    monkeypatch.setattr(win32file, 'CreateFile', deny)
    service = _service(rig, monkeypatch, lambda: KEY)
    try:
        service.start(ACCOUNT)
        state = _wait_status(service, lambda item: item['phase'] in ('waiting', 'source_busy'))
        assert state['phase'] == 'failed' and state['error']['stage'] == 'source_probe'
        assert 'WinError 5' in state['error']['message'] and state['source_busy'] is None
        assert get_current_snapshot(rig.account)['revision'] == 1
    finally:
        service.stop_and_join(ACCOUNT)


@pytest.mark.parametrize(('mutation', 'error_stage'), [
    ('first_wal', None), ('invalid_wal', 'decrypt'), ('orphan_wal', 'source_changed'),
    ('removed_db', 'source_probe'),
])
def test_idle_inventory_change_requires_fresh_verified_capture(rig, monkeypatch, mutation, error_stage):
    _seed(rig)
    service = _service(rig, monkeypatch, lambda: KEY)
    original = get_current_snapshot(rig.account)
    inventory = snapshot_refresh._source_inventory
    armed = threading.Event()

    def inventory_with_change(source):
        names = inventory(source)
        if armed.is_set():
            armed.clear()
            if mutation == 'removed_db':
                rig.paths['session.db'].unlink()
            elif mutation == 'orphan_wal':
                (source / 'missing.db-wal').write_bytes(b'unbound')
            else:
                wal = _wal_change(rig, 'first commit during probe')
                if mutation == 'invalid_wal':
                    wal.write_bytes(b'bad WAL header')
        return names

    monkeypatch.setattr(snapshot_refresh, '_source_inventory', inventory_with_change)
    try:
        service.start(ACCOUNT)
        assert _wait_status(service, lambda s: s['phase'] == 'waiting')['phase'] == 'waiting'
        armed.set()
        state = _wait_status(service, lambda s: s['phase'] == 'waiting' and s['revision'] == 2)
        if error_stage is None:
            assert state['phase'] == 'waiting' and state['last_check_trigger'] == 'change', state['error']
            pointer, verified = read_current_snapshot(rig.account)
            assert pointer['revision'] == 2 and _read(verified, 'message_0.db') == 'first commit during probe'
        else:
            assert state['phase'] == 'failed' and not state['enabled']
            assert state['error']['stage'] == error_stage
            assert get_current_snapshot(rig.account) == original
    finally:
        service.stop_and_join(ACCOUNT)


def test_only_a_db_with_changed_wal_is_decrypted(rig):
    base = _seed(rig)
    assert rig.decrypts == ['message_0.db', 'session.db']
    main_before = rig.paths['message_0.db'].read_bytes()
    wal_file = _wal_change(rig, 'new WAL row')
    before_publish, verified = read_current_snapshot(rig.account)
    rig.decrypts.clear()
    latest = build_verified_snapshot(rig.source, KEY.hex(), rig.generations, previous=verified)
    assert rig.decrypts == ['message_0.db']
    assert latest['db_diagnostics']['message_0.db']['wal']['committed_frames'] > 0
    assert latest['db_diagnostics']['session.db']['reused_from_generation'] == Path(base['generation_path']).name
    reuse = latest['db_diagnostics']['session.db']
    assert (Path(latest['account_path']) / 'session.db').samefile(
        Path(base['account_path']) / 'session.db') == (reuse['reuse_method'] == 'hard_link')
    assert _read(latest, 'message_0.db') == 'new WAL row'
    assert _read(base, 'message_0.db') == 'original message_0.db'
    assert _read(latest, 'session.db') == _read(base, 'session.db') == 'original session.db'
    assert get_current_snapshot(rig.account) == before_publish
    assert rig.paths['message_0.db'].read_bytes() == main_before
    publish_snapshot(rig.account, latest)
    assert get_current_snapshot(rig.account)['revision'] == 2
    assert build_verified_snapshot(rig.source, KEY.hex(), rig.generations, previous=latest) is None

    wal_file.unlink()
    rig.decrypts.clear()
    without_wal = build_verified_snapshot(rig.source, KEY.hex(), rig.generations, previous=latest)
    assert rig.decrypts == ['message_0.db']
    assert _read(without_wal, 'message_0.db') == 'original message_0.db'


def test_reopened_worker_does_not_report_unchanged_with_wrong_key(rig, monkeypatch):
    _seed(rig)
    pointer = get_current_snapshot(rig.account)
    key = KEY
    service = _service(rig, monkeypatch, lambda: key)
    rig.decrypts.clear()
    assert _run_once(service)['phase'] == 'unchanged'
    key = WRONG_KEY
    state = _run_once(service)
    assert state['phase'] == 'failed'
    assert state['error']['stage'] == 'decrypt'
    assert not rig.decrypts
    assert get_current_snapshot(rig.account) == pointer
    assert len(list(rig.generations.iterdir())) == 1


def _require_local_ntfs(root):
    reason = snapshot_link_unavailable(root)
    if reason is not None:
        pytest.skip(reason)


def test_ntfs_refresh_and_gc_preserve_shared_database(rig, tmp_path):
    _require_local_ntfs(tmp_path)
    base = _seed(rig)
    first = Path(base['account_path']) / 'session.db'
    latest = base
    for revision in range(2, 5):
        _wal_change(rig, f'WAL row at revision {revision}')
        rig.decrypts.clear()
        latest = build_verified_snapshot(rig.source, KEY.hex(), rig.generations, previous=latest)
        assert rig.decrypts == ['message_0.db']
        live = Path(latest['account_path']) / 'session.db'
        assert live.samefile(first)
        assert latest['db_diagnostics']['session.db']['reuse_method'] == 'hard_link'
        publish_snapshot(rig.account, latest)
    assert reclaim_snapshot_history(rig.account)['removed_generations'] == [Path(base['generation_path']).name]
    assert not first.exists()
    with live.open('rb') as stream:
        assert readonly_snapshot_file(os.fstat(stream.fileno()))
    with pytest.raises(PermissionError):
        live.open('r+b').close()
    assert _read(latest, 'session.db') == 'original session.db'
    assert get_current_snapshot(rig.account)['revision'] == 4


def test_worker_finishes_publication_and_cleans_busy_generation_on_next_check(rig, tmp_path, monkeypatch):
    _require_local_ntfs(tmp_path)
    import win32con
    import win32file

    base = _seed(rig)
    first = Path(base['generation_path'])
    database = Path(base['account_path']) / 'message_0.db'
    alias = tmp_path / 'retained-alias.db'
    os.link(database, alias)
    service = _service(rig, monkeypatch, lambda: KEY)
    for revision in (2, 3):
        _wal_change(rig, f'WAL row at revision {revision}')
        state = _run_once(service)
        assert state['phase'] == 'idle' and state['revision'] == revision
    handle = win32file.CreateFile(str(database), win32con.GENERIC_READ, 0, None, win32con.OPEN_EXISTING, 0, None)
    try:
        _wal_change(rig, 'WAL row at revision 4')
        state = _run_once(service)
        assert state['phase'] == 'idle' and state['revision'] == 4 and state['error'] is None
        assert state['retention'] == {'removed_generations': [], 'deferred_generations': [first.name]}
        assert first.exists() and get_current_snapshot(rig.account)['revision'] == 4
    finally:
        handle.Close()
    state = _run_once(service)
    assert state['phase'] == 'unchanged' and state['revision'] == 4
    assert state['retention'] == {'removed_generations': [first.name], 'deferred_generations': []}
    assert not first.exists() and readonly_snapshot_file(alias.stat())


def test_storage_during_persist_counts_only_settled_snapshot_directories(rig, monkeypatch):
    first = _seed(rig)
    monkeypatch.setattr(snapshot_refresh, 'SNAPSHOT_REFRESH', _service(rig, monkeypatch, lambda: KEY))
    retained = snapshot_refresh._retained_bytes(rig.generations)
    _wal_change(rig, 'settings while manifest is still staged')
    rename = Path.rename
    observed = []

    def inventory_before_move(path, target):
        if path.name == ACCOUNT and path.parent.parent.name.startswith('.snapshot-'):
            with ThreadPoolExecutor(1) as reader:
                summary = reader.submit(storage_summary, ACCOUNT).result(timeout=5)
                observed.append(reader.submit(snapshot_refresh._retained_bytes, rig.generations).result(timeout=5))
            row, = summary['snapshot_history']
            assert row['id'] == Path(first['generation_path']).name and row['active']
            category = next(item for item in summary['categories'] if item['id'] == 'snapshots')
            assert category['bytes'] == retained
        return rename(path, target)

    monkeypatch.setattr(Path, 'rename', inventory_before_move)
    result = build_verified_snapshot(rig.source, KEY.hex(), rig.generations, previous=first)
    assert observed == [retained]
    assert snapshot_refresh._retained_bytes(rig.generations) > retained
    current, standalone = storage_summary(ACCOUNT)['snapshot_history']
    assert current['active'] and standalone['untracked']
    assert standalone['id'] == Path(result['generation_path']).name


def test_storage_summary_includes_active_snapshot_during_archive_after_publish(rig, monkeypatch):
    from wechat_decrypt_tool.snapshot_registry import is_snapshot_generation_in_flight
    from wechat_decrypt_tool.snapshot_retention import reclaim_untracked_snapshots

    first = _seed(rig)
    service = _service(rig, monkeypatch, lambda: KEY)
    monkeypatch.setattr(snapshot_refresh, 'SNAPSHOT_REFRESH', service)
    _wal_change(rig, 'published message observed during archive')

    observed: list[dict] = []
    original_archive = service._archive

    def inspect_during_archive(state, account_dir, generation, *, background=False):
        assert not is_snapshot_generation_in_flight(generation)
        with ThreadPoolExecutor(1) as reader:
            summary = reader.submit(storage_summary, ACCOUNT).result(timeout=5)
            reclaim = reader.submit(reclaim_untracked_snapshots, account_dir).result(timeout=5)
        observed.append({
            'generation': generation.name,
            'summary': summary,
            'retained_bytes': snapshot_refresh._retained_bytes(rig.generations),
            'reclaim': reclaim,
        })
        return original_archive(state, account_dir, generation, background=background)

    monkeypatch.setattr(service, '_archive', inspect_during_archive)
    final_state = _run_once(service)
    assert final_state['phase'] == 'idle' and final_state['revision'] == 2
    assert len(observed) == 1

    captured = observed[0]
    new_gen = captured['generation']
    assert new_gen != Path(first['generation_path']).name
    summary = captured['summary']
    history_by_id = {row['id']: row for row in summary['snapshot_history']}
    assert new_gen in history_by_id
    assert history_by_id[new_gen]['active'] is True
    assert history_by_id[new_gen]['untracked'] is False
    assert history_by_id[new_gen]['bytes'] > 0
    assert history_by_id[Path(first['generation_path']).name]['active'] is False

    snapshot_category = next(item for item in summary['categories'] if item['id'] == 'snapshots')
    assert snapshot_category['bytes'] == captured['retained_bytes']
    assert summary['total_bytes'] >= snapshot_category['bytes']
    assert captured['reclaim']['removed_generations'] == []
    assert (rig.generations / new_gen).is_dir()


def test_continuous_refresh_storage_summary_includes_active_snapshot_on_notify_and_background_archive(rig, monkeypatch):
    from wechat_decrypt_tool.snapshot_registry import is_snapshot_generation_in_flight

    first = _seed(rig)
    service = _service(rig, monkeypatch, lambda: KEY)
    monkeypatch.setattr(snapshot_refresh, 'SNAPSHOT_REFRESH', service)
    _wal_change(rig, 'continuous mode published message')

    notify_observed: list[dict] = []
    bg_archive_observed: list[dict] = []
    archive_done = threading.Event()
    original_notify = snapshot_refresh.notify_snapshot_change
    original_archive = service._archive

    def inspect_on_notify(account_name):
        current = get_current_snapshot(rig.account)
        if current is not None and current['revision'] == 2 and not notify_observed:
            gen_name = Path(current['generation_path']).name
            assert not is_snapshot_generation_in_flight(rig.generations / gen_name)
            with ThreadPoolExecutor(1) as reader:
                summary = reader.submit(storage_summary, ACCOUNT).result(timeout=5)
            notify_observed.append({'generation': gen_name, 'summary': summary})
        return original_notify(account_name)

    def inspect_during_bg_archive(state, account_dir, generation, *, background=False):
        if background and generation.name != Path(first['generation_path']).name:
            assert not is_snapshot_generation_in_flight(generation)
            with ThreadPoolExecutor(1) as reader:
                summary = reader.submit(storage_summary, ACCOUNT).result(timeout=5)
            bg_archive_observed.append({'generation': generation.name, 'summary': summary})
        result = original_archive(state, account_dir, generation, background=background)
        if background and generation.name != Path(first['generation_path']).name:
            archive_done.set()
        return result

    monkeypatch.setattr(snapshot_refresh, 'notify_snapshot_change', inspect_on_notify)
    monkeypatch.setattr(service, '_archive', inspect_during_bg_archive)
    try:
        service.start(ACCOUNT, interval_seconds=30)
        assert archive_done.wait(timeout=15), 'background archive for continuous refresh did not complete'
    finally:
        service.shutdown()

    assert len(notify_observed) == 1
    assert len(bg_archive_observed) == 1
    for captured in (notify_observed[0], bg_archive_observed[0]):
        gen_name = captured['generation']
        by_id = {row['id']: row for row in captured['summary']['snapshot_history']}
        assert gen_name in by_id
        assert by_id[gen_name]['active'] is True
        assert by_id[gen_name]['untracked'] is False
        assert by_id[gen_name]['bytes'] > 0
    require_account_idle(rig.account)


def test_failed_build_cleanup_releases_inventory_reservations(rig, monkeypatch):
    first = _seed(rig)
    monkeypatch.setattr(snapshot_refresh, 'SNAPSHOT_REFRESH', _service(rig, monkeypatch, lambda: KEY))
    _wal_change(rig, 'unpublished after cleanup failed')

    def blocked(path, parent):
        raise PermissionError('fixture staging directory still in use')

    monkeypatch.setattr(independent_snapshot, '_remove_owned_directory', blocked)
    with pytest.raises(SnapshotBuildError, match='cleanup failed: fixture staging') as failure:
        build_verified_snapshot(rig.source, KEY.hex(), rig.generations, previous=first)
    assert failure.value.stage == 'cleanup'
    summary = storage_summary(ACCOUNT)
    current, standalone = summary['snapshot_history']
    assert current['id'] == Path(first['generation_path']).name and current['active'] and standalone['untracked']
    category = next(item for item in summary['categories'] if item['id'] == 'snapshots')
    assert category['bytes'] == snapshot_refresh._retained_bytes(rig.generations)
    assert category['bytes'] > current['bytes'] + standalone['bytes']


def test_worker_measures_storage_once_after_publication_and_retirement(rig, monkeypatch):
    _seed(rig)
    service = _service(rig, monkeypatch, lambda: KEY)
    measure = snapshot_refresh._retained_bytes
    scans = []

    def inventory(parent):
        revision = get_current_snapshot(rig.account)['revision']
        scans.append((revision, len(list(parent.glob('generation-*')))))
        return measure(parent)

    monkeypatch.setattr(snapshot_refresh, '_retained_bytes', inventory)
    for revision in (2, 3, 4):
        _wal_change(rig, f'WAL row at revision {revision}')
        state = _run_once(service)
        assert state['phase'] == 'idle' and state['revision'] == revision
        assert state['retained_bytes'] == measure(rig.generations)
    assert scans == [(2, 2), (3, 3), (4, 3)]


def test_storage_error_after_publish_is_not_an_unchanged_or_successful_check(rig, monkeypatch):
    _seed(rig)
    service = _service(rig, monkeypatch, lambda: KEY)
    _wal_change(rig, 'committed before the storage scan')

    def inaccessible(parent):
        raise PermissionError('cannot measure the retained files')

    with monkeypatch.context() as blocked:
        blocked.setattr(snapshot_refresh, '_retained_bytes', inaccessible)
        state = _run_once(service)
    assert state['phase'] == 'failed' and state['error']['stage'] == 'retention'
    assert state['revision'] == get_current_snapshot(rig.account)['revision'] == 2
    assert state['retained_bytes'] is None
    assert 'cannot measure' in state['error']['message']
    recovered = _run_once(service)
    assert recovered['phase'] == 'unchanged' and recovered['revision'] == 2
    assert recovered['retained_bytes'] == snapshot_refresh._retained_bytes(rig.generations)


def test_ntfs_hard_link_does_not_reserve_space_for_an_independent_copy(rig, tmp_path, monkeypatch):
    _require_local_ntfs(tmp_path)
    base = _seed(rig)
    wal = _wal_change(rig, 'new WAL row')
    changed_bytes = 2 * (wal.stat().st_size + rig.paths['message_0.db'].stat().st_size)
    monkeypatch.setattr(independent_snapshot.shutil, 'disk_usage', lambda _: SimpleNamespace(free=changed_bytes))
    latest = build_verified_snapshot(rig.source, KEY.hex(), rig.generations, previous=base)
    assert latest['db_diagnostics']['session.db']['reuse_method'] == 'hard_link'


@pytest.mark.parametrize('link_error', [errno.EXDEV, errno.EACCES])
def test_ntfs_copy_only_for_known_link_limit(rig, tmp_path, monkeypatch, link_error):
    _require_local_ntfs(tmp_path)
    base = _seed(rig)
    first = Path(base['account_path']) / 'session.db'
    _wal_change(rig, 'new WAL row')
    original_link = os.link

    def fail_database_link(source, target):
        if target.suffix == '.db':
            raise OSError(link_error, os.strerror(link_error), str(target))
        return original_link(source, target)

    monkeypatch.setattr(independent_snapshot.os, 'link', fail_database_link)
    if link_error == errno.EACCES:
        with pytest.raises(SnapshotBuildError, match='Permission denied') as error:
            build_verified_snapshot(rig.source, KEY.hex(), rig.generations, previous=base)
        assert error.value.stage == 'reuse'
        assert list(rig.generations.iterdir()) == [Path(base['generation_path'])]
        assert get_current_snapshot(rig.account)['revision'] == 1
        return
    latest = build_verified_snapshot(rig.source, KEY.hex(), rig.generations, previous=base)
    live = Path(latest['account_path']) / 'session.db'
    assert not live.samefile(first)
    assert live.read_bytes() == first.read_bytes()
    with live.open('rb') as stream:
        assert readonly_snapshot_file(os.fstat(stream.fileno()))
    assert latest['db_diagnostics']['session.db']['reuse_method'] == 'independent_copy'
    assert 'Hard link unavailable' in latest['db_diagnostics']['session.db']['reuse_reason']


def test_ntfs_private_predecessor_is_copied_and_only_new_file_sealed(rig, tmp_path):
    _require_local_ntfs(tmp_path)
    base = _seed(rig)
    first = Path(base['account_path']) / 'session.db'
    first.chmod(stat.S_IREAD | stat.S_IWRITE)
    _wal_change(rig, 'new WAL row')
    latest = build_verified_snapshot(rig.source, KEY.hex(), rig.generations, previous=base)
    live = Path(latest['account_path']) / 'session.db'
    assert not live.samefile(first)
    assert latest['db_diagnostics']['session.db']['reuse_reason'] == 'Previous database was not sealed read-only'
    with first.open('r+b'), live.open('rb') as stream:
        assert readonly_snapshot_file(os.fstat(stream.fileno()))


def test_ntfs_refuses_shared_database_after_protection_is_removed(rig, tmp_path):
    _require_local_ntfs(tmp_path)
    base = _seed(rig)
    _wal_change(rig, 'new WAL row')
    latest = build_verified_snapshot(rig.source, KEY.hex(), rig.generations, previous=base)
    live = Path(latest['account_path']) / 'session.db'
    live.chmod(stat.S_IREAD | stat.S_IWRITE)
    try:
        with pytest.raises(SnapshotRegistryError, match='not protected'):
            publish_snapshot(rig.account, latest)
        with pytest.raises(SnapshotBuildError, match='shared without read-only protection'):
            build_verified_snapshot(rig.source, KEY.hex(), rig.generations, previous=base)
    finally:
        live.chmod(stat.S_IREAD)


@pytest.mark.parametrize('changed', [False, True])
def test_refresh_rejects_damaged_previous_output_without_publish(rig, changed, monkeypatch):
    base = _seed(rig)
    monkeypatch.setattr(independent_snapshot, '_PARALLEL_VERIFY_MIN_BYTES', 1)
    pointer, verified = read_current_snapshot(rig.account)
    previous_file = Path(base['account_path']) / 'session.db'
    corrupted = bytearray(previous_file.read_bytes())
    corrupted[-1] ^= 1
    if os.name == 'nt':
        assert previous_file.stat().st_nlink == 1
        previous_file.chmod(stat.S_IREAD | stat.S_IWRITE)
    previous_file.write_bytes(corrupted)
    if changed:
        _wal_change(rig, 'needs a new generation')
    with pytest.raises(SnapshotBuildError, match='failed content verification') as exc:
        build_verified_snapshot(rig.source, KEY.hex(), rig.generations, previous=verified)
    assert exc.value.stage == 'reuse'
    assert get_current_snapshot(rig.account) == pointer
    assert len(list(rig.generations.iterdir())) == 1


def test_snapshot_diagnostics_keep_status_not_the_source_identity(rig, caplog):
    caplog.set_level('INFO', logger='wechat_decrypt_tool.wechat_decrypt')
    _seed(rig)
    lines = [r.getMessage() for r in caplog.records if r.name == 'wechat_decrypt_tool.wechat_decrypt']
    assert any('[decrypt.scan] databases_found' in line for line in lines)
    assert any('[decrypt.diagnostic]' in line and '"success": true' in line for line in lines)
    assert all(ACCOUNT not in line and rig.source.parent.parent.name not in line for line in lines)
    assert not any('hmac_prefix' in line or 'salt_sha256' in line for line in lines)


def test_multiblock_verification_preserves_headers_prefix_and_last_short_read(tmp_path):
    data = b'A' * PAGE + b'B' * (2 * 1024 * 1024) + b'end'
    expected = {'size': len(data), 'sha256': hashlib.sha256(data).hexdigest()}
    database = tmp_path / 'test.db'
    database.write_bytes(data)
    headers = {}
    observed = independent_snapshot._file_fingerprint(database, headers=headers)
    assert headers == {database: data[:PAGE]}
    assert {key: observed[key] for key in expected} == expected
    copy = tmp_path / 'copy.db'
    independent_snapshot._verify_previous_database(database, expected, copy)
    assert copy.read_bytes() == data

    wal = tmp_path / 'test.db-wal'
    wal.write_bytes(data + b'uncommitted')
    with wal.open('rb') as pinned:
        observed = independent_snapshot._stream_fingerprint(wal, pinned, len(data))
        assert {key: observed[key] for key in expected} == expected
        assert pinned.read() == b'uncommitted'
        independent_snapshot._copy_pinned_file(pinned, len(data), tmp_path / 'committed.wal')
        assert (tmp_path / 'committed.wal').read_bytes() == data
        with pytest.raises(SnapshotBuildError, match='truncated'):
            independent_snapshot._stream_fingerprint(wal, pinned, wal.stat().st_size + 1)


@pytest.mark.parametrize('offset', [0, 2 * 1024 * 1024 - 1, 4 * 1024 * 1024, -1])
def test_warm_hash_reads_every_byte_and_keeps_standard_sha256(tmp_path, monkeypatch, offset):
    monkeypatch.setattr(independent_snapshot, '_PREFIX_MIN_BYTES', 1)
    monkeypatch.setattr(independent_snapshot, '_HASH_RANGE', 1024 * 1024)
    database = tmp_path / 'test.db'
    data = bytearray(os.urandom(6 * 1024 * 1024 + 7))
    database.write_bytes(data)
    before = database.stat()
    prefixes = {}
    for change in (False, False, True, False):
        if change:
            data[offset] ^= 1
            database.write_bytes(data)
            os.utime(database, ns=(before.st_atime_ns, before.st_mtime_ns))
        headers = {}
        expected = hashlib.sha256(data).hexdigest()
        fingerprint = independent_snapshot._file_fingerprint(database, headers=headers, prefixes=prefixes)
        assert database in prefixes and fingerprint['sha256'] == expected
        assert headers[database] == data[:PAGE]
        with database.open('rb') as stream:
            pinned = independent_snapshot._stream_fingerprint(database, stream, len(data), prefixes=prefixes)
            assert pinned == fingerprint and stream.tell() == len(data)


def test_warm_verification_excludes_wal_and_rejects_source_drift(rig, monkeypatch):
    monkeypatch.setattr(independent_snapshot, '_PREFIX_MIN_BYTES', 1)
    verification = independent_snapshot.SnapshotVerification()
    base = _seed(rig)
    pointer = get_current_snapshot(rig.account)
    assert build_verified_snapshot(rig.source, KEY.hex(), rig.generations, previous=base, verification=verification) is None
    wal = _wal_change(rig, 'first commit')
    session = rig.paths['session.db']
    before = session.stat()
    copy = independent_snapshot.shutil.copyfile

    def change_after_copy(source, destination):
        result = copy(source, destination)
        if source == wal:
            data = bytearray(session.read_bytes())
            data[-1] ^= 1
            session.write_bytes(data)
            os.utime(session, ns=(before.st_atime_ns, before.st_mtime_ns))
        return result

    monkeypatch.setattr(independent_snapshot.shutil, 'copyfile', change_after_copy)
    with pytest.raises(SnapshotBuildError, match='changed during capture') as exc:
        build_verified_snapshot(rig.source, KEY.hex(), rig.generations, previous=base, verification=verification)
    assert exc.value.stage == 'source_changed'
    assert session in verification.prefixes and wal not in verification.prefixes
    assert get_current_snapshot(rig.account) == pointer
    assert list(rig.generations.iterdir()) == [Path(base['generation_path'])]


def test_warm_hash_updates_partial_and_new_ranges_and_rejects_short_reads(tmp_path, monkeypatch):
    monkeypatch.setattr(independent_snapshot, '_PREFIX_MIN_BYTES', 1)
    monkeypatch.setattr(independent_snapshot, '_HASH_RANGE', PAGE)
    path = tmp_path / 'resized.db'
    data = os.urandom(6 * PAGE)
    prefixes = {}
    for size in (PAGE * 4, PAGE * 4 - 1, len(data), PAGE * 2):
        path.write_bytes(data[:size])
        with path.open('rb') as stream:
            got = independent_snapshot._stream_fingerprint(path, stream, size, prefixes=prefixes)
            assert got['sha256'] == hashlib.sha256(data[:size]).hexdigest()
            with pytest.raises(SnapshotBuildError, match='truncated'):
                independent_snapshot._stream_fingerprint(path, stream, size + 1, prefixes=prefixes)


def test_warm_hash_detects_replaced_range_reader_and_still_checks_reused_output(tmp_path, monkeypatch):
    monkeypatch.setattr(independent_snapshot, '_PREFIX_MIN_BYTES', 1)
    monkeypatch.setattr(independent_snapshot, '_HASH_RANGE', PAGE)
    data = b'x' * (PAGE * 5)
    path = tmp_path / 'materialized.db'
    path.write_bytes(data)
    expected = {'size': len(data), 'sha256': hashlib.sha256(data).hexdigest()}
    prefixes = {}
    independent_snapshot._verify_previous_database(path, expected, prefixes=prefixes)
    other = tmp_path / 'different.db'
    other.write_bytes(data)
    with monkeypatch.context() as replaced:
        replaced.setattr(independent_snapshot, 'open', lambda *args: other.open('rb'), raising=False)
        with pytest.raises(SnapshotBuildError, match='identity changed'):
            independent_snapshot._verify_previous_database(path, expected, prefixes=prefixes)
    path.write_bytes(b'y' + data[1:])
    with pytest.raises(SnapshotBuildError, match='failed content verification'):
        independent_snapshot._verify_previous_database(path, expected, prefixes=prefixes)


def test_verified_header_tags_are_bound_to_the_observed_page_and_pruned(rig):
    verification = independent_snapshot.SnapshotVerification()
    path = rig.paths['session.db']
    header = path.read_bytes()[:PAGE]
    verification.authenticate(path, KEY, header)
    with pytest.raises(SnapshotBuildError, match='incomplete header'):
        verification.authenticate(path, KEY, header[:-1])
    with pytest.raises(SnapshotBuildError, match='did not authenticate'):
        verification.authenticate(path, KEY, header[:-1] + bytes([header[-1] ^ 1]))
    verification.prefixes.update({path: [], Path(path.name): []})
    verification.keep_sources({rig.paths['message_0.db']})
    assert not verification._authenticated and not verification.prefixes


def test_sparse_fixture_wal_replays_only_changed_pages_and_the_commit_frame():
    from wechat_decrypt_tool.sqlite_wal import merge_wal_snapshot

    base = [bytes([i]) * PAGE for i in range(4)]
    pages = [base[0], b'x' * PAGE, base[2], base[3]]
    wal = _committed_wal(pages, base_pages=base)
    replay, info = merge_wal_snapshot(b''.join(base), wal, PAGE)
    assert info['committed_frames'] == 2
    assert replay == b''.join(pages)


def test_successful_header_receipt_does_not_survive_a_failed_read(rig, tmp_path):
    reader = wechat_decrypt.WeChatDatabaseDecryptor(KEY.hex())
    path = rig.paths['session.db']
    output = tmp_path / 'copy.db'
    assert reader.decrypt_database(path, output)
    assert reader.authenticated_header_tag is not None
    path.write_bytes(path.read_bytes()[:-1])
    assert not reader.decrypt_database(path, output)
    assert reader.authenticated_header_tag is None


def test_rebuilt_header_receipt_uses_the_base_page_not_the_wal_or_manifest(rig, monkeypatch):
    base = _seed(rig)
    verification = independent_snapshot.SnapshotVerification()
    message = rig.paths['message_0.db']
    updated = bytearray(_plain('committed row'))
    updated[60:64] = (2).to_bytes(4, 'big')  # Different user_version on WAL page one.
    pages = _pages(bytes(updated), rig.salts[message.name])
    assert pages[0] != message.read_bytes()[:PAGE]
    message.with_name(message.name + '-wal').write_bytes(_committed_wal(pages))
    latest = build_verified_snapshot(rig.source, KEY.hex(), rig.generations, previous=base, verification=verification)
    assert _read(latest, message.name) == 'committed row'
    assert 'authenticated_header_tag' not in json.dumps(latest)
    with monkeypatch.context() as patch:
        patch.setattr(independent_snapshot, '_resolve_page1_key_material',
                      lambda *_: pytest.fail('Repeated authentication of an identical verified base page'))
        assert build_verified_snapshot(rig.source, KEY.hex(), rig.generations, previous=latest,
                                       verification=verification) is None
    with pytest.raises(SnapshotBuildError, match='did not authenticate'):
        build_verified_snapshot(rig.source, WRONG_KEY.hex(), rig.generations, previous=latest, verification=verification)


@pytest.mark.parametrize('outcome', ['success', 'stop', 'corrupt', 'fingerprint_error', 'over_budget'])
def test_continuous_mixed_rebuild_joins_workers_before_staging_cleanup(rig, monkeypatch, outcome):
    base = _seed(rig)
    verification = independent_snapshot.SnapshotVerification()
    wal = _wal_change(rig, 'changed message')
    session = rig.paths['session.db']
    session.write_bytes(b''.join(_pages(_plain('changed session'), rig.salts[session.name])))
    if outcome == 'corrupt':
        session.write_bytes(session.read_bytes()[:-1])
    if outcome == 'fingerprint_error':
        fingerprint = independent_snapshot._file_fingerprint

        def fail_output(path, **kwargs):
            if path.name == session.name and path.parent.name == ACCOUNT:
                raise PermissionError('cannot fingerprint session.db')
            return fingerprint(path, **kwargs)

        monkeypatch.setattr(independent_snapshot, '_file_fingerprint', fail_output)
    if outcome == 'over_budget':
        monkeypatch.setattr(independent_snapshot, '_PARALLEL_BUILD_MAX_BYTES',
                            sum(path.stat().st_size for path in rig.paths.values()) + wal.stat().st_size - 1)
    both = threading.Barrier(2, timeout=5)
    stopped = threading.Event()
    original = wechat_decrypt.WeChatDatabaseDecryptor.decrypt_database
    workers, finished = {}, set()
    owner = threading.get_ident()

    def observe(self, source, destination):
        name = Path(source).name
        workers[name] = self
        if outcome == 'over_budget':
            assert threading.get_ident() == owner
        else:
            both.wait()
        if outcome == 'stop':
            stopped.set()
        ok = original(self, source, destination)
        finished.add(name)
        return ok

    cleanup = independent_snapshot._remove_owned_directory

    def after_join(*args):
        assert finished == set(rig.paths)
        return cleanup(*args)

    monkeypatch.setattr(wechat_decrypt.WeChatDatabaseDecryptor, 'decrypt_database', observe)
    monkeypatch.setattr(independent_snapshot, '_remove_owned_directory', after_join)
    args = dict(previous=base, verification=verification, stopped=stopped.is_set)
    if outcome in ('corrupt', 'fingerprint_error'):
        with pytest.raises(SnapshotBuildError, match='session.db') as exc:
            build_verified_snapshot(rig.source, KEY.hex(), rig.generations, **args)
        assert exc.value.stage == 'decrypt'
        assert exc.value.diagnostics['message_0.db']['success']
        assert exc.value.diagnostics['session.db']['success'] == (outcome == 'fingerprint_error')
        assert session not in verification._authenticated
    else:
        latest = build_verified_snapshot(rig.source, KEY.hex(), rig.generations, **args)
        if outcome == 'stop':
            assert latest is None
        else:
            assert _read(latest, 'message_0.db') == 'changed message'
            assert _read(latest, 'session.db') == 'changed session'
            assert list(latest['db_diagnostics']) == ['message_0.db', 'session.db']
    assert len(set(workers.values())) == (1 if outcome == 'over_budget' else 2)
    assert get_current_snapshot(rig.account)['revision'] == 1
    if outcome in ('corrupt', 'stop', 'fingerprint_error'):
        assert list(rig.generations.iterdir()) == [Path(base['generation_path'])]


def test_continuous_refresh_reuses_only_matching_authentication_and_forgets_it_on_stop(rig, monkeypatch):
    _seed(rig)
    key = KEY
    service = _service(rig, monkeypatch, lambda: key)
    authenticate = independent_snapshot._resolve_page1_key_material
    checks = []

    def counted(key_bytes, page):
        checks.append(len(page))
        return authenticate(key_bytes, page)

    def wait_for(request):
        return _wait_status(service, lambda state: state['phase'] == 'waiting'
                            and state['completed_request_id'] == request['request_id'])

    monkeypatch.setattr(independent_snapshot, '_resolve_page1_key_material', counted)
    try:
        assert wait_for(service.start(ACCOUNT))['revision'] == 1
        assert checks == [PAGE, PAGE]
        _wal_change(rig, 'new data')
        assert wait_for(service.once(ACCOUNT))['revision'] == 2
        assert wait_for(service.once(ACCOUNT))['revision'] == 2
        assert checks == [PAGE, PAGE]
        service.stop_and_join(ACCOUNT)
        assert wait_for(service.start(ACCOUNT))['revision'] == 2
        assert checks == [PAGE] * 4
        key = WRONG_KEY
        failed = wait_for(service.once(ACCOUNT))
        assert failed['phase'] == 'failed' and failed['error']['stage'] == 'decrypt'
        assert len(checks) == 5 and get_current_snapshot(rig.account)['revision'] == 2
    finally:
        service.stop_and_join(ACCOUNT)


def test_large_refresh_checks_distinct_sources_and_predecessors_concurrently(rig, monkeypatch):
    base = _seed(rig)
    monkeypatch.setattr(independent_snapshot, '_PARALLEL_VERIFY_MIN_BYTES', 1)
    source_readers = threading.Barrier(2, timeout=3)
    predecessor_readers = threading.Barrier(2, timeout=3)
    fingerprint = independent_snapshot._file_fingerprint
    verify_previous = independent_snapshot._verify_previous_database

    def read_source(path, **kwargs):
        assert path in rig.paths.values()
        source_readers.wait()
        return fingerprint(path, **kwargs)

    def read_previous(path, expected, destination=None, **kwargs):
        assert destination is None
        predecessor_readers.wait()
        return verify_previous(path, expected, **kwargs)

    monkeypatch.setattr(independent_snapshot, '_file_fingerprint', read_source)
    monkeypatch.setattr(independent_snapshot, '_verify_previous_database', read_previous)
    rig.decrypts.clear()
    assert build_verified_snapshot(rig.source, KEY.hex(), rig.generations, previous=base) is None
    assert rig.decrypts == []
    assert get_current_snapshot(rig.account)['revision'] == 1


@pytest.mark.parametrize('link_error', [errno.EMLINK, errno.EACCES, None, 'stop'],
                         ids=['link_limit', 'access_denied', 'source_changed', 'cancelled'])
def test_ntfs_large_refresh_waits_for_link_checks_before_copy_or_cleanup(rig, tmp_path, monkeypatch, link_error):
    _require_local_ntfs(tmp_path)
    general = rig.source / 'general.db'
    general.write_bytes(b''.join(_pages(_plain('unchanged general'), b'\x31' * 16)))
    base = _seed(rig)
    _wal_change(rig, 'changed message')
    monkeypatch.setattr(independent_snapshot, '_PARALLEL_VERIFY_MIN_BYTES', 1)
    attempts = threading.Barrier(2, timeout=3)
    overlaps_final_read = threading.Barrier(2, timeout=3)
    owner = threading.get_ident()
    copies = []
    session_finished = threading.Event()
    source_closed = threading.Event()
    joining_reuse = threading.Event()
    stopped = threading.Event()
    real_verify = independent_snapshot._verify_previous_database
    real_cleanup = independent_snapshot._remove_owned_directory
    real_manifest = independent_snapshot._source_manifest_locked
    real_capture = independent_snapshot._capture_scope
    manifest_reads = 0
    link = os.link

    class ObservedPool(independent_snapshot.ThreadPoolExecutor):
        def shutdown(self, wait=True, *, cancel_futures=False):
            if self._thread_name_prefix == 'snapshot-reuse':
                joining_reuse.set()
            super().shutdown(wait, cancel_futures=cancel_futures)

    @contextmanager
    def capture(*args):
        try:
            with real_capture(*args) as pinned:
                yield pinned
        finally:
            source_closed.set()

    def read_manifest(*args, **kwargs):
        nonlocal manifest_reads
        manifest_reads += 1
        if manifest_reads == 2:
            overlaps_final_read.wait()
            if link_error is None:
                _wal_change(rig, 'new source mutation during final verification')
        manifest = real_manifest(*args, **kwargs)
        if manifest_reads == 2 and link_error == 'stop':
            stopped.set()
        return manifest

    def verify(path, fingerprint, destination=None, *, try_link=False, **kwargs):
        if try_link:
            attempts.wait()
            if path.name == 'session.db':
                overlaps_final_read.wait()
                assert source_closed.wait(3), 'Source pins must not wait on output readers'
                if link_error != errno.EMLINK:
                    assert joining_reuse.wait(3), 'Abandoned builds must join running predecessor readers'
        else:
            assert threading.get_ident() == owner
            copies.append(path.name)
        result = real_verify(path, fingerprint, destination, try_link=try_link, **kwargs)
        if try_link and path.name == 'session.db':
            session_finished.set()
        return result

    def link_except_general(source, target):
        if target.name == general.name and link_error in (errno.EMLINK, errno.EACCES):
            raise OSError(link_error, os.strerror(link_error), str(target))
        return link(source, target)

    def cleanup(path, parent):
        assert session_finished.is_set(), 'Staging cleanup must wait for sibling link verification'
        return real_cleanup(path, parent)

    monkeypatch.setattr(independent_snapshot, 'ThreadPoolExecutor', ObservedPool)
    monkeypatch.setattr(independent_snapshot, '_capture_scope', capture)
    monkeypatch.setattr(independent_snapshot, '_verify_previous_database', verify)
    monkeypatch.setattr(independent_snapshot, '_remove_owned_directory', cleanup)
    monkeypatch.setattr(independent_snapshot, '_source_manifest_locked', read_manifest)
    monkeypatch.setattr(independent_snapshot.os, 'link', link_except_general)
    if link_error != errno.EMLINK:
        if link_error == 'stop':
            assert build_verified_snapshot(rig.source, KEY.hex(), rig.generations, previous=base,
                                           stopped=stopped.is_set) is None
        else:
            stage, message = (('source_changed', 'Source inventory, metadata or content changed') if link_error is None
                              else ('reuse', 'Permission denied'))
            with pytest.raises(SnapshotBuildError, match=message) as exc:
                build_verified_snapshot(rig.source, KEY.hex(), rig.generations, previous=base)
            assert exc.value.stage == stage
        assert copies == []
        assert list(rig.generations.iterdir()) == [Path(base['generation_path'])]
        prior = Path(base['account_path']) / 'session.db'
        assert prior.stat().st_nlink == 1
        with prior.open('rb') as stream:
            assert readonly_snapshot_file(os.fstat(stream.fileno()))
        assert get_current_snapshot(rig.account)['revision'] == 1
        return
    latest = build_verified_snapshot(rig.source, KEY.hex(), rig.generations, previous=base)
    assert copies == ['general.db']
    assert latest['db_diagnostics']['session.db']['reuse_method'] == 'hard_link'
    assert latest['db_diagnostics']['general.db']['reuse_method'] == 'independent_copy'
    assert _read(latest, 'general.db') == 'unchanged general'
    assert _read(latest, 'message_0.db') == 'changed message'


@pytest.mark.parametrize('suffix', ['.db-wal~RF6b4afec.TMP', '.db', '.db-wal', '.db-journal'])
def test_inventory_only_reopens_tracked_files_after_enumeration(tmp_path, monkeypatch, suffix):
    target = tmp_path / ('message_0' + suffix)
    target.write_bytes(b'transient')
    stable = tmp_path / 'stable.db'
    stable.write_bytes(b'stable')
    lstat = Path.lstat

    def withdraw_before_lookup(path):
        if path == target:
            target.unlink()
        return lstat(path)

    monkeypatch.setattr(Path, 'lstat', withdraw_before_lookup)
    if suffix.endswith('.TMP'):
        assert independent_snapshot._source_inventory(tmp_path) == ['stable.db']
    else:
        with pytest.raises(FileNotFoundError):
            independent_snapshot._source_inventory(tmp_path)


@pytest.mark.skipif(os.name != 'nt', reason='Windows directory entry metadata')
def test_replacefile_scratch_entry_can_disappear_but_link_checks_still_apply(tmp_path, monkeypatch):
    target = tmp_path / 'message_0.db-wal~RF6b4afec.TMP'
    target.write_bytes(b'transient')
    (tmp_path / 'message_0.db').write_bytes(b'stable')
    with os.scandir(tmp_path) as entries:
        captured = list(entries)
    target.unlink()

    @contextmanager
    def inventory(directory):
        assert directory == tmp_path
        yield iter(captured)

    monkeypatch.setattr(independent_snapshot.os, 'scandir', inventory)
    assert independent_snapshot._source_inventory(tmp_path) == ['message_0.db']
    reparse = SimpleNamespace(st_mode=stat.S_IFREG, st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT)
    captured.append(SimpleNamespace(name='other.tmp', path=str(tmp_path / 'other.tmp'),
                                    stat=lambda *, follow_symlinks: reparse))
    with pytest.raises(SnapshotBuildError, match='Linked paths are not accepted'):
        independent_snapshot._source_inventory(tmp_path)


def test_source_case_collision_rejected_before_pinning(rig, monkeypatch):
    path = rig.paths['message_0.db']
    alias = path.with_name(path.name.upper())
    if not alias.exists():  # Case-sensitive test volume.
        alias.write_bytes(path.read_bytes())

    # Simulate the directory entries from case-sensitive NTFS without changing host settings.
    scan = os.scandir

    @contextmanager
    def inventory(directory):
        with scan(directory) as entries:
            result = list(entries)
        if directory == path.parent and not any(entry.name == alias.name for entry in result):
            result.append(SimpleNamespace(name=alias.name, path=str(alias)))
        yield result

    def unexpected_capture(*args):
        pytest.fail('The collision must be rejected before any capture handles open')

    monkeypatch.setattr(independent_snapshot.os, 'scandir', inventory)
    monkeypatch.setattr(independent_snapshot, '_capture_scope', unexpected_capture)
    with pytest.raises(SnapshotBuildError, match='colliding case-insensitive paths') as exc:
        build_verified_snapshot(rig.source, KEY.hex(), rig.generations)
    assert exc.value.stage == 'validation'


def test_legacy_generation_has_no_output_reuse_proof(rig):
    base = _seed(rig)
    base.pop('output_fingerprint_version')
    for row in base['db_diagnostics'].values():
        row.pop('output_fingerprint')
    (Path(base['generation_path']) / 'manifest.json').write_text(json.dumps(base), encoding='utf-8')
    _, base = read_current_snapshot(rig.account)
    rig.decrypts.clear()
    result = build_verified_snapshot(rig.source, KEY.hex(), rig.generations, previous=base)
    assert rig.decrypts == ['message_0.db', 'session.db']
    assert all('output_fingerprint' in row for row in result['db_diagnostics'].values())


def test_same_size_timestamp_miss_still_decrypts_changed_bytes(rig):
    _seed(rig)
    _, base = read_current_snapshot(rig.account)
    path = rig.paths['session.db']
    before = path.stat()
    path.write_bytes(b''.join(_pages(_plain('different session value'), rig.salts[path.name])))
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
    assert path.stat().st_size == before.st_size
    assert path.stat().st_mtime_ns == before.st_mtime_ns
    rig.decrypts.clear()
    result = build_verified_snapshot(rig.source, KEY.hex(), rig.generations, previous=base)
    assert rig.decrypts == ['session.db']
    assert _read(result, 'session.db') == 'different session value'


def test_source_drift_during_copy_cleans_staging_and_keeps_pointer(rig, monkeypatch):
    _seed(rig)
    pointer, base = read_current_snapshot(rig.account)
    _wal_change(rig, 'requires capture')
    original_copy = independent_snapshot.shutil.copyfile
    session = rig.paths['session.db']

    def copy_then_change_source(source, destination):
        result = original_copy(source, destination)
        session.write_bytes(b''.join(_pages(_plain('changed after observation'), rig.salts[session.name])))
        return result

    monkeypatch.setattr(independent_snapshot.shutil, 'copyfile', copy_then_change_source)
    with pytest.raises(SnapshotBuildError, match='changed during capture') as exc:
        build_verified_snapshot(rig.source, KEY.hex(), rig.generations, previous=base)
    assert exc.value.stage == 'source_changed'
    assert get_current_snapshot(rig.account) == pointer
    assert len(list(rig.generations.iterdir())) == 1


@pytest.mark.parametrize('existing_head', [False, True])
def test_worker_discards_only_its_candidate_when_stopped_after_build(rig, monkeypatch, existing_head):
    if existing_head:
        _seed(rig)
        _wal_change(rig, 'built just before stop')
    standalone = build_verified_snapshot(rig.source, KEY.hex(), rig.generations)
    generations_before = set(rig.generations.iterdir())
    pointer_before = get_current_snapshot(rig.account)
    service = _service(rig, monkeypatch, lambda: KEY)

    def build_then_stop(*args, **kwargs):
        candidate = build_verified_snapshot(*args, **kwargs)
        assert candidate is not None and Path(candidate['generation_path']).is_dir()
        service.stop(ACCOUNT, user_paused=True)
        return candidate

    monkeypatch.setattr(snapshot_refresh, 'build_verified_snapshot', build_then_stop)
    state = _run_once(service)
    assert state['phase'] == 'stopped' and state['user_paused'] and state['error'] is None
    assert state['completed_request_id'] < state['request_id']
    assert get_current_snapshot(rig.account) == pointer_before
    assert set(rig.generations.iterdir()) == generations_before
    assert Path(standalone['generation_path']).is_dir()


def test_worker_does_not_replace_a_generation_published_during_build(rig, monkeypatch):
    _seed(rig)
    competing = build_verified_snapshot(rig.source, KEY.hex(), rig.generations)
    generations_before = set(rig.generations.iterdir())
    service = _service(rig, monkeypatch, lambda: KEY)
    _wal_change(rig, 'candidate is newer but based on a stale pointer')

    def build_then_publish_competitor(*args, **kwargs):
        candidate = build_verified_snapshot(*args, **kwargs)
        assert candidate is not None
        publish_snapshot(rig.account, competing)
        return candidate

    monkeypatch.setattr(snapshot_refresh, 'build_verified_snapshot', build_then_publish_competitor)
    state = _run_once(service)
    assert state['phase'] == 'failed'
    assert state['error']['message'] == 'Published generation changed during build'
    current, observed = read_current_snapshot(rig.account)
    assert current['revision'] == 2
    assert observed['generation_path'] == competing['generation_path']
    assert set(rig.generations.iterdir()) == generations_before


@pytest.mark.parametrize('replaced_alias_pointer', [False, True])
def test_worker_preserves_candidate_published_by_an_alias_before_stop(rig, monkeypatch, replaced_alias_pointer):
    _seed(rig)
    alias = rig.account.with_name(f'{ACCOUNT}_abcd')
    main_head = get_current_snapshot(rig.account)
    alias_next = build_verified_snapshot(rig.source, KEY.hex(), rig.generations) if replaced_alias_pointer else None
    _wal_change(rig, 'published by alias')
    service = _service(rig, monkeypatch, lambda: KEY)
    observed = {}

    def publish_elsewhere_then_stop(*args, **kwargs):
        candidate = build_verified_snapshot(*args, **kwargs)
        observed['candidate'] = candidate
        observed['alias_head'] = publish_snapshot(alias, candidate)
        if alias_next is not None:
            observed['alias_head'] = publish_snapshot(alias, alias_next)
        service.stop(ACCOUNT)
        return candidate

    monkeypatch.setattr(snapshot_refresh, 'build_verified_snapshot', publish_elsewhere_then_stop)
    state = _run_once(service)
    assert state['completed_request_id'] < state['request_id']
    assert get_current_snapshot(rig.account) == main_head
    assert get_current_snapshot(alias) == observed['alias_head']
    assert _read(observed['candidate'], 'message_0.db') == 'published by alias'


def test_worker_preserves_candidate_when_publisher_throws_after_commit(rig, monkeypatch):
    _seed(rig)
    _wal_change(rig, 'new head survived publication failure')
    service = _service(rig, monkeypatch, lambda: KEY)

    def publish_then_fail(*args, **kwargs):
        publish_snapshot(*args, **kwargs)
        raise SnapshotRegistryError('publication failed after replacing the pointer')

    monkeypatch.setattr(snapshot_refresh, 'publish_snapshot', publish_then_fail)
    state = _run_once(service)
    assert state['phase'] == 'failed' and state['error']['stage'] == 'publish'
    assert state['completed_request_id'] < state['request_id']
    pointer, manifest = read_current_snapshot(rig.account)
    assert pointer['revision'] == 2
    assert _read(manifest, 'message_0.db') == 'new head survived publication failure'


def test_worker_refuses_cleanup_when_its_candidate_path_was_replaced(rig, monkeypatch, tmp_path):
    _seed(rig)
    previous = get_current_snapshot(rig.account)
    _wal_change(rig, 'candidate before identity replacement')
    service = _service(rig, monkeypatch, lambda: KEY)
    relocated = tmp_path / 'relocated-candidate'
    observed = {}

    def replace_candidate_then_stop(*args, **kwargs):
        candidate = build_verified_snapshot(*args, **kwargs)
        candidate_path = Path(candidate['generation_path'])
        candidate_path.rename(relocated)
        candidate_path.mkdir()
        observed['replacement'] = candidate_path / 'unrelated.txt'
        observed['replacement'].write_text('unrelated', encoding='utf-8')
        service.stop(ACCOUNT)
        return candidate

    monkeypatch.setattr(snapshot_refresh, 'build_verified_snapshot', replace_candidate_then_stop)
    state = _run_once(service)
    assert state['phase'] == 'failed' and state['error']['stage'] == 'cleanup'
    assert state['completed_request_id'] < state['request_id']
    assert get_current_snapshot(rig.account) == previous
    assert (relocated / 'manifest.json').is_file()
    assert observed['replacement'].read_text(encoding='utf-8') == 'unrelated'


def test_worker_does_not_discard_candidate_with_an_active_reader(rig, monkeypatch):
    _seed(rig)
    _wal_change(rig, 'unpublished candidate still held by reader')
    service = _service(rig, monkeypatch, lambda: KEY)
    observed = {}

    with ExitStack() as reader:
        def pin_candidate_then_stop(*args, **kwargs):
            candidate = build_verified_snapshot(*args, **kwargs)
            observed['candidate'] = candidate
            reader.enter_context(hold_snapshot_generation(rig.account, Path(candidate['generation_path'])))
            service.stop(ACCOUNT)
            return candidate

        monkeypatch.setattr(snapshot_refresh, 'build_verified_snapshot', pin_candidate_then_stop)
        state = _run_once(service)
        assert state['phase'] == 'failed' and state['error']['stage'] == 'cleanup'
        assert 'active readers' in state['error']['message']
        assert _read(observed['candidate'], 'message_0.db') == 'unpublished candidate still held by reader'


def test_worker_does_not_discard_candidate_with_an_unreadable_alias_pointer(rig, monkeypatch):
    _seed(rig)
    _wal_change(rig, 'candidate could belong to an unreadable alias pointer')
    service = _service(rig, monkeypatch, lambda: KEY)
    alias = rig.account.with_name(f'{ACCOUNT}_abcd')
    alias.mkdir()
    alias_pointer = alias / '_snapshot_current.json'
    observed = {}

    def corrupt_alias_then_stop(*args, **kwargs):
        candidate = build_verified_snapshot(*args, **kwargs)
        observed['candidate'] = candidate
        alias_pointer.write_text('{', encoding='utf-8')
        service.stop(ACCOUNT)
        return candidate

    monkeypatch.setattr(snapshot_refresh, 'build_verified_snapshot', corrupt_alias_then_stop)
    state = _run_once(service)
    assert state['phase'] == 'failed' and state['error']['stage'] == 'cleanup'
    assert 'Cannot read snapshot metadata' in state['error']['message']
    assert alias_pointer.read_text(encoding='utf-8') == '{'
    assert _read(observed['candidate'], 'message_0.db') == 'candidate could belong to an unreadable alias pointer'


def test_failed_candidate_removal_keeps_storage_inventory_readable(rig, monkeypatch):
    baseline = _seed(rig)
    _wal_change(rig, 'discard incomplete when sharing prevents removal')
    service = _service(rig, monkeypatch, lambda: KEY)
    failed_paths = []

    def build_then_stop(*args, **kwargs):
        candidate = build_verified_snapshot(*args, **kwargs)
        service.stop(ACCOUNT)
        return candidate

    def fail_remove(directory):
        failed_paths.append(directory)
        raise OSError(errno.EBUSY, 'fixture discard could not remove its directory')

    monkeypatch.setattr(snapshot_refresh, 'build_verified_snapshot', build_then_stop)
    monkeypatch.setattr(snapshot_refresh, 'SNAPSHOT_REFRESH', service)
    monkeypatch.setattr(snapshot_retention, 'remove_snapshot_tree', fail_remove)
    state = _run_once(service)
    assert state['phase'] == 'failed' and state['error']['stage'] == 'cleanup'
    databases, = failed_paths
    detached = databases.parent
    assert (detached / 'ownership.json').is_file() and not (detached / 'manifest.json').exists()
    assert _read({'account_path': databases / ACCOUNT}, 'message_0.db') == 'discard incomplete when sharing prevents removal'
    summary = storage_summary(ACCOUNT)
    retained, = summary['snapshot_history']
    assert retained['active'] and retained['id'] == Path(baseline['generation_path']).name
    category = next(row for row in summary['categories'] if row['id'] == 'snapshots')
    assert category['bytes'] > retained['bytes']


def test_worker_publishes_reused_generation_before_diff_and_archive(rig, monkeypatch):
    first = _seed(rig)
    _seed(rig)
    baseline = _seed(rig)
    service = _service(rig, monkeypatch, lambda: KEY)
    _wal_change(rig, 'observed in archive')
    observed = []

    def assert_held(*generations):
        for generation in generations:
            with pytest.raises(SnapshotRegistryError, match='active readers'):
                require_snapshot_generation_idle(generation)

    def diff(**details):
        assert details['previous_generation'] == Path(baseline['generation_path'])
        assert details['revision'] == get_current_snapshot(rig.account)['revision'] == 4
        assert_held(details['previous_generation'], details['current_generation'])
        observed.append(('diff', details['current_generation']))

    def archive(state, directory, generation):
        assert directory == rig.account
        _, manifest = read_current_snapshot(directory)
        assert generation == Path(manifest['generation_path'])
        assert_held(Path(baseline['generation_path']), generation)
        assert _read(manifest, 'message_0.db') == 'observed in archive'
        observed.append(('archive', generation))
        state.update(phase='idle', running=False, archive_generation=generation.name)
        return True

    monkeypatch.setattr(service, '_emit_new_messages', diff)
    monkeypatch.setattr(service, '_archive', archive)
    rig.decrypts.clear()
    first_path = Path(first['generation_path'])
    with hold_snapshot_generation(rig.account, first_path):
        state = _run_once(service)
    assert state['phase'] == 'idle'
    assert state['revision'] == 4
    assert state['retention'] == {'removed_generations': [], 'deferred_generations': [first_path.name]}
    assert first_path.exists()
    assert state['completed_request_id'] == state['request_id'] == 1
    assert observed[0][1] == observed[1][1]
    assert [label for label, _ in observed] == ['diff', 'archive']
    assert rig.decrypts == ['message_0.db']
    unchanged = _run_once(service)
    assert unchanged['phase'] == 'unchanged' and unchanged['revision'] == 4
    assert unchanged['retention'] == {'removed_generations': [first_path.name], 'deferred_generations': []}
    assert not first_path.exists()
    require_snapshot_generation_idle(Path(baseline['generation_path']))
    require_snapshot_generation_idle(observed[0][1])


@pytest.mark.parametrize(('stop_after', 'decoded'), [(1, []), (4, ['message_0.db'])])
def test_stop_during_build_never_publishes_or_retains_staging(rig, stop_after, decoded):
    _seed(rig)
    pointer, base = read_current_snapshot(rig.account)
    _wal_change(rig, 'stop only after source capture')
    checks = iter([False] * stop_after + [True])
    rig.decrypts.clear()
    assert build_verified_snapshot(rig.source, KEY.hex(), rig.generations,
                                   previous=base, stopped=lambda: next(checks)) is None
    assert rig.decrypts == decoded
    assert get_current_snapshot(rig.account) == pointer
    assert len(list(rig.generations.iterdir())) == 1


def test_passphrase_authenticates_predecessor_as_well_as_full_decryption(rig):
    for name, path in rig.paths.items():
        enc_key = wechat_decrypt._derive_sqlcipher_enc_key(KEY, rig.salts[name])
        path.write_bytes(b''.join(_pages(_plain(name), rig.salts[name], enc_key)))
    base = _seed(rig)
    assert {row['key_mode'] for row in base['db_diagnostics'].values()} == {'sqlcipher_passphrase'}
    _, verified = read_current_snapshot(rig.account)
    rig.decrypts.clear()
    assert build_verified_snapshot(rig.source, KEY.hex(), rig.generations, previous=verified) is None
    assert rig.decrypts == []
