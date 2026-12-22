"""Check filter ordering and actual WeChat timeline XML timestamps on isolated SQLite."""

import asyncio
import base64
from contextlib import closing
from datetime import datetime
import json
import shutil
import sqlite3
from xml.sax.saxutils import escape

from fastapi import FastAPI
import httpx
import pytest
import zstandard

from test_chat_export_formats import ACCOUNT, PEER, SECOND, rig
from wechat_decrypt_tool.routers import sns
from wechat_decrypt_tool.snapshot_registry import (
    SnapshotReadMiddleware,
    SnapshotRegistryError,
    publish_snapshot,
    require_account_idle,
    require_snapshot_generation_idle,
)


def _xml(time, caption):
    timestamp = "" if time is None else f"<createTime>{time}</createTime>"
    return (
        "<root><comments><createTime>9000</createTime></comments>"
        f"<TimelineObject>{timestamp}<contentDesc>{escape(caption)}</contentDesc>"
        "<ContentObject><type>1</type></ContentObject></TimelineObject></root>"
    )


@pytest.fixture
def timeline(rig):
    with closing(sqlite3.connect(rig[0] / "sns.db")) as connection, connection:
        connection.execute("CREATE TABLE SnsTimeLine(tid INTEGER PRIMARY KEY, user_name TEXT, content)")
        connection.executemany("INSERT INTO SnsTimeLine VALUES (?, ?, ?)", [
            (12, PEER, _xml(310, "会议超出日期")),
            (11, PEER, _xml(201, "会议 100%")),
            (10, SECOND, _xml(200, "会议另一个联系人")),
            (9, PEER, _xml(200, "会议 100%")),
            (8, PEER, _xml(150, "会议 100x")),
            (7, PEER, sqlite3.Binary(zstandard.ZstdCompressor().compress(_xml(100, "会议 100%").encode()))),
            (6, PEER, _xml(99, "会议早于日期")),
            (5, PEER, "<broken>会议 100%"),
            (4, PEER, _xml(None, "会议但没有发表日期")),
        ])
    return rig


def test_timeline_date_and_keyword_apply_before_offset_and_keep_inclusive_boundaries(timeline):
    options = dict(account=ACCOUNT, usernames=PEER, keyword="会议", start_time=100, end_time=200, limit=1)
    pages = [sns.list_sns_timeline(**options, offset=i) for i in range(4)]
    assert [[item["createTime"] for item in page["timeline"]] for page in pages] == [[200], [150], [100], []]
    assert [page["hasMore"] for page in pages] == [True, True, False, False]
    assert pages[2]["timeline"][0]["contentDesc"] == "会议 100%"
    assert all(all(item["username"] == PEER for item in page["timeline"]) for page in pages)


def test_timeline_single_date_bound_and_keyword_metacharacters_are_literal(timeline):
    response = sns.list_sns_timeline(account=ACCOUNT, usernames=PEER, keyword="100%", end_time=200)
    assert [item["id"] for item in response["timeline"]] == ["9", "7"]
    response = sns.list_sns_timeline(account=ACCOUNT, usernames=PEER, start_time=200, end_time=200)
    assert [item["id"] for item in response["timeline"]] == ["9"]
    response = sns.list_sns_timeline(account=ACCOUNT, usernames=PEER, end_time=99999)
    assert "4" not in {item["id"] for item in response["timeline"]}
    assert "5" not in {item["id"] for item in response["timeline"]}


def test_timeline_filters_use_decoded_xml_values_not_markup(timeline):
    caption = '价格 < 100 & A+B，原样保留 &lt;'
    xml = _xml(150, caption).replace("<TimelineObject>", '<TimelineObject><location poiName="店 &quot;A&quot;"/>')
    compressed = zstandard.ZstdCompressor().compress(xml.encode())
    rows = [xml, escape(xml), xml.encode(), compressed, compressed.hex(), base64.b64encode(compressed).decode()]
    with closing(sqlite3.connect(timeline[0] / "sns.db")) as db, db:
        db.executemany("INSERT INTO SnsTimeLine VALUES (?, ?, ?)", [(i, PEER, raw) for i, raw in enumerate(rows, 20)])
    posts = sns.list_sns_timeline(account=ACCOUNT, keyword=caption.lower(), start_time=150, end_time=150)["timeline"]
    assert [post["contentDesc"] for post in posts] == [caption] * len(rows)
    places = sns.list_sns_timeline(account=ACCOUNT, keyword='店 "A"')["timeline"]
    assert [post["location"] for post in places] == ['店 "A"'] * len(rows)


def test_timeline_preserves_cdata_and_decodes_html_entities_outside_it(timeline):
    xml = _xml(150, "caption").replace("caption", "<![CDATA[原文 &lt;]]>A&nbsp;B")
    with closing(sqlite3.connect(timeline[0] / "sns.db")) as db, db:
        db.execute("INSERT INTO SnsTimeLine VALUES (20, ?, ?)", (PEER, xml))
    posts = sns.list_sns_timeline(account=ACCOUNT, keyword="原文 &lt;A\u00a0B")["timeline"]
    assert [post["contentDesc"] for post in posts] == ["原文 &lt;A\u00a0B"]


def test_keyword_does_not_match_xml_tags(timeline):
    assert not sns.list_sns_timeline(account=ACCOUNT, keyword="TimelineObject")["timeline"]


def test_timeline_route_accepts_inclusive_unix_seconds_and_rejects_invalid_inputs(timeline):
    async def request():
        app = FastAPI()
        app.include_router(sns.router)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1") as client:
            base = {"account": ACCOUNT, "usernames": PEER}
            url = "/api/sns/timeline"
            selected = await client.get(url, params={**base, "start_time": 100, "end_time": 100})
            assert selected.status_code == 200
            assert [row["id"] for row in selected.json()["timeline"]] == ["7"]
            reversed_range = await client.get(url, params={**base, "start_time": 201, "end_time": 200})
            assert reversed_range.status_code == 400
            negative = await client.get(url, params={**base, "start_time": -1})
            assert negative.status_code == 400
            malformed = await client.get(url, params={**base, "end_time": "not-an-integer"})
            assert malformed.status_code == 422

    asyncio.run(request())


def test_sns_calendar_counts_before_paging_by_local_post_time_not_cover_or_comment(timeline, monkeypatch):
    feb = int(datetime(2024, 2, 29).timestamp())
    march = int(datetime(2024, 3, 1).timestamp())

    def post(ts):
        return _xml(ts, "普通正文").replace("<ContentObject>", '<location poiName="北门 Café"/><ContentObject>')

    with closing(sqlite3.connect(timeline[0] / "sns.db")) as db, db:
        db.executemany("INSERT INTO SnsTimeLine VALUES (?, ?, ?)", [
            *((i, PEER, post(feb + i)) for i in range(20, 39)),
            (39, PEER, post(feb)), (40, PEER, post(march - 1)), (41, PEER, post(march)),
            (42, SECOND, post(march - 1)), (43, PEER, post(None)),
            (44, PEER, post(feb).replace("<type>1", "<type>7")),
        ])
    opts = dict(account=ACCOUNT, usernames=PEER, keyword="北门 CAFÉ", source="decrypted")
    day = dict(opts, start_time=feb, end_time=march - 1)
    first = sns.list_sns_timeline(**day)
    last = sns.list_sns_timeline(**day, offset=20)
    assert len(first["timeline"]) == 20 and first["hasMore"]
    assert len(last["timeline"]) == 1 and not last["hasMore"]
    assert len({row["id"] for row in first["timeline"] + last["timeline"]}) == 21
    assert [row["id"] for row in sns.list_sns_timeline(**opts, start_time=march)["timeline"]] == ["41"]

    def no_enrichment(*args, **kwargs):
        pytest.fail("The count query must not decorate posts or load covers")

    monkeypatch.setattr(sns, "_get_sns_covers", no_enrichment)
    monkeypatch.setattr(sns, "_parse_timeline_xml", no_enrichment)
    version = first["snapshotVersion"]
    february = sns.sns_calendar(2024, 2, snapshot_version=version, **opts)
    assert february == dict(year=2024, month=2, account=ACCOUNT, snapshotVersion=version,
                            counts={"2024-02-29": 21}, total=21, activeDays=1, unreadable=1, missingTime=1)
    assert sns.sns_calendar(2024, 2, **opts, start_time=march - 1)["total"] == 1
    assert sns.sns_calendar(2024, 3, **opts)["counts"] == {"2024-03-01": 1}
    assert sns.sns_calendar(2024, 3, **day)["counts"] == {}
    assert sns.sns_calendar(2024, 2, account=ACCOUNT, keyword="普通正文")["total"] == 22
    assert sns.sns_calendar(2024, 2, account=ACCOUNT, usernames=SECOND)["total"] == 1
    with closing(sqlite3.connect(timeline[0] / "sns.db")) as db, db:
        db.execute("INSERT INTO SnsTimeLine VALUES (45, ?, ?)", (PEER, post(feb) + " " * 9000))
    with pytest.raises(sns.HTTPException) as exc:
        sns.sns_calendar(2024, 2, snapshot_version=version, **opts)
    assert exc.value.status_code == 409


def test_sns_calendar_checks_range_and_source(timeline):
    async def run():
        app = FastAPI()
        app.include_router(sns.router)
        opts = {"account": ACCOUNT, "year": 2024, "month": 2}
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1") as client:
            for params, code in [({}, 200), ({"month": 13}, 422), ({"year": 9999}, 422), ({"source": "live"}, 400),
                                 ({"start_time": 2, "end_time": 1}, 400), ({"snapshot_version": "old"}, 409)]:
                response = await client.get("/api/sns/calendar", params=opts | params)
                assert response.status_code == code, response.text

    asyncio.run(run())


def _build_sns_generation(account_dir, suffix, extra_rows=()):
    output = account_dir.parents[1]
    generation = output / "verified_snapshots" / ("generation-" + suffix * 32)
    database_dir = generation / "databases" / account_dir.name
    database_dir.mkdir(parents=True)
    for name in ("session.db", "contact.db", "message_0.db", "sns.db"):
        shutil.copyfile(account_dir / name, database_dir / name)
    if extra_rows:
        with closing(sqlite3.connect(database_dir / "sns.db")) as db, db:
            db.executemany("INSERT INTO SnsTimeLine VALUES (?, ?, ?)", extra_rows)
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


def test_sns_calendar_holds_account_work_lease_and_detects_cross_generation_switch(timeline, monkeypatch):
    account_dir = timeline[0]
    feb = int(datetime(2024, 2, 29, 12, 0).timestamp())
    gen1, manifest1 = _build_sns_generation(account_dir, "1", [(50, PEER, _xml(feb, "第一代动态"))])
    gen2, manifest2 = _build_sns_generation(account_dir, "2", [
        (50, PEER, _xml(feb, "第一代动态")),
        (51, PEER, _xml(feb + 60, "第二代动态")),
    ])
    gen3, manifest3 = _build_sns_generation(account_dir, "3", [
        (50, PEER, _xml(feb, "第一代动态")),
        (51, PEER, _xml(feb + 60, "第二代动态")),
        (52, PEER, _xml(feb + 120, "第三代动态")),
    ])
    publish_snapshot(account_dir, manifest1)

    gen1_sns = gen1 / "databases" / account_dir.name / "sns.db"
    gen1_stat_before = (gen1_sns.stat().st_mtime_ns, gen1_sns.stat().st_size)

    original_decode = sns._decode_sns_text_blob
    switched_direct = False

    def decode_and_switch_to_gen2(content):
        nonlocal switched_direct
        if not switched_direct:
            switched_direct = True
            with pytest.raises(SnapshotRegistryError, match="Account work is active"):
                require_account_idle(account_dir)
            with pytest.raises(SnapshotRegistryError, match="active readers"):
                require_snapshot_generation_idle(gen1)
            publish_snapshot(account_dir, manifest2)
        return original_decode(content)

    monkeypatch.setattr(sns, "_decode_sns_text_blob", decode_and_switch_to_gen2)
    with pytest.raises(sns.HTTPException) as exc:
        sns.sns_calendar(2024, 2, account=ACCOUNT)
    assert exc.value.status_code == 409
    assert switched_direct
    assert (gen1_sns.stat().st_mtime_ns, gen1_sns.stat().st_size) == gen1_stat_before
    require_account_idle(account_dir)
    require_snapshot_generation_idle(gen1)
    require_snapshot_generation_idle(gen2)

    # Also verify cross-generation detection through SnapshotReadMiddleware (production HTTP stack).
    switched_http = False

    def decode_and_switch_to_gen3(content):
        nonlocal switched_http
        if not switched_http:
            switched_http = True
            with pytest.raises(SnapshotRegistryError, match="Account work is active"):
                require_account_idle(account_dir)
            with pytest.raises(SnapshotRegistryError, match="active readers"):
                require_snapshot_generation_idle(gen2)
            publish_snapshot(account_dir, manifest3)
        return original_decode(content)

    monkeypatch.setattr(sns, "_decode_sns_text_blob", decode_and_switch_to_gen3)

    async def run():
        app = FastAPI()
        app.add_middleware(SnapshotReadMiddleware)
        app.include_router(sns.router)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1") as client:
            stale = await client.get("/api/sns/calendar", params={"account": ACCOUNT, "year": 2024, "month": 2})
            assert stale.status_code == 409, stale.text
            assert switched_http
            monkeypatch.setattr(sns, "_decode_sns_text_blob", original_decode)
            fresh = await client.get("/api/sns/calendar", params={"account": ACCOUNT, "year": 2024, "month": 2})
            assert fresh.status_code == 200, fresh.text
            assert fresh.json()["total"] == 3
            assert fresh.json()["counts"] == {"2024-02-29": 3}

    asyncio.run(run())
    require_account_idle(account_dir)
    require_snapshot_generation_idle(gen1)
    require_snapshot_generation_idle(gen2)
    require_snapshot_generation_idle(gen3)


def test_sns_calendar_reports_corrupt_database_and_releases_lease(timeline):
    account_dir = timeline[0]
    (account_dir / "sns.db").write_bytes(b"not a database")
    with pytest.raises(sns.HTTPException) as exc:
        sns.sns_calendar(2024, 2, account=ACCOUNT)
    assert exc.value.status_code == 500 and "读取" in exc.value.detail
    require_account_idle(account_dir)


def test_sns_calendar_lru_cache_hits_across_12_months_and_clears_cleanly(timeline, monkeypatch):
    sns.clear_sns_calendar_cache()
    assert sns._sns_calendar_daily_counts_cached.cache_info().currsize == 0

    with closing(sqlite3.connect(timeline[0] / "sns.db")) as db, db:
        db.execute("DELETE FROM SnsTimeLine")
        rows = []
        tid = 100
        for month in range(1, 13):
            ts = int(datetime(2024, month, 10, 14, 30).timestamp())
            rows.append((tid, PEER, _xml(ts, f"第{month}月日常 关键词A")))
            tid += 1
            rows.append((tid, SECOND, _xml(ts + 60, f"第{month}月好友 关键词B")))
            tid += 1
        db.executemany("INSERT INTO SnsTimeLine VALUES (?, ?, ?)", rows)

    decode_calls = 0
    original_decode = sns._decode_sns_text_blob

    def counting_decode(content):
        nonlocal decode_calls
        decode_calls += 1
        return original_decode(content)

    monkeypatch.setattr(sns, "_decode_sns_text_blob", counting_decode)

    # Switching across all 12 months scans SnsTimeLine only ONCE (24 rows on month 1, 0 on months 2..12).
    totals = []
    for month in range(1, 13):
        page = sns.sns_calendar(2024, month, account=ACCOUNT)
        totals.append(page["total"])
    assert totals == [2] * 12
    assert decode_calls == 24
    assert sns._sns_calendar_daily_counts_cached.cache_info().currsize == 1

    # Different usernames / keyword create separate cache entries; reversed usernames share normalized key.
    assert sns.sns_calendar(2024, 3, account=ACCOUNT, usernames=f"{PEER},{SECOND}")["total"] == 2
    after_pair = decode_calls
    assert sns.sns_calendar(2024, 4, account=ACCOUNT, usernames=f"{SECOND},{PEER}")["total"] == 2
    assert decode_calls == after_pair
    assert sns.sns_calendar(2024, 5, account=ACCOUNT, keyword="关键词A")["total"] == 1
    assert sns._sns_calendar_daily_counts_cached.cache_info().currsize == 3

    # clear_sns_calendar_cache resets currsize to 0 (for lock-screen / account-switch hook).
    sns.clear_sns_calendar_cache()
    assert sns._sns_calendar_daily_counts_cached.cache_info().currsize == 0
    before_rescan = decode_calls
    assert sns.sns_calendar(2024, 1, account=ACCOUNT)["total"] == 2
    assert decode_calls == before_rescan + 24


def test_timeline_retained_only_filter_pagination_and_account_work_lease(timeline, monkeypatch):
    account_dir = timeline[0]
    feb = int(datetime(2024, 2, 29, 12, 0).timestamp())
    gen1, manifest1 = _build_sns_generation(account_dir, "8", [
        (80, PEER, _xml(feb, "留存测试帖子 A")),
        (81, PEER, _xml(feb + 60, "留存测试帖子 B 已消失")),
    ])
    gen2, manifest2 = _build_sns_generation(account_dir, "9", [
        (80, PEER, _xml(feb, "留存测试帖子 A")),
    ])
    publish_snapshot(account_dir, manifest1)
    sns.api_update_sns_retention(sns.SnsRetentionSettingsRequest(account=ACCOUNT, enabled=True))
    publish_snapshot(account_dir, manifest2)

    all_posts = sns.list_sns_timeline(account=ACCOUNT, keyword="留存测试帖子")["timeline"]
    assert [(p["id"], p["retainedOnly"]) for p in all_posts] == [("81", True), ("80", False)]

    only_gone = sns.list_sns_timeline(account=ACCOUNT, retained_only=True, keyword="留存测试帖子")["timeline"]
    assert [(p["id"], p["retainedOnly"], p["retainedLabel"]) for p in only_gone] == [
        ("81", True, "本地留存 · 当前快照不可见")
    ]

    # Verify list_sns_timeline holds account_work lease and detects mid-read generation switch (409).
    gen3, manifest3 = _build_sns_generation(account_dir, "a", [
        (80, PEER, _xml(feb, "留存测试帖子 A")),
        (82, PEER, _xml(feb + 120, "留存测试帖子 C")),
    ])
    original_decode = sns._decode_sns_text_blob
    switched = False

    def switch_mid_timeline(content):
        nonlocal switched
        if not switched:
            switched = True
            with pytest.raises(SnapshotRegistryError, match="Account work is active"):
                require_account_idle(account_dir)
            with pytest.raises(SnapshotRegistryError, match="active readers"):
                require_snapshot_generation_idle(gen2)
            publish_snapshot(account_dir, manifest3)
        return original_decode(content)

    monkeypatch.setattr(sns, "_decode_sns_text_blob", switch_mid_timeline)
    with pytest.raises(sns.HTTPException) as exc:
        sns.list_sns_timeline(account=ACCOUNT, keyword="留存测试帖子")
    assert exc.value.status_code == 409
    assert switched
    require_account_idle(account_dir)
    require_snapshot_generation_idle(gen1)
    require_snapshot_generation_idle(gen2)
    require_snapshot_generation_idle(gen3)
