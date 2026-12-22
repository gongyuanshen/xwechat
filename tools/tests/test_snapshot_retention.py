"""Retention regressions confined to synthetic, temporary profiles."""
from contextlib import closing
import errno
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess

import pytest

from tools.tests.test_snapshot_storage_history import _build
from wechat_decrypt_tool import snapshot_retention
from wechat_decrypt_tool.snapshot_registry import (
    SnapshotRegistryError, get_current_snapshot, publish_snapshot, resolve_account_database_dir, snapshot_read_scope,
)
from wechat_decrypt_tool.snapshot_retention import reclaim_snapshot_history
from wechat_decrypt_tool.storage_service import cleanup_snapshot_history


ACCOUNT = 'wxid_retention'
ALIAS = ACCOUNT + '_7e4a'


@pytest.fixture
def rig(tmp_path, monkeypatch):
    monkeypatch.setenv('WECHAT_TOOL_DATA_DIR', str(tmp_path / 'data'))
    monkeypatch.setenv('WECHAT_TOOL_OUTPUT_DIR', str(tmp_path))
    return tmp_path, tmp_path / 'databases' / ACCOUNT


def _publish(rig, suffix, *, owner=ACCOUNT):
    root, _ = rig
    directory, manifest = _build(root, owner, suffix)
    for row in manifest['db_diagnostics'].values():
        row['diagnostics']['path'] = row['output_path']
        row['output_header_debug'] = {'path': row['output_path']}
    (directory / 'manifest.json').write_text(json.dumps(manifest), encoding='utf-8')
    pointer = publish_snapshot(root / 'databases' / owner, manifest)
    return directory, manifest, pointer


def _index_cache(account, generation):
    directory = account / '_snapshot_cache' / generation.name
    directory.mkdir(parents=True)
    (directory / 'chat_search_index.db').write_bytes(b'synthetic index')
    (directory / 'chat_search_index.db-wal').write_bytes(b'synthetic index sidecar')
    return directory


def test_manual_retention_keeps_three_and_ignores_standalone_candidates(rig):
    root, account = rig
    first, _, _ = _publish(rig, '1')
    second, _, _ = _publish(rig, '2')
    third, _, _ = _publish(rig, '3')
    fourth, _, pointer = _publish(rig, '4')
    standalone, _ = _build(root, ACCOUNT, 'a')
    foreign, _, _ = _publish(rig, 'b', owner='wxid_foreign')
    staging = root / 'verified_snapshots' / '.snapshot-temp'
    staging.mkdir()
    historical = _index_cache(account, first)
    (historical / 'preserve-notes.txt').write_bytes(b'not an index')
    legacy = account / 'chat_search_index.db'
    legacy.write_bytes(b'not tied to a snapshot')
    keep = [_index_cache(account, item) for item in (second, third, fourth, standalone)]
    keep.append(_index_cache(root / 'databases' / 'wxid_foreign', foreign))
    assert cleanup_snapshot_history(ACCOUNT) == {
        'account': ACCOUNT, 'removed_generations': [first.name], 'deferred_generations': [],
    }
    assert not first.exists()
    assert all(path.exists() for path in (second, third, fourth, standalone, foreign, staging))
    assert [item.name for item in historical.iterdir()] == ['preserve-notes.txt']
    assert legacy.read_bytes() == b'not tied to a snapshot'
    assert all((directory / 'chat_search_index.db').is_file() for directory in keep)
    assert get_current_snapshot(account) == pointer


def test_history_cleanup_api_requires_local_explicit_account_and_respects_reader(rig):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from wechat_decrypt_tool.routers.storage import router

    _, account = rig
    first, _, _ = _publish(rig, '1')
    app = FastAPI()
    app.include_router(router)
    body = {'category': 'snapshot_history'}
    path = '/api/storage/cleanup'
    selected = f'{path}?account={ACCOUNT}'
    with TestClient(app, base_url='http://127.0.0.1', client=('127.0.0.1', 45000)) as local:
        with snapshot_read_scope():
            assert resolve_account_database_dir(account) == first / 'databases' / ACCOUNT
            for n in '234':
                _publish(rig, n)
            held = local.post(selected, json=body)
            assert held.status_code == 200 and held.json() == {
                'account': ACCOUNT, 'removed_generations': [], 'deferred_generations': [first.name],
            }
        with TestClient(app, base_url='http://127.0.0.1', client=('192.0.2.10', 45000)) as remote:
            assert remote.post(selected, json=body).status_code == 403
        assert local.post(path, json=body).status_code == 422
        assert local.post(selected, json={**body, 'generation': first.name}).status_code == 422
        assert first.is_dir()
        result = local.post(selected, json=body)
        assert result.status_code == 200 and result.json() == {
            'account': ACCOUNT, 'removed_generations': [first.name], 'deferred_generations': [],
        }
        assert not first.exists()


def test_alias_heads_and_readers_keep_old_generations(rig):
    root, account = rig
    first, one, _ = _publish(rig, '1')
    alias = root / 'databases' / ALIAS
    publish_snapshot(alias, one)
    indexes = [_index_cache(root, first) for root in (account, alias)]
    with snapshot_read_scope():
        assert resolve_account_database_dir(account) == first / 'databases' / ACCOUNT
        for n in '234':
            _publish(rig, n)
        assert reclaim_snapshot_history(account) == {'removed_generations': [], 'deferred_generations': []}
        assert first.exists()
        assert all(path.is_dir() for path in indexes)
        _publish(rig, '5', owner=ALIAS)
        # The alias released its current pointer, but the original request did not.
        result = reclaim_snapshot_history(account)
        assert first.name in result['deferred_generations'] and first.exists()
        assert all(path.is_dir() for path in indexes)
    assert reclaim_snapshot_history(account)['removed_generations'] == [first.name]
    assert all(not path.exists() for path in indexes)


@pytest.mark.skipif(os.name != 'nt', reason='requires native Windows file sharing')
def test_windows_locked_search_index_keeps_retirement_pending(rig):
    import win32con
    import win32file

    from wechat_decrypt_tool.chat_search_index import _init_index_db, _reuse_snapshot_index

    root, account = rig
    first, _, _ = _publish(rig, '1')
    second, _, _ = _publish(rig, '2')
    for n in '34':
        _, _, pointer = _publish(rig, n)
    sources = {'shards': {'message_0': {'synthetic': 'unchanged'}}}
    donor = account / '_snapshot_cache' / second.name / 'chat_search_index.db'
    donor.parent.mkdir(parents=True)
    with closing(sqlite3.connect(donor)) as db, db:
        _init_index_db(db)
        db.executemany('INSERT INTO meta VALUES (?, ?)', (
            ('source', 'decrypted'), ('snapshot_sources', json.dumps(sources)),
            ('message_count', '0'), ('single_char_token_count', '0'),
        ))
    index = _index_cache(account, first)
    os.utime(donor, (1000, 1000))
    handle = win32file.CreateFile(str(index / 'chat_search_index.db'), win32con.GENERIC_READ, 0,
                                 None, win32con.OPEN_EXISTING, 0, None)
    try:
        assert reclaim_snapshot_history(rig[1]) == {
            'removed_generations': [], 'deferred_generations': [first.name],
        }
        assert snapshot_retention.retired_snapshot_directories(rig[1])[0].name == first.name
        assert index.is_dir()
        assert get_current_snapshot(rig[1]) == pointer
        # The detached donor is newer and cannot be opened at all on Windows.
        with snapshot_retention.snapshot_file_inventory():
            assert _reuse_snapshot_index(account, root / 'next-index.db', sources, False) == {'message_0'}
    finally:
        handle.Close()
    assert reclaim_snapshot_history(rig[1])['removed_generations'] == [first.name]
    assert not index.exists()
    assert snapshot_retention.retired_snapshot_directories(rig[1]) == []


def test_retirement_rejects_non_file_index_sidecar_without_partial_unlink(rig):
    _, account = rig
    first, _, _ = _publish(rig, '1')
    for n in '234':
        _, _, pointer = _publish(rig, n)
    index = _index_cache(account, first)
    directory = index / 'chat_search_index.tmp.db'
    directory.mkdir()
    preserved = directory / 'note.txt'
    preserved.write_text('unrelated', encoding='utf-8')
    with pytest.raises(SnapshotRegistryError, match='not a regular file'):
        reclaim_snapshot_history(account)
    assert (index / 'chat_search_index.db').read_bytes() == b'synthetic index'
    assert preserved.read_text(encoding='utf-8') == 'unrelated'
    assert get_current_snapshot(account) == pointer
    assert snapshot_retention.retired_snapshot_directories(account)[0].name == first.name


@pytest.mark.skipif(os.name != 'nt', reason='requires an NTFS junction')
def test_retirement_rejects_an_index_cache_junction(rig):
    root, account = rig
    first, _, _ = _publish(rig, '1')
    for n in '234':
        _publish(rig, n)
    outside = root / 'not-an-index-cache'
    outside.mkdir()
    sentinel = outside / 'chat_search_index.db'
    sentinel.write_bytes(b'unrelated data')
    junction = account / '_snapshot_cache' / first.name
    junction.parent.mkdir()
    subprocess.run(['cmd.exe', '/d', '/c', 'mklink', '/J', str(junction), str(outside)],
                   check=True, capture_output=True)
    try:
        with pytest.raises(SnapshotRegistryError, match='cannot contain links'):
            reclaim_snapshot_history(account)
        assert sentinel.read_bytes() == b'unrelated data'
    finally:
        junction.rmdir()
    assert reclaim_snapshot_history(account)['removed_generations'] == [first.name]
    assert sentinel.read_bytes() == b'unrelated data'


def test_index_status_does_not_pair_build_completion_with_older_file_probe(rig, monkeypatch):
    from wechat_decrypt_tool import chat_search_index as search

    _, account = rig
    _publish(rig, '1')
    index = search._index_db_path(account)
    index.parent.mkdir(parents=True)
    monkeypatch.setitem(search._BUILD_STATE, str(index.parent), {'status': 'building'})
    inspect = search._inspect_index

    def complete_after_probe(path):
        result = inspect(path)
        assert not result['exists']
        with closing(sqlite3.connect(index)) as db, db:
            search._init_index_db(db)
        search._update_build_state(str(index.parent), status='ready')
        return result

    with monkeypatch.context() as during_build:
        during_build.setattr(search, '_inspect_index', complete_after_probe)
        before = search.get_chat_search_index_status(account)['index']
    assert not before['exists'] and before['build']['status'] == 'building'
    after = search.get_chat_search_index_status(account)['index']
    assert after['ready'] and after['build']['status'] == 'ready'


def test_failed_pointer_replace_never_makes_current_deletable(rig, monkeypatch):
    _, account = rig
    for n in '123':
        _publish(rig, n)
    current, _, pointer = _publish(rig, '4')
    _, candidate = _build(rig[0], ACCOUNT, '5')
    original_replace = os.replace

    def fail_pointer(src, dst):
        if dst == account / '_snapshot_current.json':
            raise OSError('synthetic interrupted pointer replace')
        return original_replace(src, dst)

    with monkeypatch.context() as fault:
        fault.setattr(os, 'replace', fail_pointer)
        with pytest.raises(SnapshotRegistryError, match='interrupted pointer replace'):
            publish_snapshot(account, candidate)
    assert get_current_snapshot(account) == pointer
    assert current.name not in reclaim_snapshot_history(account)['removed_generations']
    assert current.exists()


def test_sharing_violation_leaves_original_generation_intact(rig, monkeypatch):
    first, _, _ = _publish(rig, '1')
    for n in '234':
        _publish(rig, n)
    before = {p.relative_to(first): p.read_bytes() for p in first.rglob('*') if p.is_file()}
    with monkeypatch.context() as fault:
        def locked(src, dst):
            assert src == first
            raise OSError(errno.EBUSY, 'synthetic sharing conflict')
        fault.setattr(snapshot_retention.os, 'rename', locked)
        assert reclaim_snapshot_history(rig[1]) == {'removed_generations': [], 'deferred_generations': [first.name]}
        assert {p.relative_to(first): p.read_bytes() for p in first.rglob('*') if p.is_file()} == before
    assert reclaim_snapshot_history(rig[1])['removed_generations'] == [first.name]


@pytest.mark.skipif(os.name != 'nt', reason='requires native Windows directory sharing')
def test_windows_open_directory_defers_detach(rig):
    import ctypes
    from ctypes import wintypes

    first, _, _ = _publish(rig, '1')
    for n in '234':
        _publish(rig, n)
    library = ctypes.WinDLL('kernel32', use_last_error=True)
    open_directory = library.CreateFileW
    open_directory.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                               wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    open_directory.restype = wintypes.HANDLE
    library.CloseHandle.argtypes = [wintypes.HANDLE]
    library.CloseHandle.restype = wintypes.BOOL
    # GENERIC_READ + FILE_SHARE_READ/WRITE (not DELETE), OPEN_EXISTING, BACKUP_SEMANTICS.
    handle = open_directory(str(first), 0x80000000, 3, None, 3, 0x02000000, None)
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        assert reclaim_snapshot_history(rig[1]) == {'removed_generations': [], 'deferred_generations': [first.name]}
        assert (first / 'manifest.json').exists()
    finally:
        assert library.CloseHandle(handle)
    assert reclaim_snapshot_history(rig[1])['removed_generations'] == [first.name]


@pytest.mark.skipif(os.name != 'nt', reason='requires native Windows hard-link sharing')
def test_windows_exclusive_shared_database_defers_only_its_generation(rig):
    import win32con
    import win32file

    from wechat_decrypt_tool.snapshot_file_protection import readonly_snapshot_file, seal_snapshot_file

    first, manifest, _ = _publish(rig, '1')
    second, _, _ = _publish(rig, '2')
    for n in '345':
        _, _, pointer = _publish(rig, n)
    shared = Path(manifest['db_diagnostics']['message_0.db']['output_path'])
    alias = rig[0] / 'surviving-name.db'
    os.link(shared, alias)
    original = alias.read_bytes()
    seal_snapshot_file(alias)
    handle = win32file.CreateFile(str(shared), win32con.GENERIC_READ, 0, None, win32con.OPEN_EXISTING, 0, None)
    try:
        assert reclaim_snapshot_history(rig[1]) == {
            'removed_generations': [second.name], 'deferred_generations': [first.name],
        }
        assert shared.exists() and not second.exists()
        assert get_current_snapshot(rig[1]) == pointer
    finally:
        handle.Close()
    assert reclaim_snapshot_history(rig[1])['removed_generations'] == [first.name]
    assert not first.exists()
    assert alias.read_bytes() == original and readonly_snapshot_file(alias.stat())


@pytest.mark.skipif(os.name != 'nt', reason='requires Windows native error mapping')
def test_windows_shared_database_access_denial_does_not_look_deferred(rig, monkeypatch):
    import pywintypes
    import win32file

    from wechat_decrypt_tool.snapshot_file_protection import seal_snapshot_file

    first, manifest, _ = _publish(rig, '1')
    for n in '234':
        _, _, pointer = _publish(rig, n)
    shared = Path(manifest['db_diagnostics']['message_0.db']['output_path'])
    alias = rig[0] / 'surviving-name.db'
    os.link(shared, alias)
    seal_snapshot_file(alias)
    open_file = win32file.CreateFile

    def deny_database(path, *args):
        if Path(path) == shared:
            raise pywintypes.error(5, 'CreateFile', 'synthetic access denial')
        return open_file(path, *args)

    monkeypatch.setattr(win32file, 'CreateFile', deny_database)
    with pytest.raises(SnapshotRegistryError, match='Shared snapshot database is unavailable') as failure:
        reclaim_snapshot_history(rig[1])
    assert failure.value.__cause__.winerror == 5
    assert first.exists() and get_current_snapshot(rig[1]) == pointer


def test_partial_quarantine_delete_resumes_without_manifest(rig, monkeypatch):
    first, _, _ = _publish(rig, '1')
    for n in '234':
        _publish(rig, n)
    retired = rig[0] / '.snapshot-retention' / first.name
    with monkeypatch.context() as fault:
        def locked(path):
            assert path == retired
            (path / 'manifest.json').unlink()
            raise OSError(errno.EBUSY, 'synthetic interrupted recursive removal')
        fault.setattr(snapshot_retention, 'remove_snapshot_tree', locked)
        assert reclaim_snapshot_history(rig[1]) == {'removed_generations': [], 'deferred_generations': [first.name]}
        assert not first.exists() and retired.exists()
        assert snapshot_retention.retired_snapshot_directories(rig[1]) == [retired]
    assert reclaim_snapshot_history(rig[1])['removed_generations'] == [first.name]
    assert not retired.exists()


def test_replaced_generation_path_refuses_removal(rig):
    first, _, _ = _publish(rig, '1')
    for n in '234':
        _publish(rig, n)
    displaced = rig[0] / 'displaced'
    first.rename(displaced)
    first.mkdir()
    (first / 'untouched').write_bytes(b'unrelated')
    with pytest.raises(SnapshotRegistryError, match='directory identity changed'):
        reclaim_snapshot_history(rig[1])
    assert (first / 'untouched').read_bytes() == b'unrelated'
    assert displaced.exists()


def test_legacy_pointer_without_provenance_is_left_alone(rig):
    first, _, _ = _publish(rig, '1')
    pointer_path = rig[1] / '_snapshot_current.json'
    legacy = json.loads(pointer_path.read_text(encoding='utf-8'))
    legacy.pop('retention_sequence')
    pointer_path.write_text(json.dumps(legacy), encoding='utf-8')
    for n in '2345':
        _publish(rig, n)
    assert first.name not in reclaim_snapshot_history(rig[1])['removed_generations']
    assert first.exists()


def test_manual_error_reports_already_removed_generations(rig, monkeypatch):
    from fastapi import HTTPException

    first, _, _ = _publish(rig, '1')
    second, _, _ = _publish(rig, '2')
    for n in '345':
        _publish(rig, n)
    original = snapshot_retention.remove_snapshot_tree

    def deny_second(path):
        if path.name == second.name:
            raise PermissionError(errno.EACCES, 'synthetic permission failure')
        return original(path)

    monkeypatch.setattr(snapshot_retention, 'remove_snapshot_tree', deny_second)
    with pytest.raises(HTTPException) as caught:
        cleanup_snapshot_history(ACCOUNT)
    assert caught.value.status_code == 500
    assert caught.value.detail['removed_generations'] == [first.name]
    assert snapshot_retention.retired_snapshot_directories(rig[1])[0].name == second.name


def test_missing_ledger_does_not_make_pending_data_invisible(rig):
    root, account = rig
    _publish(rig, '1')
    retired = root / '.snapshot-retention' / ('generation-' + 'b' * 32)
    retired.mkdir()
    (retired / 'preserve').write_bytes(b'unclassified')
    (retired.parent / 'ledger.json').unlink()
    with pytest.raises(SnapshotRegistryError, match='ledger is missing'):
        reclaim_snapshot_history(account)
    assert (retired / 'preserve').read_bytes() == b'unclassified'


def test_interrupted_first_ledger_write_allows_initial_publication_only(rig):
    retention = rig[0] / '.snapshot-retention'
    retention.mkdir()
    (retention / '.ledger-crash001.tmp').write_bytes(b'incomplete temp')
    _, _, current = _publish(rig, '1')
    assert current['retention_sequence'] == 1
    (retention / 'ledger.json').unlink()
    with pytest.raises(SnapshotRegistryError, match='missing for existing publications'):
        reclaim_snapshot_history(rig[1])
    assert get_current_snapshot(rig[1]) == current


@pytest.mark.skipif(not shutil.which('node'), reason='requires the desktop Node runtime')
def test_desktop_migration_then_backend_recovers_retired_generation(rig, monkeypatch):
    node = shutil.which('node')
    if subprocess.run([node, '-e', 'process.exit(typeof JSON.rawJSON === "function" ? 0 : 1)'], check=False).returncode:
        pytest.skip('requires the desktop runtime JSON source-context support')
    first, _, _ = _publish(rig, '1')
    for n in '234':
        _publish(rig, n)
    retired = rig[0] / '.snapshot-retention' / first.name
    with monkeypatch.context() as fault:
        def busy(path):
            assert path == retired
            raise OSError(errno.EBUSY, 'simulated held payload')
        fault.setattr(snapshot_retention, 'remove_snapshot_tree', busy)
        assert reclaim_snapshot_history(rig[1])['deferred_generations'] == [first.name]
    target = rig[0].with_name(rig[0].name + '-relocated')
    module = Path(__file__).resolve().parents[2] / 'desktop' / 'src' / 'output-dir.cjs'
    subprocess.run([node, '-e', """
      const move = require(process.argv[1]).migrateOutputDirectory;
      move({currentDir: process.argv[2], nextDir: process.argv[3]}).catch(error => {
        console.error(error); process.exitCode = 1;
      });
    """, str(module), str(rig[0]), str(target)], check=True, timeout=20)
    monkeypatch.setenv('WECHAT_TOOL_OUTPUT_DIR', str(target))
    account = target / 'databases' / ACCOUNT
    assert get_current_snapshot(account)['revision'] == 4
    assert snapshot_retention.retired_snapshot_directories(account) == [target / '.snapshot-retention' / first.name]
    assert reclaim_snapshot_history(account)['removed_generations'] == [first.name]
    assert snapshot_retention.retired_snapshot_directories(account) == []


def test_untracked_cleanup_removes_only_account_untracked_and_preserves_current_published_foreign_and_partial(rig, monkeypatch):
    from wechat_decrypt_tool.snapshot_refresh import SNAPSHOT_REFRESH
    from wechat_decrypt_tool.storage_service import cleanup_untracked_snapshots, storage_summary

    monkeypatch.setattr(SNAPSHOT_REFRESH, 'status', lambda account: dict(
        enabled=False, running=False, user_paused=False, refresh_available=False,
        unavailable_reason='', phase='disabled',
    ))

    root, account = rig
    first, _, _ = _publish(rig, '1')
    second, _, _ = _publish(rig, '2')
    third, _, _ = _publish(rig, '3')
    fourth, _, pointer = _publish(rig, '4')
    alias_current, _, alias_pointer = _publish(rig, '5', owner=ALIAS)
    untracked_a, _ = _build(root, ACCOUNT, 'a')
    untracked_alias, _ = _build(root, ALIAS, 'c')
    foreign_untracked, _ = _build(root, 'wxid_foreign', 'd')
    staging = root / 'verified_snapshots' / '.snapshot-temp'
    staging.mkdir()
    (staging / 'ownership.json').write_text(json.dumps({
        'version': 1, 'account': ACCOUNT, 'source_db_storage_path': str(root / 'synthetic-source'),
    }), encoding='utf-8')
    partial_gen = root / 'verified_snapshots' / ('generation-' + 'e' * 32)
    partial_gen.mkdir()
    (partial_gen / 'ownership.json').write_text(json.dumps({
        'version': 1, 'account': ACCOUNT, 'source_db_storage_path': str(root / 'synthetic-source'),
    }), encoding='utf-8')
    (partial_gen / 'partial').write_bytes(b'partial build')

    untracked_cache = _index_cache(account, untracked_a)
    (untracked_cache / 'preserve-notes.txt').write_bytes(b'keep user note')
    alias_untracked_cache = _index_cache(root / 'databases' / ALIAS, untracked_alias)
    keep_caches = [
        _index_cache(account, first),
        _index_cache(account, fourth),
        _index_cache(root / 'databases' / 'wxid_foreign', foreign_untracked),
    ]

    before_summary = storage_summary(ACCOUNT)
    assert before_summary['snapshot_retention']['untracked_count'] == 2
    assert before_summary['snapshot_retention']['untracked_pending'] == 0
    assert before_summary['snapshot_retention']['untracked_bytes'] > 0

    result = cleanup_untracked_snapshots(ACCOUNT)
    assert result['status'] == 'success'
    assert result['cancelled'] is False
    assert result['category'] == 'untracked_snapshots'
    assert result['account'] == ACCOUNT
    assert result['removed_generations'] == sorted([untracked_a.name, untracked_alias.name])
    assert result['deferred_generations'] == []
    assert result['removed_files'] > 0 and result['removed_bytes'] > 0

    assert not untracked_a.exists() and not untracked_alias.exists()
    # Active, ledger-tracked published (including older than KEEP_GENERATIONS), foreign, staging & partial remain intact.
    assert all(path.exists() for path in (first, second, third, fourth, alias_current, foreign_untracked, staging, partial_gen))
    assert [item.name for item in untracked_cache.iterdir()] == ['preserve-notes.txt']
    assert not alias_untracked_cache.exists()
    assert all((directory / 'chat_search_index.db').is_file() for directory in keep_caches)
    assert get_current_snapshot(account) == pointer
    assert get_current_snapshot(root / 'databases' / ALIAS) == alias_pointer

    after_summary = storage_summary(ACCOUNT)
    assert after_summary['snapshot_retention']['untracked_count'] == 0
    assert after_summary['snapshot_retention']['untracked_pending'] == 0
    assert after_summary['snapshot_retention']['untracked_bytes'] == 0


def test_untracked_cleanup_api_respects_active_readers_pending_candidates_and_security(rig):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from wechat_decrypt_tool.routers.storage import router
    from wechat_decrypt_tool.snapshot_registry import hold_pending_snapshot_candidate, hold_snapshot_generation

    root, account = rig
    # Create a legacy pointer without retention_sequence, pin it in an active read scope, then supersede it.
    first, _, _ = _publish(rig, '1')
    pointer_path = account / '_snapshot_current.json'
    legacy = json.loads(pointer_path.read_text(encoding='utf-8'))
    legacy.pop('retention_sequence')
    pointer_path.write_text(json.dumps(legacy), encoding='utf-8')
    standalone, _ = _build(root, ACCOUNT, 'a')
    pending_candidate, _ = _build(root, ACCOUNT, 'b')

    app = FastAPI()
    app.include_router(router)
    path = '/api/storage/cleanup'
    selected = f'{path}?account={ACCOUNT}'
    body = {'category': 'untracked_snapshots'}

    with TestClient(app, base_url='http://127.0.0.1', client=('127.0.0.1', 45000)) as local:
        with snapshot_read_scope():
            assert resolve_account_database_dir(account) == first / 'databases' / ACCOUNT
            _publish(rig, '2')
            with hold_snapshot_generation(account, standalone), hold_pending_snapshot_candidate(pending_candidate):
                held = local.post(selected, json=body)
                assert held.status_code == 200
                payload = held.json()
                assert payload['removed_generations'] == []
                assert sorted(payload['deferred_generations']) == sorted([first.name, standalone.name])
                assert first.is_dir() and standalone.is_dir() and pending_candidate.is_dir()
        with TestClient(app, base_url='http://127.0.0.1', client=('192.0.2.10', 45000)) as remote:
            assert remote.post(selected, json=body).status_code == 403
        assert local.post(path, json=body).status_code == 422
        assert local.post(selected, json={**body, 'extra_field': 1}).status_code == 422

        done = local.post(selected, json=body)
        assert done.status_code == 200
        done_payload = done.json()
        assert sorted(done_payload['removed_generations']) == sorted([first.name, standalone.name, pending_candidate.name])
        assert done_payload['deferred_generations'] == []
        assert not first.exists() and not standalone.exists() and not pending_candidate.exists()


def test_untracked_cleanup_supports_cancellation_and_app_lock_epoch(rig, monkeypatch):
    from fastapi import HTTPException
    from wechat_decrypt_tool.credential_vault import get_credential_vault
    from wechat_decrypt_tool.storage_service import cancel_storage_cleanup, cleanup_untracked_snapshots

    root, _ = rig
    _publish(rig, '1')
    u1, _ = _build(root, ACCOUNT, 'a')
    u2, _ = _build(root, ACCOUNT, 'b')
    u3, _ = _build(root, ACCOUNT, 'c')

    op_id = 'untracked-cancel-test'
    calls = 0

    def cancel_after_first():
        nonlocal calls
        calls += 1
        if calls == 2:
            assert cancel_storage_cleanup(ACCOUNT, op_id)['cancelled'] is True

    cancelled = cleanup_untracked_snapshots(ACCOUNT, operation_id=op_id, checkpoint=cancel_after_first)
    assert cancelled['status'] == 'cancelled' and cancelled['cancelled'] is True
    assert cancelled['removed_generations'] == [u1.name]
    assert not u1.exists() and u2.is_dir() and u3.is_dir()

    vault = get_credential_vault()
    monkeypatch.setattr(vault, 'request_epoch_is_current', lambda epoch: False)
    with pytest.raises(HTTPException) as locked:
        cleanup_untracked_snapshots(ACCOUNT, request_epoch=999)
    assert locked.value.status_code == 423
    assert u2.is_dir() and u3.is_dir()


def test_untracked_cleanup_resumes_interrupted_discard_and_reports_partial_error(rig, monkeypatch):
    from fastapi import HTTPException
    from wechat_decrypt_tool.snapshot_refresh import SNAPSHOT_REFRESH
    from wechat_decrypt_tool.storage_service import cleanup_untracked_snapshots, storage_summary

    monkeypatch.setattr(SNAPSHOT_REFRESH, 'status', lambda account: dict(
        enabled=False, running=False, user_paused=False, refresh_available=False,
        unavailable_reason='', phase='disabled',
    ))

    root, _ = rig
    _publish(rig, '1')
    u1, _ = _build(root, ACCOUNT, 'a')
    u2, _ = _build(root, ACCOUNT, 'b')
    detached_u1 = root / 'verified_snapshots' / ('.snapshot-discard-' + u1.name.removeprefix('generation-'))
    original_remove = snapshot_retention.remove_snapshot_tree

    # 1) Sharing error during remove_snapshot_tree leaves .snapshot-discard-* recoverable and visible in summary.
    with monkeypatch.context() as fault:
        def busy_first(path):
            if path.parent == detached_u1:
                raise OSError(errno.EBUSY, 'synthetic busy during discard removal')
            return original_remove(path)

        fault.setattr(snapshot_retention, 'remove_snapshot_tree', busy_first)
        first_run = cleanup_untracked_snapshots(ACCOUNT)
    assert first_run['removed_generations'] == [u2.name]
    assert first_run['deferred_generations'] == [u1.name]
    assert not u1.exists() and detached_u1.is_dir() and (detached_u1 / 'ownership.json').is_file()
    assert not (detached_u1 / 'manifest.json').exists()

    mid_summary = storage_summary(ACCOUNT)
    assert mid_summary['snapshot_retention']['untracked_count'] == 0
    assert mid_summary['snapshot_retention']['untracked_pending'] == 1
    assert mid_summary['snapshot_retention']['untracked_bytes'] > 0

    resumed = cleanup_untracked_snapshots(ACCOUNT)
    assert resumed['removed_generations'] == [u1.name]
    assert resumed['deferred_generations'] == []
    assert not detached_u1.exists()
    assert storage_summary(ACCOUNT)['snapshot_retention']['untracked_pending'] == 0

    # 2) Non-sharing failure after removing one generation reports already-removed generations truthfully.
    u3, _ = _build(root, ACCOUNT, 'c')
    u4, _ = _build(root, ACCOUNT, 'd')
    detached_u4 = root / 'verified_snapshots' / ('.snapshot-discard-' + u4.name.removeprefix('generation-'))

    def deny_second(path):
        if path.parent == detached_u4:
            raise PermissionError(errno.EACCES, 'synthetic permission denied')
        return original_remove(path)

    monkeypatch.setattr(snapshot_retention, 'remove_snapshot_tree', deny_second)
    with pytest.raises(HTTPException) as caught:
        cleanup_untracked_snapshots(ACCOUNT)
    assert caught.value.status_code == 500
    assert caught.value.detail['removed_generations'] == [u3.name]
    assert caught.value.detail['removed_bytes'] > 0
    assert not u3.exists() and detached_u4.is_dir()


def test_untracked_cleanup_refuses_unexpected_entries_corrupt_ledger_or_corrupt_pointer(rig):
    from wechat_decrypt_tool.snapshot_retention import reclaim_untracked_snapshots

    root, account = rig
    _publish(rig, '1')
    untracked, _ = _build(root, ACCOUNT, 'a')

    # Unexpected extra file inside untracked snapshot must refuse deletion.
    extra = untracked / 'user-notes.txt'
    extra.write_text('keep me', encoding='utf-8')
    with pytest.raises(SnapshotRegistryError, match='Unexpected entries in untracked snapshot'):
        reclaim_untracked_snapshots(account)
    assert extra.read_text(encoding='utf-8') == 'keep me'
    extra.unlink()

    # Missing retention ledger while active pointer has retention_sequence must halt immediately.
    ledger_path = root / '.snapshot-retention' / 'ledger.json'
    saved_ledger = ledger_path.read_text(encoding='utf-8')
    ledger_path.unlink()
    with pytest.raises(SnapshotRegistryError, match='ledger is missing'):
        reclaim_untracked_snapshots(account)
    assert untracked.is_dir()
    ledger_path.write_text(saved_ledger, encoding='utf-8')

    # Corrupt current pointer must halt immediately without deleting untracked directories.
    pointer_path = account / '_snapshot_current.json'
    saved_pointer = pointer_path.read_text(encoding='utf-8')
    pointer_path.write_text('{corrupt', encoding='utf-8')
    with pytest.raises(SnapshotRegistryError):
        reclaim_untracked_snapshots(account)
    assert untracked.is_dir()
    pointer_path.write_text(saved_pointer, encoding='utf-8')

    assert reclaim_untracked_snapshots(account)['removed_generations'] == [untracked.name]
    assert not untracked.exists()


@pytest.mark.skipif(os.name != 'nt', reason='requires native Windows directory and hard-link sharing')
def test_windows_untracked_cleanup_defers_open_handle_and_preserves_shared_hardlinks(rig):
    import ctypes
    from ctypes import wintypes
    import win32con
    import win32file
    from wechat_decrypt_tool.snapshot_file_protection import readonly_snapshot_file, seal_snapshot_file
    from wechat_decrypt_tool.snapshot_retention import reclaim_untracked_snapshots

    root, account = rig
    _, _, pointer = _publish(rig, '1')
    open_gen, _ = _build(root, ACCOUNT, 'a')
    shared_gen, shared_manifest = _build(root, ACCOUNT, 'b')

    shared_db = Path(shared_manifest['db_diagnostics']['message_0.db']['output_path'])
    surviving_alias = root / 'surviving-current-alias.db'
    os.link(shared_db, surviving_alias)
    original_bytes = surviving_alias.read_bytes()
    seal_snapshot_file(surviving_alias)

    library = ctypes.WinDLL('kernel32', use_last_error=True)
    open_directory = library.CreateFileW
    open_directory.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                               wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    open_directory.restype = wintypes.HANDLE
    library.CloseHandle.argtypes = [wintypes.HANDLE]
    library.CloseHandle.restype = wintypes.BOOL

    dir_handle = open_directory(str(open_gen), 0x80000000, 3, None, 3, 0x02000000, None)
    if dir_handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    file_handle = win32file.CreateFile(str(shared_db), win32con.GENERIC_READ, 0, None, win32con.OPEN_EXISTING, 0, None)
    try:
        during = reclaim_untracked_snapshots(account)
        assert during['removed_generations'] == []
        assert sorted(during['deferred_generations']) == sorted([open_gen.name, shared_gen.name])
        assert (open_gen / 'manifest.json').is_file() and (shared_gen / 'manifest.json').is_file()
    finally:
        file_handle.Close()
        assert library.CloseHandle(dir_handle)

    after = reclaim_untracked_snapshots(account)
    assert sorted(after['removed_generations']) == sorted([open_gen.name, shared_gen.name])
    assert after['deferred_generations'] == []
    assert not open_gen.exists() and not shared_gen.exists()
    assert surviving_alias.read_bytes() == original_bytes and readonly_snapshot_file(surviving_alias.stat())
    assert get_current_snapshot(account) == pointer


@pytest.mark.skipif(os.name != 'nt', reason='requires an NTFS junction')
def test_windows_untracked_cleanup_rejects_junction_inside_generation(rig):
    from wechat_decrypt_tool.snapshot_retention import reclaim_untracked_snapshots

    root, account = rig
    _publish(rig, '1')
    untracked, _ = _build(root, ACCOUNT, 'a')
    outside = root / 'outside-protected'
    outside.mkdir()
    sentinel = outside / 'secret.txt'
    sentinel.write_text('must not be deleted', encoding='utf-8')
    junction = untracked / 'databases' / 'linked-dir'
    subprocess.run(['cmd.exe', '/d', '/c', 'mklink', '/J', str(junction), str(outside)], check=True, capture_output=True)
    try:
        with pytest.raises(SnapshotRegistryError, match='cannot contain links'):
            reclaim_untracked_snapshots(account)
        assert sentinel.read_text(encoding='utf-8') == 'must not be deleted'
    finally:
        junction.rmdir()
    assert reclaim_untracked_snapshots(account)['removed_generations'] == [untracked.name]
    assert sentinel.read_text(encoding='utf-8') == 'must not be deleted'


@pytest.mark.skipif(os.name != 'nt', reason='requires native Windows NTFS SQLite handle semantics')
def test_windows_untracked_cleanup_defers_sqlite_ro_handle_and_allows_open_surviving_alias(rig):
    from wechat_decrypt_tool.snapshot_file_protection import readonly_snapshot_file, seal_snapshot_file
    from wechat_decrypt_tool.snapshot_retention import reclaim_untracked_snapshots

    root, account = rig
    _, _, pointer = _publish(rig, '1')

    def build_real_sqlite_gen(suffix):
        gen, manifest = _build(root, ACCOUNT, suffix)
        db = Path(manifest['db_diagnostics']['message_0.db']['output_path'])
        db.unlink()
        with closing(sqlite3.connect(db)) as conn:
            conn.execute('CREATE TABLE msg(id INTEGER PRIMARY KEY, body TEXT)')
            conn.execute("INSERT INTO msg VALUES (1, 'hello')")
            conn.commit()
        manifest['manifest']['message_0.db']['size'] = db.stat().st_size
        (gen / 'manifest.json').write_text(json.dumps(manifest), encoding='utf-8')
        return gen, db

    private_busy_gen, private_db = build_real_sqlite_gen('a')
    shared_busy_gen, shared_busy_db = build_real_sqlite_gen('b')
    alias_busy_gen, alias_busy_db = build_real_sqlite_gen('c')

    busy_alias = root / 'surviving-busy-alias.db'
    os.link(shared_busy_db, busy_alias)
    seal_snapshot_file(shared_busy_db)

    active_alias = root / 'surviving-active-alias.db'
    os.link(alias_busy_db, active_alias)
    seal_snapshot_file(alias_busy_db)

    # SQLite RO handles on private_db and shared_busy_db cause Windows os.rename to raise WinError 5.
    # Meanwhile, an open SQLite RO handle ONLY on active_alias must NOT block cleaning alias_busy_gen.
    ro_private = sqlite3.connect(private_db.resolve().as_uri() + '?mode=ro&immutable=1', uri=True)
    ro_shared = sqlite3.connect(shared_busy_db.resolve().as_uri() + '?mode=ro&immutable=1', uri=True)
    ro_active_alias = sqlite3.connect(active_alias.resolve().as_uri() + '?mode=ro&immutable=1', uri=True)
    try:
        assert ro_private.execute('SELECT body FROM msg').fetchone() == ('hello',)
        assert ro_shared.execute('SELECT body FROM msg').fetchone() == ('hello',)
        assert ro_active_alias.execute('SELECT body FROM msg').fetchone() == ('hello',)

        during = reclaim_untracked_snapshots(account)
        assert during['removed_generations'] == [alias_busy_gen.name]
        assert sorted(during['deferred_generations']) == sorted([private_busy_gen.name, shared_busy_gen.name])
        assert not alias_busy_gen.exists()
        assert (private_busy_gen / 'manifest.json').is_file()
        assert (shared_busy_gen / 'manifest.json').is_file()
        assert readonly_snapshot_file(active_alias.stat())
        assert ro_active_alias.execute('SELECT body FROM msg').fetchone() == ('hello',)
    finally:
        ro_private.close()
        ro_shared.close()
        ro_active_alias.close()

    after = reclaim_untracked_snapshots(account)
    assert sorted(after['removed_generations']) == sorted([private_busy_gen.name, shared_busy_gen.name])
    assert after['deferred_generations'] == []
    assert not private_busy_gen.exists() and not shared_busy_gen.exists()
    assert readonly_snapshot_file(busy_alias.stat())
    assert get_current_snapshot(account) == pointer


def test_untracked_cleanup_rmdir_failure_restores_ownership_and_keeps_summary_healthy(rig, monkeypatch):
    from wechat_decrypt_tool.snapshot_refresh import SNAPSHOT_REFRESH
    from wechat_decrypt_tool.snapshot_retention import reclaim_untracked_snapshots
    from wechat_decrypt_tool.storage_service import storage_summary

    monkeypatch.setattr(SNAPSHOT_REFRESH, 'status', lambda account: dict(
        enabled=False, running=False, user_paused=False, refresh_available=False,
        unavailable_reason='', phase='disabled',
    ))

    root, account = rig
    _publish(rig, '1')
    untracked, _ = _build(root, ACCOUNT, 'a')
    detached = root / 'verified_snapshots' / ('.snapshot-discard-' + untracked.name.removeprefix('generation-'))
    original_rmdir = Path.rmdir

    def fail_detached_rmdir(self):
        if self == detached:
            raise OSError(errno.EBUSY, 'simulated Windows rmdir sharing violation')
        return original_rmdir(self)

    with monkeypatch.context() as fault:
        fault.setattr(Path, 'rmdir', fail_detached_rmdir)
        during = reclaim_untracked_snapshots(account)
    assert during['removed_generations'] == []
    assert during['deferred_generations'] == [untracked.name]
    assert detached.is_dir()
    assert (detached / 'ownership.json').is_file()

    # storage_summary must remain completely healthy and report the pending discard.
    mid = storage_summary(ACCOUNT)
    assert mid['snapshot_retention']['untracked_count'] == 0
    assert mid['snapshot_retention']['untracked_pending'] == 1
    assert mid['snapshot_retention']['untracked_pending_bytes'] > 0
    assert mid['snapshot_retention']['untracked_bytes'] == mid['snapshot_retention']['untracked_pending_bytes']

    resumed = reclaim_untracked_snapshots(account)
    assert resumed['removed_generations'] == [untracked.name]
    assert resumed['deferred_generations'] == []
    assert not detached.exists()
    assert storage_summary(ACCOUNT)['snapshot_retention']['untracked_pending'] == 0


def test_untracked_summary_separates_legacy_unowned_pending_candidates_and_rejects_nested_extra_files(rig, monkeypatch):
    from wechat_decrypt_tool.snapshot_refresh import SNAPSHOT_REFRESH
    from wechat_decrypt_tool.snapshot_registry import hold_pending_snapshot_candidate
    from wechat_decrypt_tool.snapshot_retention import reclaim_untracked_snapshots
    from wechat_decrypt_tool.storage_service import storage_summary

    monkeypatch.setattr(SNAPSHOT_REFRESH, 'status', lambda account: dict(
        enabled=False, running=False, user_paused=False, refresh_available=False,
        unavailable_reason='', phase='disabled',
    ))

    root, account = rig
    _publish(rig, '1')
    cleanable, _ = _build(root, ACCOUNT, 'a')
    unowned, _ = _build(root, ACCOUNT, 'b')
    (unowned / 'ownership.json').unlink()
    in_flight, _ = _build(root, ACCOUNT, 'c')

    with hold_pending_snapshot_candidate(in_flight):
        summary = storage_summary(ACCOUNT)
        assert [row['id'] for row in summary['snapshot_history'] if row['id'] == in_flight.name] == []
        by_id = {row['id']: row for row in summary['snapshot_history']}
        assert by_id[cleanable.name]['untracked'] is True and by_id[cleanable.name]['unowned'] is False
        assert by_id[unowned.name]['untracked'] is True and by_id[unowned.name]['unowned'] is True
        retention = summary['snapshot_retention']
        assert retention['untracked_count'] == 1
        assert retention['untracked_unowned_count'] == 1
        assert retention['untracked_unowned_bytes'] == by_id[unowned.name]['bytes'] > 0
        assert retention['locations'] == [{'path': str((root / 'verified_snapshots').absolute()), 'kind': 'directory'}]
        assert retention['untracked_live_bytes'] == retention['untracked_bytes']
        assert retention['untracked_pending'] == 0

    # Extra unexpected file tucked inside databases/<account>/ must refuse deletion.
    nested_extra = cleanable / 'databases' / ACCOUNT / 'user-backup.txt'
    nested_extra.write_text('keep nested file', encoding='utf-8')
    with pytest.raises(SnapshotRegistryError, match='Unexpected files in untracked snapshot database directory'):
        reclaim_untracked_snapshots(account)
    assert nested_extra.read_text(encoding='utf-8') == 'keep nested file'
    nested_extra.unlink()

    reclaimed = reclaim_untracked_snapshots(account)
    assert sorted(reclaimed['removed_generations']) == sorted([cleanable.name, in_flight.name])
    assert not cleanable.exists() and not in_flight.exists()
    assert unowned.is_dir()

    after = storage_summary(ACCOUNT)['snapshot_retention']
    assert after['untracked_count'] == 0
    assert after['untracked_bytes'] == 0
    assert after['untracked_unowned_count'] == 1


def test_untracked_cleanup_concurrent_with_publications_and_readers_never_breaks_live_data(rig):
    from contextlib import ExitStack
    import threading
    import time
    from wechat_decrypt_tool.snapshot_registry import (
        hold_pending_snapshot_candidate,
        hold_snapshot_generation,
        require_account_idle,
        snapshot_build_directory,
    )
    from wechat_decrypt_tool.snapshot_retention import reclaim_untracked_snapshots

    root, account = rig
    _publish(rig, '0')
    verified_parent = root / 'verified_snapshots'
    untracked_gens = []
    for idx in range(1, 16):
        gen = verified_parent / f'generation-{idx:032x}'
        db = gen / 'databases' / ACCOUNT / 'message_0.db'
        db.parent.mkdir(parents=True)
        db.write_bytes(f'untracked-{idx}'.encode('utf-8'))
        (gen / 'ownership.json').write_text(json.dumps({
            'version': 1, 'account': ACCOUNT, 'source_db_storage_path': str(root / 'synthetic-source'),
        }), encoding='utf-8')
        manifest = dict(
            status='success', account=ACCOUNT, account_path=str(db.parent), generation_path=str(gen),
            guarantee='stable_observation', source_unchanged=True, total_databases=1,
            manifest={db.name: {'size': db.stat().st_size}},
            db_diagnostics={db.name: {
                'success': True, 'key_authenticated': True, 'output_path': str(db),
                'diagnostics': {'integrity_check_ok': True},
            }},
        )
        (gen / 'manifest.json').write_text(json.dumps(manifest), encoding='utf-8')
        untracked_gens.append(gen)

    errors: list[BaseException] = []
    stop = threading.Event()
    published_names: list[str] = []

    def publisher():
        try:
            for seq in range(1, 9):
                with ExitStack() as pending_stack:
                    with snapshot_build_directory(verified_parent, staging=False) as gen:
                        db = gen / 'databases' / ACCOUNT / 'message_0.db'
                        db.parent.mkdir(parents=True)
                        db.write_bytes(f'published-{seq}'.encode('utf-8'))
                        (gen / 'ownership.json').write_text(json.dumps({
                            'version': 1, 'account': ACCOUNT, 'source_db_storage_path': str(root / 'synthetic-source'),
                        }), encoding='utf-8')
                        manifest = dict(
                            status='success', account=ACCOUNT, account_path=str(db.parent), generation_path=str(gen),
                            guarantee='stable_observation', source_unchanged=True, total_databases=1,
                            manifest={db.name: {'size': db.stat().st_size}},
                            db_diagnostics={db.name: {
                                'success': True, 'key_authenticated': True, 'output_path': str(db),
                                'diagnostics': {'integrity_check_ok': True},
                            }},
                        )
                        (gen / 'manifest.json').write_text(json.dumps(manifest), encoding='utf-8')
                        # Exact handoff used by SnapshotRefreshService.remember_candidate before leaving _BUILD_DIRECTORIES.
                        pending_stack.enter_context(hold_snapshot_generation(account, gen))
                        pending_stack.enter_context(hold_pending_snapshot_candidate(gen))
                    # Now gen has exited _BUILD_DIRECTORIES while awaiting publication.
                    time.sleep(0.002)
                    pointer = publish_snapshot(account, manifest)
                    published_names.append(Path(pointer['generation_path']).name)
        except BaseException as exc:
            errors.append(exc)
        finally:
            stop.set()

    def reader():
        try:
            while not stop.is_set():
                with snapshot_read_scope(independent=True):
                    db_dir = resolve_account_database_dir(account)
                    assert (db_dir / 'message_0.db').is_file()
        except BaseException as exc:
            errors.append(exc)

    def cleaner():
        try:
            while not stop.is_set():
                reclaim_untracked_snapshots(account)
        except BaseException as exc:
            errors.append(exc)

    threads = [
        threading.Thread(target=publisher),
        threading.Thread(target=reader),
        threading.Thread(target=cleaner),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
        assert not t.is_alive()

    assert errors == []
    # Final sweep after concurrency completes.
    reclaim_untracked_snapshots(account)
    for gen in untracked_gens:
        assert not gen.exists()
    for name in published_names:
        assert (verified_parent / name).is_dir()
    assert get_current_snapshot(account) is not None
    require_account_idle(account)


def test_untracked_cleanup_manifest_unlink_non_busy_failure_rolls_back_and_keeps_storage_healthy(rig, monkeypatch):
    import stat as stat_mod
    from fastapi import HTTPException
    from wechat_decrypt_tool.snapshot_refresh import SNAPSHOT_REFRESH
    from wechat_decrypt_tool.snapshot_retention import reclaim_untracked_snapshots
    from wechat_decrypt_tool.storage_service import cleanup_untracked_snapshots, storage_summary

    monkeypatch.setattr(SNAPSHOT_REFRESH, 'status', lambda account: dict(
        enabled=False, running=False, user_paused=False, refresh_available=False,
        unavailable_reason='', phase='disabled',
    ))

    root, account = rig
    _publish(rig, '1')
    # 1) Single untracked generation with read-only / denied manifest.json must roll back detached -> live.
    u_only, _ = _build(root, ACCOUNT, 'a')
    detached_only = root / 'verified_snapshots' / ('.snapshot-discard-' + u_only.name.removeprefix('generation-'))
    manifest_only = u_only / 'manifest.json'

    if os.name == 'nt':
        os.chmod(manifest_only, stat_mod.S_IREAD)
        try:
            with pytest.raises(PermissionError):
                reclaim_untracked_snapshots(account)
            assert not detached_only.exists()
            assert u_only.is_dir() and manifest_only.is_file()
            summary = storage_summary(ACCOUNT)
            assert summary['snapshot_retention']['untracked_count'] == 1
            assert summary['snapshot_retention']['untracked_pending'] == 0
        finally:
            if manifest_only.exists():
                os.chmod(manifest_only, stat_mod.S_IWRITE | stat_mod.S_IREAD)
    else:
        original_unlink = Path.unlink

        def deny_manifest(self, *args, **kwargs):
            if self == detached_only / 'manifest.json':
                raise PermissionError(errno.EACCES, 'synthetic manifest ACL denial')
            return original_unlink(self, *args, **kwargs)

        with monkeypatch.context() as fault:
            fault.setattr(Path, 'unlink', deny_manifest)
            with pytest.raises(PermissionError):
                reclaim_untracked_snapshots(account)
        assert not detached_only.exists()
        assert u_only.is_dir() and manifest_only.is_file()
        summary = storage_summary(ACCOUNT)
        assert summary['snapshot_retention']['untracked_count'] == 1
        assert summary['snapshot_retention']['untracked_pending'] == 0

    # 2) Partial cleanup: first generation succeeds, second fails manifest unlink -> rolls back second, reports first.
    u_second, _ = _build(root, ACCOUNT, 'b')
    detached_second = root / 'verified_snapshots' / ('.snapshot-discard-' + u_second.name.removeprefix('generation-'))
    manifest_second = u_second / 'manifest.json'
    original_unlink = Path.unlink

    def deny_second_manifest(self, *args, **kwargs):
        if self == detached_second / 'manifest.json':
            raise PermissionError(errno.EACCES, 'synthetic ACL deny on manifest')
        return original_unlink(self, *args, **kwargs)

    with monkeypatch.context() as fault:
        fault.setattr(Path, 'unlink', deny_second_manifest)
        with pytest.raises(HTTPException) as caught:
            cleanup_untracked_snapshots(ACCOUNT)
    assert caught.value.status_code == 500
    assert caught.value.detail['removed_generations'] == [u_only.name]
    assert caught.value.detail['deferred_generations'] == []
    assert not u_only.exists()
    assert not detached_second.exists()
    assert u_second.is_dir() and manifest_second.is_file()

    # storage_summary remains healthy and retry cleans u_second completely.
    healthy = storage_summary(ACCOUNT)
    assert healthy['snapshot_retention']['untracked_count'] == 1
    assert healthy['snapshot_retention']['untracked_pending'] == 0
    done = cleanup_untracked_snapshots(ACCOUNT)
    assert done['removed_generations'] == [u_second.name]
    assert done['deferred_generations'] == []
    assert not u_second.exists()
    assert storage_summary(ACCOUNT)['snapshot_retention']['untracked_count'] == 0


def test_untracked_cleanup_manifest_unlink_transient_busy_defers_without_toctou_500(rig, monkeypatch):
    from wechat_decrypt_tool.snapshot_refresh import SNAPSHOT_REFRESH
    from wechat_decrypt_tool.snapshot_retention import reclaim_untracked_snapshots
    from wechat_decrypt_tool.storage_service import storage_summary

    monkeypatch.setattr(SNAPSHOT_REFRESH, 'status', lambda account: dict(
        enabled=False, running=False, user_paused=False, refresh_available=False,
        unavailable_reason='', phase='disabled',
    ))

    root, account = rig
    _publish(rig, '1')
    u1, _ = _build(root, ACCOUNT, 'a')
    detached_u1 = root / 'verified_snapshots' / ('.snapshot-discard-' + u1.name.removeprefix('generation-'))
    original_unlink = Path.unlink
    probe_calls: list[tuple[Path, ...]] = []

    def transient_unlink_busy(self, *args, **kwargs):
        if self == detached_u1 / 'manifest.json':
            err = PermissionError(errno.EACCES, 'Access is denied', str(self))
            if os.name == 'nt':
                err.winerror = 5
            raise err
        return original_unlink(self, *args, **kwargs)

    def transient_busy_probe(error, *paths):
        probe_calls.append(paths)
        # First probe (on detached) detects the transient handle; simulate handle closing immediately
        # so any subsequent TOCTOU re-probe on live would return False.
        return len(probe_calls) == 1 and paths == (detached_u1,)

    with monkeypatch.context() as fault:
        fault.setattr(Path, 'unlink', transient_unlink_busy)
        fault.setattr(snapshot_retention, '_is_sharing_or_windows_busy', transient_busy_probe)
        result = reclaim_untracked_snapshots(account)

    assert result['status'] == 'success'
    assert result['removed_generations'] == []
    assert result['deferred_generations'] == [u1.name]
    assert probe_calls == [(detached_u1,)]
    assert not detached_u1.exists()
    assert u1.is_dir() and (u1 / 'manifest.json').is_file()
    assert storage_summary(ACCOUNT)['snapshot_retention']['untracked_count'] == 1

    # Once the transient handle is gone, a subsequent cleanup succeeds cleanly.
    recovered = reclaim_untracked_snapshots(account)
    assert recovered['removed_generations'] == [u1.name]
    assert recovered['deferred_generations'] == []
    assert not u1.exists()


def test_untracked_cleanup_manifest_unlink_rollback_failure_surfaces_registry_error(rig, monkeypatch):
    from wechat_decrypt_tool.snapshot_retention import reclaim_untracked_snapshots

    root, account = rig
    _publish(rig, '1')
    u1, _ = _build(root, ACCOUNT, 'a')
    detached_u1 = root / 'verified_snapshots' / ('.snapshot-discard-' + u1.name.removeprefix('generation-'))
    original_unlink = Path.unlink
    original_rename = os.rename

    def fail_manifest_unlink(self, *args, **kwargs):
        if self == detached_u1 / 'manifest.json':
            raise PermissionError(errno.EACCES, 'synthetic unlink deny')
        return original_unlink(self, *args, **kwargs)

    def fail_rollback_rename(src, dst):
        if Path(src) == detached_u1 and Path(dst) == u1:
            raise PermissionError(errno.EACCES, 'synthetic rollback rename deny')
        return original_rename(src, dst)

    with monkeypatch.context() as fault:
        fault.setattr(Path, 'unlink', fail_manifest_unlink)
        fault.setattr(snapshot_retention.os, 'rename', fail_rollback_rename)
        with pytest.raises(SnapshotRegistryError, match='Failed to roll back detached snapshot'):
            reclaim_untracked_snapshots(account)


@pytest.mark.skipif(os.name != 'nt', reason='requires native Windows file sharing semantics')
def test_windows_manifest_unlink_sustained_open_handle_defers_and_recovers_without_409_deadlock(rig, monkeypatch):
    from wechat_decrypt_tool.snapshot_refresh import SNAPSHOT_REFRESH
    from wechat_decrypt_tool.snapshot_retention import reclaim_untracked_snapshots
    from wechat_decrypt_tool.storage_service import storage_summary

    monkeypatch.setattr(SNAPSHOT_REFRESH, 'status', lambda account: dict(
        enabled=False, running=False, user_paused=False, refresh_available=False,
        unavailable_reason='', phase='disabled',
    ))

    root, account = rig
    _publish(rig, '1')
    u1, _ = _build(root, ACCOUNT, 'a')
    detached_u1 = root / 'verified_snapshots' / ('.snapshot-discard-' + u1.name.removeprefix('generation-'))
    original_unlink = Path.unlink
    expected_files = sum(1 for item in u1.rglob('*') if item.is_file())
    expected_bytes = sum(item.stat().st_size for item in u1.rglob('*') if item.is_file())
    held_handles = []

    # Hold a REAL Windows file handle on detached/manifest.json across BOTH unlink() (WinError 32)
    # and the rollback os.rename(detached, live) (WinError 5).
    def hold_real_handle_during_unlink(self, *args, **kwargs):
        if self == detached_u1 / 'manifest.json' and not held_handles:
            held_handles.append(open(self, 'rb'))
        return original_unlink(self, *args, **kwargs)

    try:
        with monkeypatch.context() as fault:
            fault.setattr(Path, 'unlink', hold_real_handle_during_unlink)
            during = reclaim_untracked_snapshots(account)
        assert during['status'] == 'success'
        assert during['removed_generations'] == []
        assert during['deferred_generations'] == [u1.name]
        assert not u1.exists() and detached_u1.is_dir() and (detached_u1 / 'manifest.json').is_file()

        # storage_summary MUST stay healthy (no permanent 409) and expose the interrupted discard as pending.
        mid_summary = storage_summary(ACCOUNT)
        assert mid_summary['snapshot_retention']['untracked_count'] == 0
        assert mid_summary['snapshot_retention']['untracked_pending'] == 1
        assert mid_summary['snapshot_retention']['untracked_pending_bytes'] == expected_bytes

        # Retrying while the handle is still open keeps deferring cleanly without crashing.
        still_busy = reclaim_untracked_snapshots(account)
        assert still_busy['removed_generations'] == []
        assert still_busy['deferred_generations'] == [u1.name]
    finally:
        for handle in held_handles:
            handle.close()

    # Once the handle is released, retry recovers and removes the interrupted discard completely.
    recovered = reclaim_untracked_snapshots(account)
    assert recovered['removed_generations'] == [u1.name]
    assert recovered['deferred_generations'] == []
    assert recovered['removed_files'] == expected_files
    assert recovered['removed_bytes'] == expected_bytes
    assert not detached_u1.exists()
    after_summary = storage_summary(ACCOUNT)
    assert after_summary['snapshot_retention']['untracked_pending'] == 0
    assert after_summary['snapshot_retention']['untracked_count'] == 0


def test_untracked_cleanup_recovers_crash_interrupted_discard_and_rejects_tampered_discard_metadata(rig, monkeypatch):
    from wechat_decrypt_tool.snapshot_refresh import SNAPSHOT_REFRESH
    from wechat_decrypt_tool.snapshot_retention import reclaim_untracked_snapshots
    from wechat_decrypt_tool.storage_service import storage_summary

    monkeypatch.setattr(SNAPSHOT_REFRESH, 'status', lambda account: dict(
        enabled=False, running=False, user_paused=False, refresh_available=False,
        unavailable_reason='', phase='disabled',
    ))

    root, account = rig
    _publish(rig, '1')

    # 1) Simulate crash right after os.rename(live, detached) before manifest.json.unlink().
    u1, _ = _build(root, ACCOUNT, 'a')
    detached_u1 = root / 'verified_snapshots' / ('.snapshot-discard-' + u1.name.removeprefix('generation-'))
    os.rename(u1, detached_u1)
    assert (detached_u1 / 'manifest.json').is_file()

    mid = storage_summary(ACCOUNT)
    assert mid['snapshot_retention']['untracked_pending'] == 1
    assert mid['snapshot_retention']['untracked_pending_bytes'] > 0
    assert [row['id'] for row in mid['snapshot_history'] if row['id'] == u1.name] == []

    recovered = reclaim_untracked_snapshots(account)
    assert recovered['removed_generations'] == [u1.name]
    assert not detached_u1.exists()
    assert storage_summary(ACCOUNT)['snapshot_retention']['untracked_pending'] == 0

    # 2) Tampered discard pointing to a different generation must be rejected by both summary and cleanup.
    u2, _ = _build(root, ACCOUNT, 'b')
    tampered = root / 'verified_snapshots' / ('.snapshot-discard-' + 'f' * 32)
    os.rename(u2, tampered)
    with pytest.raises(SnapshotRegistryError, match='ownership and manifest disagree'):
        storage_summary(ACCOUNT)
    with pytest.raises(SnapshotRegistryError, match='Unexpected metadata in detached snapshot directory'):
        reclaim_untracked_snapshots(account)
    shutil.rmtree(tampered)

    # 3) Detached discard whose `databases` entry is a regular file (or Windows junction) must raise SnapshotRegistryError.
    bad_discard = root / 'verified_snapshots' / ('.snapshot-discard-' + 'c' * 32)
    bad_discard.mkdir()
    (bad_discard / 'ownership.json').write_text(json.dumps({
        'version': 1, 'account': ACCOUNT, 'source_db_storage_path': str(root / 'synthetic-source'),
    }), encoding='utf-8')
    (bad_discard / 'databases').write_bytes(b'not a directory')
    with pytest.raises(SnapshotRegistryError, match='Invalid database directory in detached snapshot'):
        reclaim_untracked_snapshots(account)
    (bad_discard / 'databases').unlink()

    if os.name == 'nt':
        outside = root / 'outside-discard-target'
        outside.mkdir()
        sentinel = outside / 'keep.txt'
        sentinel.write_text('untouched', encoding='utf-8')
        junction = bad_discard / 'databases'
        subprocess.run(['cmd.exe', '/d', '/c', 'mklink', '/J', str(junction), str(outside)], check=True, capture_output=True)
        try:
            with pytest.raises(SnapshotRegistryError, match='cannot contain links'):
                reclaim_untracked_snapshots(account)
            assert sentinel.read_text(encoding='utf-8') == 'untouched'
        finally:
            junction.rmdir()
    shutil.rmtree(bad_discard)
