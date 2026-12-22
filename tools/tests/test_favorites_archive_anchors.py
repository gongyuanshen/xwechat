"""Backend tests for Batch 7 Item 29: Favorites archiving to Library/Matters, Topic citations, exact anchor resolution, and shared biz contract."""
from __future__ import annotations

import base64
from contextlib import closing
from hashlib import md5, sha256
from io import BytesIO
import json
from pathlib import Path
import sqlite3
from zipfile import ZipFile

from fastapi import HTTPException
from fastapi.testclient import TestClient
import pytest

from wechat_decrypt_tool import application_backup, credential_vault
from wechat_decrypt_tool.ai import agent_service, service as ai_service
from wechat_decrypt_tool.ai.storage import AIStore
from wechat_decrypt_tool.ai.topic_materials import TopicMaterials
from wechat_decrypt_tool.api import app
from wechat_decrypt_tool.routers import biz as biz_router

ACCOUNT_A = "wxid_fav_alpha"
ACCOUNT_B = "wxid_fav_beta"
PEER = "wxid_peer_lin"
GROUP_ROOM = "99887766@chatroom"
BASE_TIME = 1_700_000_000

BIG_FAV_CHAT_SID = 9007199254740993111
BIG_FAV_GROUP_SID = 9007199254740993112
BIG_FAV_LINK_SID = 9007199254740993113
BIG_FAV_FILE_SID = 9007199254740993114
BIG_FAV_NOTE_SID = 9007199254740993115
BIG_FAV_HISTORY_SID = 9007199254740993116
BIG_FAV_MISSING_SID = 9007199254740993117
BIG_FAV_DUP_SID = 9007199254740993118
BIG_FAV_CONFLICT_SID = 9007199254740993119

BIG_MSG_PEER_SID = 9007199254740993501
BIG_MSG_GROUP_SID = 9007199254740993502
BIG_MSG_LINK_SID = 9007199254740993503
BIG_MSG_HISTORY_SID = 9007199254740993504
BIG_MSG_DUP_SID = 9007199254740993505
BIG_MSG_MISSING_SID = 9007199254740993599

DEK_B64 = base64.b64encode(b"\x17" * 32).decode("ascii")


def _msg_table(username: str) -> str:
    return "Msg_" + md5(username.encode("utf-8")).hexdigest()


def _create_message_shard(path: Path, account: str, tables: dict[str, list[tuple]]) -> None:
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE Name2Id (user_name TEXT NOT NULL)")
        users = [account, *tables.keys(), PEER]
        db.executemany("INSERT INTO Name2Id VALUES (?)", [(u,) for u in dict.fromkeys(users)])
        for username, rows in tables.items():
            tbl = _msg_table(username)
            db.execute(
                f"CREATE TABLE {tbl} ("
                "local_id INTEGER PRIMARY KEY, server_id INTEGER, local_type INTEGER, "
                "sort_seq INTEGER, is_sender INTEGER, real_sender_id INTEGER, create_time INTEGER, "
                "message_content TEXT, compress_content BLOB, packed_info_data BLOB)"
            )
            db.executemany(f"INSERT INTO {tbl} VALUES (?,?,?,?,?,?,?,?,?,?)", rows)


@pytest.fixture
def fav_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    root = tmp_path / "output"
    db_root = root / "databases"
    dir_a = db_root / ACCOUNT_A
    dir_b = db_root / ACCOUNT_B
    dir_a.mkdir(parents=True)
    dir_b.mkdir(parents=True)

    monkeypatch.setenv("WECHAT_TOOL_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("WECHAT_TOOL_OUTPUT_DIR", str(root))
    store = AIStore(root / "ai")
    ai_svc = ai_service.AIService(store=store)
    ag_svc = agent_service.AgentService(ai_svc)
    monkeypatch.setattr(ai_service, "_service", ai_svc)
    monkeypatch.setattr(agent_service, "_agent", ag_svc)

    for acc_dir, acc_name, contacts in (
        (dir_a, ACCOUNT_A, [(PEER, "林舟备注", "林舟", ""), (GROUP_ROOM, "", "产品设计群", "")]),
        (dir_b, ACCOUNT_B, [("wxid_bob", "鲍勃", "Bob", "")]),
    ):
        (acc_dir / "account.json").write_text(
            json.dumps({"username": acc_name, "nickname": acc_name}, ensure_ascii=False),
            encoding="utf-8",
        )
        with closing(sqlite3.connect(acc_dir / "session.db")) as db, db:
            db.execute(
                "CREATE TABLE SessionTable(username TEXT, unread_count INT, is_hidden INT, "
                "summary TEXT, draft TEXT, last_timestamp INT, sort_timestamp INT, last_msg_type INT, "
                "last_msg_sub_type INT, last_msg_locald_id INT, last_msg_sender TEXT, last_sender_display_name TEXT)"
            )
            for u, _r, nick, _a in contacts:
                db.execute(
                    "INSERT INTO SessionTable VALUES(?,0,0,'','',?,?,1,0,1,?,?)",
                    (u, BASE_TIME + 5000, BASE_TIME + 5000, u, nick),
                )
        with closing(sqlite3.connect(acc_dir / "contact.db")) as db, db:
            db.execute(
                "CREATE TABLE contact(username TEXT PRIMARY KEY, remark TEXT, nick_name TEXT, alias TEXT, "
                "small_head_url TEXT, big_head_url TEXT, local_type INT, flag INT)"
            )
            db.executemany("INSERT INTO contact VALUES(?,?,?,?,'','',1,3)", contacts)

    # Account A message_0.db: deeply buried originals + 1,000 newer messages (>30 pages).
    peer_rows = [
        (5, BIG_MSG_PEER_SID, 1, 5, 0, 2, BASE_TIME + 5, "重要合同条款已确认，请周五前签字。", None, None),
        (6, BIG_MSG_LINK_SID, 49, 6, 0, 2, BASE_TIME + 6, "<msg><appmsg><title>架构设计规范</title></appmsg></msg>", None, None),
        (7, BIG_MSG_HISTORY_SID, 49, 7, 0, 2, BASE_TIME + 7, "<msg><appmsg><title>评审聊天记录</title></appmsg></msg>", None, None),
        (8, BIG_MSG_DUP_SID, 1, 8, 0, 2, BASE_TIME + 8, "重复服务端 ID 消息分片零", None, None),
        # Same text as missing favorite — must NEVER be matched by loose text!
        (9, 777001, 1, 9, 0, 2, BASE_TIME + 9, "已被删除原消息的同名文本干扰", None, None),
    ]
    for idx in range(100, 1100):
        peer_rows.append((idx, 200_000 + idx, 1, idx, idx % 2, 1 if idx % 2 else 2, BASE_TIME + idx, f"普通消息 #{idx}", None, None))

    group_rows = [
        (12, BIG_MSG_GROUP_SID, 1, 12, 0, 3, BASE_TIME + 12, f"{PEER}:\n群内发布窗口确定为周四晚八点。", None, None),
    ]
    _create_message_shard(dir_a / "message_0.db", ACCOUNT_A, {PEER: peer_rows, GROUP_ROOM: group_rows})

    # Account A message_1.db: duplicate server_id to test ambiguity.
    _create_message_shard(
        dir_a / "message_1.db",
        ACCOUNT_A,
        {PEER: [(201, BIG_MSG_DUP_SID, 1, 201, 0, 2, BASE_TIME + 201, "重复服务端 ID 消息分片一", None, None)]},
    )

    # Account A favorite.db covering text, group chat, link, file, note (ms timestamp), chatHistory, missing, dup, conflict.
    with closing(sqlite3.connect(dir_a / "favorite.db")) as db, db:
        db.execute(
            "CREATE TABLE fav_db_item ("
            "local_id INTEGER PRIMARY KEY, server_id INTEGER, type INTEGER, update_time INTEGER, "
            "content TEXT, source_id TEXT, sync_status INTEGER, upload_status INTEGER, "
            "fromusr TEXT, realchatname TEXT)"
        )
        db.execute(
            "CREATE TABLE fav_tag_db_item (local_id INTEGER PRIMARY KEY, server_id INTEGER, name TEXT, seq INTEGER)"
        )
        db.execute(
            "CREATE TABLE fav_bind_tag_db_item ("
            "tag_local_id INTEGER, tag_server_id INTEGER, fav_local_id INTEGER, fav_server_id INTEGER, op_code INTEGER)"
        )
        db.execute("INSERT INTO fav_tag_db_item VALUES (1, 101, '项目重点', 1)")
        db.execute("INSERT INTO fav_bind_tag_db_item VALUES (1, 101, 1, ?, 0)", (BIG_FAV_CHAT_SID,))
        db.execute("INSERT INTO fav_bind_tag_db_item VALUES (1, 101, 5, ?, 0)", (BIG_FAV_NOTE_SID,))

        fav_rows = [
            # 1: Direct private-chat text favorite with 64-bit server_id and 64-bit source_id -> exact anchor in message_0.
            (
                1, BIG_FAV_CHAT_SID, 1, BASE_TIME + 900,
                "<favitem type='1'><desc>重要合同条款已确认，请周五前签字。</desc><source><fromusr>" + PEER + "</fromusr></source></favitem>",
                str(BIG_MSG_PEER_SID), 0, 0, PEER, "",
            ),
            # 2: Group-chat favorite where realchatname holds @chatroom and XML holds <source><msgid>.
            (
                2, BIG_FAV_GROUP_SID, 1, BASE_TIME + 890,
                f"<favitem type='1'><desc>群内发布窗口确定为周四晚八点。</desc><source><fromusr>{PEER}</fromusr><realchatname>{GROUP_ROOM}</realchatname><msgid>{BIG_MSG_GROUP_SID}</msgid></source></favitem>",
                "", 0, 0, PEER, GROUP_ROOM,
            ),
            # 3: Link favorite backed by exact original message.
            (
                3, BIG_FAV_LINK_SID, 5, BASE_TIME + 880,
                "<favitem type='5'><title>架构设计规范</title><weburlitem><pagetitle>架构设计规范</pagetitle><pagedesc>接口鉴权与只读快照规范</pagedesc><link>https://docs.example.test/arch</link></weburlitem><source><fromusr>" + PEER + "</fromusr></source></favitem>",
                str(BIG_MSG_LINK_SID), 0, 0, PEER, "",
            ),
            # 4: File favorite without original message ID.
            (
                4, BIG_FAV_FILE_SID, 8, BASE_TIME + 870,
                "<favitem type='8'><datalist><dataitem datatype='8' dataid='f1'><datatitle>预算明细.xlsx</datatitle><datafmt>xlsx</datafmt><fullsize>24576</fullsize></dataitem></datalist></favitem>",
                "", 0, 0, PEER, "",
            ),
            # 5: Standalone Note (type=18) with millisecond timestamp and no chat message ID.
            (
                5, BIG_FAV_NOTE_SID, 18, (BASE_TIME + 860) * 1000,
                "<favitem type='18'><title>周五评审清单</title><datalist><dataitem datatype='1' dataid='n1'><datadesc>核对安全红线与性能基线</datadesc></dataitem></datalist></favitem>",
                "Note_local_only", 0, 0, ACCOUNT_A, "",
            ),
            # 6: Merged chat history snippet favorite (type=14) backed by exact original message.
            (
                6, BIG_FAV_HISTORY_SID, 14, BASE_TIME + 850,
                "<favitem type='14'><title>评审聊天记录</title><datalist>"
                "<dataitem datatype='1' dataid='c1'><sourcename>林舟</sourcename><sourcetime>2026-12-15 10:00</sourcetime><datadesc>方案 A 通过复核</datadesc></dataitem>"
                "<dataitem datatype='1' dataid='c2'><sourcename>我</sourcename><sourcetime>2026-12-15 10:05</sourcetime><datadesc>已排入下周发布</datadesc></dataitem>"
                "</datalist><source><fromusr>" + PEER + "</fromusr></source></favitem>",
                str(BIG_MSG_HISTORY_SID), 0, 0, PEER, "",
            ),
            # 7: Favorite whose original message is missing from snapshot (must NOT guess row 9 with same text!).
            (
                7, BIG_FAV_MISSING_SID, 1, BASE_TIME + 840,
                "<favitem type='1'><desc>已被删除原消息的同名文本干扰</desc><source><fromusr>" + PEER + "</fromusr></source></favitem>",
                str(BIG_MSG_MISSING_SID), 0, 0, PEER, "",
            ),
            # 8: Favorite whose source_id is duplicated across message_0 and message_1 -> ambiguous.
            (
                8, BIG_FAV_DUP_SID, 1, BASE_TIME + 830,
                "<favitem type='1'><desc>重复服务端 ID 消息</desc><source><fromusr>" + PEER + "</fromusr></source></favitem>",
                str(BIG_MSG_DUP_SID), 0, 0, PEER, "",
            ),
            # 9: Favorite with conflicting source_id vs XML <source><msgid> -> ambiguous.
            (
                9, BIG_FAV_CONFLICT_SID, 1, BASE_TIME + 820,
                f"<favitem type='1'><desc>冲突标识记录</desc><source><fromusr>{PEER}</fromusr><msgid>{BIG_MSG_GROUP_SID}</msgid></source></favitem>",
                str(BIG_MSG_PEER_SID), 0, 0, PEER, "",
            ),
        ]
        db.executemany("INSERT INTO fav_db_item VALUES (?,?,?,?,?,?,?,?,?,?)", fav_rows)

    # Account B has its own empty favorite.db (strict isolation).
    with closing(sqlite3.connect(dir_b / "favorite.db")) as db, db:
        db.execute(
            "CREATE TABLE fav_db_item ("
            "local_id INTEGER PRIMARY KEY, server_id INTEGER, type INTEGER, update_time INTEGER, "
            "content TEXT, source_id TEXT, sync_status INTEGER, upload_status INTEGER, "
            "fromusr TEXT, realchatname TEXT)"
        )

    client = TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 8080))
    try:
        yield client, store, ag_svc, dir_a, dir_b
    finally:
        client.close()


def test_favorites_exact_anchor_resolution_64bit_ids_and_explicit_missing_reasons(fav_env):
    client, _store, _ag, dir_a, _dir_b = fav_env
    fav_hash_before = sha256((dir_a / "favorite.db").read_bytes()).hexdigest()
    msg_hash_before = sha256((dir_a / "message_0.db").read_bytes()).hexdigest()

    resp = client.get("/api/favorites", params={"account": ACCOUNT_A, "limit": 50})
    assert resp.status_code == 200, resp.text
    # 64-bit IDs must be stringified in raw JSON so JS never loses precision.
    assert f'"{BIG_FAV_CHAT_SID}"' in resp.text
    assert f'"{BIG_MSG_PEER_SID}"' in resp.text
    assert f'"{BIG_MSG_GROUP_SID}"' in resp.text

    by_local = {item["localId"]: item for item in resp.json()["items"]}

    # 1: Private chat deep-history exact anchor.
    fav1 = by_local[1]
    assert fav1["serverIdStr"] == str(BIG_FAV_CHAT_SID)
    assert fav1["favoriteAnchor"] == f"favorite:1:{BIG_FAV_CHAT_SID}"
    assert fav1["anchorStatus"] == "available"
    assert fav1["anchorUsername"] == PEER
    assert fav1["anchorId"] == f"message_0:{_msg_table(PEER)}:5"
    assert fav1["anchorReason"] == ""

    # Confirm the resolved anchor opens the exact deep-history bubble (>30 pages back).
    around = client.get(
        "/api/chat/messages/around",
        params={"account": ACCOUNT_A, "username": fav1["anchorUsername"], "anchor_id": fav1["anchorId"], "before": 0, "after": 0},
    )
    assert around.status_code == 200, around.text
    assert around.json()["anchorId"] == fav1["anchorId"]
    assert "重要合同条款已确认" in around.json()["messages"][0]["content"]

    # 2: Group chat where realchatname carries @chatroom and XML carries <source><msgid>.
    fav2 = by_local[2]
    assert fav2["conversationUsername"] == GROUP_ROOM
    assert fav2["anchorStatus"] == "available"
    assert fav2["anchorUsername"] == GROUP_ROOM
    assert fav2["anchorId"] == f"message_0:{_msg_table(GROUP_ROOM)}:12"

    # 5: Standalone note -> explicit reason, no anchor.
    fav5 = by_local[5]
    assert fav5["anchorStatus"] == "missing"
    assert fav5["anchorId"] is None
    assert "笔记" in fav5["anchorReason"]

    # 7: Missing original message -> must NEVER guess row 9 with matching text!
    fav7 = by_local[7]
    assert fav7["anchorStatus"] == "missing"
    assert fav7["anchorId"] is None
    assert "未找到" in fav7["anchorReason"]

    # 8: Duplicate server_id across shards -> ambiguous.
    fav8 = by_local[8]
    assert fav8["anchorStatus"] == "ambiguous"
    assert fav8["anchorId"] is None
    assert "多条" in fav8["anchorReason"]

    # 9: Conflicting source_id vs XML msgid -> ambiguous.
    fav9 = by_local[9]
    assert fav9["anchorStatus"] == "ambiguous"
    assert fav9["anchorId"] is None
    assert "不一致" in fav9["anchorReason"]

    # Strictly read-only: source DB bytes untouched.
    assert sha256((dir_a / "favorite.db").read_bytes()).hexdigest() == fav_hash_before
    assert sha256((dir_a / "message_0.db").read_bytes()).hexdigest() == msg_hash_before


def test_favorites_corrupt_message_db_raises_500_instead_of_silent_missing(fav_env):
    client, _store, _ag, dir_a, _dir_b = fav_env
    (dir_a / "message_0.db").write_bytes(b"not a sqlite file")
    resp = client.get("/api/favorites", params={"account": ACCOUNT_A, "limit": 50})
    assert resp.status_code == 500
    assert "消息库" in resp.json()["detail"]


def test_favorites_corrupt_tag_table_returns_structured_500(fav_env):
    client, _store, _ag, dir_a, _dir_b = fav_env
    fav1 = client.get("/api/favorites", params={"account": ACCOUNT_A}).json()["items"][0]
    folder_id = client.post("/api/library/folders", params={"account": ACCOUNT_A}, json={"name": "标签损坏测试"}).json()["id"]

    # Break fav_tag_db_item columns so _load_tags raises sqlite3.OperationalError.
    with closing(sqlite3.connect(dir_a / "favorite.db")) as db, db:
        db.execute("DROP TABLE fav_tag_db_item")
        db.execute("CREATE TABLE fav_tag_db_item (broken_col INTEGER)")

    list_resp = client.get("/api/favorites", params={"account": ACCOUNT_A})
    assert list_resp.status_code == 500
    assert "favorite.db" in list_resp.json()["detail"]

    matter_resp = client.post(
        "/api/matters/source",
        params={"account": ACCOUNT_A},
        json={"username": fav1["favoriteSourceUsername"], "anchor": fav1["favoriteAnchor"]},
    )
    assert matter_resp.status_code == 500
    assert "favorite.db" in matter_resp.json()["detail"]

    lib_resp = client.post(
        "/api/library/items",
        params={"account": ACCOUNT_A},
        json={
            "folder_id": folder_id,
            "kind": "favorite",
            "source": {"username": fav1["favoriteSourceUsername"], "anchor": fav1["favoriteAnchor"]},
        },
    )
    assert lib_resp.status_code == 500
    assert "favorite.db" in lib_resp.json()["detail"]


def test_save_favorites_to_library_dossier_versions_agent_citations_and_exports(fav_env):
    client, store, ag_svc, _dir_a, _dir_b = fav_env
    params = {"account": ACCOUNT_A}

    favs = {item["localId"]: item for item in client.get("/api/favorites", params=params).json()["items"]}
    folder_id = client.post("/api/library/folders", params=params, json={"name": "合规专题"}).json()["id"]

    # Save 4 favorite kinds: Link (3), File (4), Note (5, ms ts), ChatHistory snippet (6).
    saved_items = {}
    for lid, custom_title in ((3, "架构设计规范收藏"), (4, "预算明细附件收藏"), (5, "周五评审清单笔记"), (6, "评审聊天记录摘录")):
        fav = favs[lid]
        resp = client.post(
            "/api/library/items",
            params=params,
            json={
                "folder_id": folder_id,
                "kind": "favorite",
                "title": custom_title,
                "notes": f"来自收藏 #{lid}",
                "tags": ["收藏归档"],
                "source": {
                    "username": fav["favoriteSourceUsername"],
                    "anchor": fav["favoriteAnchor"],
                },
            },
        )
        assert resp.status_code == 200, resp.text
        saved_items[lid] = resp.json()

    # Check provenance fields, Unix-second normalization for ms timestamp, and original_chat binding.
    link_item = saved_items[3]
    assert link_item["kind"] == "favorite"
    assert link_item["source"]["source_kind"] == "favorite"
    assert link_item["source"]["favorite_id"] == f"3:{BIG_FAV_LINK_SID}"
    assert link_item["source"]["url"] == "https://docs.example.test/arch"
    assert link_item["source"]["original_chat"]["anchor"] == f"message_0:{_msg_table(PEER)}:6"

    file_item = saved_items[4]
    assert "预算明细.xlsx" in file_item["content"]
    assert "original_chat" not in file_item["source"]

    note_item = saved_items[5]
    assert note_item["source"]["create_time"] == BASE_TIME + 860  # normalized from ms to seconds!
    assert "核对安全红线与性能基线" in note_item["content"]

    hist_item = saved_items[6]
    assert "方案 A 通过复核" in hist_item["content"]
    assert hist_item["source"]["original_chat"]["anchor"] == f"message_0:{_msg_table(PEER)}:7"

    # Favorite content is read-only; notes/verified edits succeed.
    bad_edit = client.patch(f"/api/library/items/{note_item['id']}", params=params, json={"content": "篡改原文"})
    assert bad_edit.status_code == 422
    assert "原始收藏内容不能修改" in bad_edit.json()["detail"]

    ok_edit = client.patch(f"/api/library/items/{note_item['id']}", params=params, json={"verified": True, "notes": "已核对"})
    assert ok_edit.status_code == 200 and ok_edit.json()["verified"] is True

    # Dossier diff and immutable version snapshot include all 4 saved favorites.
    dossier = client.get(f"/api/library/folders/{folder_id}/dossier", params=params).json()
    assert dossier["item_count"] == 4
    assert len(dossier["changes"]["added"]) == 4

    ver = client.post(
        f"/api/library/folders/{folder_id}/versions",
        params=params,
        json={"name": "含微信收藏首版", "expected_token": dossier["token"], "arrangements": "周五前复核", "conclusions": ""},
    )
    assert ver.status_code == 200, ver.text
    version = ver.json()
    assert len(version["items"]) == 4

    # Participate in Agent TopicMaterials & Report citations.
    run_id = "run-topic-fav-1"
    scope = {
        "folder_id": version["folder_id"],
        "folder_name": version["folder_name"],
        "version_id": version["id"],
        "version_name": version["name"],
        "version_number": version["number"],
        "saved_at": version["created_at"],
        "item_count": len(version["items"]),
    }
    store.put(
        "agent_thread",
        {
            "id": "thread-topic-fav-1",
            "account": ACCOUNT_A,
            "username": "",
            "origin": "agent",
            "title": "合规专题问答",
            "chat_scope": None,
            "library_scope": scope,
            "messages": [],
            "latest_run": run_id,
            "created": BASE_TIME + 1000,
            "updated_at": BASE_TIME + 1000,
        },
    )
    store.put(
        "agent_run",
        {
            "id": run_id,
            "account": ACCOUNT_A,
            "thread_id": "thread-topic-fav-1",
            "status": "running",
            "version": 1,
            "library_scope": scope,
            "created": BASE_TIME + 1000,
            "updated_at": BASE_TIME + 1000,
            "observations": [],
            "timeline": [],
            "references": {},
            "profile": {"name": "local", "provider": "local", "model": "qwen"},
        },
    )
    ag_svc.workspace.put(run_id, 1, "topic:snapshot", "topic_snapshot", version)
    materials = TopicMaterials(ag_svc, run_id, 1)
    listed = materials.list_materials()
    fav_entries = [m for m in listed["items"] if m["material_kind"] == "favorite" and m["component"] == "content"]
    assert len(fav_entries) == 4
    assert any(f"3:{BIG_FAV_LINK_SID}" in m["coverage"] for m in fav_entries)

    hits = materials.search_materials("核对安全红线")
    assert hits["total"] >= 1
    note_source_id = hits["items"][0]["source"]
    read_res = materials.read_material(note_source_id)
    assert "核对安全红线与性能基线" in read_res["material"]["text"]
    assert read_res["material"]["original_source"]["source_kind"] == "favorite"
    assert read_res["material"]["original_source"]["favorite_id"] == f"5:{BIG_FAV_NOTE_SID}"

    answer = f"根据已保存的微信收藏笔记，需核对安全红线与性能基线 [[{note_source_id}]]。"
    materials.validate_answer(answer)

    # Complete the run and save as a report -> verify favorite citation survives into saved report!
    ag_svc.update(run_id, status="completed", answer=answer)
    report_resp = client.post(
        "/api/library/items",
        params=params,
        json={"folder_id": folder_id, "kind": "report", "title": "收藏专题汇总报告", "run_id": run_id},
    )
    assert report_resp.status_code == 200, report_resp.text
    evidence_rows = report_resp.json()["report"]["evidence"]
    assert len(evidence_rows) == 1
    assert evidence_rows[0]["material_kind"] == "favorite"
    assert evidence_rows[0]["original_source"]["favorite_id"] == f"5:{BIG_FAV_NOTE_SID}"

    # Export saved favorite item across Markdown, HTML, DOCX, PDF.
    md_resp = client.get(f"/api/library/items/{link_item['id']}/export", params={**params, "format": "markdown"})
    assert md_resp.status_code == 200
    assert f"3:{BIG_FAV_LINK_SID}" in md_resp.text
    assert "https://docs.example.test/arch" in md_resp.text

    html_resp = client.get(f"/api/library/items/{link_item['id']}/export", params={**params, "format": "html"})
    assert html_resp.status_code == 200 and "微信收藏来源" in html_resp.text

    docx_resp = client.get(f"/api/library/items/{link_item['id']}/export", params={**params, "format": "docx"})
    assert docx_resp.status_code == 200
    with ZipFile(BytesIO(docx_resp.content)) as zf:
        doc_xml = zf.read("word/document.xml").decode("utf-8")
    assert f"3:{BIG_FAV_LINK_SID}" in doc_xml
    assert "https://docs.example.test/arch" in doc_xml

    pdf_resp = client.get(f"/api/library/items/{link_item['id']}/export", params={**params, "format": "pdf"})
    assert pdf_resp.status_code == 200
    pdf_doc = pdf_resp.json()["document"]
    assert any(m["label"] == "收藏编号" and m["value"] == f"3:{BIG_FAV_LINK_SID}" for m in pdf_doc["metadata"])


def test_save_favorites_to_matters_reschedule_and_drift_detection(fav_env):
    client, _store, _ag, _dir_a, _dir_b = fav_env
    params = {"account": ACCOUNT_A}
    favs = {item["localId"]: item for item in client.get("/api/favorites", params=params).json()["items"]}
    fav1 = favs[1]
    fav5 = favs[5]

    preview = client.post(
        "/api/matters/source",
        params=params,
        json={"username": fav1["favoriteSourceUsername"], "anchor": fav1["favoriteAnchor"]},
    )
    assert preview.status_code == 200, preview.text
    evidence = preview.json()
    assert evidence["source_kind"] == "favorite"
    assert evidence["favorite_id"] == f"1:{BIG_FAV_CHAT_SID}"
    assert evidence["original_chat"]["anchor"] == f"message_0:{_msg_table(PEER)}:5"

    # Tampered text must be rejected with HTTP 409.
    tampered = client.post(
        "/api/matters",
        params=params,
        json={"title": "伪造事项", "source": {**evidence, "text": "被篡改的正文"}, "due_at": BASE_TIME + 9999, "reminder_enabled": True},
    )
    assert tampered.status_code == 409

    # Valid creation succeeds with provenance intact.
    created = client.post(
        "/api/matters",
        params=params,
        json={"title": "周五前签署合同", "source": evidence, "due_at": BASE_TIME + 9999, "reminder_enabled": True},
    )
    assert created.status_code == 200, created.text
    matter = created.json()
    assert matter["source"]["favorite_id"] == f"1:{BIG_FAV_CHAT_SID}"

    # Reschedule using standalone note favorite as rescheduling evidence.
    note_preview = client.post(
        "/api/matters/source",
        params=params,
        json={"username": fav5["favoriteSourceUsername"], "anchor": fav5["favoriteAnchor"]},
    )
    assert note_preview.status_code == 200, note_preview.text
    rescheduled = client.post(
        f"/api/matters/{matter['id']}/reschedule",
        params=params,
        json={"revision": 1, "due_at": BASE_TIME + 19999, "source": note_preview.json(), "confirmed": True},
    )
    assert rescheduled.status_code == 200, rescheduled.text
    assert rescheduled.json()["revision"] == 2
    assert rescheduled.json()["history"][-1]["source"]["favorite_id"] == f"5:{BIG_FAV_NOTE_SID}"


def test_shared_biz_provenance_contract_and_cross_kind_spoofing_rejection(fav_env, monkeypatch: pytest.MonkeyPatch):
    client, _store, _ag, _dir_a, _dir_b = fav_env
    params = {"account": ACCOUNT_A}

    biz_anchor = "biz:biz_message_0:Msg_gh_demo:42:1"
    biz_record = {
        "username": "gh_demo",
        "anchor": biz_anchor,
        "sender": "效率周刊",
        "biz_name": "效率周刊",
        "biz_type": 0,
        "item_kind": "article",
        "create_time": BASE_TIME + 700,
        "render_type": "biz_article",
        "title": "本地知识库实践指南",
        "text": "本地知识库实践指南\n摘要：如何建立可溯源的本地专题归档。",
        "url": "https://mp.weixin.qq.com/s/demo-article",
        "local_id": 42,
        "article_index": 1,
        "source_kind": "biz",
    }

    def fake_resolve_biz(account_dir: Path, username: str, anchor: str, expected: dict | None = None) -> dict:
        if account_dir.name != ACCOUNT_A or username != "gh_demo" or anchor.casefold() != biz_anchor.casefold():
            raise HTTPException(404, "公众号条目不存在")
        if expected:
            for k, v in expected.items():
                if v is not None and biz_record.get(k) != v:
                    raise HTTPException(409, "公众号内容已变化")
        return dict(biz_record)

    monkeypatch.setattr(biz_router, "resolve_biz_source", fake_resolve_biz, raising=False)

    folder_id = client.post("/api/library/folders", params=params, json={"name": "公众号专题"}).json()["id"]

    # Save biz item into library.
    saved_biz = client.post(
        "/api/library/items",
        params=params,
        json={"folder_id": folder_id, "kind": "biz", "title": "本地知识库实践指南", "source": {"username": "gh_demo", "anchor": biz_anchor}},
    )
    assert saved_biz.status_code == 200, saved_biz.text
    biz_item = saved_biz.json()
    assert biz_item["kind"] == "biz"
    assert biz_item["source"]["biz_name"] == "效率周刊"
    assert biz_item["source"]["url"] == "https://mp.weixin.qq.com/s/demo-article"

    # Export biz item as Markdown & PDF.
    md = client.get(f"/api/library/items/{biz_item['id']}/export", params={**params, "format": "markdown"})
    assert md.status_code == 200 and "效率周刊" in md.text and "https://mp.weixin.qq.com/s/demo-article" in md.text

    # Save biz item as matter + detect drift.
    biz_src = client.post("/api/matters/source", params=params, json={"username": "gh_demo", "anchor": biz_anchor})
    assert biz_src.status_code == 200, biz_src.text
    biz_matter = client.post(
        "/api/matters",
        params=params,
        json={"title": "跟进账单与知识库指南", "source": biz_src.json(), "due_at": BASE_TIME + 5000, "reminder_enabled": False},
    )
    assert biz_matter.status_code == 200, biz_matter.text
    assert biz_matter.json()["source"]["biz_name"] == "效率周刊"

    drift_matter = client.post(
        "/api/matters",
        params=params,
        json={"title": "篡改", "source": {**biz_src.json(), "url": "https://evil.test/phish"}, "due_at": None, "reminder_enabled": False},
    )
    assert drift_matter.status_code == 409

    # Cross-kind spoofing must be rejected with 422 at entry boundary.
    assert client.post(
        "/api/library/items",
        params=params,
        json={"folder_id": folder_id, "kind": "message", "source": {"username": "gh_demo", "anchor": biz_anchor}},
    ).status_code == 422
    assert client.post(
        "/api/library/items",
        params=params,
        json={"folder_id": folder_id, "kind": "favorite", "source": {"username": PEER, "anchor": f"message_0:{_msg_table(PEER)}:5"}},
    ).status_code == 422
    assert client.post(
        "/api/matters/source",
        params=params,
        json={"username": "gh_demo", "anchor": biz_anchor, "source_kind": "favorite"},
    ).status_code == 422


def test_account_isolation_backup_validation_and_app_lock_423(fav_env, monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    client, store, _ag, _dir_a, _dir_b = fav_env
    fav1 = client.get("/api/favorites", params={"account": ACCOUNT_A}).json()["items"][0]

    # Account B cannot see Account A's favorites or archive them into Account B's library/matters.
    resp_b = client.get("/api/favorites", params={"account": ACCOUNT_B})
    assert resp_b.status_code == 200 and resp_b.json()["items"] == []

    folder_b = client.post("/api/library/folders", params={"account": ACCOUNT_B}, json={"name": "B资料夹"}).json()["id"]
    cross_lib = client.post(
        "/api/library/items",
        params={"account": ACCOUNT_B},
        json={"folder_id": folder_b, "kind": "favorite", "source": {"username": fav1["favoriteSourceUsername"], "anchor": fav1["favoriteAnchor"]}},
    )
    assert cross_lib.status_code == 404

    cross_matter = client.post(
        "/api/matters/source",
        params={"account": ACCOUNT_B},
        json={"username": fav1["favoriteSourceUsername"], "anchor": fav1["favoriteAnchor"]},
    )
    assert cross_matter.status_code == 404

    # Save one favorite into Account A's library & matters, then verify backup export validates cleanly.
    folder_a = client.post("/api/library/folders", params={"account": ACCOUNT_A}, json={"name": "A资料夹"}).json()["id"]
    saved_a = client.post(
        "/api/library/items",
        params={"account": ACCOUNT_A},
        json={"folder_id": folder_a, "kind": "favorite", "source": {"username": fav1["favoriteSourceUsername"], "anchor": fav1["favoriteAnchor"]}},
    )
    assert saved_a.status_code == 200
    dossier_a = client.get(f"/api/library/folders/{folder_a}/dossier", params={"account": ACCOUNT_A}).json()
    assert client.post(
        f"/api/library/folders/{folder_a}/versions",
        params={"account": ACCOUNT_A},
        json={"name": "v1", "expected_token": dossier_a["token"]},
    ).status_code == 200
    preview_a = client.post(
        "/api/matters/source",
        params={"account": ACCOUNT_A},
        json={"username": fav1["favoriteSourceUsername"], "anchor": fav1["favoriteAnchor"]},
    ).json()
    assert client.post(
        "/api/matters",
        params={"account": ACCOUNT_A},
        json={"title": "备份事项", "source": preview_a, "due_at": None, "reminder_enabled": False},
    ).status_code == 200

    # Export and validate backup bundle for Account A (confirming favorite items & matters pass backup validation).
    from wechat_decrypt_tool.routers.library import service as library_router_service

    backup_zip = tmp_path / "backup_a.zip"
    exported_backup = application_backup.export_backup(library_router_service(), ACCOUNT_A, backup_zip)
    assert exported_backup["account"] == ACCOUNT_A
    restored_dir = tmp_path / "restored_a"
    restored = application_backup.restore_backup(backup_zip, restored_dir)
    assert restored["account"] == ACCOUNT_A
    assert restored["counts"]["items"] == 1
    assert restored["counts"]["matters"] == 1

    # App lock (HTTP 423) blocks favorites listing, library archiving, and matter creation.
    runtime = credential_vault.CredentialVaultRuntime()
    monkeypatch.setattr(credential_vault, "_VAULT_RUNTIME", runtime)
    runtime.migrate_vault(mode="seal", new_key_b64=DEK_B64, new_key_id="fav-lock-test-key")
    runtime.lock_session()

    for method, url, kwargs in (
        ("GET", "/api/favorites", {"params": {"account": ACCOUNT_A}}),
        ("POST", "/api/library/items", {"params": {"account": ACCOUNT_A}, "json": {"folder_id": folder_a, "kind": "favorite", "source": {"username": fav1["favoriteSourceUsername"], "anchor": fav1["favoriteAnchor"]}}}),
        ("POST", "/api/matters/source", {"params": {"account": ACCOUNT_A}, "json": {"username": fav1["favoriteSourceUsername"], "anchor": fav1["favoriteAnchor"]}}),
        ("POST", "/api/matters", {"params": {"account": ACCOUNT_A}, "json": {"title": "锁屏测试", "source": preview_a, "due_at": None, "reminder_enabled": False}}),
    ):
        locked = client.request(method, url, **kwargs)
        assert locked.status_code == 423, f"{method} {url}: {locked.status_code} {locked.text}"
        assert locked.json()["code"] == "APP_LOCK_LOCKED"
