"""Synthetic tests for SQLite-pushed pagination & UNION ALL sorting in routers/general.py."""
from __future__ import annotations

from contextlib import closing
from hashlib import md5
import json
import sqlite3
from types import SimpleNamespace

from starlette.requests import Request
import pytest

from wechat_decrypt_tool.routers import general


def _fake_request() -> Request:
    return Request({
        "type": "http",
        "method": "GET",
        "path": "/",
        "headers": [],
        "scheme": "http",
        "server": ("127.0.0.1", 10392),
        "client": ("127.0.0.1", 0),
        "query_string": b"",
    })


@pytest.fixture
def general_env(tmp_path, monkeypatch):
    account_dir = tmp_path / "wxid_general_test"
    account_dir.mkdir(parents=True)
    account = account_dir.name

    with closing(sqlite3.connect(account_dir / "contact.db")) as db, db:
        db.execute(
            "CREATE TABLE contact(username TEXT PRIMARY KEY, remark TEXT, nick_name TEXT, alias TEXT, "
            "small_head_url TEXT, big_head_url TEXT, local_type INT, flag INT)"
        )
        db.executemany(
            "INSERT INTO contact VALUES(?,?,?,?,'','',1,3)",
            [
                ("wxid_alice", "爱丽丝备注", "Alice", ""),
                ("wxid_bob", "", "鲍勃", ""),
            ],
        )

    # Create message_0.db with redpacket & transfer & revoke messages so message hydration works.
    with closing(sqlite3.connect(account_dir / "message_0.db")) as db, db:
        for peer, rows in (
            ("wxid_alice", [
                (10, 5001, 49, 1_700_000_250, "<msg><appmsg><type>2001</type><title>恭喜发财</title></appmsg></msg>", None),
                (11, 1002, 49, 1_700_000_200, "<msg><appmsg><type>2000</type><wcpayinfo><feedesc>¥88.00</feedesc><paysubtype>3</paysubtype></wcpayinfo></appmsg></msg>", None),
                (12, 9001, 1, 1_700_000_300, "原消息内容甲", None),
            ]),
            ("wxid_bob", [
                (20, 5002, 49, 1_700_000_350, "<msg><appmsg><type>2001</type><title>大吉大利</title></appmsg></msg>", None),
                (21, 9002, 1, 1_700_000_100, "原消息内容乙", None),
            ]),
        ):
            tbl = "Msg_" + md5(peer.encode()).hexdigest()
            db.execute(
                f"CREATE TABLE {tbl}(local_id INTEGER PRIMARY KEY, server_id INT, local_type INT, "
                "create_time INT, message_content TEXT, compress_content BLOB)"
            )
            db.executemany(f"INSERT INTO {tbl} VALUES(?,?,?,?,?,?)", rows)

    with closing(sqlite3.connect(account_dir / "general.db")) as db, db:
        db.execute(
            "CREATE TABLE wacontact(user_name TEXT, type INT, brand_icon_url TEXT, external_info TEXT, "
            "contact_pack_data BLOB, wx_app_opt INT, head_image_status TEXT, app_id TEXT)"
        )
        db.execute("CREATE TABLE WeAppBizAttrSyncBufferTableV02(user_name TEXT, last_update_time INT, version BLOB)")
        for i in range(5):
            ext = json.dumps({"RegisterSource": {"RegisterBody": f"主体{i}"}}, ensure_ascii=False)
            db.execute("INSERT INTO wacontact VALUES(?,?,?,?,?,?,?,?)", (f"gh_{i}@app", 0, "", ext, b"pk", 0, "", f"wx{i}"))
            db.execute("INSERT INTO WeAppBizAttrSyncBufferTableV02 VALUES(?,?,?)", (f"gh_{i}@app", 1_700_000_000 + i * 10, b"v"))

        db.execute(
            "CREATE TABLE wcfinderlivestatus(finder_live_id INT, finder_username TEXT, finder_export_id TEXT, "
            "live_status INT, replay_status INT, charge_flag INT)"
        )
        db.execute("CREATE TABLE wcfinderuserpage(username TEXT, extra_buffer BLOB)")
        db.executemany(
            "INSERT INTO wcfinderlivestatus VALUES(?,?,?,?,?,?)",
            [
                (101, "v2_a@finder", "export/101", 1, 0, 0),
                (102, "v2_b@finder", "", 2, 1, 0),
                (103, "v2_c@finder", "export/103", 1, 0, 1),
                (104, "v2_skip@finder", "export/104", 0, 0, 0),  # filtered out by live_status IN (1, 2)
            ],
        )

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
                ("tr_old", "tx1", 1001, 0, "wxid_bob", 4, "me", "wxid_bob", 1_700_000_100, 1_700_000_100, 0, 1_700_000_100, 0, 0),
                ("tr_mid", "tx2", 1002, 0, "wxid_alice", 3, "me", "wxid_alice", 1_700_000_200, 1_700_000_200, 0, 1_700_000_200, 0, 0),
                ("tr_new", "tx3", 1003, 0, "wxid_alice", 2, "me", "wxid_alice", 1_700_000_400, 1_700_000_400, 1_700_000_410, 1_700_000_400, 0, 0),
            ],
        )
        db.executemany(
            "INSERT INTO redEnvelopeTable VALUES(?,?,?,?,?,?,?,?,?)",
            [
                (5001, "wxid_alice", "wxid_alice", "", "send_5001", 1, 2, 1, 2),  # msg create_time = 1_700_000_250
                (5002, "wxid_bob", "wxid_bob", "", "send_5002", 1, 2, 1, 2),      # msg create_time = 1_700_000_350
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
                (1, 10, "u1", "wxid_alice", 12, 1_700_000_300),
                (2, 11, "u2", "wxid_bob", 21, 1_700_000_100),
            ],
        )
        db.executemany(
            "INSERT INTO revokemessage VALUES(?,?,?,?,?,?)",
            [
                ("wxid_alice", 9001, 1, 1_700_000_300, "撤回了一条消息", ""),  # same timestamp as batch local_id=1 -> batch first!
                ("wxid_bob", 9002, 1, 1_700_000_500, "另一条撤回", ""),
            ],
        )

    ctx = SimpleNamespace(name=account, account_dir=account_dir)
    monkeypatch.setattr(general, "_general_context", lambda _a=None: (ctx, account_dir / "general.db"))
    return ctx


def test_mini_programs_and_finder_sql_pagination_and_filters(general_env):
    req = _fake_request()
    p1 = general.list_mini_programs(account=general_env.name, source="decrypted", limit=2, offset=0)
    p2 = general.list_mini_programs(account=general_env.name, source="decrypted", limit=2, offset=2)
    p3 = general.list_mini_programs(account=general_env.name, source="decrypted", limit=2, offset=4)
    assert p1["total"] == p2["total"] == p3["total"] == 5
    assert [p1["hasMore"], p2["hasMore"], p3["hasMore"]] == [True, True, False]
    all_names = [it["userName"] for p in (p1, p2, p3) for it in p["items"]]
    assert all_names == ["gh_4@app", "gh_3@app", "gh_2@app", "gh_1@app", "gh_0@app"]

    filtered = general.list_mini_programs(account=general_env.name, q="主体2", source="decrypted", limit=10, offset=0)
    assert filtered["total"] == 1 and filtered["items"][0]["userName"] == "gh_2@app"

    f1 = general.list_finder_records(req, account=general_env.name, source="decrypted", limit=2, offset=0)
    f2 = general.list_finder_records(req, account=general_env.name, source="decrypted", limit=2, offset=2)
    assert f1["total"] == f1["liveTotal"] == 3
    assert f1["openableTotal"] == 2
    assert [it["finderLiveId"] for it in f1["items"]] == [103, 102]
    assert f1["hasMore"] is True
    assert [it["finderLiveId"] for it in f2["items"]] == [101]
    assert f2["hasMore"] is False

    f_kw = general.list_finder_records(req, account=general_env.name, q="v2_b", source="decrypted", limit=10, offset=0)
    assert f_kw["total"] == 1 and f_kw["openableTotal"] == 0 and f_kw["items"][0]["finderLiveId"] == 102


def test_payments_union_all_ordering_pagination_and_status_filters(general_env):
    req = _fake_request()
    # Expected interleaved order by (sortTime DESC, messageServerId DESC):
    # 1) tr_new (400) -> 2) redpacket 5002 (350) -> 3) redpacket 5001 (250) -> 4) tr_mid (200) -> 5) tr_old (100)
    page1 = general.list_payment_records(req, account=general_env.name, kind="all", status="all", source="decrypted", limit=2, offset=0)
    page2 = general.list_payment_records(req, account=general_env.name, kind="all", status="all", source="decrypted", limit=2, offset=2)
    page3 = general.list_payment_records(req, account=general_env.name, kind="all", status="all", source="decrypted", limit=2, offset=4)
    assert page1["total"] == 5 and page1["hasMore"] is True
    assert page2["hasMore"] is True and page3["hasMore"] is False
    ordered = [(it["kind"], it["messageServerId"]) for p in (page1, page2, page3) for it in p["items"]]
    assert ordered == [
        ("transfer", 1003),
        ("redpacket", 5002),
        ("redpacket", 5001),
        ("transfer", 1002),
        ("transfer", 1001),
    ]
    assert page1["stats"]["transferCount"] == 3 and page1["stats"]["redPacketCount"] == 2
    assert page2["items"][1]["amount"] == "¥88.00"
    assert page1["items"][0]["sessionContact"]["displayName"] == "爱丽丝备注"

    # Status filter excludes redpackets and matches SQLite status predicate.
    expired = general.list_payment_records(req, account=general_env.name, kind="all", status="expired", source="decrypted", limit=10, offset=0)
    assert expired["total"] == 1 and expired["items"][0]["transferId"] == "tr_new"
    assert general.list_payment_records(req, account=general_env.name, kind="redpacket", status="received", source="decrypted")["total"] == 0

    # Keyword filter matches resolved contact display name.
    kw = general.list_payment_records(req, account=general_env.name, q="爱丽丝备注", kind="all", status="all", source="decrypted", limit=10, offset=0)
    assert kw["total"] == 3
    assert [it["messageServerId"] for it in kw["items"]] == [1003, 5001, 1002]


def test_revokes_union_all_ordering_pagination_and_keyword(general_env):
    req = _fake_request()
    # Expected order by sort_time DESC, batch before single on tie:
    # 1) single 9002 (500) -> 2) batch localId=1 (300) -> 3) single 9001 (300) -> 4) batch localId=2 (100)
    r1 = general.list_revoke_records(req, account=general_env.name, source="decrypted", limit=2, offset=0)
    r2 = general.list_revoke_records(req, account=general_env.name, source="decrypted", limit=2, offset=2)
    assert r1["total"] == 4 and r1["actualTotal"] == 2 and r1["candidateTotal"] == 2
    assert r1["hasMore"] is True and r2["hasMore"] is False
    seq = [(it["kind"], it.get("svrId") or it.get("localId")) for it in r1["items"] + r2["items"]]
    assert seq == [("single", 9002), ("batch", 1), ("single", 9001), ("batch", 2)]
    assert r1["items"][0]["messageSummary"] == "原消息内容乙"
    assert r1["items"][1]["sessionContact"]["displayName"] == "爱丽丝备注"

    r_kw = general.list_revoke_records(req, account=general_env.name, q="爱丽丝备注", source="decrypted", limit=10, offset=0)
    assert r_kw["total"] == 2 and r_kw["actualTotal"] == 1 and r_kw["candidateTotal"] == 1
    assert [(it["kind"], it.get("svrId") or it.get("localId")) for it in r_kw["items"]] == [("batch", 1), ("single", 9001)]


def test_redpacket_create_time_lookup_opens_readonly_and_surfaces_corrupt_shard(general_env, monkeypatch):
    req = _fake_request()

    # Verify _lookup_redpacket_create_times opens message shards via open_sqlite_readonly.
    opened: list[str] = []
    orig_open = general.open_sqlite_readonly

    def tracking_open(path, *args, **kwargs):
        opened.append(str(path))
        return orig_open(path, *args, **kwargs)

    monkeypatch.setattr(general, "open_sqlite_readonly", tracking_open)
    res = general.list_payment_records(req, account=general_env.name, kind="redpacket", status="all", source="decrypted")
    assert res["total"] == 2
    assert any("message_0.db" in p for p in opened)
    monkeypatch.setattr(general, "open_sqlite_readonly", orig_open)

    # Corrupt message table schema (missing create_time column) must raise explicitly, never swallow.
    tbl = "Msg_" + md5(b"wxid_alice").hexdigest()
    with closing(sqlite3.connect(general_env.account_dir / "message_0.db")) as db, db:
        db.execute(f"DROP TABLE {tbl}")
        db.execute(f"CREATE TABLE {tbl}(local_id INTEGER PRIMARY KEY, server_id INT)")
        db.execute(f"INSERT INTO {tbl} VALUES(10, 5001)")
    with pytest.raises(sqlite3.Error):
        general.list_payment_records(req, account=general_env.name, kind="redpacket", status="all", source="decrypted")

    # Corrupt message shard file header must also surface sqlite3.Error explicitly.
    (general_env.account_dir / "message_0.db").write_bytes(b"corrupt-sqlite-header")
    with pytest.raises(sqlite3.Error):
        general.list_payment_records(req, account=general_env.name, kind="redpacket", status="all", source="decrypted")
