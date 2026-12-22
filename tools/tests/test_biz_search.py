"""Read-only cross-biz search, target lookup, unified search biz source, and provenance tests."""
from contextlib import closing
import hashlib
import json
import sqlite3
from types import SimpleNamespace

from fastapi import HTTPException
from fastapi.testclient import TestClient
import pytest

from wechat_decrypt_tool import credential_vault
from wechat_decrypt_tool.ai import service
from wechat_decrypt_tool.ai.storage import AIStore
from wechat_decrypt_tool.api import app
from wechat_decrypt_tool.library_service import LibraryService
from wechat_decrypt_tool.routers.biz import (
    WECHAT_PAY_USERNAME,
    build_biz_anchor,
    resolve_biz_source,
)
from wechat_decrypt_tool.snapshot_registry import account_work

try:
    import zstandard as zstd
except Exception:
    zstd = None


ACCOUNT_A = "wxid_biz_alpha"
ACCOUNT_B = "wxid_biz_beta"
BIZ_TECH = "gh_tech_weekly"
BIZ_TRAVEL = "gh_airline_service"
BIZ_LOGISTICS = "gh_express_alert"
BIZ_BETA_ONLY = "gh_beta_private"
BASE_TS = 1750240800


def _table(username: str) -> str:
    return f"Msg_{hashlib.md5(username.encode('utf-8')).hexdigest().lower()}"


def _write_json(path, payload):
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _article_push_xml(
    *,
    title: str,
    des: str,
    url: str,
    pub_time: int,
    sub_articles: list[dict] | None = None,
) -> str:
    items = [
        f"<item><title>{title}</title><url>{url}</url><cover>https://img.example/main.jpg</cover>"
        f"<summary>{des}</summary><pub_time>{pub_time}</pub_time></item>"
    ]
    for sub in sub_articles or []:
        items.append(
            f"<item><title>{sub['title']}</title><url>{sub['url']}</url>"
            f"<cover>{sub.get('cover', '')}</cover><digest>{sub['summary']}</digest>"
            f"<pub_time>{sub.get('pub_time', pub_time)}</pub_time></item>"
        )
    return (
        f"<msg><appmsg><title>{title}</title><des>{des}</des><url>{url}</url>"
        f"<thumburl>https://img.example/main.jpg</thumburl>"
        f"<mmreader><category count=\"{len(items)}\">{''.join(items)}</category></mmreader>"
        f"</appmsg></msg>"
    )


def _service_card_xml(
    *,
    title: str,
    des: str,
    url: str,
    display_name: str,
    lines: list[tuple[str, str]],
    pub_time: int,
) -> str:
    rendered_lines = "".join(
        f"<line><key><word>{k}</word></key><value><word>{v}</word></value></line>"
        for k, v in lines
    )
    return (
        f"<msg><appmsg><title>{title}</title><des>{des}</des><url>{url}</url>"
        f"<mmreader>"
        f"<template_header><title>{title}</title><display_name>{display_name}</display_name><pub_time>{pub_time}</pub_time></template_header>"
        f"<template_detail><line_content><lines>{rendered_lines}</lines></line_content></template_detail>"
        f"</mmreader></appmsg></msg>"
    )


def _pay_record_xml(*, title: str, des: str, merchant: str, pub_time: int, url: str = "") -> str:
    return (
        f"<msg><appmsg><title>{title}</title><des>{des}</des><url>{url}</url>"
        f"<mmreader><template_header><display_name>{merchant}</display_name>"
        f"<icon_url>https://img.example/pay.png</icon_url></template_header>"
        f"<pub_time>{pub_time}</pub_time></mmreader></appmsg></msg>"
    )


def _seed_biz_account(root, account: str, *, include_biz: bool = True) -> dict[str, str]:
    account_dir = root / "databases" / account
    account_dir.mkdir(parents=True, exist_ok=True)
    _write_json(account_dir / "account.json", {"username": account, "nickname": f"测试 {account}"})

    # Minimal contact.db and session.db so the account is recognized as a valid chat account.
    with (
        closing(sqlite3.connect(account_dir / "contact.db")) as contacts,
        contacts,
        closing(sqlite3.connect(account_dir / "session.db")) as sessions,
        sessions,
        closing(sqlite3.connect(account_dir / "message_0.db")) as msg_db,
        msg_db,
    ):
        contacts.execute(
            "CREATE TABLE contact (username TEXT, remark TEXT, nick_name TEXT, alias TEXT, "
            "big_head_url TEXT, small_head_url TEXT, type INTEGER, local_type INTEGER, flag INTEGER)"
        )
        contacts.execute("CREATE TABLE biz_info (username TEXT, type INTEGER)")
        sessions.execute(
            "CREATE TABLE SessionTable (username TEXT, unread_count INTEGER, is_hidden INTEGER, "
            "summary TEXT, draft TEXT, last_timestamp INTEGER, sort_timestamp INTEGER, "
            "last_msg_type INTEGER, last_msg_sub_type INTEGER, last_msg_locald_id INTEGER, "
            "last_msg_sender TEXT, last_sender_display_name TEXT)"
        )
        msg_db.execute("CREATE TABLE Name2Id (user_name TEXT NOT NULL)")

        if account == ACCOUNT_A:
            contacts.executemany(
                "INSERT INTO contact VALUES (?,'',?,'','','',3,1,3)",
                [
                    (BIZ_TECH, "深蓝技术观察"),
                    (BIZ_TRAVEL, "云端航旅服务"),
                    (BIZ_LOGISTICS, "极速物流提醒"),
                    (WECHAT_PAY_USERNAME, "微信支付"),
                ],
            )
            contacts.executemany(
                "INSERT INTO biz_info VALUES (?,?)",
                [
                    (BIZ_TECH, 0),
                    (BIZ_TRAVEL, 1),
                    (BIZ_LOGISTICS, 1),
                    (WECHAT_PAY_USERNAME, 1),
                ],
            )
        else:
            contacts.execute(
                "INSERT INTO contact VALUES (?,'',?,'','','',3,1,3)",
                (BIZ_BETA_ONLY, "Beta 内部通报"),
            )
            contacts.execute("INSERT INTO biz_info VALUES (?,?)", (BIZ_BETA_ONLY, 0))

    anchors: dict[str, str] = {}
    if not include_biz:
        return anchors

    if account == ACCOUNT_A:
        with closing(sqlite3.connect(account_dir / "biz_message_0.db")) as db0, db0:
            db0.execute("CREATE TABLE Name2Id (user_name TEXT NOT NULL)")
            db0.executemany(
                "INSERT INTO Name2Id VALUES (?)",
                [(BIZ_TECH,), (BIZ_TRAVEL,), (WECHAT_PAY_USERNAME,)],
            )
            for uname in (BIZ_TECH, BIZ_TRAVEL, WECHAT_PAY_USERNAME):
                db0.execute(
                    f"CREATE TABLE {_table(uname)} "
                    "(local_id INTEGER PRIMARY KEY, local_type INTEGER, create_time INTEGER, message_content BLOB)"
                )

            # 1) Multi-article push in BIZ_TECH: headline + sub-article both searchable
            tech_xml = _article_push_xml(
                title="2025 季度账单与差旅核销指南",
                des="整理企业差旅与云服务账单核对要点，支持自动归档。",
                url="https://mp.weixin.qq.com/s/tech-invoice-2025",
                pub_time=BASE_TS + 300,
                sub_articles=[
                    {
                        "title": "本地知识库备份避坑清单",
                        "summary": "详细解释 SQLite 只读隔离与云端账单归档。",
                        "url": "https://mp.weixin.qq.com/s/tech-sub-backup",
                        "pub_time": BASE_TS + 300,
                    }
                ],
            )
            db0.execute(
                f"INSERT INTO {_table(BIZ_TECH)} VALUES (?,?,?,?)",
                (10, 49, BASE_TS + 300, tech_xml),
            )
            anchors["tech_main"] = build_biz_anchor("biz_message_0", _table(BIZ_TECH), 10, 0)
            anchors["tech_sub"] = build_biz_anchor("biz_message_0", _table(BIZ_TECH), 10, 1)

            # Also add 25 newer filler articles in BIZ_TECH so local_id=10 is beyond page 1 (limit=20)
            for i in range(1, 26):
                filler = _article_push_xml(
                    title=f"日常技术周报 #{i}",
                    des=f"第 {i} 期常规技术动态汇总",
                    url=f"https://mp.weixin.qq.com/s/weekly-{i}",
                    pub_time=BASE_TS + 1000 + i * 10,
                )
                db0.execute(
                    f"INSERT INTO {_table(BIZ_TECH)} VALUES (?,?,?,?)",
                    (100 + i, 49, BASE_TS + 1000 + i * 10, filler),
                )

            # Plain text non-card row (local_type=10000) to verify explicit skipped_non_card counting
            db0.execute(
                f"INSERT INTO {_table(BIZ_TECH)} VALUES (?,?,?,?)",
                (9, 10000, BASE_TS + 50, "你已关注深蓝技术观察"),
            )

            # 2) Service notification card in BIZ_TRAVEL (bill + itinerary in template_detail)
            travel_xml = _service_card_xml(
                title="航班行程与电子账单提醒",
                des="您的 MU5101 行程已出票，请核对报销凭证。",
                url="https://service.example/itinerary/MU5101",
                display_name="云端航旅服务",
                lines=[
                    ("航班号", "MU5101 上海虹桥-北京首都"),
                    ("账单金额", "￥1,280.00"),
                    ("起飞时间", "2025-06-20 08:30"),
                ],
                pub_time=BASE_TS + 500,
            )
            travel_payload = zstd.ZstdCompressor().compress(travel_xml.encode("utf-8")) if zstd is not None else travel_xml
            db0.execute(
                f"INSERT INTO {_table(BIZ_TRAVEL)} VALUES (?,?,?,?)",
                (20, 49, BASE_TS + 500, travel_payload),
            )
            anchors["travel_card"] = build_biz_anchor("biz_message_0", _table(BIZ_TRAVEL), 20, 0)

            # 3) WeChat Pay bill card in WECHAT_PAY_USERNAME
            pay_xml = _pay_record_xml(
                title="微信支付账单凭证",
                des="付款金额：￥88.50\n商品：季度云端账单续费",
                merchant="星辰云计算",
                pub_time=BASE_TS + 600,
                url="https://pay.weixin.qq.com/bill/9001",
            )
            db0.execute(
                f"INSERT INTO {_table(WECHAT_PAY_USERNAME)} VALUES (?,?,?,?)",
                (30, 21474836529, BASE_TS + 600, pay_xml),
            )
            anchors["pay_bill"] = build_biz_anchor("biz_message_0", _table(WECHAT_PAY_USERNAME), 30, 0)

        # Second shard biz_message_1.db with logistics alert card
        with closing(sqlite3.connect(account_dir / "biz_message_1.db")) as db1, db1:
            db1.execute("CREATE TABLE Name2Id (username TEXT NOT NULL)")
            db1.execute("INSERT INTO Name2Id VALUES (?)", (BIZ_LOGISTICS,))
            db1.execute(
                f"CREATE TABLE {_table(BIZ_LOGISTICS)} "
                "(local_id INTEGER PRIMARY KEY, local_type INTEGER, create_time INTEGER, message_content TEXT)"
            )
            logistics_xml = _service_card_xml(
                title="物流签收提醒",
                des="您的包裹 SF889900 已送达前台。",
                url="https://express.example/track/SF889900",
                display_name="极速物流提醒",
                lines=[("运单号", "SF889900"), ("备注", "季度账单纸质发票")],
                pub_time=BASE_TS + 400,
            )
            db1.execute(
                f"INSERT INTO {_table(BIZ_LOGISTICS)} VALUES (?,?,?,?)",
                (40, 49, BASE_TS + 400, logistics_xml),
            )
            anchors["logistics_card"] = build_biz_anchor("biz_message_1", _table(BIZ_LOGISTICS), 40, 0)
    else:
        with closing(sqlite3.connect(account_dir / "biz_message_0.db")) as db_b, db_b:
            db_b.execute("CREATE TABLE Name2Id (user_name TEXT NOT NULL)")
            db_b.execute("INSERT INTO Name2Id VALUES (?)", (BIZ_BETA_ONLY,))
            db_b.execute(
                f"CREATE TABLE {_table(BIZ_BETA_ONLY)} "
                "(local_id INTEGER PRIMARY KEY, local_type INTEGER, create_time INTEGER, message_content TEXT)"
            )
            beta_xml = _article_push_xml(
                title="Beta 专属机密账单通报",
                des="仅属于账号 B 的账单数据，禁止跨号泄漏。",
                url="https://mp.weixin.qq.com/s/beta-secret",
                pub_time=BASE_TS + 999,
            )
            db_b.execute(
                f"INSERT INTO {_table(BIZ_BETA_ONLY)} VALUES (?,?,?,?)",
                (50, 49, BASE_TS + 999, beta_xml),
            )
            anchors["beta_article"] = build_biz_anchor("biz_message_0", _table(BIZ_BETA_ONLY), 50, 0)

    return anchors


@pytest.fixture
def biz_env(tmp_path, monkeypatch):
    root = tmp_path / "output"
    monkeypatch.setenv("WECHAT_TOOL_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("WECHAT_TOOL_OUTPUT_DIR", str(root))
    anchors_a = _seed_biz_account(root, ACCOUNT_A, include_biz=True)
    anchors_b = _seed_biz_account(root, ACCOUNT_B, include_biz=True)
    store = AIStore(root / "ai")
    monkeypatch.setattr(service, "_service", service.AIService(store=store))
    client = TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 8080))
    yield SimpleNamespace(
        client=client,
        root=root,
        store=store,
        dir_a=root / "databases" / ACCOUNT_A,
        dir_b=root / "databases" / ACCOUNT_B,
        anchors_a=anchors_a,
        anchors_b=anchors_b,
    )
    client.close()


def test_cross_biz_search_hits_article_subarticle_service_card_and_pay_bill(biz_env):
    db0_path = biz_env.dir_a / "biz_message_0.db"
    db1_path = biz_env.dir_a / "biz_message_1.db"
    before_hashes = {
        db0_path.name: hashlib.sha256(db0_path.read_bytes()).hexdigest(),
        db1_path.name: hashlib.sha256(db1_path.read_bytes()).hexdigest(),
    }

    res = biz_env.client.get("/api/biz/search", params={"account": ACCOUNT_A, "q": "账单"})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["status"] == "ready"
    assert body["account"] == ACCOUNT_A
    assert body["snapshotGeneration"] == "legacy"
    assert body["total"] == 5
    assert body["coverage"]["accounts_scanned"] == 4
    assert body["coverage"]["skipped_non_card"] == 1

    # Ordered newest first: pay_bill (+600), travel_card (+500), logistics_card (+400), tech_main (+300, idx 0), tech_sub (+300, idx 1)
    ids = [item["id"] for item in body["items"]]
    assert ids == [
        biz_env.anchors_a["pay_bill"],
        biz_env.anchors_a["travel_card"],
        biz_env.anchors_a["logistics_card"],
        biz_env.anchors_a["tech_main"],
        biz_env.anchors_a["tech_sub"],
    ]
    kinds = [item["item_kind"] for item in body["items"]]
    assert kinds == ["pay_record", "service_card", "service_card", "article", "article"]
    assert body["items"][1]["biz_name"] == "云端航旅服务"
    assert "body" in body["items"][1]["matched_fields"]
    assert body["items"][3]["url"] == "https://mp.weixin.qq.com/s/tech-invoice-2025"
    assert body["items"][4]["article_index"] == 1
    assert "summary" in body["items"][4]["matched_fields"]

    # Pagination across multiple official accounts & shards
    p1 = biz_env.client.get("/api/biz/search", params={"account": ACCOUNT_A, "q": "账单", "limit": 2, "offset": 0}).json()
    p2 = biz_env.client.get("/api/biz/search", params={"account": ACCOUNT_A, "q": "账单", "limit": 2, "offset": p1["next_offset"]}).json()
    p3 = biz_env.client.get("/api/biz/search", params={"account": ACCOUNT_A, "q": "账单", "limit": 2, "offset": p2["next_offset"]}).json()
    assert p1["has_more"] is True and p2["has_more"] is True and p3["has_more"] is False
    assert [i["id"] for i in (*p1["items"], *p2["items"], *p3["items"])] == ids

    # Multi-token AND + item_kind + username filters
    travel_only = biz_env.client.get(
        "/api/biz/search",
        params={"account": ACCOUNT_A, "q": "MU5101 账单", "item_kind": "service_card"},
    ).json()
    assert [item["id"] for item in travel_only["items"]] == [biz_env.anchors_a["travel_card"]]

    scoped_tech = biz_env.client.get(
        "/api/biz/search",
        params={"account": ACCOUNT_A, "q": "账单", "username": BIZ_TECH},
    ).json()
    assert [item["id"] for item in scoped_tech["items"]] == [
        biz_env.anchors_a["tech_main"],
        biz_env.anchors_a["tech_sub"],
    ]

    # Strictly read-only: source DB bytes and sidecar files untouched
    assert hashlib.sha256(db0_path.read_bytes()).hexdigest() == before_hashes[db0_path.name]
    assert hashlib.sha256(db1_path.read_bytes()).hexdigest() == before_hashes[db1_path.name]
    assert not (biz_env.dir_a / "biz_message_0.db-wal").exists()


def test_target_local_id_locates_historical_article_and_reports_missing_explicitly(biz_env):
    # Page 1 of BIZ_TECH only has local_id 106..125 (newest 20); local_id=10 is historical
    page1 = biz_env.client.get(
        "/api/biz/messages",
        params={"account": ACCOUNT_A, "username": BIZ_TECH, "limit": 20, "offset": 0},
    ).json()
    assert all(m["local_id"] != 10 for m in page1["data"])
    assert page1["snapshotGeneration"] == "legacy"

    # Direct locate via target_local_id + target_db_stem finds local_id=10 with full anchors
    located = biz_env.client.get(
        "/api/biz/messages",
        params={
            "account": ACCOUNT_A,
            "username": BIZ_TECH,
            "limit": 20,
            "target_local_id": 10,
            "target_db_stem": "biz_message_0",
        },
    ).json()
    assert located["targetFound"] is True
    assert located["hasNewer"] is True
    hit = next(m for m in located["data"] if m["local_id"] == 10)
    assert hit["anchor"] == biz_env.anchors_a["tech_main"]
    assert hit["biz_name"] == "深蓝技术观察"
    assert hit["content_list"][1]["anchor"] == biz_env.anchors_a["tech_sub"]
    assert hit["content_list"][1]["article_index"] == 1

    # Missing target_local_id must explicitly report targetFound=False (no silent fallback)
    missing = biz_env.client.get(
        "/api/biz/messages",
        params={"account": ACCOUNT_A, "username": BIZ_TECH, "target_local_id": 99999},
    ).json()
    assert missing["targetFound"] is False
    assert missing["data"] == []

    # Non-card row (local_type=10000 plain text, local_id=9) must report targetFound=False instead of lying
    non_card = biz_env.client.get(
        "/api/biz/messages",
        params={"account": ACCOUNT_A, "username": BIZ_TECH, "target_local_id": 9},
    ).json()
    assert non_card["targetFound"] is False
    assert non_card["data"] == []

    # Pay record target lookup
    pay = biz_env.client.get(
        "/api/biz/pay_records",
        params={"account": ACCOUNT_A, "target_local_id": 30, "target_db_stem": "biz_message_0"},
    ).json()
    assert pay["targetFound"] is True
    assert pay["data"][0]["anchor"] == biz_env.anchors_a["pay_bill"]
    assert pay["data"][0]["item_kind"] == "pay_record"

    # Corrupt XML on target_local_id must raise HTTP 500 instead of silently dropping the target
    with closing(sqlite3.connect(biz_env.dir_a / "biz_message_0.db")) as db0, db0:
        db0.execute(f"INSERT INTO {_table(BIZ_TECH)} VALUES (?,?,?,?)", (777, 49, BASE_TS + 55, "<broken"))
        db0.execute(f"INSERT INTO {_table(WECHAT_PAY_USERNAME)} VALUES (?,?,?,?)", (778, 21474836529, BASE_TS + 55, "<broken"))
        db0.execute(f"INSERT INTO {_table(WECHAT_PAY_USERNAME)} VALUES (?,?,?,?)", (779, 10000, BASE_TS + 56, "普通支付系统提示"))

    corrupt_msg = biz_env.client.get(
        "/api/biz/messages",
        params={"account": ACCOUNT_A, "username": BIZ_TECH, "target_local_id": 777},
    )
    assert corrupt_msg.status_code == 500 and "无法解析" in corrupt_msg.json()["detail"]

    corrupt_pay = biz_env.client.get(
        "/api/biz/pay_records",
        params={"account": ACCOUNT_A, "target_local_id": 778},
    )
    assert corrupt_pay.status_code == 500 and "无法解析" in corrupt_pay.json()["detail"]

    non_card_pay = biz_env.client.get(
        "/api/biz/pay_records",
        params={"account": ACCOUNT_A, "target_local_id": 779},
    ).json()
    assert non_card_pay["targetFound"] is False
    assert non_card_pay["data"] == []


def test_resolve_biz_source_authoritative_provenance_and_error_guards(biz_env):
    with account_work(biz_env.dir_a):
        # Headline article provenance
        src_main = resolve_biz_source(biz_env.dir_a, BIZ_TECH, biz_env.anchors_a["tech_main"])
        assert src_main == {
            "source_kind": "biz",
            "username": BIZ_TECH,
            "anchor": biz_env.anchors_a["tech_main"],
            "sender": "深蓝技术观察",
            "biz_name": "深蓝技术观察",
            "biz_type": 0,
            "item_kind": "article",
            "create_time": BASE_TS + 300,
            "render_type": "biz_article",
            "title": "2025 季度账单与差旅核销指南",
            "text": src_main["text"],
            "url": "https://mp.weixin.qq.com/s/tech-invoice-2025",
            "local_id": 10,
            "article_index": 0,
        }
        assert "深蓝技术观察" in src_main["text"]
        assert "https://mp.weixin.qq.com/s/tech-invoice-2025" in src_main["text"]

        # Sub-article provenance (article_index=1)
        src_sub = resolve_biz_source(biz_env.dir_a, BIZ_TECH, biz_env.anchors_a["tech_sub"])
        assert src_sub["article_index"] == 1
        assert src_sub["title"] == "本地知识库备份避坑清单"
        assert src_sub["url"] == "https://mp.weixin.qq.com/s/tech-sub-backup"

        # Service notification card provenance (zstd compressed)
        src_card = resolve_biz_source(biz_env.dir_a, BIZ_TRAVEL, biz_env.anchors_a["travel_card"])
        assert src_card["item_kind"] == "service_card"
        assert src_card["render_type"] == "biz_service_card"
        assert src_card["biz_name"] == "云端航旅服务"
        assert "MU5101" in src_card["text"]
        assert src_card["url"] == "https://service.example/itinerary/MU5101"

        # WeChat Pay bill provenance
        src_pay = resolve_biz_source(biz_env.dir_a, WECHAT_PAY_USERNAME, biz_env.anchors_a["pay_bill"])
        assert src_pay["item_kind"] == "pay_record"
        assert src_pay["render_type"] == "biz_pay_record"
        assert src_pay["sender"] == "微信支付"
        assert "星辰云计算" in src_pay["text"]

        # Drift check -> HTTP 409
        with pytest.raises(HTTPException) as drift_exc:
            resolve_biz_source(
                biz_env.dir_a,
                BIZ_TECH,
                biz_env.anchors_a["tech_main"],
                expected={"url": "https://evil.example/tampered"},
            )
        assert drift_exc.value.status_code == 409

        # Wrong username for table -> HTTP 422
        with pytest.raises(HTTPException) as mismatch_exc:
            resolve_biz_source(biz_env.dir_a, BIZ_TRAVEL, biz_env.anchors_a["tech_main"])
        assert mismatch_exc.value.status_code == 422

        # Path traversal / invalid anchor -> HTTP 422
        with pytest.raises(HTTPException) as bad_anchor:
            resolve_biz_source(biz_env.dir_a, BIZ_TECH, f"biz:../message_0:{_table(BIZ_TECH)}:10:0")
        assert bad_anchor.value.status_code == 422

        # Missing article_index -> HTTP 404
        with pytest.raises(HTTPException) as missing_sub:
            resolve_biz_source(biz_env.dir_a, BIZ_TECH, build_biz_anchor("biz_message_0", _table(BIZ_TECH), 10, 9))
        assert missing_sub.value.status_code == 404


def test_account_isolation_app_lock_423_local_only_and_corruption_errors(biz_env, monkeypatch):
    # Account isolation: A sees only A's biz items; B sees only B's biz items
    res_a = biz_env.client.get("/api/search", params={"account": ACCOUNT_A, "q": "账单", "source": "biz"}).json()
    res_b = biz_env.client.get("/api/search", params={"account": ACCOUNT_B, "q": "账单", "source": "biz"}).json()
    assert all(item["username"] != BIZ_BETA_ONLY for item in res_a["items"])
    assert [item["id"] for item in res_b["items"]] == [biz_env.anchors_b["beta_article"]]

    # Notes search accepts saved library_item records of kind='biz' with full authoritative provenance contract
    with account_work(biz_env.dir_a):
        full_biz_source = resolve_biz_source(biz_env.dir_a, BIZ_TRAVEL, biz_env.anchors_a["travel_card"])
    with biz_env.store.connection() as db:
        LibraryService.put(
            db,
            "library_folder",
            {"id": "f-biz", "account": ACCOUNT_A, "name": "公众号归档", "created_at": BASE_TS, "updated_at": BASE_TS},
        )
        LibraryService.put(
            db,
            "library_item",
            {
                "id": "item-biz-1",
                "account": ACCOUNT_A,
                "folder_id": "f-biz",
                "kind": "biz",
                "title": "差旅账单归档副本",
                "content": full_biz_source["text"],
                "notes": "已核销",
                "tags": ["账单"],
                "verified": False,
                "report": None,
                "source": full_biz_source,
                "created_at": BASE_TS,
                "updated_at": BASE_TS,
            },
        )
    notes_res = biz_env.client.get("/api/search", params={"account": ACCOUNT_A, "q": "MU5101", "source": "notes"})
    assert notes_res.status_code == 200, notes_res.text
    assert [i["id"] for i in notes_res.json()["items"]] == ["item-biz-1"]
    assert notes_res.json()["items"][0]["item_kind"] == "biz"

    # Remote client rejected with 403
    remote = TestClient(app, base_url="http://127.0.0.1", client=("192.0.2.4", 8000))
    assert remote.get("/api/biz/search", params={"account": ACCOUNT_A, "q": "账单"}).status_code == 403
    assert remote.get("/api/search", params={"account": ACCOUNT_A, "q": "账单", "source": "biz"}).status_code == 403
    remote.close()

    # Input validation boundaries -> 422
    for bad in (
        {"q": "   "},
        {"q": "1 2 3 4 5 6 7 8 9"},
        {"q": "账单", "start_time": 200, "end_time": 100},
        {"q": "账单", "item_kind": "unknown_kind"},
    ):
        assert biz_env.client.get("/api/biz/search", params={"account": ACCOUNT_A, **bad}).status_code == 422

    # App lock HTTP 423 blocks all biz endpoints and unified search source=biz
    with monkeypatch.context() as locked:
        locked.setattr(
            credential_vault.get_credential_vault(),
            "authorize_request",
            lambda: (None, "APP_LOCK_LOCKED"),
        )
        for path, params in (
            ("/api/biz/list", {"account": ACCOUNT_A}),
            ("/api/biz/search", {"account": ACCOUNT_A, "q": "账单"}),
            ("/api/biz/messages", {"account": ACCOUNT_A, "username": BIZ_TECH}),
            ("/api/biz/pay_records", {"account": ACCOUNT_A}),
            ("/api/search", {"account": ACCOUNT_A, "q": "账单", "source": "biz"}),
        ):
            r = biz_env.client.get(path, params=params)
            assert r.status_code == 423 and r.json()["code"] == "APP_LOCK_LOCKED"
            assert r.headers.get("cache-control") == "no-store"

    # Corrupt XML raises 500 instead of silently returning empty
    with closing(sqlite3.connect(biz_env.dir_b / "biz_message_0.db")) as db_b, db_b:
        db_b.execute(f"UPDATE {_table(BIZ_BETA_ONLY)} SET message_content='<broken' WHERE local_id=50")
    corrupt_xml_res = biz_env.client.get("/api/biz/search", params={"account": ACCOUNT_B, "q": "账单"})
    assert corrupt_xml_res.status_code == 500 and "无法解析" in corrupt_xml_res.json()["detail"]

    # Corrupt SQLite file raises 500 on /api/search?source=biz
    (biz_env.dir_b / "biz_message_0.db").write_bytes(b"corrupt")
    corrupt_db_res = biz_env.client.get("/api/search", params={"account": ACCOUNT_B, "q": "账单", "source": "biz"})
    assert corrupt_db_res.status_code == 500 and "biz" in corrupt_db_res.json()["detail"]

    # Missing biz_message*.db reports status='unavailable' cleanly
    (biz_env.dir_b / "biz_message_0.db").unlink()
    unavail = biz_env.client.get("/api/search", params={"account": ACCOUNT_B, "q": "账单", "source": "biz"})
    assert unavail.status_code == 200
    assert unavail.json()["status"] == "unavailable"
    assert unavail.json()["items"] == []


def test_biz_search_time_range_and_contact_identity_warning(biz_env):
    # Time window [BASE_TS + 400, BASE_TS + 500] matches logistics_card (+400) and travel_card (+500) only
    windowed = biz_env.client.get(
        "/api/search",
        params={
            "account": ACCOUNT_A,
            "q": "账单",
            "source": "biz",
            "start_time": BASE_TS + 400,
            "end_time": BASE_TS + 500,
        },
    )
    assert windowed.status_code == 200, windowed.text
    assert [i["id"] for i in windowed.json()["items"]] == [
        biz_env.anchors_a["travel_card"],
        biz_env.anchors_a["logistics_card"],
    ]

    # Broken contact.db table schema: /api/search?source=biz preserves biz hits with explicit identity_warning,
    # whereas /api/biz/search fails loudly with HTTP 500.
    with closing(sqlite3.connect(biz_env.dir_a / "contact.db")) as cdb, cdb:
        cdb.execute("ALTER TABLE contact RENAME TO missing_contact_cols")
    unified_warn = biz_env.client.get("/api/search", params={"account": ACCOUNT_A, "q": "MU5101", "source": "biz"})
    assert unified_warn.status_code == 200, unified_warn.text
    warn_body = unified_warn.json()
    assert [i["id"] for i in warn_body["items"]] == [biz_env.anchors_a["travel_card"]]
    assert "联系人名称读取失败" in warn_body["coverage"]["identity_warning"]

    direct_fail = biz_env.client.get("/api/biz/search", params={"account": ACCOUNT_A, "q": "MU5101"})
    assert direct_fail.status_code == 500
