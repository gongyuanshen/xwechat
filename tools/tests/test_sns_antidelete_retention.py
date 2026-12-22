"""Comprehensive tests for Batch 9 Item 33: Moments Anti-Delete Local Read-Only Retention."""

from __future__ import annotations

import asyncio
from contextlib import closing
from datetime import datetime
import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
from xml.sax.saxutils import escape

from fastapi import FastAPI, HTTPException
import httpx
import pytest
import zstandard

from test_chat_export_formats import ACCOUNT, PEER, PEER_NAME, SECOND, rig
from wechat_decrypt_tool import sns_archive, snapshot_archive
from wechat_decrypt_tool.app_lock_access import AppLockAccessMiddleware
from wechat_decrypt_tool.credential_vault import get_credential_vault
from wechat_decrypt_tool.routers import sns
from wechat_decrypt_tool.snapshot_registry import (
    SnapshotReadMiddleware,
    SnapshotRegistryError,
    publish_snapshot,
    require_account_idle,
    require_snapshot_generation_idle,
)


def _post_xml(create_time: int, caption: str, *, post_type: int = 1, author: str = PEER, extra_nick: str = "") -> str:
    extra = f"<LocalExtraInfo><nickname>{escape(extra_nick)}</nickname></LocalExtraInfo>" if extra_nick else ""
    return (
        f"<root><TimelineObject><username>{escape(author)}</username>"
        f"<createTime>{create_time}</createTime>"
        f"<contentDesc>{escape(caption)}</contentDesc>"
        f"<ContentObject><type>{post_type}</type></ContentObject>"
        f"</TimelineObject>{extra}</root>"
    )


def _create_sns_db(db_path: Path, timeline_rows: list[tuple[int, str, object]], event_rows: list[tuple] = ()) -> None:
    with closing(sqlite3.connect(db_path)) as db, db:
        db.execute("DROP TABLE IF EXISTS SnsTimeLine")
        db.execute("DROP TABLE IF EXISTS SnsMessage_tmp3")
        db.execute("CREATE TABLE SnsTimeLine(tid INTEGER PRIMARY KEY, user_name TEXT, content)")
        db.execute(
            """
            CREATE TABLE SnsMessage_tmp3(
                local_id INTEGER PRIMARY KEY, client_id, create_time INTEGER, type INTEGER, feed_id INTEGER,
                from_username TEXT, from_nickname TEXT, to_username TEXT COLLATE NOCASE, to_nickname TEXT,
                content TEXT, comment_id INTEGER, del_status INTEGER, is_relative_me INTEGER
            )
            """
        )
        if timeline_rows:
            db.executemany("INSERT INTO SnsTimeLine VALUES (?, ?, ?)", timeline_rows)
        if event_rows:
            db.executemany(
                "INSERT INTO SnsMessage_tmp3 VALUES(NULL, ?, ?, ?, ?, ?, ?, ?, '我', ?, 7, 0, 1)",
                event_rows,
            )


def _build_generation(
    account_dir: Path,
    suffix: str,
    timeline_rows: list[tuple[int, str, object]],
    event_rows: list[tuple] = (),
) -> tuple[Path, dict]:
    output = account_dir.parents[1]
    generation = output / "verified_snapshots" / ("generation-" + suffix * 32)
    database_dir = generation / "databases" / account_dir.name
    database_dir.mkdir(parents=True)
    for name in ("session.db", "contact.db", "message_0.db"):
        shutil.copyfile(account_dir / name, database_dir / name)
    _create_sns_db(database_dir / "sns.db", timeline_rows, event_rows)

    db_files = sorted(database_dir.glob("*.db"))
    manifest = {
        "status": "success",
        "account": account_dir.name,
        "account_path": str(database_dir),
        "generation_path": str(generation),
        "guarantee": "stable_observation",
        "source_unchanged": True,
        "total_databases": len(db_files),
        "manifest": {path.name: {"size": path.stat().st_size} for path in db_files},
        "db_diagnostics": {
            path.name: {
                "success": True,
                "key_authenticated": True,
                "output_path": str(path),
                "diagnostics": {"integrity_check_ok": True},
            }
            for path in db_files
        },
    }
    (generation / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return generation, manifest


def _sha256_and_mtime(path: Path) -> tuple[str, int, int]:
    st = path.stat()
    return hashlib.sha256(path.read_bytes()).hexdigest(), int(st.st_mtime_ns), int(st.st_size)


def test_default_off_and_never_modifies_sns_db(rig):
    account_dir = rig[0]
    ts_a = int(datetime(2025, 5, 1, 10, 0).timestamp())
    ts_b = int(datetime(2025, 5, 1, 11, 0).timestamp())
    tid_a = -10
    tid_b = -11
    u64_a = str(tid_a & 0xFFFFFFFFFFFFFFFF)
    u64_b = str(tid_b & 0xFFFFFFFFFFFFFFFF)

    gen1, manifest1 = _build_generation(
        account_dir,
        "1",
        [
            (tid_a, PEER, _post_xml(ts_a, "保留帖子 A")),
            (tid_b, SECOND, _post_xml(ts_b, "三天可见消失帖子 B", author=SECOND, extra_nick="二号好友")),
            (-12, PEER, _post_xml(ts_a, "封面更新", post_type=7)),
        ],
        [
            ("ev-b", ts_b + 60, 2, tid_b, SECOND, "二号好友", ACCOUNT, "评论了已消失动态 B"),
            ("ev-a", ts_a + 60, 1, tid_a, PEER, PEER_NAME, ACCOUNT, ""),
        ],
    )
    gen2, manifest2 = _build_generation(
        account_dir,
        "2",
        [(tid_a, PEER, _post_xml(ts_a, "保留帖子 A"))],
        [
            ("ev-b", ts_b + 60, 2, tid_b, SECOND, "二号好友", ACCOUNT, "评论了已消失动态 B"),
            ("ev-a", ts_a + 60, 1, tid_a, PEER, PEER_NAME, ACCOUNT, ""),
        ],
    )
    gen1_sns = gen1 / "databases" / account_dir.name / "sns.db"
    gen2_sns = gen2 / "databases" / account_dir.name / "sns.db"
    gen1_before = _sha256_and_mtime(gen1_sns)
    gen2_before = _sha256_and_mtime(gen2_sns)

    # Gen 1 published: default OFF creates no sns_retention.db file.
    publish_snapshot(account_dir, manifest1)
    assert not sns_archive.get_sns_retention_db_path(account_dir).exists()
    status_default = sns.api_get_sns_retention(account=ACCOUNT)
    assert status_default["enabled"] is False
    assert status_default["retainedCount"] == 0
    assert status_default["disappearedCount"] == 0
    assert not sns_archive.get_sns_retention_db_path(account_dir).exists()

    # While OFF, publishing Gen 2 shows only A and interaction for B is missing.
    publish_snapshot(account_dir, manifest2)
    off_tl = sns.list_sns_timeline(account=ACCOUNT)
    assert [p["id"] for p in off_tl["timeline"]] == [u64_a]
    assert off_tl["retentionEnabled"] is False
    off_ev = {item["postId"]: item for item in sns.list_sns_interactions(ACCOUNT)["items"]}
    assert off_ev[u64_b]["postState"] == "missing"
    assert off_ev[u64_b]["postRetainedOnly"] is False

    # Back to Gen 1, turn ON retention -> archives A & B (skips type=7 cover).
    publish_snapshot(account_dir, manifest1)
    enabled_status = sns.api_update_sns_retention(
        sns.SnsRetentionSettingsRequest(account=ACCOUNT, enabled=True)
    )
    assert enabled_status["enabled"] is True
    assert enabled_status["retainedCount"] == 2
    assert enabled_status["disappearedCount"] == 0

    # Publish Gen 2 (only A remains in sns.db).
    publish_snapshot(account_dir, manifest2)

    # Timeline shows BOTH A (live) and B (retainedOnly + badge).
    on_tl = sns.list_sns_timeline(account=ACCOUNT)
    assert on_tl["retentionEnabled"] is True
    by_id = {item["id"]: item for item in on_tl["timeline"]}
    assert list(by_id.keys()) == [u64_a, u64_b]
    assert by_id[u64_a]["retainedOnly"] is False
    assert by_id[u64_a]["retainedLabel"] == ""
    assert by_id[u64_b]["retainedOnly"] is True
    assert by_id[u64_b]["retainedLabel"] == "本地留存 · 当前快照不可见"
    assert by_id[u64_b]["contentDesc"] == "三天可见消失帖子 B"

    # Filter "仅看已消失动态" shows ONLY B.
    only_disappeared = sns.list_sns_timeline(account=ACCOUNT, retained_only=True)
    assert [item["id"] for item in only_disappeared["timeline"]] == [u64_b]
    assert only_disappeared["timeline"][0]["retainedOnly"] is True

    # Keyword + author filter also work on retained_only.
    assert [item["id"] for item in sns.list_sns_timeline(account=ACCOUNT, retained_only=True, keyword="三天可见")["timeline"]] == [u64_b]
    assert sns.list_sns_timeline(account=ACCOUNT, retained_only=True, keyword="不存在")["timeline"] == []
    assert [item["id"] for item in sns.list_sns_timeline(account=ACCOUNT, retained_only=True, usernames=SECOND)["timeline"]] == [u64_b]
    assert sns.list_sns_timeline(account=ACCOUNT, retained_only=True, usernames=PEER)["timeline"] == []

    # Users sidebar keeps SECOND (even though SECOND has 0 posts in Gen 2 sns.db).
    users = {u["username"]: u for u in sns.list_sns_users(account=ACCOUNT)["items"]}
    assert SECOND in users and users[SECOND]["postCount"] == 1
    assert PEER in users and users[PEER]["postCount"] == 1

    # Calendar counts include B when ON and only B when retained_only=True.
    cal_all = sns.sns_calendar(2025, 5, account=ACCOUNT)
    assert cal_all["total"] == 2 and cal_all["counts"] == {"2025-05-01": 2}
    cal_ret = sns.sns_calendar(2025, 5, account=ACCOUNT, retained_only=True)
    assert cal_ret["total"] == 1 and cal_ret["counts"] == {"2025-05-01": 1}

    # Interactions ("与我有关") marks B as available + postRetainedOnly=True and jump locates B.
    interactions = sns.list_sns_interactions(ACCOUNT)
    by_post = {item["postId"]: item for item in interactions["items"]}
    assert by_post[u64_b]["postState"] == "available"
    assert by_post[u64_b]["postRetainedOnly"] is True
    assert by_post[u64_a]["postState"] == "available"
    assert by_post[u64_a]["postRetainedOnly"] is False

    jump_resp = sns.list_sns_timeline(account=ACCOUNT, post_id=u64_b)
    assert len(jump_resp["timeline"]) == 1
    assert jump_resp["timeline"][0]["id"] == u64_b
    assert jump_resp["timeline"][0]["retainedOnly"] is True
    assert jump_resp["timeline"][0]["retainedLabel"] == "本地留存 · 当前快照不可见"
    assert jump_resp["snapshotVersion"] == interactions["snapshotVersion"]

    # Retention status reports exact retainedCount=2, disappearedCount=1.
    mid_status = sns.api_get_sns_retention(account=ACCOUNT)
    assert mid_status["enabled"] is True
    assert mid_status["retainedCount"] == 2
    assert mid_status["disappearedCount"] == 1

    # Turning OFF immediately returns to current snapshot only (only A).
    off_status = sns.api_update_sns_retention(
        sns.SnsRetentionSettingsRequest(account=ACCOUNT, enabled=False)
    )
    assert off_status["enabled"] is False
    assert [item["id"] for item in sns.list_sns_timeline(account=ACCOUNT)["timeline"]] == [u64_a]
    assert sns.list_sns_timeline(account=ACCOUNT, retained_only=True)["timeline"] == []
    assert sns.list_sns_timeline(account=ACCOUNT, post_id=u64_b)["timeline"] == []
    assert sns.sns_calendar(2025, 5, account=ACCOUNT)["total"] == 1
    off_ev2 = {item["postId"]: item for item in sns.list_sns_interactions(ACCOUNT)["items"]}
    assert off_ev2[u64_b]["postState"] == "missing"
    assert off_ev2[u64_b]["postRetainedOnly"] is False

    # Turning back ON restores B, then explicit CLEAR removes B immediately without re-archiving current snapshot.
    sns.api_update_sns_retention(sns.SnsRetentionSettingsRequest(account=ACCOUNT, enabled=True))
    assert [item["id"] for item in sns.list_sns_timeline(account=ACCOUNT)["timeline"]] == [u64_a, u64_b]

    cleared = sns.api_clear_sns_retention(account=ACCOUNT)
    assert cleared["clearedPosts"] == 2
    assert cleared["retainedCount"] == 0
    assert cleared["disappearedCount"] == 0
    assert cleared["recoveredFromCorruption"] is False

    after_clear_tl = sns.list_sns_timeline(account=ACCOUNT)
    assert [item["id"] for item in after_clear_tl["timeline"]] == [u64_a]
    assert sns.list_sns_timeline(account=ACCOUNT, retained_only=True)["timeline"] == []
    assert sns.api_get_sns_retention(account=ACCOUNT)["retainedCount"] == 0
    after_clear_ev = {item["postId"]: item for item in sns.list_sns_interactions(ACCOUNT)["items"]}
    assert after_clear_ev[u64_b]["postState"] == "missing"

    # HARD REDLINE: neither Gen 1 nor Gen 2 sns.db was ever modified.
    assert _sha256_and_mtime(gen1_sns) == gen1_before
    assert _sha256_and_mtime(gen2_sns) == gen2_before
    require_account_idle(account_dir)
    require_snapshot_generation_idle(gen1)
    require_snapshot_generation_idle(gen2)


def test_unsigned_64bit_boundaries_and_zstd_blob_content_preserved(rig):
    account_dir = rig[0]
    ts = int(datetime(2025, 6, 15, 9, 30).timestamp())
    # Exercise full unsigned 64-bit boundary space: max u64, 2^63, max i64, and negative i64.
    boundary_tids = [
        -1,                   # 18446744073709551615 (2^64 - 1)
        -(1 << 63),           # 9223372036854775808  (2^63)
        (1 << 63) - 1,        # 9223372036854775807  (2^63 - 1)
        -3,                   # 18446744073709551613
    ]
    u64_ids = [str(t & 0xFFFFFFFFFFFFFFFF) for t in boundary_tids]
    compressed_xml = sqlite3.Binary(
        zstandard.ZstdCompressor().compress(_post_xml(ts, "压缩BLOB动态内容").encode("utf-8"))
    )

    gen1, manifest1 = _build_generation(
        account_dir,
        "a",
        [
            (boundary_tids[0], PEER, _post_xml(ts, "u64最大边界")),
            (boundary_tids[1], PEER, compressed_xml),
            (boundary_tids[2], PEER, _post_xml(ts, "i64最大正边界")),
            (boundary_tids[3], PEER, _post_xml(ts, "保留的基准动态")),
        ],
        [
            ("ev-max", ts + 10, 2, boundary_tids[0], PEER, PEER_NAME, ACCOUNT, "边界互动1"),
            ("ev-min", ts + 20, 4, boundary_tids[1], PEER, PEER_NAME, ACCOUNT, ""),
        ],
    )
    gen2, manifest2 = _build_generation(
        account_dir,
        "b",
        [(boundary_tids[3], PEER, _post_xml(ts, "保留的基准动态"))],
        [
            ("ev-max", ts + 10, 2, boundary_tids[0], PEER, PEER_NAME, ACCOUNT, "边界互动1"),
            ("ev-min", ts + 20, 4, boundary_tids[1], PEER, PEER_NAME, ACCOUNT, ""),
        ],
    )

    publish_snapshot(account_dir, manifest1)
    sns.api_update_sns_retention(sns.SnsRetentionSettingsRequest(account=ACCOUNT, enabled=True))
    publish_snapshot(account_dir, manifest2)

    disappeared = sns.list_sns_timeline(account=ACCOUNT, retained_only=True)["timeline"]
    by_id = {item["id"]: item for item in disappeared}
    assert set(by_id.keys()) == {u64_ids[0], u64_ids[1], u64_ids[2]}
    assert by_id[u64_ids[0]]["contentDesc"] == "u64最大边界"
    assert by_id[u64_ids[1]]["contentDesc"] == "压缩BLOB动态内容"
    assert by_id[u64_ids[2]]["contentDesc"] == "i64最大正边界"

    # Lookup each boundary post ID directly as unsigned decimal string.
    for expected_id in u64_ids[:3]:
        found = sns.list_sns_timeline(account=ACCOUNT, post_id=expected_id)["timeline"]
        assert len(found) == 1 and found[0]["id"] == expected_id and found[0]["retainedOnly"] is True

    # Verify interactions carry exact 64-bit unsigned postId strings and resolve to retained posts.
    events_by_post = {item["postId"]: item for item in sns.list_sns_interactions(ACCOUNT)["items"]}
    assert events_by_post[u64_ids[0]]["postState"] == "available"
    assert events_by_post[u64_ids[0]]["postRetainedOnly"] is True
    assert events_by_post[u64_ids[1]]["postState"] == "available"
    assert events_by_post[u64_ids[1]]["postRetainedOnly"] is True


def test_corrupt_retention_db_raises_explicit_error_and_clear_recovers(rig):
    account_dir = rig[0]
    ts = int(datetime(2025, 7, 1, 12, 0).timestamp())
    _create_sns_db(
        account_dir / "sns.db",
        [(100, PEER, _post_xml(ts, "正常当前快照动态"))],
        [("ev-1", ts + 10, 2, 100, PEER, PEER_NAME, ACCOUNT, "评论")],
    )
    sns_before = _sha256_and_mtime(account_dir / "sns.db")
    ret_path = sns_archive.get_sns_retention_db_path(account_dir)

    # 1) Garbage bytes in sns_retention.db -> MUST surface HTTP 500 across ALL SNS endpoints.
    ret_path.write_bytes(b"not a valid sqlite database payload")
    for fn in (
        lambda: sns.api_get_sns_retention(account=ACCOUNT),
        lambda: sns.api_update_sns_retention(sns.SnsRetentionSettingsRequest(account=ACCOUNT, enabled=True)),
        lambda: sns.list_sns_timeline(account=ACCOUNT),
        lambda: sns.list_sns_timeline(account=ACCOUNT, retained_only=True),
        lambda: sns.list_sns_interactions(ACCOUNT),
        lambda: sns.sns_calendar(2025, 7, account=ACCOUNT),
        lambda: sns.list_sns_users(account=ACCOUNT),
    ):
        with pytest.raises(HTTPException) as exc:
            fn()
        assert exc.value.status_code == 500
        assert "留存" in str(exc.value.detail)

    # 2) Truncated 0-byte sns_retention.db -> MUST NOT silently heal into empty default.
    ret_path.write_bytes(b"")
    with pytest.raises(HTTPException) as exc:
        sns.list_sns_timeline(account=ACCOUNT)
    assert exc.value.status_code == 500

    # 3) Valid SQLite DB missing required table -> MUST surface explicit schema error.
    ret_path.unlink()
    with closing(sqlite3.connect(ret_path)) as db, db:
        db.execute("CREATE TABLE unrelated(id INTEGER)")
    with pytest.raises(HTTPException) as exc:
        sns.api_get_sns_retention(account=ACCOUNT)
    assert exc.value.status_code == 500
    assert "结构" in str(exc.value.detail)

    # 4) Explicit user clear recovers cleanly without touching sns.db.
    recovered = sns.api_clear_sns_retention(account=ACCOUNT)
    assert recovered["recoveredFromCorruption"] is True
    assert recovered["enabled"] is False
    assert recovered["retainedCount"] == 0
    assert not ret_path.exists()
    assert _sha256_and_mtime(account_dir / "sns.db") == sns_before
    assert [p["id"] for p in sns.list_sns_timeline(account=ACCOUNT)["timeline"]] == ["100"]
    require_account_idle(account_dir)


def test_account_isolation_for_retention_settings_and_posts(rig):
    acc_a_dir = rig[0]
    ts = int(datetime(2025, 8, 1, 8, 0).timestamp())
    _create_sns_db(
        acc_a_dir / "sns.db",
        [(10, PEER, _post_xml(ts, "账号A动态1")), (11, PEER, _post_xml(ts + 10, "账号A将被删动态2"))],
    )
    gen1_a, m1_a = _build_generation(
        acc_a_dir,
        "c",
        [(10, PEER, _post_xml(ts, "账号A动态1")), (11, PEER, _post_xml(ts + 10, "账号A将被删动态2"))],
    )
    gen2_a, m2_a = _build_generation(
        acc_a_dir,
        "d",
        [(10, PEER, _post_xml(ts, "账号A动态1"))],
    )
    publish_snapshot(acc_a_dir, m1_a)
    sns.api_update_sns_retention(sns.SnsRetentionSettingsRequest(account=ACCOUNT, enabled=True))
    publish_snapshot(acc_a_dir, m2_a)

    # Create isolated second account directory.
    acc_b_dir = acc_a_dir.parent / SECOND
    acc_b_dir.mkdir()
    (acc_b_dir / "account.json").write_text(json.dumps({"username": SECOND}), encoding="utf-8")
    (acc_b_dir / "_source.json").write_text('{"import_mode":"manual_import"}', encoding="utf-8")
    for name in ("session.db", "contact.db", "message_0.db"):
        shutil.copyfile(acc_a_dir / name, acc_b_dir / name)
    _create_sns_db(acc_b_dir / "sns.db", [(20, PEER, _post_xml(ts, "账号B专属动态"))])

    # Account B defaults to OFF and sees only its own post.
    assert sns.api_get_sns_retention(account=SECOND)["enabled"] is False
    assert [p["id"] for p in sns.list_sns_timeline(account=SECOND)["timeline"]] == ["20"]

    # Even if Account A's sns_retention.db file were copied into Account B's dir,
    # row-level `account = ?` isolation ensures Account B NEVER reads Account A's config or posts.
    shutil.copyfile(
        sns_archive.get_sns_retention_db_path(acc_a_dir),
        sns_archive.get_sns_retention_db_path(acc_b_dir),
    )
    assert sns.api_get_sns_retention(account=SECOND)["enabled"] is False
    assert sns.api_get_sns_retention(account=SECOND)["retainedCount"] == 0
    sns.api_update_sns_retention(sns.SnsRetentionSettingsRequest(account=SECOND, enabled=True))
    tl_b = sns.list_sns_timeline(account=SECOND)["timeline"]
    assert [p["id"] for p in tl_b] == ["20"]
    assert sns.list_sns_timeline(account=SECOND, retained_only=True)["timeline"] == []
    # Account A still retains its disappeared post 11.
    assert [p["id"] for p in sns.list_sns_timeline(account=ACCOUNT, retained_only=True)["timeline"]] == ["11"]


def test_snapshot_archive_transactional_sns_archival_and_stop_boundary(rig):
    account_dir = rig[0]
    ts = int(datetime(2025, 9, 1, 9, 0).timestamp())
    gen1, m1 = _build_generation(
        account_dir,
        "e",
        [(101, PEER, _post_xml(ts, "世代1帖子A")), (102, PEER, _post_xml(ts + 60, "世代1帖子B"))],
    )
    gen2, m2 = _build_generation(
        account_dir,
        "f",
        [(101, PEER, _post_xml(ts, "世代1帖子A"))],
    )
    publish_snapshot(account_dir, m1)

    # 1) When retention is OFF, archive_published_snapshot does NOT create sns_retention.db.
    assert snapshot_archive.archive_published_snapshot(
        account_dir, gen1, progress=lambda _: None, stopped=lambda: False
    ) is not None
    assert not sns_archive.get_sns_retention_db_path(account_dir).exists()

    # 2) Enable retention (without scanning sns.db directly yet by clearing archive then testing generation archive).
    sns.api_update_sns_retention(sns.SnsRetentionSettingsRequest(account=ACCOUNT, enabled=True))
    sns.api_clear_sns_retention(account=ACCOUNT)
    # Remove state row so archive_published_snapshot performs the gen1 archival itself.
    with closing(sqlite3.connect(sns_archive.get_sns_retention_db_path(account_dir))) as db, db:
        db.execute("DELETE FROM sns_retention_state WHERE account = ?", (ACCOUNT,))

    # Interruption via stopped() returns None and commits nothing to sns_retained_posts/state.
    assert snapshot_archive.archive_published_snapshot(
        account_dir, gen1, progress=lambda _: None, stopped=lambda: True
    ) is None
    with closing(sqlite3.connect(sns_archive.get_sns_retention_db_path(account_dir))) as db:
        assert db.execute("SELECT COUNT(*) FROM sns_retained_posts WHERE account = ?", (ACCOUNT,)).fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM sns_retention_state WHERE account = ?", (ACCOUNT,)).fetchone()[0] == 0

    # Uninterrupted archive on gen1 succeeds even though message archive already recorded gen1.
    assert snapshot_archive.archive_published_snapshot(
        account_dir, gen1, progress=lambda _: None, stopped=lambda: False
    ) is not None
    with closing(sqlite3.connect(sns_archive.get_sns_retention_db_path(account_dir))) as db:
        assert db.execute("SELECT COUNT(*) FROM sns_retained_posts WHERE account = ?", (ACCOUNT,)).fetchone()[0] == 2
        assert db.execute("SELECT generation FROM sns_retention_state WHERE account = ?", (ACCOUNT,)).fetchone()[0] == gen1.name

    # Publish & archive Gen 2 (only post 101 remains).
    publish_snapshot(account_dir, m2)
    assert snapshot_archive.archive_published_snapshot(
        account_dir, gen2, progress=lambda _: None, stopped=lambda: False
    ) is not None

    tl = sns.list_sns_timeline(account=ACCOUNT)["timeline"]
    assert [(item["id"], item["retainedOnly"]) for item in tl] == [("102", True), ("101", False)]
    require_account_idle(account_dir)


def test_http_routes_enforce_app_lock_423_local_only_and_strict_validation(rig, monkeypatch):
    account_dir = rig[0]
    ts = int(datetime(2025, 10, 1, 10, 0).timestamp())
    _create_sns_db(
        account_dir / "sns.db",
        [(301, PEER, _post_xml(ts, "锁屏测试动态"))],
        [("ev-301", ts + 10, 1, 301, PEER, PEER_NAME, ACCOUNT, "")],
    )

    locked = {"value": False}

    class _FakeVault:
        def authorize_request(self):
            if locked["value"]:
                return 0, "APP_LOCK_LOCKED"
            return 1, None

        def request_epoch_is_current(self, epoch: int) -> bool:
            return not locked["value"] and epoch == 1

    monkeypatch.setattr("wechat_decrypt_tool.app_lock_access.get_credential_vault", lambda: _FakeVault())

    async def run():
        app = FastAPI()
        app.add_middleware(SnapshotReadMiddleware)
        app.add_middleware(AppLockAccessMiddleware, require_desktop_approval=False)
        app.include_router(sns.router)

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://127.0.0.1",
        ) as client:
            # Strict boolean validation rejects non-boolean enabled payload.
            bad_put = await client.put("/api/sns/retention", json={"account": ACCOUNT, "enabled": "yes"})
            assert bad_put.status_code == 422

            # Non-loopback Host is rejected by local_only (403).
            bad_host = await client.get(
                "/api/sns/retention",
                params={"account": ACCOUNT},
                headers={"host": "example.com"},
            )
            assert bad_host.status_code == 403

            # Normal unlocked flow works.
            r_get = await client.get("/api/sns/retention", params={"account": ACCOUNT})
            assert r_get.status_code == 200 and r_get.json()["enabled"] is False
            r_put = await client.put("/api/sns/retention", json={"account": ACCOUNT, "enabled": True})
            assert r_put.status_code == 200 and r_put.json()["enabled"] is True

            # Lock engaged -> ALL SNS endpoints return HTTP 423 with no-store.
            locked["value"] = True
            for method, path, kwargs in (
                ("GET", "/api/sns/retention", {"params": {"account": ACCOUNT}}),
                ("PUT", "/api/sns/retention", {"json": {"account": ACCOUNT, "enabled": False}}),
                ("DELETE", "/api/sns/retention", {"params": {"account": ACCOUNT}}),
                ("GET", "/api/sns/timeline", {"params": {"account": ACCOUNT, "retained_only": "true"}}),
                ("GET", "/api/sns/interactions", {"params": {"account": ACCOUNT}}),
                ("GET", "/api/sns/calendar", {"params": {"account": ACCOUNT, "year": 2025, "month": 10}}),
            ):
                resp = await client.request(method, path, **kwargs)
                assert resp.status_code == 423, f"{method} {path}: {resp.text}"
                assert resp.json()["code"] == "APP_LOCK_LOCKED"
                assert resp.headers.get("cache-control") == "no-store"

    asyncio.run(run())
    require_account_idle(account_dir)
