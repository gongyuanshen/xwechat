"""Tests for Item 15: comparing two published contact snapshots for one account."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import threading

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from wechat_decrypt_tool import snapshot_diff, snapshot_retention
from wechat_decrypt_tool.routers.chat_contacts import router as contacts_router
from wechat_decrypt_tool.snapshot_diff import (
    SnapshotDiffCancelled,
    SnapshotDiffError,
    compare_account_contact_snapshots,
)
from wechat_decrypt_tool.snapshot_file_protection import seal_snapshot_file
from wechat_decrypt_tool.snapshot_registry import (
    OUTPUT_FINGERPRINT_VERSION,
    publish_snapshot,
    require_account_idle,
    require_snapshot_generation_idle,
)
from wechat_decrypt_tool.snapshot_retention import reclaim_snapshot_history


ACCOUNT_A = "wxid_diff_alpha"
ACCOUNT_B = "wxid_diff_beta"


def _create_contact_db(
    db_path: Path,
    rows: list[tuple[str, str, str, str, int, int, int, str, str, str]],
    *,
    create_contact_table: bool = True,
) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(db_path)) as conn, conn:
        if create_contact_table:
            conn.execute(
                """
                CREATE TABLE contact (
                    username TEXT,
                    remark TEXT,
                    nick_name TEXT,
                    alias TEXT,
                    local_type INTEGER,
                    verify_flag INTEGER,
                    flag INTEGER,
                    quan_pin TEXT,
                    big_head_url TEXT,
                    small_head_url TEXT,
                    description TEXT DEFAULT '',
                    extra_buffer BLOB DEFAULT x''
                )
                """
            )
            conn.executemany(
                """
                INSERT INTO contact (
                    username, remark, nick_name, alias, local_type,
                    verify_flag, flag, quan_pin, big_head_url, small_head_url
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                rows,
            )
        else:
            conn.execute("CREATE TABLE unrelated (id INTEGER PRIMARY KEY)")


def _create_session_db(db_path: Path, usernames: list[str]) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(db_path)) as conn, conn:
        conn.execute("CREATE TABLE SessionTable (username TEXT, sort_timestamp INTEGER)")
        conn.executemany(
            "INSERT INTO SessionTable (username, sort_timestamp) VALUES (?, ?)",
            [(u, 1700000000) for u in usernames],
        )


def _sha256_file(path: Path) -> dict[str, object]:
    data = path.read_bytes()
    return {"size": len(data), "sha256": hashlib.sha256(data).hexdigest()}


def _build_contact_generation(
    output: Path,
    account: str,
    suffix: str,
    contacts: list[tuple[str, str, str, str, int, int, int, str, str, str]],
    *,
    observed_at: str | None = "2026-12-15T09:00:00+00:00",
    source_path: Path | None = None,
    session_usernames: list[str] | None = None,
    include_contact_db: bool = True,
    integrity_check_ok: bool = True,
    with_fingerprint: bool = True,
    create_contact_table: bool = True,
    hardlink_contact_from: Path | None = None,
    import_mode: str | None = None,
) -> tuple[Path, dict]:
    generation = output / "verified_snapshots" / ("generation-" + suffix * 32)
    db_dir = generation / "databases" / account
    db_dir.mkdir(parents=True, exist_ok=True)

    source_dir = source_path if source_path is not None else (output / "sources" / account / "db_storage")
    (generation / "ownership.json").write_text(
        json.dumps(
            {
                "version": 1,
                "account": account,
                "source_db_storage_path": str(source_dir),
            }
        ),
        encoding="utf-8",
    )
    if import_mode is not None:
        (db_dir / "_source.json").write_text(
            json.dumps({"import_mode": import_mode, "db_storage_path": str(source_dir)}),
            encoding="utf-8",
        )

    db_diagnostics: dict[str, dict] = {}
    source_manifest: dict[str, dict] = {}

    def register_db(path: Path, *, ok: bool = True) -> None:
        entry = {
            "success": True,
            "key_authenticated": True,
            "output_path": str(path),
            "source_db_path": str(source_dir / path.name),
            "diagnostics": {"integrity_check_ok": ok, "path": str(path)},
            "output_header_debug": {"path": str(path)},
        }
        if with_fingerprint:
            entry["output_fingerprint"] = _sha256_file(path)
        db_diagnostics[path.name] = entry
        source_manifest[path.name] = {"size": path.stat().st_size}

    if include_contact_db:
        contact_db = db_dir / "contact.db"
        if hardlink_contact_from is not None:
            seal_snapshot_file(hardlink_contact_from)
            os.link(hardlink_contact_from, contact_db)
        else:
            _create_contact_db(contact_db, contacts, create_contact_table=create_contact_table)
        register_db(contact_db, ok=integrity_check_ok)
    else:
        message_db = db_dir / "message_0.db"
        with closing(sqlite3.connect(message_db)) as conn, conn:
            conn.execute("CREATE TABLE Name2Id (user_name TEXT)")
        register_db(message_db, ok=True)

    if session_usernames is not None:
        session_db = db_dir / "session.db"
        _create_session_db(session_db, session_usernames)
        register_db(session_db, ok=True)

    manifest: dict = {
        "status": "success",
        "account": account,
        "account_path": str(db_dir),
        "generation_path": str(generation),
        "guarantee": "stable_observation",
        "source_unchanged": True,
        "total_databases": len(db_diagnostics),
        "manifest": source_manifest,
        "db_diagnostics": db_diagnostics,
    }
    if observed_at is not None:
        manifest["observation_completed_at"] = observed_at
    if with_fingerprint:
        manifest["output_fingerprint_version"] = OUTPUT_FINGERPRINT_VERSION

    (generation / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return generation, manifest


def _publish(output: Path, account: str, suffix: str, contacts: list, **kwargs) -> tuple[Path, dict, dict]:
    generation, manifest = _build_contact_generation(output, account, suffix, contacts, **kwargs)
    pointer = publish_snapshot(output / "databases" / account, manifest)
    return generation, manifest, pointer


def _friend(
    username: str,
    nick_name: str,
    remark: str = "",
    *,
    alias: str = "",
    avatar: str = "https://example.invalid/a1.jpg",
) -> tuple[str, str, str, str, int, int, int, str, str, str]:
    return (username, remark, nick_name, alias, 1, 0, 0, "pinyin", avatar, avatar)


@pytest.fixture
def env_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    data_dir = tmp_path / "data"
    output_dir = tmp_path / "output"
    monkeypatch.setenv("WECHAT_TOOL_DATA_DIR", str(data_dir))
    monkeypatch.setenv("WECHAT_TOOL_OUTPUT_DIR", str(output_dir))
    for acct in (ACCOUNT_A, ACCOUNT_B):
        (output_dir / "databases" / acct).mkdir(parents=True, exist_ok=True)
    return output_dir


@pytest.fixture
def local_client(env_root: Path) -> TestClient:
    app = FastAPI()
    app.include_router(contacts_router)
    with TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 45123)) as client:
        yield client


def test_first_snapshot_and_zero_snapshots_report_no_baseline(env_root: Path, local_client: TestClient):
    # 0 published snapshots
    resp0 = local_client.get("/api/chat/contacts/changes", params={"account": ACCOUNT_A})
    assert resp0.status_code == 200
    body0 = resp0.json()
    assert body0["status"] == "no_baseline"
    assert body0["currentSnapshot"] is None
    assert body0["previousSnapshot"] is None
    assert body0["items"] == []

    # 1 published snapshot + an untracked candidate + staging dir (both must be excluded)
    g1, _, _ = _publish(
        env_root,
        ACCOUNT_A,
        "1",
        [_friend("wxid_alice", "Alice", "同事")],
        observed_at="2026-12-14T08:00:00+00:00",
    )
    _build_contact_generation(
        env_root,
        ACCOUNT_A,
        "9",
        [_friend("wxid_ghost", "Untracked")],
        observed_at="2026-12-14T09:00:00+00:00",
    )
    staging = env_root / "verified_snapshots" / ".snapshot-inprogress"
    staging.mkdir(parents=True)
    (staging / "partial.txt").write_text("partial", encoding="utf-8")

    resp1 = local_client.get("/api/chat/contacts/changes", params={"account": ACCOUNT_A})
    assert resp1.status_code == 200
    body1 = resp1.json()
    assert body1["status"] == "no_baseline"
    assert body1["currentSnapshot"]["id"] == g1.name
    assert body1["currentSnapshot"]["observedAt"] == "2026-12-14T08:00:00.000+00:00"
    assert body1["previousSnapshot"] is None
    assert body1["items"] == []
    require_snapshot_generation_idle(g1)
    require_account_idle(env_root / "databases" / ACCOUNT_A)


def test_combined_edits_same_names_grouping_search_pagination_and_idempotency(
    env_root: Path,
    local_client: TestClient,
):
    prev_contacts = [
        _friend("wxid_wang", "小王", "老王", alias="wang_id"),
        _friend("wxid_same_1", "张伟", "客户A"),
        _friend("wxid_same_2", "张伟", "客户A"),
        _friend("wxid_absent", "已消失联系人", "旧同事"),
        _friend("wxid_avatar_only", "头像变化人", "备注不变", avatar="https://example.invalid/old.jpg"),
    ]
    curr_contacts = [
        # Nickname changed + remark cleared -> MUST produce 1 row with 2 diffs
        _friend("wxid_wang", "王明", "", alias="wang_id"),
        # Same-name contact #1 changes nickname; #2 stays identical -> NEVER merged
        _friend("wxid_same_1", "张伟-新昵称", "客户A"),
        _friend("wxid_same_2", "张伟", "客户A"),
        # Same-name contact #3 added
        _friend("wxid_same_3", "张伟", "新客户"),
        # Avatar URL changed ONLY -> MUST NOT appear in diff
        _friend("wxid_avatar_only", "头像变化人", "备注不变", avatar="https://example.invalid/new.jpg"),
    ]

    g1, _, _ = _publish(
        env_root,
        ACCOUNT_A,
        "1",
        prev_contacts,
        observed_at="2026-12-14T10:00:00+00:00",
        session_usernames=["10001@chatroom"],  # session-only group must NEVER be synthesized into diff
    )
    g2, _, _ = _publish(
        env_root,
        ACCOUNT_A,
        "2",
        curr_contacts,
        observed_at="2026-12-15T10:00:00+00:00",
        session_usernames=["10002@chatroom"],  # session-only group must NEVER be synthesized into diff
    )

    def snapshot_files() -> dict[Path, bytes]:
        return {
            p: p.read_bytes()
            for p in env_root.rglob("*")
            if p.is_file() and not p.is_relative_to(env_root / "logs")
        }

    before_files = snapshot_files()

    resp1 = local_client.get("/api/chat/contacts/changes", params={"account": ACCOUNT_A})
    assert resp1.status_code == 200
    body1 = resp1.json()
    assert body1["status"] == "ok"
    assert body1["previousSnapshot"]["id"] == g1.name
    assert body1["previousSnapshot"]["observedAt"] == "2026-12-14T10:00:00.000+00:00"
    assert body1["currentSnapshot"]["id"] == g2.name
    assert body1["currentSnapshot"]["observedAt"] == "2026-12-15T10:00:00.000+00:00"
    assert body1["counts"] == {
        "total": 4,
        "added": 1,
        "absent": 1,
        "changed": 2,
        "changedFields": 3,
        "nicknameChanged": 2,
        "remarkChanged": 1,
        "previousContactCount": 5,
        "currentContactCount": 5,
    }

    by_user = {item["username"]: item for item in body1["items"]}
    assert set(by_user) == {"wxid_wang", "wxid_same_1", "wxid_same_3", "wxid_absent"}
    assert "wxid_avatar_only" not in by_user
    assert "wxid_same_2" not in by_user
    assert "10001@chatroom" not in by_user
    assert "10002@chatroom" not in by_user
    # Ensure no avatar URLs are exposed in diff payload
    for item in body1["items"]:
        assert "avatar" not in item and "avatarLink" not in item

    # Nickname change + cleared remark in ONE row with TWO diffs
    wang = by_user["wxid_wang"]
    assert wang["category"] == "changed"
    assert wang["inCurrentSnapshot"] is True
    assert wang["previousNickname"] == "小王"
    assert wang["currentNickname"] == "王明"
    assert wang["previousRemark"] == "老王"
    assert wang["currentRemark"] == ""
    assert wang["changes"] == [
        {"field": "nickname", "label": "昵称", "oldValue": "小王", "newValue": "王明", "cleared": False},
        {"field": "remark", "label": "备注", "oldValue": "老王", "newValue": "", "cleared": True},
    ]

    assert by_user["wxid_same_1"]["category"] == "changed"
    assert by_user["wxid_same_3"]["category"] == "added"
    assert by_user["wxid_same_3"]["inCurrentSnapshot"] is True
    assert by_user["wxid_absent"]["category"] == "absent"
    assert by_user["wxid_absent"]["inCurrentSnapshot"] is False

    # Search over OLD cleared value ("老王") and NEW value ("王明") computed on full diff before paging
    old_search = local_client.get(
        "/api/chat/contacts/changes",
        params={"account": ACCOUNT_A, "keyword": "老王", "limit": 1, "offset": 0},
    ).json()
    assert old_search["counts"]["total"] == 4
    assert old_search["filteredTotal"] == 1
    assert [row["username"] for row in old_search["items"]] == ["wxid_wang"]

    new_search = local_client.get(
        "/api/chat/contacts/changes",
        params={"account": ACCOUNT_A, "keyword": "王明"},
    ).json()
    assert [row["username"] for row in new_search["items"]] == ["wxid_wang"]

    # Category filter & pagination across full diff
    page1 = local_client.get(
        "/api/chat/contacts/changes",
        params={"account": ACCOUNT_A, "limit": 2, "offset": 0},
    ).json()
    page2 = local_client.get(
        "/api/chat/contacts/changes",
        params={"account": ACCOUNT_A, "limit": 2, "offset": 2},
    ).json()
    assert page1["hasMore"] is True and page1["nextOffset"] == 2
    assert page2["hasMore"] is False and page2["nextOffset"] == 4
    assert [r["username"] for r in page1["items"] + page2["items"]] == [r["username"] for r in body1["items"]]

    absent_only = local_client.get(
        "/api/chat/contacts/changes",
        params={"account": ACCOUNT_A, "category": "absent"},
    ).json()
    assert [r["username"] for r in absent_only["items"]] == ["wxid_absent"]

    # Repeat comparison is strictly idempotent and writes nothing to databases/snapshots/retention
    resp2 = local_client.get("/api/chat/contacts/changes", params={"account": ACCOUNT_A})
    assert resp2.json() == body1
    assert snapshot_files() == before_files
    require_snapshot_generation_idle(g1)
    require_snapshot_generation_idle(g2)
    require_account_idle(env_root / "databases" / ACCOUNT_A)


def test_identical_hardlinked_contact_db_returns_no_changes(env_root: Path, local_client: TestClient):
    contacts = [_friend("wxid_alice", "Alice", "朋友")]
    g1, _, _ = _publish(env_root, ACCOUNT_A, "1", contacts, observed_at="2026-12-14T10:00:00+00:00")
    g2, _, _ = _publish(
        env_root,
        ACCOUNT_A,
        "2",
        contacts,
        observed_at="2026-12-15T10:00:00+00:00",
        hardlink_contact_from=g1 / "databases" / ACCOUNT_A / "contact.db",
    )

    resp = local_client.get("/api/chat/contacts/changes", params={"account": ACCOUNT_A})
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "no_changes"
    assert body["previousSnapshot"]["id"] == g1.name
    assert body["currentSnapshot"]["id"] == g2.name
    assert body["counts"]["total"] == 0
    assert body["counts"]["previousContactCount"] == 1
    assert body["counts"]["currentContactCount"] == 1
    assert body["items"] == []


def test_expired_history_when_previous_snapshot_is_reclaimed_or_retiring(
    env_root: Path,
    local_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
):
    account_dir = env_root / "databases" / ACCOUNT_A
    g1, _, _ = _publish(env_root, ACCOUNT_A, "1", [_friend("wxid_a", "A1")])
    g2, _, _ = _publish(env_root, ACCOUNT_A, "2", [_friend("wxid_a", "A2")])

    # Reclaim G1 by setting KEEP_GENERATIONS=1
    monkeypatch.setattr(snapshot_retention, "KEEP_GENERATIONS", 1)
    reclaimed = reclaim_snapshot_history(account_dir)
    assert reclaimed["removed_generations"] == [g1.name]

    resp = local_client.get("/api/chat/contacts/changes", params={"account": ACCOUNT_A})
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "expired_history"
    assert body["currentSnapshot"]["id"] == g2.name
    assert body["previousSnapshot"] is None
    assert body["items"] == []

    # Also test explicit request for a reclaimed generation when newer history exists
    monkeypatch.setattr(snapshot_retention, "KEEP_GENERATIONS", 3)
    g3, _, _ = _publish(env_root, ACCOUNT_A, "3", [_friend("wxid_a", "A3")])
    resp_old = local_client.get(
        "/api/chat/contacts/changes",
        params={"account": ACCOUNT_A, "previous_generation": g1.name},
    )
    assert resp_old.status_code == 200
    assert resp_old.json()["status"] == "expired_history"
    # Default now compares g2 vs g3
    resp_default = local_client.get("/api/chat/contacts/changes", params={"account": ACCOUNT_A})
    assert resp_default.json()["status"] == "ok"
    assert resp_default.json()["previousSnapshot"]["id"] == g2.name
    assert resp_default.json()["currentSnapshot"]["id"] == g3.name


def test_cleanup_race_defers_reclamation_during_read_and_releases_without_extending_retention(
    env_root: Path,
):
    account_dir = env_root / "databases" / ACCOUNT_A
    g1, _, _ = _publish(env_root, ACCOUNT_A, "1", [_friend("wxid_a", "OldName")])
    g2, _, _ = _publish(env_root, ACCOUNT_A, "2", [_friend("wxid_a", "NewName")])
    g3, m3 = _build_contact_generation(env_root, ACCOUNT_A, "3", [_friend("wxid_a", "ThirdName")])
    g4, m4 = _build_contact_generation(env_root, ACCOUNT_A, "4", [_friend("wxid_a", "FourthName")])

    entered_read = threading.Event()
    allow_finish = threading.Event()
    from wechat_decrypt_tool.routers.chat_contacts import load_snapshot_contacts_map

    def pausing_loader(contact_db_path: Path, **kwargs):
        if contact_db_path.is_relative_to(g1):
            entered_read.set()
            assert allow_finish.wait(5), "timed out waiting for cleanup race"
        return load_snapshot_contacts_map(contact_db_path, **kwargs)

    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(
            compare_account_contact_snapshots,
            ACCOUNT_A,
            contact_loader=pausing_loader,
        )
        try:
            assert entered_read.wait(5)
            # _PUBLISH_LOCK MUST NOT be held during SQLite reads: publishing g3 & g4 succeeds!
            publish_snapshot(account_dir, m3)
            publish_snapshot(account_dir, m4)
            # Retention cleanup sees g1 exceeds KEEP_GENERATIONS=3, but MUST defer g1 while diff holds lease!
            during = reclaim_snapshot_history(account_dir)
            assert during == {"removed_generations": [], "deferred_generations": [g1.name]}
            assert g1.is_dir()
        finally:
            allow_finish.set()
        result = future.result(timeout=5)

    assert result["status"] == "ok"
    assert result["previousSnapshot"]["id"] == g1.name
    assert result["currentSnapshot"]["id"] == g2.name
    assert result["items"][0]["changes"][0]["oldValue"] == "OldName"
    assert result["items"][0]["changes"][0]["newValue"] == "NewName"

    # Both leases are released immediately without extending retention
    require_snapshot_generation_idle(g1)
    require_snapshot_generation_idle(g2)
    require_account_idle(account_dir)
    after = reclaim_snapshot_history(account_dir)
    assert after == {"removed_generations": [g1.name], "deferred_generations": []}
    assert not g1.exists()


def test_cleanup_race_before_lease_acquisition_returns_expired_history_cleanly(
    env_root: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    account_dir = env_root / "databases" / ACCOUNT_A
    g1, _, _ = _publish(env_root, ACCOUNT_A, "1", [_friend("wxid_a", "OldName")])
    g2, _, _ = _publish(env_root, ACCOUNT_A, "2", [_friend("wxid_a", "NewName")])

    def retire_g1_before_lease():
        monkeypatch.setattr(snapshot_retention, "KEEP_GENERATIONS", 1)
        assert reclaim_snapshot_history(account_dir)["removed_generations"] == [g1.name]

    result = compare_account_contact_snapshots(
        ACCOUNT_A,
        before_lease_hook=retire_g1_before_lease,
    )
    assert result["status"] == "expired_history"
    assert result["items"] == []
    assert result["previousSnapshot"] is None
    require_snapshot_generation_idle(g2)
    require_account_idle(account_dir)


def test_cancellation_aborts_and_releases_both_leases(env_root: Path):
    account_dir = env_root / "databases" / ACCOUNT_A
    g1, _, _ = _publish(env_root, ACCOUNT_A, "1", [_friend("wxid_a", "OldName")])
    g2, _, _ = _publish(env_root, ACCOUNT_A, "2", [_friend("wxid_a", "NewName")])
    cancel = threading.Event()

    def cancelling_loader(contact_db_path: Path, **kwargs):
        cancel.set()
        if kwargs.get("cancel_event") is not None and kwargs["cancel_event"].is_set():
            raise kwargs["on_cancelled"]()
        return {}

    with pytest.raises(SnapshotDiffCancelled):
        compare_account_contact_snapshots(
            ACCOUNT_A,
            cancel_event=cancel,
            contact_loader=cancelling_loader,
        )

    require_snapshot_generation_idle(g1)
    require_snapshot_generation_idle(g2)
    require_account_idle(account_dir)


def test_mismatched_account_source_import_and_rejected_paths(env_root: Path, local_client: TestClient):
    # Account A has 2 snapshots from source_1; Account B has 1 snapshot with same contact name
    src_1 = env_root / "sources" / "machine1" / "db_storage"
    src_2 = env_root / "sources" / "machine2" / "db_storage"
    g_a1, _, _ = _publish(env_root, ACCOUNT_A, "1", [_friend("wxid_shared_name", "同名好友")], source_path=src_1)
    g_a2, _, _ = _publish(env_root, ACCOUNT_A, "2", [_friend("wxid_shared_name", "同名好友-B")], source_path=src_2)
    g_b1, _, _ = _publish(env_root, ACCOUNT_B, "3", [_friend("wxid_shared_name", "同名好友")])

    # G_a1 (src_1) and G_a2 (src_2) have different source_db_storage_path -> MUST NOT compare across sources!
    mismatch_default = local_client.get("/api/chat/contacts/changes", params={"account": ACCOUNT_A})
    assert mismatch_default.status_code == 200
    assert mismatch_default.json()["status"] == "no_baseline"
    assert mismatch_default.json()["items"] == []

    # Explicit mismatched source generation -> 409
    mismatch_explicit = local_client.get(
        "/api/chat/contacts/changes",
        params={"account": ACCOUNT_A, "previous_generation": g_a1.name},
    )
    assert mismatch_explicit.status_code == 409
    assert mismatch_explicit.json()["detail"]["code"] == "mismatched_snapshot_lineage"

    # Explicit foreign account generation -> 409
    foreign_explicit = local_client.get(
        "/api/chat/contacts/changes",
        params={"account": ACCOUNT_A, "previous_generation": g_b1.name},
    )
    assert foreign_explicit.status_code == 409
    assert foreign_explicit.json()["detail"]["code"] == "mismatched_snapshot_lineage"

    # Imported account (_source.json import_mode=manual_import) -> no_baseline, never diffs raw DBs
    imported_dir = env_root / "databases" / "wxid_imported"
    imported_dir.mkdir(parents=True)
    (imported_dir / "_source.json").write_text(json.dumps({"import_mode": "manual_import"}), encoding="utf-8")
    _create_contact_db(imported_dir / "contact.db", [_friend("wxid_imp", "Imported")])
    imp_resp = local_client.get("/api/chat/contacts/changes", params={"account": "wxid_imported"})
    assert imp_resp.status_code == 200
    assert imp_resp.json()["status"] == "no_baseline"

    # Frontend database paths or path-like generation IDs MUST be rejected with 422
    bad_path = local_client.get(
        "/api/chat/contacts/changes",
        params={"account": ACCOUNT_A, "db_path": str(g_a1 / "databases" / ACCOUNT_A / "contact.db")},
    )
    assert bad_path.status_code == 422
    bad_gen = local_client.get(
        "/api/chat/contacts/changes",
        params={"account": ACCOUNT_A, "previous_generation": "../verified_snapshots/x"},
    )
    assert bad_gen.status_code == 422

    # Non-loopback client MUST be rejected by local_only (403)
    app = FastAPI()
    app.include_router(contacts_router)
    with TestClient(app, base_url="http://127.0.0.1", client=("192.0.2.50", 45000)) as remote:
        assert remote.get("/api/chat/contacts/changes", params={"account": ACCOUNT_A}).status_code == 403


def test_corrupt_or_incomplete_contact_db_raises_error_never_mass_disappearance(
    env_root: Path,
    local_client: TestClient,
):
    account_dir = env_root / "databases" / ACCOUNT_A
    # Case 1: contact.db corrupted in place after publication (must fail with 500 read_failed, NOT report all contacts absent!)
    g1, _, _ = _publish(
        env_root,
        ACCOUNT_A,
        "1",
        [_friend(f"wxid_u{i}", f"User {i}") for i in range(10)],
        with_fingerprint=False,
    )
    g2, _, _ = _publish(
        env_root,
        ACCOUNT_A,
        "2",
        [_friend(f"wxid_u{i}", f"User {i}") for i in range(10)],
        with_fingerprint=False,
    )
    corrupt_target = g2 / "databases" / ACCOUNT_A / "contact.db"
    corrupt_target.write_bytes(b"not a valid sqlite database at all" * 64)

    resp = local_client.get("/api/chat/contacts/changes", params={"account": ACCOUNT_A})
    assert resp.status_code == 500
    assert resp.json()["detail"]["code"] == "read_failed"
    require_snapshot_generation_idle(g1)
    require_snapshot_generation_idle(g2)
    require_account_idle(account_dir)

    # Case 2: contact.db missing required contact table
    g3, _, _ = _publish(
        env_root,
        ACCOUNT_B,
        "3",
        [_friend("wxid_b1", "Bob")],
    )
    g4, _, _ = _publish(
        env_root,
        ACCOUNT_B,
        "4",
        [],
        create_contact_table=False,
    )
    resp_missing_tbl = local_client.get("/api/chat/contacts/changes", params={"account": ACCOUNT_B})
    assert resp_missing_tbl.status_code == 500
    assert resp_missing_tbl.json()["detail"]["code"] == "read_failed"
    require_snapshot_generation_idle(g3)
    require_snapshot_generation_idle(g4)
    require_account_idle(env_root / "databases" / ACCOUNT_B)

    # Case 3: manifest missing contact.db diagnostics completely
    acct_c = "wxid_diff_gamma"
    (env_root / "databases" / acct_c).mkdir(parents=True)
    _publish(env_root, acct_c, "5", [_friend("wxid_c1", "Carol")])
    _publish(env_root, acct_c, "6", [], include_contact_db=False)
    resp_missing_db = local_client.get("/api/chat/contacts/changes", params={"account": acct_c})
    assert resp_missing_db.status_code == 500
    assert resp_missing_db.json()["detail"]["code"] == "read_failed"
    require_account_idle(env_root / "databases" / acct_c)

    # Case 4: fingerprint mismatch on tampered contact.db
    acct_d = "wxid_diff_delta"
    (env_root / "databases" / acct_d).mkdir(parents=True)
    g7, _, _ = _publish(env_root, acct_d, "7", [_friend("wxid_d1", "Dave")], with_fingerprint=True)
    g8, _, _ = _publish(env_root, acct_d, "8", [_friend("wxid_d1", "Dave")], with_fingerprint=True)
    # Tamper same-size bytes in g8 contact.db so size matches manifest but sha256 fails!
    tampered = g8 / "databases" / acct_d / "contact.db"
    raw = bytearray(tampered.read_bytes())
    raw[-1] ^= 0xFF
    tampered.write_bytes(bytes(raw))
    with pytest.raises(SnapshotDiffError) as exc_info:
        compare_account_contact_snapshots(acct_d)
    assert exc_info.value.status_code == 500
    assert exc_info.value.code == "read_failed"
    require_snapshot_generation_idle(g7)
    require_snapshot_generation_idle(g8)
    require_account_idle(env_root / "databases" / acct_d)


def test_untracked_snapshot_cleanup_does_not_affect_published_contact_diff(env_root: Path):
    from wechat_decrypt_tool.snapshot_retention import reclaim_untracked_snapshots

    account_dir = env_root / "databases" / ACCOUNT_A
    g1, _, _ = _publish(env_root, ACCOUNT_A, "1", [_friend("wxid_a", "OldName")])
    g2, _, _ = _publish(env_root, ACCOUNT_A, "2", [_friend("wxid_a", "NewName")])
    untracked, _ = _build_contact_generation(env_root, ACCOUNT_A, "9", [_friend("wxid_a", "UntrackedName")])

    reclaimed = reclaim_untracked_snapshots(account_dir)
    assert reclaimed["removed_generations"] == [untracked.name]
    assert not untracked.exists()
    assert g1.is_dir() and g2.is_dir()

    diff = compare_account_contact_snapshots(ACCOUNT_A)
    assert diff["status"] == "ok"
    assert diff["currentSnapshot"]["id"] == g2.name
    assert diff["previousSnapshot"]["id"] == g1.name
    assert len(diff["items"]) == 1
    assert diff["items"][0]["username"] == "wxid_a"
    assert diff["items"][0]["currentNickname"] == "NewName"
    require_snapshot_generation_idle(g1)
    require_snapshot_generation_idle(g2)
    require_account_idle(account_dir)
