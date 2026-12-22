"""Staged work must never keep the live capture pinned or outlive staging."""
from contextlib import contextmanager
from pathlib import Path
import threading

import pytest

from tools.tests.test_incremental_snapshot import (
    ACCOUNT, KEY, _pages, _plain, _read, _seed, _service, _wait_status, _wal_change, rig,
)
from wechat_decrypt_tool import independent_snapshot as builder
from wechat_decrypt_tool import snapshot_refresh
from wechat_decrypt_tool.snapshot_registry import get_current_snapshot


def test_probe_trigger_still_verifies_both_reads_without_duplicate_probe(rig, monkeypatch):
    _seed(rig)
    service = _service(rig, monkeypatch, lambda: KEY)
    probe = snapshot_refresh._source_change_token
    capture = builder._source_manifest_locked
    events = []

    def observe(source):
        token = probe(source)
        if (rig.source / 'message/message_0.db-wal').exists() and any(
                entry[0].endswith('message_0.db-wal') for entry in token[1]):
            events.append('probe')
        return token

    def read(*args, **kwargs):
        if events:
            events.append('read')
        return capture(*args, **kwargs)

    monkeypatch.setattr(snapshot_refresh, '_source_change_token', observe)
    monkeypatch.setattr(builder, '_source_manifest_locked', read)
    try:
        service.start(ACCOUNT)
        assert _wait_status(service, lambda s: s['phase'] == 'waiting')['phase'] == 'waiting'
        _wal_change(rig, 'stored while waiting')
        state = _wait_status(service, lambda s: s['phase'] == 'waiting' and s['revision'] == 2)
        assert state['phase'] == 'waiting' and state['last_check_trigger'] == 'change'
        assert events[:3] == ['probe', 'read', 'read']
    finally:
        service.stop_and_join(ACCOUNT)


@pytest.mark.parametrize('outcome', ['publishable', 'drift', 'stop'])
def test_staged_rebuild_waits_for_capture_release_before_completion(rig, monkeypatch, outcome):
    base = _seed(rig)
    _wal_change(rig, 'changed message')
    session = rig.paths['session.db']
    session.write_bytes(b''.join(_pages(_plain('changed session'), rig.salts[session.name])))
    monkeypatch.setattr(builder, '_PARALLEL_VERIFY_MIN_BYTES', 1)
    capture = builder._capture_scope
    manifest = builder._source_manifest_locked
    process = builder.WeChatDatabaseDecryptor.decrypt_database
    remove = builder._remove_owned_directory
    started = threading.Barrier(3, timeout=5)
    stopped, released = threading.Event(), threading.Event()
    reads, completed = [], set()

    @contextmanager
    def tracked(*args):
        try:
            with capture(*args) as pinned:
                yield pinned
        finally:
            released.set()

    def observe(*args, **kwargs):
        reads.append(True)
        if len(reads) == 2:
            started.wait()
            if outcome == 'drift':
                _wal_change(rig, 'changed again')
            if outcome == 'stop':
                stopped.set()
        return manifest(*args, **kwargs)

    def staged(worker, source, target):
        assert Path(source).is_relative_to(rig.generations)
        started.wait()
        assert released.wait(5)
        ok = process(worker, source, target)
        completed.add(Path(source).name)
        return ok

    def cleanup(*args):
        assert completed == set(rig.paths)
        return remove(*args)

    monkeypatch.setattr(builder, '_capture_scope', tracked)
    monkeypatch.setattr(builder, '_source_manifest_locked', observe)
    monkeypatch.setattr(builder.WeChatDatabaseDecryptor, 'decrypt_database', staged)
    monkeypatch.setattr(builder, '_remove_owned_directory', cleanup)
    verification = builder.SnapshotVerification()
    args = dict(previous=base, verification=verification, stopped=stopped.is_set)
    if outcome == 'drift':
        with pytest.raises(builder.SnapshotBuildError, match='changed during capture'):
            builder.build_verified_snapshot(rig.source, KEY.hex(), rig.generations, **args)
    else:
        result = builder.build_verified_snapshot(rig.source, KEY.hex(), rig.generations, **args)
        if outcome == 'publishable':
            assert _read(result, 'session.db') == 'changed session'
            assert _read(result, 'message_0.db') == 'changed message'
        else:
            assert result is None
    assert completed == set(rig.paths)
    if outcome != 'publishable':
        assert not verification._authenticated
        assert list(rig.generations.iterdir()) == [Path(base['generation_path'])]
    assert get_current_snapshot(rig.account)['revision'] == 1
