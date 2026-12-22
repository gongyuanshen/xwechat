"""Backend tests for Plan #20: 64-bit ID stringification, unique anchors, >30-page jumps, anti-revoke provenance, and matter/library saving."""
from __future__ import annotations

from contextlib import closing
from hashlib import md5
import json
import sqlite3

from fastapi.testclient import TestClient
import pytest

from wechat_decrypt_tool.ai import service as ai_service
from wechat_decrypt_tool.ai.storage import AIStore
from wechat_decrypt_tool.api import app

ACCOUNT_A = "wxid_ledger_alpha"
ACCOUNT_B = "wxid_ledger_beta"
PEER = "wxid_peer_alice"
BIG_TRANSFER_SID = 9007199254740993123  # > 2^53 - 1 (Number.MAX_SAFE_INTEGER = 9007199254740991)
BIG_TRANSFER_STATUS_SID = 9007199254740993124
BIG_REDPACKET_SID = 9007199254740993221
BIG_REVOKE_SHARD_SID = 9007199254740993456
BIG_REVOKE_ARCHIVE_ONLY_SID = 9007199254740993789
BIG_REVOKE_INPLACE_SID = 9007199254740993888
BIG_DUP_SID = 9007199254740993999
SAFE_SMALL_SID = 424242
BASE_TIME = 1_700_000_000


def _table(username: str) -> str:
    return "Msg_" + md5(username.encode("utf-8")).hexdigest()


def _create_message_shard(path, account: str, peer: str, rows: list[tuple]) -> None:
    tbl = _table(peer)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE Name2Id (user_name TEXT NOT NULL)")
        db.executemany("INSERT INTO Name2Id VALUES (?)", [(account,), (peer,)])
        db.execute(
            f"CREATE TABLE {tbl} ("
            "local_id INTEGER PRIMARY KEY, server_id INTEGER, local_type INTEGER, "
            "sort_seq INTEGER, is_sender INTEGER, real_sender_id INTEGER, create_time INTEGER, "
            "message_content TEXT, compress_content BLOB, packed_info_data BLOB)"
        )
        db.executemany(f"INSERT INTO {tbl} VALUES (?,?,?,?,?,?,?,?,?,?)", rows)


@pytest.fixture
def ledger_env(tmp_path, monkeypatch):
    root = tmp_path / "output"
    db_root = root / "databases"
    dir_a = db_root / ACCOUNT_A
    dir_b = db_root / ACCOUNT_B
    dir_a.mkdir(parents=True)
    dir_b.mkdir(parents=True)

    monkeypatch.setenv("WECHAT_TOOL_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("WECHAT_TOOL_OUTPUT_DIR", str(root))
    store = AIStore(root / "ai")
    monkeypatch.setattr(ai_service, "_service", ai_service.AIService(store=store))

    # Contacts and session.db for both accounts (required by account discovery).
    for acc_dir, acc_name, contact_rows in (
        (dir_a, ACCOUNT_A, [(PEER, "林舟备注", "林舟", "")]),
        (dir_b, ACCOUNT_B, [("wxid_other_bob", "鲍勃", "Bob", "")]),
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
            for u, _remark, nick, _alias in contact_rows:
                db.execute(
                    "INSERT INTO SessionTable VALUES(?,0,0,'','',?,?,1,0,1,?,?)",
                    (u, BASE_TIME + 2000, BASE_TIME + 2000, u, nick),
                )
        with closing(sqlite3.connect(acc_dir / "contact.db")) as db, db:
            db.execute(
                "CREATE TABLE contact(username TEXT PRIMARY KEY, remark TEXT, nick_name TEXT, alias TEXT, "
                "small_head_url TEXT, big_head_url TEXT, local_type INT, flag INT)"
            )
            db.executemany("INSERT INTO contact VALUES(?,?,?,?,'','',1,3)", contact_rows)

    # Account A message_0.db: target historical messages at local_id 5..12 plus 1,000 newer messages (>30 pages).
    transfer_xml = (
        "<msg><appmsg><type>2000</type><title>微信转账</title>"
        "<wcpayinfo><feedesc>¥1688.00</feedesc><paysubtype>1</paysubtype>"
        "<transferid>tr_big_01</transferid><pay_memo>项目首付款</pay_memo></wcpayinfo></appmsg></msg>"
    )
    transfer_status_xml = (
        "<msg><appmsg><type>2000</type><title>微信转账</title>"
        "<wcpayinfo><feedesc>¥1688.00</feedesc><paysubtype>3</paysubtype>"
        "<transferid>tr_big_01</transferid></wcpayinfo></appmsg></msg>"
    )
    redpacket_xml = "<msg><appmsg><type>2001</type><title>恭喜发财</title></appmsg></msg>"

    shard0_rows = [
        (5, BIG_TRANSFER_SID, 49, 5, 0, 2, BASE_TIME + 5, transfer_xml, None, None),
        (6, BIG_TRANSFER_STATUS_SID, 49, 6, 1, 1, BASE_TIME + 6, transfer_status_xml, None, None),
        (7, BIG_REDPACKET_SID, 49, 7, 0, 2, BASE_TIME + 7, redpacket_xml, None, None),
        (8, BIG_REVOKE_SHARD_SID, 1, 8, 0, 2, BASE_TIME + 8, "历史关键撤回原文（距最新页超30页）", None, None),
        (9, BIG_REVOKE_INPLACE_SID, 10000, 9, 0, 2, BASE_TIME + 9, "林舟撤回了一条消息", None, None),
        (10, SAFE_SMALL_SID, 1, 10, 1, 1, BASE_TIME + 10, "批量撤回候选正文", None, None),
        (11, BIG_DUP_SID, 49, 11, 0, 2, BASE_TIME + 11, transfer_xml, None, None),
        # Distinct message with same text as missing transfer — must NEVER be guessed by text.
        (12, 777777, 1, 12, 0, 2, BASE_TIME + 12, "同名文本干扰消息", None, None),
        # Batch duplicate local_id across shard0/shard1 with distinct create_time.
        (15, 777778, 1, 15, 1, 1, BASE_TIME + 15, "分片零时间甲", None, None),
        (16, 777779, 1, 16, 1, 1, BASE_TIME + 16, "同时间戳冲突消息", None, None),
    ]
    # Add 1,000 newer messages (>30 pages of 30 msgs) so local_id 5..10 are deeply buried in history.
    for idx in range(100, 1100):
        shard0_rows.append((idx, 200_000 + idx, 1, idx, idx % 2, 1 if idx % 2 else 2, BASE_TIME + idx, f"历史消息 #{idx}", None, None))
    _create_message_shard(dir_a / "message_0.db", ACCOUNT_A, PEER, shard0_rows)

    # Account A message_1.db: holds duplicate server_id and duplicate local_id rows for ambiguity / disambiguation tests.
    shard1_rows = [
        (201, BIG_DUP_SID, 49, 201, 0, 2, BASE_TIME + 201, transfer_xml, None, None),
        (15, 888888, 1, 15, 1, 1, BASE_TIME + 1500, "分片一时间乙", None, None),
        (16, 888889, 1, 16, 1, 1, BASE_TIME + 16, "同时间戳冲突消息二", None, None),
    ]
    _create_message_shard(dir_a / "message_1.db", ACCOUNT_A, PEER, shard1_rows)

    # Account A anti_revoke.db: archive-only original, in-place replacement original, and cross-account rogue row.
    with closing(sqlite3.connect(dir_a / "anti_revoke.db")) as db, db:
        db.execute(
            "CREATE TABLE revoked_messages ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, account TEXT NOT NULL DEFAULT '', username TEXT NOT NULL, "
            "server_id TEXT NOT NULL DEFAULT '0', local_id INTEGER NOT NULL DEFAULT 0, create_time INTEGER NOT NULL DEFAULT 0, "
            "revoke_time INTEGER NOT NULL DEFAULT 0, is_revoked INTEGER NOT NULL DEFAULT 0, sort_seq INTEGER NOT NULL DEFAULT 0, "
            "sender_username TEXT NOT NULL DEFAULT '', is_sent INTEGER NOT NULL DEFAULT 0, local_type INTEGER NOT NULL DEFAULT 0, "
            "content TEXT NOT NULL DEFAULT '', extra_json TEXT NOT NULL DEFAULT '{}', "
            "source_db TEXT NOT NULL DEFAULT '', source_table TEXT NOT NULL DEFAULT '')"
        )
        db.executemany(
            "INSERT INTO revoked_messages(account, username, server_id, local_id, create_time, revoke_time, is_revoked, "
            "sort_seq, sender_username, is_sent, local_type, content, extra_json, source_db, source_table) "
            "VALUES (?,?,?,?,?,?,1,?,?,?,?,?,?,?,?)",
            [
                (
                    ACCOUNT_A, PEER, str(BIG_REVOKE_ARCHIVE_ONLY_SID), 901, BASE_TIME + 30, BASE_TIME + 35,
                    901, PEER, 0, 1, "仅在防撤回归档中的机密原文", "{}", "message_old", _table(PEER),
                ),
                (
                    ACCOUNT_A, PEER, str(BIG_REVOKE_INPLACE_SID), 9, BASE_TIME + 9, BASE_TIME + 12,
                    9, PEER, 0, 1, "原地覆盖前捕获的真实原文", "{}", "message_0", _table(PEER),
                ),
                (
                    ACCOUNT_B, PEER, "9007199254740993911", 902, BASE_TIME + 40, BASE_TIME + 45,
                    902, PEER, 0, 1, "串号污染记录绝不可泄露", "{}", "message_0", _table(PEER),
                ),
            ],
        )

    # Account A general.db
    with closing(sqlite3.connect(dir_a / "general.db")) as db, db:
        db.execute(
            "CREATE TABLE transferTable(transfer_id TEXT, transcation_id TEXT, message_server_id INT, "
            "second_message_server_id INT, session_name TEXT, pay_sub_type INT, pay_receiver TEXT, pay_payer TEXT, "
            "begin_transfer_time INT, last_modified_time INT, invalid_time INT, last_update_time INT, "
            "delay_confirm_flag INT, bubble_clicked_flag INT)"
        )
        db.execute(
            "CREATE TABLE redEnvelopeTable(message_server_id INT, session_name TEXT, sender_user_name TEXT, "
            "native_url TEXT, send_id TEXT, scene_id INT, hb_status INT, hb_type INT, receive_status INT)"
        )
        db.executemany(
            "INSERT INTO transferTable VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            [
                ("tr_big_01", "tx_big_01", BIG_TRANSFER_SID, BIG_TRANSFER_STATUS_SID, PEER, 3, ACCOUNT_A, PEER,
                 BASE_TIME + 5, BASE_TIME + 6, 0, BASE_TIME + 6, 0, 0),
                ("tr_small_02", "tx_small_02", SAFE_SMALL_SID, 0, PEER, 3, ACCOUNT_A, PEER,
                 BASE_TIME + 10, BASE_TIME + 10, 0, BASE_TIME + 10, 0, 0),
                ("tr_dup_03", "tx_dup_03", BIG_DUP_SID, 0, PEER, 2, ACCOUNT_A, PEER,
                 BASE_TIME + 11, BASE_TIME + 11, 0, BASE_TIME + 11, 0, 0),
                ("tr_miss_04", "tx_miss_04", 9007199254740993555, 0, PEER, 2, ACCOUNT_A, PEER,
                 BASE_TIME + 12, BASE_TIME + 12, 0, BASE_TIME + 12, 0, 0),
            ],
        )
        db.executemany(
            "INSERT INTO redEnvelopeTable VALUES(?,?,?,?,?,?,?,?,?)",
            [
                (BIG_REDPACKET_SID, PEER, PEER, "", "send_big_01", 1, 2, 1, 2),
            ],
        )
        db.execute(
            "CREATE TABLE revokebatchmessage(local_id INT, batch_id INT, msg_unique_id TEXT, "
            "session_name TEXT, msg_local_id INT, msg_create_time INT)"
        )
        db.execute(
            "CREATE TABLE revokemessage(to_user_name TEXT, svr_id INT, message_type INT, "
            "revoke_time INT, content TEXT, at_user_list TEXT)"
        )
        db.executemany(
            "INSERT INTO revokebatchmessage VALUES(?,?,?,?,?,?)",
            [
                (1, 101, "uniq_1", PEER, 10, BASE_TIME + 10),
                (2, 102, "uniq_2", PEER, 15, BASE_TIME + 1500),  # disambiguated to message_1 by exact create_time
                (3, 103, "uniq_3", PEER, 16, BASE_TIME + 16),    # still ambiguous across shard0 and shard1
            ],
        )
        db.executemany(
            "INSERT INTO revokemessage VALUES(?,?,?,?,?,?)",
            [
                (PEER, BIG_REVOKE_SHARD_SID, 1, BASE_TIME + 80, "林舟撤回了一条消息", ""),
                (PEER, BIG_REVOKE_ARCHIVE_ONLY_SID, 1, BASE_TIME + 90, "林舟撤回了一条消息", ""),
                (PEER, BIG_REVOKE_INPLACE_SID, 1, BASE_TIME + 85, "林舟撤回了一条消息", ""),
                (PEER, 9007199254740993911, 1, BASE_TIME + 95, "同名文本干扰消息", ""),  # wrong-account row in anti_revoke
            ],
        )

    # Account B has its own empty ledger (strict isolation check).
    with closing(sqlite3.connect(dir_b / "general.db")) as db, db:
        db.execute(
            "CREATE TABLE transferTable(transfer_id TEXT, transcation_id TEXT, message_server_id INT, "
            "second_message_server_id INT, session_name TEXT, pay_sub_type INT, pay_receiver TEXT, pay_payer TEXT, "
            "begin_transfer_time INT, last_modified_time INT, invalid_time INT, last_update_time INT, "
            "delay_confirm_flag INT, bubble_clicked_flag INT)"
        )
        db.execute(
            "CREATE TABLE redEnvelopeTable(message_server_id INT, session_name TEXT, sender_user_name TEXT, "
            "native_url TEXT, send_id TEXT, scene_id INT, hb_status INT, hb_type INT, receive_status INT)"
        )
        db.execute(
            "CREATE TABLE revokebatchmessage(local_id INT, batch_id INT, msg_unique_id TEXT, "
            "session_name TEXT, msg_local_id INT, msg_create_time INT)"
        )
        db.execute(
            "CREATE TABLE revokemessage(to_user_name TEXT, svr_id INT, message_type INT, "
            "revoke_time INT, content TEXT, at_user_list TEXT)"
        )

    client = TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 8080))
    yield client
    client.close()


def test_payments_64bit_stringification_unique_anchors_and_deep_history_roundtrip(ledger_env: TestClient):
    resp = ledger_env.get("/api/general/payments", params={"account": ACCOUNT_A, "source": "decrypted", "limit": 50})
    assert resp.status_code == 200, resp.text
    # Raw JSON must carry the exact decimal strings for > 2^53 - 1 IDs.
    assert f'"{BIG_TRANSFER_SID}"' in resp.text
    assert f'"{BIG_TRANSFER_STATUS_SID}"' in resp.text
    assert f'"{BIG_REDPACKET_SID}"' in resp.text

    data = resp.json()
    assert data["account"] == ACCOUNT_A
    assert data["snapshotGeneration"] == "legacy"

    by_id = {it.get("transferId") or it.get("sendId"): it for it in data["items"]}
    tbl = _table(PEER)

    big_tr = by_id["tr_big_01"]
    assert big_tr["messageServerId"] == str(BIG_TRANSFER_SID)
    assert isinstance(big_tr["messageServerId"], str)
    assert big_tr["secondMessageServerId"] == str(BIG_TRANSFER_STATUS_SID)
    assert big_tr["message"]["serverId"] == str(BIG_TRANSFER_SID)
    assert big_tr["statusMessage"]["serverId"] == str(BIG_TRANSFER_STATUS_SID)
    assert big_tr["anchorId"] == f"message_0:{tbl}:5"
    assert big_tr["anchorStatus"] == "available"
    assert big_tr["anchorSource"] == "message_db"
    assert big_tr["canSaveSource"] is True

    # Small safe ID stays int for existing consumers.
    small_tr = by_id["tr_small_02"]
    assert small_tr["messageServerId"] == SAFE_SMALL_SID
    assert isinstance(small_tr["messageServerId"], int)
    assert small_tr["anchorId"] == f"message_0:{tbl}:10"

    # Big redpacket also stringifies cleanly and resolves its exact anchor + create_time sortTime.
    big_rp = by_id["send_big_01"]
    assert big_rp["messageServerId"] == str(BIG_REDPACKET_SID)
    assert isinstance(big_rp["messageServerId"], str)
    assert big_rp["sortTime"] == BASE_TIME + 7
    assert big_rp["anchorId"] == f"message_0:{tbl}:7"
    assert big_rp["anchorStatus"] == "available"
    assert big_rp["canSaveSource"] is True

    # Exact keyword search by 64-bit server ID works cleanly.
    kw_pay = ledger_env.get("/api/general/payments", params={"account": ACCOUNT_A, "q": str(BIG_TRANSFER_SID), "source": "decrypted"})
    assert kw_pay.status_code == 200 and kw_pay.json()["total"] == 1
    assert kw_pay.json()["items"][0]["transferId"] == "tr_big_01"

    # Duplicate server_id across shards must be flagged ambiguous (never pick arbitrary first match).
    dup_tr = by_id["tr_dup_03"]
    assert dup_tr["messageServerId"] == str(BIG_DUP_SID)
    assert dup_tr["anchorId"] is None
    assert dup_tr["anchorStatus"] == "ambiguous"
    assert dup_tr["canSaveSource"] is False

    # Missing server_id must stay missing (never guess by text).
    miss_tr = by_id["tr_miss_04"]
    assert miss_tr["anchorId"] is None
    assert miss_tr["anchorStatus"] == "missing"
    assert miss_tr["canSaveSource"] is False

    # >30 pages old historical message is directly reachable via /api/chat/messages/around.
    around = ledger_env.get(
        "/api/chat/messages/around",
        params={"account": ACCOUNT_A, "username": PEER, "anchor_id": big_tr["anchorId"], "before": 10, "after": 10},
    )
    assert around.status_code == 200, around.text
    around_body = around.json()
    assert around_body["anchorId"] == big_tr["anchorId"]
    assert around_body["anchorServerId"] == str(BIG_TRANSFER_SID)
    assert around_body["messages"][around_body["anchorIndex"]]["id"] == big_tr["anchorId"]
    assert around_body["snapshotGeneration"] == data["snapshotGeneration"]

    # Save payment source into Matter and Local Library with complete original message reference.
    source_ref = {"username": PEER, "anchor": big_tr["anchorId"]}
    preview = ledger_env.post("/api/matters/source", params={"account": ACCOUNT_A}, json=source_ref)
    assert preview.status_code == 200, preview.text
    assert preview.json()["anchor"] == big_tr["anchorId"]

    matter = ledger_env.post(
        "/api/matters",
        params={"account": ACCOUNT_A},
        json={"title": "核对项目首付款转账", "source": preview.json(), "due_at": None, "reminder_enabled": False},
    )
    assert matter.status_code == 200, matter.text
    assert matter.json()["source"]["anchor"] == big_tr["anchorId"]
    assert matter.json()["source"]["username"] == PEER

    folder = ledger_env.post("/api/library/folders", params={"account": ACCOUNT_A}, json={"name": "付款凭证"})
    assert folder.status_code == 200, folder.text
    saved_item = ledger_env.post(
        "/api/library/items",
        params={"account": ACCOUNT_A},
        json={"folder_id": folder.json()["id"], "kind": "message", "title": "首付款凭证", "source": source_ref},
    )
    assert saved_item.status_code == 200, saved_item.text
    assert saved_item.json()["source"]["anchor"] == big_tr["anchorId"]
    assert saved_item.json()["source"]["username"] == PEER


def test_revokes_64bit_ids_anti_revoke_provenance_ambiguity_and_account_isolation(ledger_env: TestClient):
    resp = ledger_env.get("/api/general/revokes", params={"account": ACCOUNT_A, "source": "decrypted", "limit": 50})
    assert resp.status_code == 200, resp.text
    assert f'"{BIG_REVOKE_SHARD_SID}"' in resp.text
    assert f'"{BIG_REVOKE_ARCHIVE_ONLY_SID}"' in resp.text

    data = resp.json()
    assert data["account"] == ACCOUNT_A
    assert data["snapshotGeneration"] == "legacy"
    tbl = _table(PEER)

    singles = {str(it["svrId"]): it for it in data["items"] if it["kind"] == "single"}
    batches = {it["msgUniqueId"]: it for it in data["items"] if it["kind"] == "batch"}

    # 1. Shard-backed revoked message (>30 pages old): exact anchor + around + matter/library save work.
    shard_rev = singles[str(BIG_REVOKE_SHARD_SID)]
    assert isinstance(shard_rev["svrId"], str)
    assert shard_rev["anchorId"] == f"message_0:{tbl}:8"
    assert shard_rev["anchorStatus"] == "available"
    assert shard_rev["anchorSource"] == "message_db"
    assert shard_rev["canSaveSource"] is True

    around = ledger_env.get(
        "/api/chat/messages/around",
        params={"account": ACCOUNT_A, "username": PEER, "anchor_id": shard_rev["anchorId"], "before": 5, "after": 5},
    )
    assert around.status_code == 200, around.text
    assert around.json()["anchorServerId"] == str(BIG_REVOKE_SHARD_SID)
    assert around.json()["messages"][around.json()["anchorIndex"]]["id"] == shard_rev["anchorId"]

    preview = ledger_env.post(
        "/api/matters/source",
        params={"account": ACCOUNT_A},
        json={"username": PEER, "anchor": shard_rev["anchorId"]},
    )
    assert preview.status_code == 200, preview.text
    assert preview.json()["text"] == "历史关键撤回原文（距最新页超30页）"

    # 2. Anti-revoke-only record: hydrated from anti_revoke.db, no false 404, no bogus anchorId.
    archive_only = singles[str(BIG_REVOKE_ARCHIVE_ONLY_SID)]
    assert isinstance(archive_only["svrId"], str)
    assert archive_only["messageSummary"] == "仅在防撤回归档中的机密原文"
    assert archive_only["anchorId"] is None
    assert archive_only["anchorStatus"] == "anti_revoke_only"
    assert archive_only["anchorSource"] == "anti_revoke"
    assert archive_only["canSaveSource"] is False
    assert archive_only["antiRevokeId"] == f"anti_revoke:{PEER}:{BIG_REVOKE_ARCHIVE_ONLY_SID}"
    assert "anti_revoke.db" in archive_only["anchorReason"]

    # 3. In-place replaced system row in shard + archived original in anti_revoke.db.
    inplace = singles[str(BIG_REVOKE_INPLACE_SID)]
    assert inplace["anchorId"] == f"message_0:{tbl}:9"
    assert inplace["anchorStatus"] == "available"
    assert inplace["canSaveSource"] is True
    assert inplace["archivedSummary"] == "原地覆盖前捕获的真实原文"

    # 4. Wrong-account row inside anti_revoke.db must be ignored (strict account isolation).
    rogue = singles["9007199254740993911"]
    assert rogue["anchorId"] is None
    assert rogue["anchorStatus"] == "missing"
    assert rogue["canSaveSource"] is False
    assert "串号污染" not in json.dumps(rogue, ensure_ascii=False)

    # 5. Batch revoke: unique match, exact-timestamp disambiguation across shards, and unresolved ambiguity.
    assert batches["uniq_1"]["anchorId"] == f"message_0:{tbl}:10"
    assert batches["uniq_1"]["anchorStatus"] == "available"
    assert batches["uniq_1"]["canSaveSource"] is True

    assert batches["uniq_2"]["anchorId"] == f"message_1:{tbl}:15"
    assert batches["uniq_2"]["anchorStatus"] == "available"

    assert batches["uniq_3"]["anchorId"] is None
    assert batches["uniq_3"]["anchorStatus"] == "ambiguous"
    assert batches["uniq_3"]["canSaveSource"] is False

    # Exact keyword search by 64-bit svrId finds archive-only revoke without 404.
    kw_rev = ledger_env.get("/api/general/revokes", params={"account": ACCOUNT_A, "q": str(BIG_REVOKE_ARCHIVE_ONLY_SID), "source": "decrypted"})
    assert kw_rev.status_code == 200 and kw_rev.json()["total"] == 1
    assert kw_rev.json()["items"][0]["anchorStatus"] == "anti_revoke_only"

    # 6. Cross-account isolation: Account B sees zero records from Account A.
    resp_b_pay = ledger_env.get("/api/general/payments", params={"account": ACCOUNT_B, "source": "decrypted"})
    resp_b_rev = ledger_env.get("/api/general/revokes", params={"account": ACCOUNT_B, "source": "decrypted"})
    assert resp_b_pay.status_code == 200 and resp_b_pay.json()["items"] == []
    assert resp_b_rev.status_code == 200 and resp_b_rev.json()["items"] == []
