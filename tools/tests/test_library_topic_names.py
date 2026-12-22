"""Tests for Task 15.2a: resolved contact/session display names in library topic searches & matches."""
from __future__ import annotations

from contextlib import closing
import sqlite3

from fastapi.testclient import TestClient
import pytest

from tools.seed_ui_search import A, EPOCH, OTHER, PEER, seed
from wechat_decrypt_tool.ai import service
from wechat_decrypt_tool.ai.storage import AIStore
from wechat_decrypt_tool.api import app


@pytest.fixture
def library_client(tmp_path, monkeypatch):
    root = tmp_path / "output"
    monkeypatch.setenv("WECHAT_TOOL_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("WECHAT_TOOL_OUTPUT_DIR", str(root))
    seed(root)
    store = AIStore(root / "ai")
    monkeypatch.setattr(service, "_service", service.AIService(store=store))
    client = TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 8080))
    try:
        yield client, root / "databases" / A, store
    finally:
        client.close()


def test_library_searches_and_topic_matches_resolve_contact_and_group_display_names(
    library_client,
) -> None:
    client, db_dir, _store = library_client
    params = {"account": A}

    # Add a group chat contact row to verify @chatroom names are also resolved cleanly.
    group_id = "99887766@chatroom"
    with closing(sqlite3.connect(db_dir / "contact.db")) as db, db:
        db.execute(
            "INSERT INTO contact (username, remark, nick_name, alias, local_type, flag) "
            "VALUES (?, '项目核心群', '原群名', '', 1, 3)",
            (group_id,),
        )

    folder_id = client.post("/api/library/folders", params=params, json={"name": "专题"}).json()["id"]

    # Create 3 saved searches: 1:1 conversation, group conversation, and global keyword search.
    peer_search = client.post(
        "/api/library/searches",
        params=params,
        json={
            "name": "私聊搜索",
            "criteria": {
                "scope": "conversation",
                "username": PEER,
                "query": "松针",
                "retrieval_mode": "keyword",
                "render_types": "",
            },
        },
    ).json()
    group_search = client.post(
        "/api/library/searches",
        params=params,
        json={
            "name": "群聊搜索",
            "criteria": {
                "scope": "conversation",
                "username": group_id,
                "query": "不存在的词",
                "retrieval_mode": "keyword",
                "render_types": "",
            },
        },
    ).json()
    global_search = client.post(
        "/api/library/searches",
        params=params,
        json={
            "name": "全局搜索",
            "criteria": {
                "scope": "global",
                "username": "",
                "query": "青杉",
                "retrieval_mode": "keyword",
                "render_types": "file",
                "start_time": EPOCH - 480,
                "end_time": EPOCH - 60,
            },
        },
    ).json()

    # GET /api/library/searches resolves conversation_name without mutating criteria.
    listed = client.get("/api/library/searches", params=params)
    assert listed.status_code == 200, listed.text
    by_id = {entry["id"]: entry for entry in listed.json()}
    assert by_id[peer_search["id"]]["conversation_name"] == "林舟"
    assert by_id[peer_search["id"]]["criteria"]["username"] == PEER
    assert by_id[group_search["id"]]["conversation_name"] == "项目核心群"
    assert by_id[group_search["id"]]["criteria"]["username"] == group_id
    assert "conversation_name" not in by_id[global_search["id"]]

    # POST /api/library/folders/{id}/matches attaches conversation_name on candidates
    # without mutating source or breaking archival comparison.
    assert client.put(
        f"/api/library/folders/{folder_id}/search",
        params=params,
        json={"search_id": global_search["id"]},
    ).status_code == 200
    matches_resp = client.post(
        f"/api/library/folders/{folder_id}/matches",
        params=params,
        json={"search_id": global_search["id"]},
    )
    assert matches_resp.status_code == 200, matches_resp.text
    matches = matches_resp.json()
    assert matches["candidates"]
    expected_names = {PEER: "林舟", OTHER: "设计小组"}
    for candidate in matches["candidates"]:
        uname = candidate["source"]["username"]
        assert candidate["conversation_name"] == expected_names[uname]
        assert "conversation_name" not in candidate["source"]
        assert "sender_name" not in candidate["source"]

    # Archiving one candidate keeps pure source and removes it cleanly on subsequent check.
    first_sig = matches["candidates"][0]["signature"]
    archive_resp = client.post(
        f"/api/library/folders/{folder_id}/matches",
        params=params,
        json={
            "search_id": global_search["id"],
            "token": matches["token"],
            "as_of": matches["as_of"],
            "selected": [first_sig],
        },
    )
    assert archive_resp.status_code == 200, archive_resp.text
    assert len(archive_resp.json()["candidates"]) == len(matches["candidates"]) - 1

    # Conversation-scoped search with 0 hits still resolves conversation_name from contact.db.
    assert client.put(
        f"/api/library/folders/{folder_id}/search",
        params=params,
        json={"search_id": group_search["id"]},
    ).status_code == 200
    empty_group = client.post(
        f"/api/library/folders/{folder_id}/matches",
        params=params,
        json={"search_id": group_search["id"]},
    )
    assert empty_group.status_code == 200, empty_group.text
    assert empty_group.json()["conversation_name"] == "项目核心群"
    assert empty_group.json()["candidates"] == []


def test_library_searches_handles_application_only_account_without_chat_snapshot(
    library_client,
) -> None:
    client, _db_dir, store = library_client
    orphan = "wxid_restored_only"
    with store.transaction() as db:
        from wechat_decrypt_tool.library_service import LibraryService

        svc = LibraryService(service.get_ai_service(), lambda value: value)
        svc.put(
            db,
            "library_search",
            {
                "id": "orphan-search-1",
                "account": orphan,
                "name": "仅应用资料账号搜索",
                "criteria": {
                    "scope": "conversation",
                    "username": "wxid_some_peer",
                    "query": "合同",
                    "retrieval_mode": "keyword",
                    "render_types": "text",
                    "sender": "",
                    "session_type": "",
                    "start_time": None,
                    "end_time": None,
                    "relative_days": None,
                },
                "created_at": 1,
                "updated_at": 1,
            },
        )

    resp = client.get("/api/library/searches", params={"account": orphan})
    assert resp.status_code == 200, resp.text
    entries = resp.json()
    assert len(entries) == 1
    assert entries[0]["criteria"]["username"] == "wxid_some_peer"
    assert "conversation_name" not in entries[0]


def test_topic_matches_batches_original_message_reads_per_shard(library_client, monkeypatch) -> None:
    from tools.seed_ui_search import table
    from wechat_decrypt_tool.chat_search_index import _build_worker

    client, db_dir, _store = library_client
    params = {"account": A}
    keyword = "批合并验证"

    # Seed 10 hits across two tables in message_0.db and 5 hits in message_1.db.
    with closing(sqlite3.connect(db_dir / "message_0.db")) as db0, db0:
        for i in range(1, 6):
            db0.execute(
                f"INSERT INTO {table(PEER)} VALUES (?,?,?,?,?,0,2,?,NULL,NULL)",
                (600 + i, 910600 + i, 1, EPOCH + 500 + i, 600 + i, f"{keyword} 甲消息 {i}"),
            )
            db0.execute(
                f"INSERT INTO {table(OTHER)} VALUES (?,?,?,?,?,0,2,?,NULL,NULL)",
                (620 + i, 910620 + i, 1, EPOCH + 520 + i, 620 + i, f"{keyword} 乙消息 {i}"),
            )
    shard1 = db_dir / "message_1.db"
    with closing(sqlite3.connect(shard1)) as db1, db1:
        db1.execute("CREATE TABLE Name2Id (user_name TEXT NOT NULL)")
        db1.executemany("INSERT INTO Name2Id VALUES (?)", [(A,), (PEER,)])
        db1.execute(
            f"CREATE TABLE {table(PEER)} (local_id INTEGER PRIMARY KEY, server_id INTEGER, "
            "local_type INTEGER, create_time INTEGER, sort_seq INTEGER, is_sender INTEGER, "
            "real_sender_id INTEGER, message_content TEXT, compress_content BLOB, packed_info_data BLOB)"
        )
        for i in range(1, 6):
            db1.execute(
                f"INSERT INTO {table(PEER)} VALUES (?,?,?,?,?,0,2,?,NULL,NULL)",
                (700 + i, 910700 + i, 1, EPOCH + 540 + i, 700 + i, f"{keyword} 丙分片消息 {i}"),
            )
    _build_worker(db_dir, rebuild=True)

    folder_id = client.post("/api/library/folders", params=params, json={"name": "批量专题"}).json()["id"]
    search_id = client.post(
        "/api/library/searches",
        params=params,
        json={
            "name": "批量关键词",
            "criteria": {
                "scope": "global",
                "username": "",
                "query": keyword,
                "retrieval_mode": "keyword",
                "render_types": "text",
            },
        },
    ).json()["id"]
    assert client.put(f"/api/library/folders/{folder_id}/search", params=params, json={"search_id": search_id}).status_code == 200

    opened_shards: list[str] = []
    from wechat_decrypt_tool.routers import library as library_router
    orig_open = library_router.open_sqlite_readonly

    def tracking_open(path, *args, **kwargs):
        opened_shards.append(str(path))
        return orig_open(path, *args, **kwargs)

    monkeypatch.setattr(library_router, "open_sqlite_readonly", tracking_open)

    resp = client.post(
        f"/api/library/folders/{folder_id}/matches",
        params=params,
        json={"search_id": search_id, "limit": 50},
    )
    assert resp.status_code == 200, resp.text
    payload = resp.json()
    assert payload["complete"] is True
    assert payload["scanned"] == 15
    assert len(payload["candidates"]) == 15
    # Each message shard (message_0.db & message_1.db) is opened ONCE, not 15 times!
    msg_opens = [p for p in opened_shards if "message_0.db" in p or "message_1.db" in p]
    assert len(msg_opens) == 2, msg_opens
