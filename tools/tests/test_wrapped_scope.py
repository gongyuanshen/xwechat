"""End-to-end tests for custom date range, single-chat scope, cache isolation, and strict error boundaries."""
from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime
from hashlib import md5, sha256
import json
from shutil import copyfile
import sqlite3

from fastapi import FastAPI, HTTPException
import httpx
import pytest

from test_chat_export_formats import ACCOUNT, PEER, PEER_NAME, ROOM, SECOND, rig
from wechat_decrypt_tool import app_lock_access
from wechat_decrypt_tool.chat_search_index import _build_worker, get_chat_search_index_db_path, get_chat_search_index_status
from wechat_decrypt_tool.routers import wrapped
from wechat_decrypt_tool.wrapped import WrappedIdentityError, exclusions, scope as wrapped_scope, service
from wechat_decrypt_tool.wrapped.detail import build_wrapped_annual_detail
from wechat_decrypt_tool.wrapped.storage import wrapped_cache_dir

YEAR = 2025
PEER_PHRASE_IN = "春天见面计划"
PEER_PHRASE_OUT = "深秋远行计划"
SECOND_PHRASE_IN = "次席季度同步"
ROOM_PHRASE_IN = "群内季度复盘"


def _ts(y: int, m: int, d: int, h: int = 10, mi: int = 0, s: int = 0) -> int:
    return int(datetime(y, m, d, h, mi, s).timestamp())


@pytest.fixture
def multi_period_profile(rig):
    """Profile with deterministic messages spanning Dec 2024, Jan 2025, Mar-May 2025 (90d window), and Oct 2025."""
    directory = rig[0]
    with closing(sqlite3.connect(directory / "session.db")) as db, db:
        db.executemany(
            "INSERT INTO SessionTable VALUES (?,?,1,1)",
            [(ROOM, 0), (ACCOUNT, 0), ("gh_official", 0), ("wxid_hidden", 1), ("filehelper", 0)],
        )
    with closing(sqlite3.connect(directory / "contact.db")) as db, db:
        db.execute("INSERT OR REPLACE INTO contact VALUES (?, ?, ?, '', '', '')", (ROOM, "核心项目群", "核心项目群"))

    with closing(sqlite3.connect(directory / "message_0.db")) as db, db:
        db.execute("INSERT INTO Name2Id VALUES (?)", (ROOM,))
        rows = db.execute("SELECT rowid, user_name FROM Name2Id").fetchall()
        id_by_name = {name: int(rid) for rid, name in rows}
        me_id = id_by_name[ACCOUNT]
        peer_id = id_by_name[PEER]
        second_id = id_by_name[SECOND]

        peer_table = "Msg_" + md5(PEER.encode()).hexdigest()
        second_table = "Msg_" + md5(SECOND.encode()).hexdigest()
        room_table = "Msg_" + md5(ROOM.encode()).hexdigest()

        for table in (peer_table, second_table, room_table):
            db.execute(f"DELETE FROM {table}")

        # PEER private chat:
        # - Cross-year boundary: 2024-12-31 & 2025-01-01 (2 consecutive days across year!)
        # - Jan 2025 (outside 90d window): 2 outgoing + 1 incoming
        # - 90-day window (2025-03-01 .. 2025-05-29):
        #     * 2025-03-10: peer->me (gap 120s), me->peer (gap 300s) -> 3 msgs on 03-10
        #     * 2025-03-11: me->peer, peer->me (gap 60s), me->peer (gap 180s) -> 3 msgs on 03-11 (2-day streak!)
        #     * 2025-04-20: 4 msgs (2 me, 2 peer, gap me=60s, them=240s)
        #     * 2025-05-29 (inclusive end_date boundary): 2 msgs (peer, me gap=30s)
        #     Total PEER in 90d window = 12 messages (7 sent by me, 5 received from peer)
        #     Sent phrases in 90d: PEER_PHRASE_IN x 4
        # - Oct 2025 (outside 90d window): 4 msgs (3 sent PEER_PHRASE_OUT, 1 received)
        peer_rows = [
            # Dec 31, 2024 & Jan 1, 2025 (cross-year streak)
            (1, 1001, 1, 1, me_id, _ts(2024, 12, 31, 23, 30, 0), "跨年前夕消息", None),
            (2, 1002, 1, 2, peer_id, _ts(2025, 1, 1, 0, 5, 0), "新年快乐呀", None),
            (3, 1003, 1, 3, me_id, _ts(2025, 1, 15, 9, 0, 0), PEER_PHRASE_OUT, None),
            # Inside 90-day window: 2025-03-01 .. 2025-05-29
            (4, 1004, 1, 4, peer_id, _ts(2025, 3, 10, 10, 0, 0), "早上好", None),
            (5, 1005, 1, 5, me_id, _ts(2025, 3, 10, 10, 2, 0), PEER_PHRASE_IN, None),     # me reply: 120s
            (6, 1006, 1, 6, peer_id, _ts(2025, 3, 10, 10, 7, 0), "方案看完了", None),      # them reply: 300s
            (7, 1007, 1, 7, me_id, _ts(2025, 3, 11, 14, 0, 0), PEER_PHRASE_IN, None),      # new conv initiated by me
            (8, 1008, 1, 8, peer_id, _ts(2025, 3, 11, 14, 1, 0), "没问题", None),          # them reply: 60s
            (9, 1009, 1, 9, me_id, _ts(2025, 3, 11, 14, 4, 0), "太好了", None),            # me reply: 180s
            (10, 1010, 1, 10, peer_id, _ts(2025, 4, 20, 20, 0, 0), "晚上吃啥", None),      # new conv initiated by peer
            (11, 1011, 1, 11, me_id, _ts(2025, 4, 20, 20, 1, 0), PEER_PHRASE_IN, None),    # me reply: 60s
            (12, 1012, 1, 12, peer_id, _ts(2025, 4, 20, 20, 5, 0), "火锅吧", None),        # them reply: 240s
            (13, 1013, 1, 13, me_id, _ts(2025, 4, 20, 20, 6, 0), "出发出发", None),        # me reply: 60s
            (14, 1014, 1, 14, peer_id, _ts(2025, 5, 29, 22, 10, 0), "边界测试", None),     # inclusive end date
            (15, 1015, 1, 15, me_id, _ts(2025, 5, 29, 22, 10, 30), PEER_PHRASE_IN, None),  # me reply: 30s
            # Outside 90-day window: Oct 2025
            (16, 1016, 1, 16, me_id, _ts(2025, 10, 5, 11, 0, 0), PEER_PHRASE_OUT, None),
            (17, 1017, 1, 17, me_id, _ts(2025, 10, 5, 11, 1, 0), PEER_PHRASE_OUT, None),
            (18, 1018, 1, 18, me_id, _ts(2025, 10, 5, 11, 2, 0), PEER_PHRASE_OUT, None),
            (19, 1019, 1, 19, peer_id, _ts(2025, 10, 5, 11, 5, 0), "秋天快乐", None),
        ]
        db.executemany(f"INSERT INTO {peer_table} VALUES (?, ?, ?, ?, ?, ?, ?, ?)", peer_rows)

        # SECOND private chat: 3 msgs inside 90d window (2 sent, 1 received), 2 msgs in Nov 2025
        second_rows = [
            (1, 2001, 1, 1, me_id, _ts(2025, 3, 20, 15, 0, 0), SECOND_PHRASE_IN, None),
            (2, 2002, 1, 2, me_id, _ts(2025, 3, 20, 15, 1, 0), SECOND_PHRASE_IN, None),
            (3, 2003, 1, 3, second_id, _ts(2025, 3, 20, 15, 2, 0), "收到收到", None),
            (4, 2004, 1, 4, me_id, _ts(2025, 11, 2, 16, 0, 0), "年终盘点", None),
            (5, 2005, 1, 5, second_id, _ts(2025, 11, 2, 16, 5, 0), "好的了解", None),
        ]
        db.executemany(f"INSERT INTO {second_table} VALUES (?, ?, ?, ?, ?, ?, ?, ?)", second_rows)

        # ROOM group chat: 5 msgs inside 90d window (2 sent by me, 2 by peer, 1 by second), 1 msg in Dec 2025
        room_rows = [
            (1, 3001, 1, 1, me_id, _ts(2025, 4, 2, 11, 0, 0), ROOM_PHRASE_IN, None),
            (2, 3002, 1, 2, me_id, _ts(2025, 4, 2, 11, 5, 0), ROOM_PHRASE_IN, None),
            (3, 3003, 1, 3, peer_id, _ts(2025, 4, 2, 11, 6, 0), "群里同步一下", None),
            (4, 3004, 1, 4, peer_id, _ts(2025, 4, 3, 11, 7, 0), "明天开会", None),
            (5, 3005, 1, 5, second_id, _ts(2025, 4, 3, 11, 8, 0), "准时参加", None),
            (6, 3006, 1, 6, me_id, _ts(2025, 12, 10, 11, 0, 0), "年末总结", None),
        ]
        db.executemany(f"INSERT INTO {room_table} VALUES (?, ?, ?, ?, ?, ?, ?, ?)", room_rows)

    _build_worker(directory, rebuild=True)
    index = get_chat_search_index_status(directory)["index"]
    assert index["ready"] and index["upToDate"], index
    return directory


def _card(report_obj: dict, card_id: int) -> dict:
    return next(card for card in report_obj["cards"] if card["id"] == card_id)


def test_90_day_custom_window_metrics_match_formulas_and_preserve_annual_cache(multi_period_profile):
    directory = multi_period_profile
    annual = service.build_wrapped_annual_response(account=ACCOUNT, year=YEAR)
    assert annual["status"] == "ok" and annual["scope"] == "global"
    assert annual["isCustomDateRange"] is False
    # Full 2025: PEER has 18 (1..19 except row 1 in 2024), SECOND has 5, ROOM has 6 => 29 total
    assert _card(annual, 0)["data"]["annualHeatmap"]["totalMessages"] == 29
    assert len(_card(annual, 0)["data"]["annualHeatmap"]["dailyCounts"]) == 365

    cache_dir = wrapped_cache_dir(directory)
    annual_files_before = {
        p.name: sha256(p.read_bytes()).hexdigest()
        for p in cache_dir.glob("*.json")
    }
    assert any(name.startswith("global_2025_upto_") for name in annual_files_before)

    # 90-day window: 2025-03-01 .. 2025-05-29 (inclusive = 90 days)
    window = service.build_wrapped_annual_response(
        account=ACCOUNT,
        year=YEAR,
        start_date="2025-03-01",
        end_date="2025-05-29",
    )
    assert window["status"] == "ok"
    assert window["scope"] == "range"
    assert window["isCustomDateRange"] is True
    assert window["startDate"] == "2025-03-01"
    assert window["endDate"] == "2025-05-29"
    assert window["days"] == 90
    assert window["username"] is None

    c0 = _card(window, 0)["data"]
    assert c0["annualHeatmap"]["startDate"] == "2025-03-01"
    assert c0["annualHeatmap"]["endDate"] == "2025-05-29"
    assert c0["annualHeatmap"]["days"] == 90
    assert len(c0["annualHeatmap"]["dailyCounts"]) == 90
    # 12 (PEER) + 3 (SECOND) + 5 (ROOM) = 20 total in window; outgoing by me = 6 + 2 + 2 = 10
    assert c0["annualHeatmap"]["totalMessages"] == 20
    assert c0["totalMessages"] == 10
    # Peak day inside 90d window is 2025-04-20 (4 msgs)
    assert c0["peakDay"]["date"] == "2025-04-20"
    assert c0["peakDay"]["count"] == 4

    # Keywords card #6 must only include phrases inside the 90-day window, never Oct PEER_PHRASE_OUT
    c6 = _card(window, 6)["data"]
    words = {item["word"]: item["count"] for item in c6["keywords"]}
    assert words[PEER_PHRASE_IN] == 4
    assert words[SECOND_PHRASE_IN] == 2
    assert words[ROOM_PHRASE_IN] == 2
    assert PEER_PHRASE_OUT not in words

    # Reply speed card #3: only PEER has replies inside 90d (6 replies by me: 30, 60, 60, 120, 180, 100380)
    c3 = _card(window, 3)["data"]
    assert c3["replyEvents"] == 6
    assert c3["fastestReplySeconds"] == 30
    assert c3["longestReplySeconds"] == _ts(2025, 3, 11, 14, 0, 0) - _ts(2025, 3, 10, 10, 7, 0)
    assert c3["replyStats"] == {"p50Seconds": 60, "p90Seconds": c3["longestReplySeconds"]}
    assert c3["race"]["startDate"] == "2025-03-01"
    assert c3["race"]["endDate"] == "2025-05-29"
    assert c3["race"]["days"] == 90

    # Verify standard annual cache files were NOT overwritten or mutated
    annual_files_after = {
        p.name: sha256(p.read_bytes()).hexdigest()
        for p in cache_dir.glob("*.json")
    }
    assert annual_files_after == annual_files_before
    # Re-reading standard annual report still returns full-year 29 messages
    annual_again = service.build_wrapped_annual_response(account=ACCOUNT, year=YEAR)
    assert _card(annual_again, 0)["data"]["annualHeatmap"]["totalMessages"] == 29
    # Re-reading 90-day window hits its own isolated scoped cache
    window_cached = service.build_wrapped_annual_response(
        account=ACCOUNT, year=YEAR, start_date="2025-03-01", end_date="2025-05-29"
    )
    assert window_cached["cached"] is True
    assert _card(window_cached, 0)["data"]["annualHeatmap"]["totalMessages"] == 20


def test_cross_year_custom_window_counts_consecutive_streak_across_new_year(multi_period_profile):
    report = service.build_wrapped_annual_response(
        account=ACCOUNT,
        year=None,
        start_date="2024-11-15",
        end_date="2025-02-12",
        username=PEER,
    )
    assert report["status"] == "ok"
    assert report["year"] == 2025
    assert report["days"] == 90
    c0 = _card(report, 0)["data"]
    assert len(c0["annualHeatmap"]["dailyCounts"]) == 90
    # 2024-12-31 (1) + 2025-01-01 (1) + 2025-01-15 (1) = 3 total msgs
    assert c0["annualHeatmap"]["totalMessages"] == 3
    # Streak across Dec 31, 2024 -> Jan 1, 2025 MUST be 2 consecutive days
    assert c0["relationship"]["longestStreakDays"] == 2
    assert c0["relationship"]["firstMessageDate"] == "2024-12-31"
    assert c0["relationship"]["lastMessageDate"] == "2025-01-15"


def test_single_private_and_group_chat_deep_relationship_and_cache_isolation(multi_period_profile):
    directory = multi_period_profile
    # Populate global annual card 0 cache first
    global_card0 = service.build_wrapped_annual_card(account=ACCOUNT, year=YEAR, card_id=0)
    assert global_card0["data"]["annualHeatmap"]["totalMessages"] == 29
    cache_dir = wrapped_cache_dir(directory)
    global_card0_path = cache_dir / f"global_{YEAR}_card_0_v{service._CACHE_VERSION}.json"
    global_card0_hash = sha256(global_card0_path.read_bytes()).hexdigest()

    # Single private chat (PEER) inside 90-day window
    priv = service.build_wrapped_annual_response(
        account=ACCOUNT,
        year=YEAR,
        start_date="2025-03-01",
        end_date="2025-05-29",
        username=PEER,
    )
    assert priv["scope"] == "chat"
    assert priv["username"] == PEER
    assert priv["chatScope"] == {
        "username": PEER,
        "displayName": PEER_NAME,
        "maskedName": "*" * min(len(PEER_NAME), 6),
        "isGroup": False,
        "chatType": "private",
    }
    p0 = _card(priv, 0)["data"]
    assert p0["annualHeatmap"]["totalMessages"] == 12
    assert p0["totalMessages"] == 6
    assert p0["topContact"]["username"] == PEER
    assert p0["topGroup"] is None
    rel = p0["relationship"]
    assert rel["chatType"] == "private"
    assert rel["totalMessages"] == 12
    assert rel["sentMessages"] == 6
    assert rel["receivedMessages"] == 6
    assert rel["sentRatioPct"] == 50.0
    assert rel["receivedRatioPct"] == 50.0
    assert rel["balanceRatio"] == 1.0
    assert rel["longestStreakDays"] == 2
    assert rel["activeDays"] == 4
    assert rel["totalDays"] == 90
    assert rel["conversationCount"] == 4
    assert rel["initiatedByMe"] == 1
    assert rel["initiatedByOthers"] == 3
    # Consistency check: relationship.myReply / theirReply match BOTH card_03 AND detail.py identically
    detail_contact = build_wrapped_annual_detail(
        account=ACCOUNT, year=YEAR, kind="contact", value=PEER,
        start_date="2025-03-01", end_date="2025-05-29", username=PEER,
    )
    assert detail_contact["status"] == "ok"
    assert rel["myReply"]["count"] == detail_contact["summary"]["reply"]["me"]["count"] == 6
    assert rel["myReply"]["p50Seconds"] == detail_contact["summary"]["reply"]["me"]["p50Seconds"] == 60
    assert rel["myReply"]["p90Seconds"] == detail_contact["summary"]["reply"]["me"]["p90Seconds"]
    assert rel["myReply"]["fastestSeconds"] == 30
    assert rel["theirReply"]["count"] == detail_contact["summary"]["reply"]["them"]["count"] == 5
    assert rel["theirReply"]["p50Seconds"] == detail_contact["summary"]["reply"]["them"]["p50Seconds"]
    assert rel["theirReply"]["p90Seconds"] == detail_contact["summary"]["reply"]["them"]["p90Seconds"]

    # Consistency check: card_03 reply stats must match relationship.myReply identically
    p3 = _card(priv, 3)["data"]
    assert p3["replyEvents"] == rel["myReply"]["count"]
    assert p3["replyStats"]["p50Seconds"] == rel["myReply"]["p50Seconds"]
    assert p3["replyStats"]["p90Seconds"] == rel["myReply"]["p90Seconds"]
    assert {c["username"] for c in p3["allContacts"]} == {PEER}
    assert SECOND_PHRASE_IN not in json.dumps(priv, ensure_ascii=False)
    assert ROOM_PHRASE_IN not in json.dumps(priv, ensure_ascii=False)

    # Bento card #7 must carry enriched relationship with char counts
    p7 = _card(priv, 7)["data"]["snapshot"]
    assert p7["relationship"]["sentChars"] == _card(priv, 2)["data"]["sentChars"]
    assert p7["relationship"]["receivedChars"] == _card(priv, 2)["data"]["receivedChars"]
    assert p7["timeRange"]["startDate"] == "2025-03-01"

    # Single group chat (ROOM) inside 90-day window
    grp = service.build_wrapped_annual_response(
        account=ACCOUNT,
        year=YEAR,
        start_date="2025-03-01",
        end_date="2025-05-29",
        username=ROOM,
    )
    assert grp["scope"] == "chat"
    assert grp["chatScope"]["isGroup"] is True
    assert grp["chatScope"]["displayName"] == "核心项目群"
    g0 = _card(grp, 0)["data"]
    assert g0["annualHeatmap"]["totalMessages"] == 5
    assert g0["totalMessages"] == 2
    assert g0["topGroup"]["username"] == ROOM
    assert g0["topContact"] is None
    g_rel = g0["relationship"]
    assert g_rel["chatType"] == "group"
    assert g_rel["sentMessages"] == 2
    assert g_rel["receivedMessages"] == 3
    assert g_rel["distinctSendersCount"] == 3
    assert g_rel["myRankInGroup"] in (1, 2)
    assert g_rel["myReply"] is None and g_rel["theirReply"] is None
    assert _card(grp, 3)["data"]["allContacts"] == []
    assert _card(grp, 3)["data"]["topTotals"] == []

    # Cache isolation & filename privacy: NO filename under _wrapped may contain raw PEER or ROOM
    assert sha256(global_card0_path.read_bytes()).hexdigest() == global_card0_hash
    for file in (directory / "_wrapped").rglob("*"):
        assert PEER not in file.name
        assert ROOM not in file.name

    # Exclusion change cleans obsolete exclusion cache dir INCLUDING scoped/ subdirs
    old_version = exclusions.read_exclusions(directory).version
    old_dir = directory / "_wrapped" / "cache" / old_version
    assert (old_dir / "scoped").is_dir()
    new_version = exclusions.save_exclusions(
        directory,
        exclusions.ExclusionChange(version=old_version, usernames=[SECOND]),
    )["exclusionVersion"]
    assert not old_dir.exists()
    # Now requesting SECOND as single-chat scope must be rejected with 422 because it is excluded
    with pytest.raises(HTTPException) as exc:
        service.build_wrapped_annual_meta(account=ACCOUNT, year=YEAR, username=SECOND)
    assert exc.value.status_code == 422
    assert new_version != old_version


def test_invalid_dates_unknown_username_corrupt_db_and_sessions_route(multi_period_profile):
    directory = multi_period_profile

    async def run():
        app = FastAPI()
        app.include_router(wrapped.router)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1") as client:
            # 1. Sessions list returns private & group chats, excludes hidden/official/self/filehelper
            sess = await client.get("/api/wrapped/annual/sessions", params={"account": ACCOUNT})
            assert sess.status_code == 200, sess.text
            items = {item["username"]: item for item in sess.json()["items"]}
            assert set(items) == {PEER, SECOND, ROOM}
            assert items[PEER]["isGroup"] is False and items[ROOM]["isGroup"] is True

            # 2. Invalid/malformed/inverted/half-specified dates -> HTTP 422 across all endpoints
            bad_date_cases = [
                {"start_date": "2025-05-01", "end_date": "2025-04-01"},  # inverted
                {"start_date": "2025-02-30", "end_date": "2025-03-10"},  # nonexistent calendar day
                {"start_date": "2025/03/01", "end_date": "2025-03-10"},  # non-ISO slash
                {"start_date": "2025-3-1", "end_date": "2025-03-10"},    # non-padded
                {"start_date": "2025-03-01"},                            # missing end_date
                {"end_date": "2025-05-29"},                              # missing start_date
                {"start_date": "", "end_date": ""},                      # empty strings
                {"start_date": "2010-01-01", "end_date": "2025-12-31"},  # > 3660 days
            ]
            for extra in bad_date_cases:
                for path in ("/api/wrapped/annual", "/api/wrapped/annual/meta", "/api/wrapped/annual/cards/0"):
                    resp = await client.get(path, params={"account": ACCOUNT, "year": YEAR, **extra})
                    assert resp.status_code == 422, (path, extra, resp.status_code, resp.text)

            # 3. Unknown / disallowed usernames -> HTTP 422
            for bad_user in ("wxid_unknown_other", "wxid_hidden", "gh_official", "filehelper", ACCOUNT, " "):
                resp = await client.get("/api/wrapped/annual/meta", params={"account": ACCOUNT, "year": YEAR, "username": bad_user})
                assert resp.status_code == 422, (bad_user, resp.status_code, resp.text)

            # 4. Detail endpoint obeys custom range & rejects out-of-range day
            ok_day = await client.get(
                "/api/wrapped/annual/detail",
                params={
                    "account": ACCOUNT, "year": YEAR, "kind": "day", "value": "2025-04-20",
                    "start_date": "2025-03-01", "end_date": "2025-05-29", "username": PEER,
                },
            )
            assert ok_day.status_code == 200, ok_day.text
            assert ok_day.json()["total"] == 4
            assert ok_day.json()["isCustomDateRange"] is True
            assert ok_day.json()["username"] == PEER

            out_day = await client.get(
                "/api/wrapped/annual/detail",
                params={
                    "account": ACCOUNT, "year": YEAR, "kind": "day", "value": "2025-10-05",
                    "start_date": "2025-03-01", "end_date": "2025-05-29",
                },
            )
            assert out_day.status_code == 400

            # 5. Corrupt session.db raises HTTP 500, never masked as empty
            with closing(sqlite3.connect(directory / "session.db")) as db, db:
                db.execute("ALTER TABLE SessionTable RENAME COLUMN username TO broken_col")
            for path, params in (
                ("/api/wrapped/annual/sessions", {"account": ACCOUNT}),
                ("/api/wrapped/annual/meta", {"account": ACCOUNT, "year": YEAR, "username": PEER}),
            ):
                err = await client.get(path, params=params)
                assert err.status_code == 500, (path, err.status_code, err.text)

    asyncio.run(run())


def test_app_lock_423_and_account_isolation(multi_period_profile, monkeypatch):
    directory = multi_period_profile

    # Create a neighbor account with different session/messages to verify strict account isolation
    neighbor = directory.with_name("wxid_scope_neighbor")
    neighbor.mkdir()
    for filename in ("message_0.db", "session.db", "contact.db"):
        copyfile(directory / filename, neighbor / filename)
    (neighbor / "account.json").write_text(json.dumps({"username": ACCOUNT}), encoding="utf-8")
    (neighbor / "_source.json").write_text('{"import_mode":"manual_import"}', encoding="utf-8")
    with closing(sqlite3.connect(neighbor / "session.db")) as db, db:
        db.execute("DELETE FROM SessionTable WHERE username = ?", (PEER,))
    _build_worker(neighbor, rebuild=True)

    # PEER belongs to ACCOUNT, NOT neighbor -> neighbor must reject PEER with 422
    with pytest.raises(HTTPException) as exc:
        service.build_wrapped_annual_meta(account=neighbor.name, year=YEAR, username=PEER)
    assert exc.value.status_code == 422

    # Concurrent scoped calculations on both accounts stay completely isolated
    with ThreadPoolExecutor(max_workers=2) as pool:
        f_a = pool.submit(
            service.build_wrapped_annual_response,
            account=ACCOUNT, year=YEAR, start_date="2025-03-01", end_date="2025-05-29", username=PEER,
        )
        f_b = pool.submit(
            service.build_wrapped_annual_response,
            account=neighbor.name, year=YEAR, start_date="2025-03-01", end_date="2025-05-29", username=SECOND,
        )
        res_a, res_b = f_a.result(), f_b.result()
    assert _card(res_a, 0)["data"]["annualHeatmap"]["totalMessages"] == 12
    assert _card(res_b, 0)["data"]["annualHeatmap"]["totalMessages"] == 3

    # Locked app screen -> HTTP 423 on ALL wrapped scope routes
    async def run_locked():
        class _LockedVault:
            def authorize_request(self):
                return 0, "APP_LOCK_LOCKED"
            def request_epoch_is_current(self, epoch):
                return False

        monkeypatch.setattr(app_lock_access, "get_credential_vault", lambda: _LockedVault())
        app = FastAPI()
        app.add_middleware(app_lock_access.AppLockAccessMiddleware, require_desktop_approval=False)
        app.include_router(wrapped.router)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1") as client:
            for path, params in (
                ("/api/wrapped/annual/sessions", {"account": ACCOUNT}),
                ("/api/wrapped/annual/meta", {"account": ACCOUNT, "year": YEAR, "start_date": "2025-03-01", "end_date": "2025-05-29"}),
                ("/api/wrapped/annual", {"account": ACCOUNT, "year": YEAR, "username": PEER}),
                ("/api/wrapped/annual/cards/0", {"account": ACCOUNT, "year": YEAR, "username": PEER}),
                ("/api/wrapped/annual/detail", {"account": ACCOUNT, "year": YEAR, "kind": "day", "value": "2025-04-20", "username": PEER}),
            ):
                resp = await client.get(path, params=params)
                assert resp.status_code == 423, (path, resp.status_code, resp.text)

    asyncio.run(run_locked())


def test_corrupt_message_db_and_missing_session_db_raise_explicit_errors(multi_period_profile):
    directory = multi_period_profile

    async def run():
        app = FastAPI()
        app.include_router(wrapped.router)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1") as client:
            # Corrupt message_0.db -> card #6 (direct shard scan) must raise explicit 500, never silent empty
            (directory / "message_0.db").write_bytes(b"corrupted-not-sqlite")
            resp_card6 = await client.get(
                "/api/wrapped/annual/cards/6",
                params={"account": ACCOUNT, "year": YEAR, "start_date": "2025-03-01", "end_date": "2025-05-29"},
            )
            assert resp_card6.status_code == 500, (resp_card6.status_code, resp_card6.text)

            # Missing session.db -> 404 on sessions & single-chat meta
            (directory / "session.db").unlink()
            resp_sess = await client.get("/api/wrapped/annual/sessions", params={"account": ACCOUNT})
            assert resp_sess.status_code == 404, (resp_sess.status_code, resp_sess.text)
            resp_meta = await client.get(
                "/api/wrapped/annual/meta",
                params={"account": ACCOUNT, "year": YEAR, "username": PEER},
            )
            assert resp_meta.status_code == 404, (resp_meta.status_code, resp_meta.text)

    asyncio.run(run())


def test_snapshot_version_change_isolates_scoped_cache_and_mcp_stays_untouched(multi_period_profile):
    from wechat_decrypt_tool.mcp.tools import _wrapped_annual

    directory = multi_period_profile
    # Populate global annual report first
    annual = service.build_wrapped_annual_response(account=ACCOUNT, year=YEAR)
    assert _card(annual, 0)["data"]["annualHeatmap"]["totalMessages"] == 29

    # Build a scoped 90-day report
    scoped_v1 = service.build_wrapped_annual_response(
        account=ACCOUNT, year=YEAR, start_date="2025-03-01", end_date="2025-05-29", username=PEER
    )
    key_v1 = scoped_v1["scopeKey"]
    assert _card(scoped_v1, 0)["data"]["annualHeatmap"]["totalMessages"] == 12

    # MCP cache-only annual reader still sees full-year 29, completely untouched by scoped caches
    mcp_res = _wrapped_annual({"account": ACCOUNT, "year": YEAR}, None)
    assert _card(mcp_res, 0)["data"]["annualHeatmap"]["totalMessages"] == 29

    # Add a new message inside the 90-day window and rebuild index -> snapshot version changes, cache key rotates
    with closing(sqlite3.connect(directory / "message_0.db")) as db, db:
        me_id = int(db.execute("SELECT rowid FROM Name2Id WHERE user_name = ?", (ACCOUNT,)).fetchone()[0])
        peer_table = "Msg_" + md5(PEER.encode()).hexdigest()
        db.execute(
            f"INSERT INTO {peer_table} VALUES (?, ?, 1, ?, ?, ?, ?, NULL)",
            (99, 9999, 99, me_id, _ts(2025, 4, 21, 12, 0, 0), PEER_PHRASE_IN),
        )
    _build_worker(directory, rebuild=True)

    scoped_v2 = service.build_wrapped_annual_response(
        account=ACCOUNT, year=YEAR, start_date="2025-03-01", end_date="2025-05-29", username=PEER
    )
    assert scoped_v2["scopeKey"] != key_v1
    assert scoped_v2["cached"] is False
    assert _card(scoped_v2, 0)["data"]["annualHeatmap"]["totalMessages"] == 13


def test_single_chat_relationship_raises_identity_error_on_missing_self_or_unknown_sender(
    multi_period_profile, monkeypatch
):
    directory = multi_period_profile
    scope_obj = wrapped_scope.build_wrapped_scope(
        account_dir=directory,
        year=YEAR,
        parsed_range=wrapped_scope.parse_custom_date_range("2025-03-01", "2025-05-29"),
        validated_chat=wrapped_scope.validate_scope_username(directory, PEER),
    )

    async def call_card0():
        app = FastAPI()
        app.include_router(wrapped.router)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1") as client:
            return await client.get(
                "/api/wrapped/annual/cards/0",
                params={
                    "account": ACCOUNT,
                    "year": YEAR,
                    "start_date": "2025-03-01",
                    "end_date": "2025-05-29",
                    "username": PEER,
                    "refresh": "true",
                },
            )

    # 1. Missing self identity raises WrappedIdentityError directly and HTTP 409 via router
    with monkeypatch.context() as mp:
        mp.setattr(wrapped_scope, "resolve_wrapped_self_username", lambda _dir: None)
        with exclusions.report_scope(directory), wrapped_scope.bind_query_scope(scope_obj):
            with pytest.raises(WrappedIdentityError):
                wrapped_scope.compute_single_chat_relationship_stats(account_dir=directory, scope=scope_obj)
        resp_missing_self = asyncio.run(call_card0())
        assert resp_missing_self.status_code == 409, (resp_missing_self.status_code, resp_missing_self.text)

    # 2. Private chat row with unknown or empty sender_username raises WrappedIdentityError -> HTTP 409
    index_db = get_chat_search_index_db_path(directory)
    for bad_sender in ("wxid_intruder_other", ""):
        with closing(sqlite3.connect(index_db)) as db, db:
            db.execute(
                "UPDATE message_fts SET sender_username = ? WHERE username = ? AND local_id = 4",
                (bad_sender, PEER),
            )
        with exclusions.report_scope(directory), wrapped_scope.bind_query_scope(scope_obj):
            with pytest.raises(WrappedIdentityError):
                wrapped_scope.compute_single_chat_relationship_stats(account_dir=directory, scope=scope_obj)
        resp_bad_sender = asyncio.run(call_card0())
        assert resp_bad_sender.status_code == 409, (bad_sender, resp_bad_sender.status_code, resp_bad_sender.text)
