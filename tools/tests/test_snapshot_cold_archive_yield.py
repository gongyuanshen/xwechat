"""Regression tests for per-shard cold-archive yielding and concurrent live refresh."""
from __future__ import annotations

from contextlib import closing
from hashlib import md5
from pathlib import Path
import sqlite3
import threading
import time
from types import SimpleNamespace

import pytest

from tools.tests.test_incremental_snapshot import (
    ACCOUNT, KEY, _committed_wal, _pages, _plain, _wait_status,
)
from wechat_decrypt_tool import snapshot_archive, snapshot_refresh
from wechat_decrypt_tool.independent_snapshot import build_verified_snapshot
from wechat_decrypt_tool.snapshot_registry import (
    get_current_snapshot, publish_snapshot, require_account_idle,
    require_snapshot_generation_idle,
)


def _make_message_shard(path: Path, peer: str, rows: int) -> bytes:
    table = f"Msg_{md5(peer.encode()).hexdigest()}"
    path.write_bytes(_plain("shard"))
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE Name2Id(user_name TEXT)")
        db.executemany("INSERT INTO Name2Id VALUES(?)", [(ACCOUNT,), (peer,)])
        db.execute(
            f"CREATE TABLE {table}("
            "local_id INTEGER PRIMARY KEY, server_id INTEGER, local_type INTEGER, "
            "sort_seq INTEGER, real_sender_id INTEGER, create_time INTEGER, "
            "message_content TEXT, compress_content BLOB)"
        )
        db.executemany(
            f"INSERT INTO {table} VALUES(?,?,1,?,2,?,?,NULL)",
            [(i, 200000 + i, i, 1700000000 + i, f"synthetic cold message #{i}") for i in range(1, rows + 1)],
        )
    return path.read_bytes()


def _setup_multi_shard_rig(tmp_path: Path, monkeypatch, *, shards: int = 6, rows_per_shard: int = 450):
    output = tmp_path / "output"
    source = tmp_path / ACCOUNT / "db_storage"
    account_dir = output / "databases" / ACCOUNT
    generations = output / "verified_snapshots"
    account_dir.mkdir(parents=True)
    generations.mkdir(parents=True)
    monkeypatch.setenv("WECHAT_TOOL_OUTPUT_DIR", str(output))
    monkeypatch.setenv("WECHAT_TOOL_DATA_DIR", str(tmp_path / "data"))

    salts: dict[str, bytes] = {}
    paths: dict[str, Path] = {}
    sess_path = source / "session" / "session.db"
    sess_path.parent.mkdir(parents=True)
    salts["session.db"] = bytes((19,)) * 16
    sess_plain = tmp_path / "session_plain.db"
    sess_plain.write_bytes(_plain("session"))
    with closing(sqlite3.connect(sess_plain)) as db, db:
        db.execute("CREATE TABLE SessionTable(username TEXT, summary TEXT, sort_timestamp INT, last_timestamp INT)")
        for s in range(shards):
            db.execute("INSERT INTO SessionTable VALUES(?, 'hi', 1700000000, 1700000000)", (f"wxid_peer_{s}",))
    sess_path.write_bytes(b"".join(_pages(sess_plain.read_bytes(), salts["session.db"])))
    paths["session.db"] = sess_path

    shard_plains: dict[int, Path] = {}
    for s in range(shards):
        name = f"message_{s}.db"
        p = source / "message" / name
        p.parent.mkdir(parents=True, exist_ok=True)
        salts[name] = bytes((20 + s,)) * 16
        plain_path = tmp_path / f"shard_{s}_plain.db"
        raw_plain = _make_message_shard(plain_path, f"wxid_peer_{s}", rows_per_shard)
        p.write_bytes(b"".join(_pages(raw_plain, salts[name])))
        paths[name] = p
        shard_plains[s] = plain_path

    gen1 = build_verified_snapshot(source, KEY.hex(), generations)
    publish_snapshot(account_dir, gen1)

    context = SimpleNamespace(name=ACCOUNT, account_dir=account_dir, db_storage_path=str(source), source_info={})
    monkeypatch.setattr(snapshot_refresh, "resolve_chat_account_context", lambda _: context)
    monkeypatch.setattr(snapshot_refresh, "load_account_keys_store", lambda **_: {
        ACCOUNT: {"db_key": KEY.hex(), "db_key_source_db_storage_path": str(source)},
    })
    return SimpleNamespace(
        source=source,
        account=account_dir,
        generations=generations,
        paths=paths,
        salts=salts,
        shard_plains=shard_plains,
        gen1=Path(gen1["generation_path"]),
        shards=shards,
        rows_per_shard=rows_per_shard,
    )


def test_archive_yield_control_pauses_for_live_priority_and_wakes_on_stop():
    stop = threading.Event()
    control = snapshot_refresh._ArchiveYieldControl(stop, shard_yield_seconds=0.002)
    assert control.maybe_yield(shard_boundary=True) is True
    assert control.yield_count == 1

    resumed = threading.Event()
    entered_wait = threading.Event()

    def worker():
        entered_wait.set()
        control.maybe_yield(shard_boundary=False)
        resumed.set()

    with control.prioritize_live():
        assert control.live_active is True
        t = threading.Thread(target=worker)
        t.start()
        assert entered_wait.wait(2)
        time.sleep(0.03)
        assert not resumed.is_set(), "cold archive must remain yielded while live refresh is active"

    assert resumed.wait(2), "cold archive must resume immediately after prioritize_live exits"
    t.join(timeout=2)
    assert control.yield_count == 2

    # Stopping while paused wakes the yielded archive immediately.
    stop_resumed = threading.Event()

    def stopper_worker():
        control.maybe_yield(shard_boundary=False)
        stop_resumed.set()

    with control.prioritize_live():
        t2 = threading.Thread(target=stopper_worker)
        t2.start()
        time.sleep(0.02)
        stop.set()
        control.wake_for_stop()
        assert stop_resumed.wait(2)
        t2.join(timeout=2)


def test_live_incremental_refresh_publishes_subsecond_during_six_shard_cold_archive(tmp_path, monkeypatch):
    """During a 6-shard cold archive, a live WAL commit publishes sub-second without breaking archive atomicity."""
    rig = _setup_multi_shard_rig(tmp_path, monkeypatch, shards=6, rows_per_shard=450)
    archive_started = threading.Event()
    orig_save = snapshot_archive.save_messages_to_archive

    def slow_save(directory, account, peer, rows):
        archive_started.set()
        # Simulate multi-second cold archive workload across 6 shards (~1.8s total).
        time.sleep(0.15)
        return orig_save(directory, account, peer, rows)

    monkeypatch.setattr(snapshot_archive, "save_messages_to_archive", slow_save)
    service = snapshot_refresh.SnapshotRefreshService()
    yield_count_observed = 0
    try:
        service.start(ACCOUNT, interval_seconds=30)
        assert archive_started.wait(5), "cold archive did not begin"
        time.sleep(0.05)

        table0 = f"Msg_{md5(b'wxid_peer_0').hexdigest()}"
        with closing(sqlite3.connect(rig.shard_plains[0])) as db, db:
            db.execute(
                f"INSERT INTO {table0} VALUES(?, ?, 1, ?, 2, ?, 'LIVE_SUBSECOND_BUBBLE', NULL)",
                (rig.rows_per_shard + 1, 999001, rig.rows_per_shard + 1, int(time.time())),
            )
        wal_path = rig.paths["message_0.db"].with_name("message_0.db-wal")
        t0 = time.perf_counter()
        wal_path.write_bytes(_committed_wal(_pages(rig.shard_plains[0].read_bytes(), rig.salts["message_0.db"])))

        deadline = time.perf_counter() + 5.0
        while time.perf_counter() < deadline:
            cur = get_current_snapshot(rig.account)
            if cur and cur["revision"] >= 2:
                break
            time.sleep(0.005)
        live_publish_ms = (time.perf_counter() - t0) * 1000.0

        cur = get_current_snapshot(rig.account)
        assert cur is not None and cur["revision"] == 2
        assert live_publish_ms < 1000.0, f"expected sub-second live publish during cold archive, got {live_publish_ms:.1f} ms"
        # Rev 2 was published BEFORE the 6-shard cold archive completed rev 1.
        assert service.status(ACCOUNT)["archive_generation"] is None

        # Wait for cold archive + incremental rev 2 archive to drain cleanly.
        settled = _wait_status(
            service,
            lambda s: s["phase"] == "waiting" and s["revision"] == 2 and s["archive_generation"] == s["generation"],
        )
        assert settled["phase"] == "waiting"
        assert settled["archive_generation"] == settled["generation"]
        assert service._yield_control is not None
        yield_count_observed = service._yield_control.yield_count
    finally:
        service.stop_and_join(ACCOUNT)

    assert yield_count_observed >= 6, f"expected per-shard yields across 6 shards, got {yield_count_observed}"
    require_account_idle(rig.account)
    for gen_dir in rig.generations.iterdir():
        require_snapshot_generation_idle(gen_dir)

    # Verify anti-revoke archive durability: all 6 shards + live message + rev 2 proofs committed.
    with closing(sqlite3.connect(rig.account / "anti_revoke.db")) as db:
        archived_total = db.execute("SELECT COUNT(*) FROM revoked_messages").fetchone()[0]
        live_row = db.execute("SELECT content FROM revoked_messages WHERE server_id='999001'").fetchone()
        proof_shards = {r[0] for r in db.execute("SELECT shard FROM snapshot_archive_proofs").fetchall()}
    assert archived_total == rig.shards * rig.rows_per_shard + 1
    assert live_row == ("LIVE_SUBSECOND_BUBBLE",)
    assert proof_shards == {f"message_{s}.db" for s in range(rig.shards)}


def test_cold_archive_error_surfaces_and_releases_all_leases(tmp_path, monkeypatch):
    """Errors during background cold archiving must fail the watcher and never leak leases."""
    rig = _setup_multi_shard_rig(tmp_path, monkeypatch, shards=3, rows_per_shard=50)
    entered = threading.Event()
    proceed = threading.Event()

    def failing_save(*args, **kwargs):
        entered.set()
        assert proceed.wait(5)
        raise sqlite3.OperationalError("synthetic cold archive failure")

    monkeypatch.setattr(snapshot_archive, "save_messages_to_archive", failing_save)
    service = snapshot_refresh.SnapshotRefreshService()
    try:
        service.start(ACCOUNT, interval_seconds=30)
        assert entered.wait(5)
        proceed.set()
        failed = _wait_status(service, lambda s: s["phase"] == "failed")
        assert failed["phase"] == "failed"
        assert failed["error"]["stage"] == "archive"
        assert "synthetic cold archive failure" in failed["error"]["message"]
    finally:
        proceed.set()
        service.stop_and_join(ACCOUNT)

    require_account_idle(rig.account)
    require_snapshot_generation_idle(rig.gen1)
    assert snapshot_archive.read_archive_state(rig.account) is None


def test_stop_during_cold_archive_preserves_atomicity_and_releases_leases(tmp_path, monkeypatch):
    """Stopping mid-cold-archive must leave archive_state uncommitted and release all holds."""
    rig = _setup_multi_shard_rig(tmp_path, monkeypatch, shards=4, rows_per_shard=50)
    entered = threading.Event()
    orig_save = snapshot_archive.save_messages_to_archive

    def slow_save(directory, account, peer, rows):
        entered.set()
        time.sleep(0.15)
        return orig_save(directory, account, peer, rows)

    monkeypatch.setattr(snapshot_archive, "save_messages_to_archive", slow_save)
    service = snapshot_refresh.SnapshotRefreshService()
    try:
        service.start(ACCOUNT, interval_seconds=30)
        assert entered.wait(5)
        service.stop_and_join(ACCOUNT)
    finally:
        service.stop_and_join(ACCOUNT)

    assert service.status(ACCOUNT)["phase"] == "stopped"
    assert snapshot_archive.read_archive_state(rig.account) is None
    require_account_idle(rig.account)
    require_snapshot_generation_idle(rig.gen1)


def test_cold_archive_tail_does_not_overwrite_newly_published_generation_phase(tmp_path, monkeypatch):
    """If rev 1 cold archive finishes while rev 2 is published (in _emit_new_messages before enqueue), rev 2 stays archiving."""
    rig = _setup_multi_shard_rig(tmp_path, monkeypatch, shards=3, rows_per_shard=40)
    rev1_archive_paused = threading.Event()
    allow_rev1_archive_finish = threading.Event()
    rev2_in_emit = threading.Event()
    allow_rev2_emit_finish = threading.Event()
    rev1_tail_done = threading.Event()

    service = snapshot_refresh.SnapshotRefreshService()
    orig_archive = service._archive
    orig_emit = service._emit_new_messages
    orig_hold = snapshot_refresh.hold_snapshot_generation

    from contextlib import contextmanager

    @contextmanager
    def tracked_hold(account_dir, generation):
        with orig_hold(account_dir, generation):
            yield
        if generation == rig.gen1 and allow_rev1_archive_finish.is_set() and rev2_in_emit.is_set():
            # Hold closed inside drain_cold_archive's finally right before its tail lock block.
            rev1_tail_done.set()

    def gated_archive(state, account_dir, generation, *, background=False):
        res = orig_archive(state, account_dir, generation, background=background)
        if generation == rig.gen1:
            # Pause right after rev 1 archive finishes so we can align drain_cold_archive's
            # tail transition with rev 2's publish -> _emit_new_messages window.
            rev1_archive_paused.set()
            assert allow_rev1_archive_finish.wait(5)
        return res

    def gated_emit(**kwargs):
        rev2_in_emit.set()
        assert allow_rev2_emit_finish.wait(5)
        return orig_emit(**kwargs)

    monkeypatch.setattr(service, "_archive", gated_archive)
    monkeypatch.setattr(service, "_emit_new_messages", gated_emit)
    monkeypatch.setattr(snapshot_refresh, "hold_snapshot_generation", tracked_hold)

    try:
        service.start(ACCOUNT, interval_seconds=30)
        assert rev1_archive_paused.wait(5)

        # Trigger live WAL update for rev 2 while rev 1 cold archive is still running.
        table0 = f"Msg_{md5(b'wxid_peer_0').hexdigest()}"
        with closing(sqlite3.connect(rig.shard_plains[0])) as db, db:
            db.execute(
                f"INSERT INTO {table0} VALUES(?, ?, 1, ?, 2, ?, 'RACE_WINDOW_MSG', NULL)",
                (rig.rows_per_shard + 1, 999777, rig.rows_per_shard + 1, int(time.time())),
            )
        wal_path = rig.paths["message_0.db"].with_name("message_0.db-wal")
        wal_path.write_bytes(_committed_wal(_pages(rig.shard_plains[0].read_bytes(), rig.salts["message_0.db"])))

        # Wait until rev 2 has published (state['generation']=gen2, phase='archiving') and paused in _emit_new_messages.
        assert rev2_in_emit.wait(5)
        assert get_current_snapshot(rig.account)["revision"] == 2
        rev2_gen = service.status(ACCOUNT)["generation"]
        assert rev2_gen != rig.gen1.name

        # Release rev 1 archive while rev 2 is still in _emit_new_messages (before rev 2 is enqueued/pending).
        allow_rev1_archive_finish.set()
        assert rev1_tail_done.wait(5)
        # Wait until rev 1's archive_generation commits and drain_cold_archive runs its tail check.
        deadline = time.perf_counter() + 5.0
        while time.perf_counter() < deadline:
            if service.status(ACCOUNT)["archive_generation"] == rig.gen1.name:
                break
            time.sleep(0.01)
        time.sleep(0.05)

        mid_status = service.status(ACCOUNT)
        assert mid_status["generation"] == rev2_gen
        assert mid_status["archive_generation"] == rig.gen1.name
        assert mid_status["phase"] == "archiving", f"rev 1 tail clobbered rev 2 phase: {mid_status}"
        assert mid_status["running"] is True

        # Let rev 2 finish _emit_new_messages and archive cleanly.
        allow_rev2_emit_finish.set()
        settled = _wait_status(
            service,
            lambda s: s["phase"] == "waiting" and s["revision"] == 2 and s["archive_generation"] == rev2_gen,
        )
        assert settled["phase"] == "waiting"
        assert settled["archive_generation"] == rev2_gen
    finally:
        allow_rev1_archive_finish.set()
        allow_rev2_emit_finish.set()
        service.stop_and_join(ACCOUNT)

    require_account_idle(rig.account)
    for gen_dir in rig.generations.iterdir():
        require_snapshot_generation_idle(gen_dir)
