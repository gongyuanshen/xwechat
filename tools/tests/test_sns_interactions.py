"""Incoming Moments events: synthetic local records, never a live account."""

import asyncio
from contextlib import closing
import json
import shutil
import sqlite3

from fastapi import FastAPI, HTTPException
import httpx
import pytest

from test_chat_export_formats import ACCOUNT, PEER, PEER_NAME, SECOND, rig
from wechat_decrypt_tool import snapshot_registry
from wechat_decrypt_tool.routers import sns
from wechat_decrypt_tool.snapshot_registry import (
    SnapshotReadMiddleware,
    SnapshotRegistryError,
    publish_snapshot,
    require_account_idle,
    require_snapshot_generation_idle,
)


def _add(db, key, at, *, kind=2, feed=-3, actor=PEER, to=ACCOUNT, text="评论", deleted=0):
    # Like and comment can have identical feed_id and comment_id. Neither
    # nickname nor is_relative_me is evidence of the intended recipient.
    db.execute(
        "INSERT INTO SnsMessage_tmp3 VALUES(NULL, ?, ?, ?, ?, ?, '同名好友', ?, '我', ?, 7, ?, 1)",
        (key, at, kind, feed, actor, to, text, deleted),
    )


@pytest.fixture
def events(rig):
    path = rig[0] / "sns.db"
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("""CREATE TABLE SnsMessage_tmp3(
            local_id INTEGER PRIMARY KEY, client_id, create_time INTEGER, type INTEGER, feed_id INTEGER,
            from_username TEXT, from_nickname TEXT, to_username TEXT COLLATE NOCASE, to_nickname TEXT,
            content TEXT, comment_id INTEGER, del_status INTEGER, is_relative_me INTEGER
        )""")
        db.execute("CREATE TABLE SnsTimeLine(tid INTEGER PRIMARY KEY, user_name TEXT, content TEXT)")
        db.execute("INSERT INTO SnsTimeLine VALUES (-3, ?, ?)", (
            PEER, "<TimelineObject><createTime>900</createTime><ContentObject><type>1</type></ContentObject></TimelineObject>",
        ))
    return path


def test_explicit_recipient_only_and_same_sender_same_time_events(events):
    with closing(sqlite3.connect(events)) as db, db:
        _add(db, "c1", 1010, text="第一条回复")
        _add(db, "c2", 1010, text="第二条回复")
        _add(db, "l1", 1011, kind=1)
        _add(db, "c1", 1010, text="第一条回复")
        _add(db, "other", 1020, to=SECOND)
        _add(db, "case", 1020, to=ACCOUNT.upper())
        _add(db, "self", 1020, actor=ACCOUNT)
        _add(db, "deleted", 1020, deleted=1)
    result = sns.list_sns_interactions(ACCOUNT)
    items = result["items"]
    assert [i["kind"] for i in items] == ["like", "comment", "comment"]
    assert [i["createTime"] for i in items] == [1011, 1010, 1010]
    assert {i["content"] for i in items} == {None, "第一条回复", "第二条回复"}
    assert {i["postId"] for i in items} == {str(2**64 - 3)}
    assert {i["postState"] for i in items} == {"available"}
    assert {i["actor"] for i in items} == {PEER}
    assert len({i["id"] for i in items}) == 3
    assert result["incomplete"] == 0
    assert sns.list_sns_interactions(ACCOUNT) == result
    assert sns.list_sns_interactions(ACCOUNT, "like")["items"] == items[:1]
    assert sns.list_sns_interactions(ACCOUNT, "comment")["items"] == items[1:]
    post = sns.list_sns_timeline(account=ACCOUNT, post_id=items[0]["postId"])["timeline"][0]
    assert post["id"] == items[0]["postId"] and post["createTime"] == 900


def test_reminder_requires_addressed_event_not_post_visibility_or_display_name(events):
    with closing(sqlite3.connect(events)) as db, db:
        # The same author posted twice. Only the second post produced a type 4 event.
        post = f"""<record><TimelineObject><username>{PEER}</username><createTime>1000</createTime>
            </TimelineObject><LocalExtraInfo><nickname>提及作者</nickname></LocalExtraInfo></record>"""
        db.execute("INSERT INTO SnsTimeLine VALUES (-4, ?, ?)", (PEER, post))
        _add(db, "mention", 1001, kind=4, feed=-4, text="")
        _add(db, "mention", 1001, kind=4, feed=-4, text="")
        _add(db, "wrong", 1002, kind=4, feed=-3, to=SECOND)
        _add(db, "own", 1002, kind=4, actor=ACCOUNT)
        _add(db, "gone", 1002, kind=4, deleted=1)
        _add(db, "plain", 1003, kind=2, text="@我 提到了我")
        db.execute("UPDATE SnsMessage_tmp3 SET comment_id=0, from_nickname='' WHERE client_id='mention'")
    result = sns.list_sns_interactions(ACCOUNT, kind="mention")
    assert result["incomplete"] == 0 and result["nextCursor"] is None
    item, = result["items"]
    assert item["kind"] == "mention" and item["createTime"] == 1001 and item["content"] is None
    assert item["actor"] == PEER and item["actorName"] == "提及作者"
    assert item["postId"] == str(2**64 - 4) and item["postState"] == "available"
    assert sns.list_sns_interactions(ACCOUNT, kind="mention") == result
    assert [i["kind"] for i in sns.list_sns_interactions(ACCOUNT)["items"]] == ["comment", "mention"]
    assert not sns.list_sns_interactions(ACCOUNT, kind="like")["items"]
    with closing(sqlite3.connect(events)) as db, db:
        db.execute("UPDATE SnsTimeLine SET user_name=? WHERE tid=-4", (SECOND,))
    mismatched, = sns.list_sns_interactions(ACCOUNT, kind="mention")["items"]
    assert mismatched["actorName"] == PEER_NAME and mismatched["actorName"] != "提及作者"
    with closing(sqlite3.connect(events)) as db, db:
        db.execute("DELETE FROM SnsTimeLine WHERE tid=-4")
    missing, = sns.list_sns_interactions(ACCOUNT, kind="mention")["items"]
    assert missing["id"] == item["id"] and missing["postState"] == "missing" and missing["actorName"] == PEER_NAME


def test_pages_scope_and_snapshot_change(events):
    with closing(sqlite3.connect(events)) as db, db:
        for n in range(47):
            _add(db, 2**60 + n, 1000, text=str(n))
        _add(db, str(2**60), 1000, text="text-id")
    first = sns.list_sns_interactions(ACCOUNT)
    params = dict(snapshot_version=first["snapshotVersion"], cursor=first["nextCursor"])
    page2 = sns.list_sns_interactions(ACCOUNT, **params)
    page3 = sns.list_sns_interactions(ACCOUNT, cursor=page2["nextCursor"])
    assert not page3["nextCursor"]
    items = first["items"] + page2["items"] + page3["items"]
    assert len(items) == len({i["id"] for i in items}) == 48
    assert items == sns.list_sns_interactions(ACCOUNT, limit=100)["items"]
    for invalid in (dict(kind="comment", **params), dict(cursor="tampered"), dict(snapshot_version="stale")):
        with pytest.raises(HTTPException) as exc:
            sns.list_sns_interactions(ACCOUNT, **invalid)
        assert exc.value.status_code == 409
    with closing(sqlite3.connect(events)) as db, db:
        _add(db, "new", 1001)
    with pytest.raises(HTTPException) as exc:
        sns.list_sns_interactions(ACCOUNT, cursor=first["nextCursor"])
    assert exc.value.status_code == 409


def test_explicit_imported_account_identity_and_missing_or_broken_posts(events):
    (events.parent / "account.json").write_text(json.dumps({"username": SECOND}), encoding="utf-8")
    with closing(sqlite3.connect(events)) as db, db:
        _add(db, "other", 1000)
        _add(db, "missing", 1001, to=SECOND, feed=123)
        _add(db, "broken", 1002, to=SECOND, feed=124)
        db.execute("INSERT INTO SnsTimeLine VALUES (124, ?, '<bad>')", (SECOND,))
    items = sns.list_sns_interactions(ACCOUNT)["items"]
    assert [i["postState"] for i in items] == ["unreadable", "missing"]
    assert [i["postId"] for i in items] == ["124", "123"]
    with closing(sqlite3.connect(events)) as db, db:
        db.execute("DROP TABLE SnsTimeLine")
    items = sns.list_sns_interactions(ACCOUNT)["items"]
    assert [i["postState"] for i in items] == ["unavailable", "unavailable"]


def test_incomplete_records_reported_not_guessed_or_treated_as_matches(events):
    assert sns.list_sns_interactions(ACCOUNT)["incomplete"] == 0
    with closing(sqlite3.connect(events)) as db, db:
        _add(db, "", 1000)
        _add(db, None, 1000)
        _add(db, "missing-time", None)
        _add(db, "millis", 1700000000000)
        _add(db, "bad-post", 1000, feed=0)
        _add(db, "missing-recipient", 1000, to="")
        _add(db, "bad-actor", 1000, actor=None)
        _add(db, "unknown", 1000, kind=7)
        _add(db, "conflict", 1000)
        _add(db, "conflict", 1000, kind=1)
    result = sns.list_sns_interactions(ACCOUNT)
    assert not result["items"] and result["incomplete"] == 10
    assert not sns.list_sns_interactions(ACCOUNT, kind="mention")["items"]


def test_unavailable_schema_and_read_failure_are_not_no_matches(rig):
    path = rig[0] / "sns.db"
    with pytest.raises(HTTPException) as exc:
        sns.list_sns_interactions(ACCOUNT)
    assert exc.value.status_code == 404
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE SnsTimeLine(tid INTEGER PRIMARY KEY, content TEXT)")
        db.execute("INSERT INTO SnsTimeLine VALUES (1, '<likes>me</likes>')")
    with pytest.raises(HTTPException) as exc:
        sns.list_sns_interactions(ACCOUNT)
    assert exc.value.status_code == 422
    for field in ("create_time", "client_id", "to_username", "from_username", "feed_id"):
        assert field in exc.value.detail
    path.write_bytes(b"not a database")
    with pytest.raises(HTTPException) as exc:
        sns.list_sns_interactions(ACCOUNT)
    assert exc.value.status_code == 500 and "读取" in exc.value.detail
    require_account_idle(rig[0])


def test_http_account_routing_disallows_cross_account_cursor_and_reused_local_ids(events):
    with closing(sqlite3.connect(events)) as db, db:
        db.execute("ALTER TABLE SnsMessage_tmp3 RENAME TO sample")
        db.execute("CREATE TABLE SnsMessage_tmp3 AS SELECT * FROM sample")
        for key, recipient, content in [("same", ACCOUNT, "first"), ("same", SECOND, "second"), ("older", ACCOUNT, "old")]:
            _add(db, key, 1000 if key == "same" else 900, to=recipient, text=content)
        db.execute("UPDATE SnsMessage_tmp3 SET local_id = 1")

    second = events.parent.parent / SECOND
    second.mkdir()
    (second / "account.json").write_text(json.dumps({"username": SECOND}), encoding="utf-8")
    (second / "_source.json").write_text('{"import_mode":"manual_import"}', encoding="utf-8")
    for name in ["session.db", "contact.db", "sns.db", "message_0.db"]:
        (second / name).write_bytes((events.parent / name).read_bytes())

    async def request():
        app = FastAPI()
        app.include_router(sns.router)
        path = "/api/sns/interactions"
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://local") as client:
            for args in [{}, {"account": " "}, {"account": ACCOUNT, "kind": "other"}, {"account": ACCOUNT, "limit": 101}]:
                assert (await client.get(path, params=args)).status_code == 422
            mentions = await client.get(path, params={"account": ACCOUNT, "kind": "mention"})
            assert mentions.status_code == 200 and mentions.json()["items"] == []
            a = (await client.get(path, params={"account": ACCOUNT, "limit": 1})).json()
            b = (await client.get(path, params={"account": SECOND})).json()
            assert a["account"] == ACCOUNT and b["account"] == SECOND
            assert a["items"][0]["id"] != b["items"][0]["id"]
            assert [row["content"] for row in a["items"]] == ["first"]
            assert [row["content"] for row in b["items"]] == ["second"]
            assert (await client.get(path, params={"account": SECOND, "cursor": a["nextCursor"]})).status_code == 409

    asyncio.run(request())


def test_first_legacy_contact_read_does_not_version_the_snapshot(events, monkeypatch):
    # Deterministically finish any read-triggered background work before the
    # interaction request, reproducing the first-visit ordering from the UI.
    monkeypatch.setattr(snapshot_registry, "start_snapshot_thread", lambda directory, fn, *, name: fn())
    with closing(sqlite3.connect(events)) as db, db:
        _add(db, "active", 1000)
    version = sns.list_sns_timeline(account=ACCOUNT)["snapshotVersion"]
    before = events.read_bytes()
    assert sns.list_sns_users(account=ACCOUNT)["count"] == 1
    result = sns.list_sns_interactions(account=ACCOUNT, snapshot_version=version)
    assert result["snapshotVersion"] == version and len(result["items"]) == 1
    assert events.read_bytes() == before


def _build_interactions_generation(account_dir, suffix, extra_events=()):
    output = account_dir.parents[1]
    generation = output / "verified_snapshots" / ("generation-" + suffix * 32)
    database_dir = generation / "databases" / account_dir.name
    database_dir.mkdir(parents=True)
    for name in ("session.db", "contact.db", "message_0.db", "sns.db"):
        shutil.copyfile(account_dir / name, database_dir / name)
    if extra_events:
        with closing(sqlite3.connect(database_dir / "sns.db")) as db, db:
            for key, at, text in extra_events:
                _add(db, key, at, text=text)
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


def test_interactions_holds_account_work_lease_and_detects_cross_generation_switch(events, monkeypatch):
    account_dir = events.parent
    gen1, manifest1 = _build_interactions_generation(account_dir, "a", [("g1", 1010, "第一代互动")])
    gen2, manifest2 = _build_interactions_generation(account_dir, "b", [
        ("g1", 1010, "第一代互动"),
        ("g2", 1020, "第二代互动"),
    ])
    gen3, manifest3 = _build_interactions_generation(account_dir, "c", [
        ("g1", 1010, "第一代互动"),
        ("g2", 1020, "第二代互动"),
        ("g3", 1030, "第三代互动"),
    ])
    publish_snapshot(account_dir, manifest1)

    gen1_sns = gen1 / "databases" / account_dir.name / "sns.db"
    gen1_stat_before = (gen1_sns.stat().st_mtime_ns, gen1_sns.stat().st_size)

    original_page = sns._interaction_page
    switched_direct = False

    def page_and_switch_to_gen2(db, recipient, kind, offset, limit):
        nonlocal switched_direct
        result = original_page(db, recipient, kind, offset, limit)
        if not switched_direct:
            switched_direct = True
            with pytest.raises(SnapshotRegistryError, match="Account work is active"):
                require_account_idle(account_dir)
            with pytest.raises(SnapshotRegistryError, match="active readers"):
                require_snapshot_generation_idle(gen1)
            publish_snapshot(account_dir, manifest2)
        return result

    monkeypatch.setattr(sns, "_interaction_page", page_and_switch_to_gen2)
    with pytest.raises(HTTPException) as exc:
        sns.list_sns_interactions(ACCOUNT)
    assert exc.value.status_code == 409
    assert switched_direct
    assert (gen1_sns.stat().st_mtime_ns, gen1_sns.stat().st_size) == gen1_stat_before
    require_account_idle(account_dir)
    require_snapshot_generation_idle(gen1)
    require_snapshot_generation_idle(gen2)

    # Also verify cross-generation detection through SnapshotReadMiddleware (production HTTP stack).
    switched_http = False

    def page_and_switch_to_gen3(db, recipient, kind, offset, limit):
        nonlocal switched_http
        result = original_page(db, recipient, kind, offset, limit)
        if not switched_http:
            switched_http = True
            with pytest.raises(SnapshotRegistryError, match="Account work is active"):
                require_account_idle(account_dir)
            with pytest.raises(SnapshotRegistryError, match="active readers"):
                require_snapshot_generation_idle(gen2)
            publish_snapshot(account_dir, manifest3)
        return result

    monkeypatch.setattr(sns, "_interaction_page", page_and_switch_to_gen3)

    async def run():
        app = FastAPI()
        app.add_middleware(SnapshotReadMiddleware)
        app.include_router(sns.router)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1") as client:
            stale = await client.get("/api/sns/interactions", params={"account": ACCOUNT})
            assert stale.status_code == 409, stale.text
            assert switched_http
            monkeypatch.setattr(sns, "_interaction_page", original_page)
            fresh = await client.get("/api/sns/interactions", params={"account": ACCOUNT})
            assert fresh.status_code == 200, fresh.text
            assert [item["content"] for item in fresh.json()["items"]] == ["第三代互动", "第二代互动", "第一代互动"]

    asyncio.run(run())
    require_account_idle(account_dir)
    require_snapshot_generation_idle(gen1)
    require_snapshot_generation_idle(gen2)
    require_snapshot_generation_idle(gen3)


def test_interactions_resolve_raw_wxid_and_missing_mention_post_from_contact_db(events):
    stranger = "wxid_unlisted_stranger"
    with closing(sqlite3.connect(events)) as db, db:
        post = f"""<record><TimelineObject><username>{stranger}</username><createTime>1000</createTime>
            </TimelineObject><LocalExtraInfo><nickname>不匹配的缓存名</nickname></LocalExtraInfo></record>"""
        db.execute("INSERT INTO SnsTimeLine VALUES (-9, ?, ?)", (SECOND, post))
        _add(db, "m-remark", 1010, kind=4, feed=-100, actor=PEER, text="")
        _add(db, "m-nick", 1011, kind=4, feed=-101, actor=SECOND, text="")
        _add(db, "m-stranger", 1012, kind=4, feed=-9, actor=stranger, text="")
        _add(db, "c-raw-wxid", 1013, kind=2, feed=-3, actor=PEER, text="原始wxid昵称")
        _add(db, "l-blank", 1014, kind=1, feed=-3, actor=SECOND, text="")
        db.execute("UPDATE SnsMessage_tmp3 SET from_nickname='' WHERE client_id IN ('m-remark', 'm-nick', 'm-stranger', 'l-blank')")
        db.execute("UPDATE SnsMessage_tmp3 SET from_nickname=? WHERE client_id='c-raw-wxid'", (PEER,))

    by_time = {item["createTime"]: item for item in sns.list_sns_interactions(ACCOUNT)["items"]}
    assert by_time[1010]["postState"] == "missing" and by_time[1010]["actorName"] == PEER_NAME
    assert by_time[1011]["postState"] == "missing" and by_time[1011]["actorName"] == "Fixture Second"
    assert by_time[1012]["actorName"] is None
    assert by_time[1013]["actorName"] == PEER_NAME
    assert by_time[1014]["actorName"] == "Fixture Second"

    with closing(sqlite3.connect(events.parent / "contact.db")) as cdb, cdb:
        cdb.execute("DROP TABLE contact")
        cdb.execute("CREATE TABLE other_table(id INTEGER)")
    with pytest.raises(HTTPException) as exc:
        sns.list_sns_interactions(ACCOUNT)
    assert exc.value.status_code == 500
    require_account_idle(events.parent)


def test_interactions_jump_to_retained_disappeared_post_and_respects_toggle_clear(events):
    account_dir = events.parent
    disappeared_tid = -99
    disappeared_u64 = str(disappeared_tid & 0xFFFFFFFFFFFFFFFF)
    with closing(sqlite3.connect(events)) as db, db:
        db.execute(
            "INSERT INTO SnsTimeLine VALUES (?, ?, ?)",
            (
                disappeared_tid,
                PEER,
                f"<record><TimelineObject><username>{PEER}</username><createTime>1050</createTime>"
                "<contentDesc>世代1中存在但世代2已消失的动态</contentDesc>"
                "<ContentObject><type>1</type></ContentObject></TimelineObject>"
                "<LocalExtraInfo><nickname>消失帖作者</nickname></LocalExtraInfo></record>",
            ),
        )
        _add(db, "ev-gone-post", 1060, kind=4, feed=disappeared_tid, actor=PEER, text="")
        db.execute("UPDATE SnsMessage_tmp3 SET from_nickname='' WHERE client_id='ev-gone-post'")

    gen1, manifest1 = _build_interactions_generation(account_dir, "d")
    gen2, manifest2 = _build_interactions_generation(account_dir, "e")
    with closing(sqlite3.connect(gen2 / "databases" / account_dir.name / "sns.db")) as db, db:
        db.execute("DELETE FROM SnsTimeLine WHERE tid = ?", (disappeared_tid,))
    # Rebuild manifest2 size metadata for updated sns.db so validation passes.
    gen2_sns = gen2 / "databases" / account_dir.name / "sns.db"
    manifest2["manifest"]["sns.db"]["size"] = gen2_sns.stat().st_size
    (gen2 / "manifest.json").write_text(json.dumps(manifest2), encoding="utf-8")

    # Gen 1 -> enable retention -> Gen 2 (disappeared_tid removed from SnsTimeLine).
    publish_snapshot(account_dir, manifest1)
    sns.api_update_sns_retention(sns.SnsRetentionSettingsRequest(account=ACCOUNT, enabled=True))
    publish_snapshot(account_dir, manifest2)

    ev_list = sns.list_sns_interactions(ACCOUNT, kind="mention")
    item, = ev_list["items"]
    assert item["postId"] == disappeared_u64
    assert item["postState"] == "available"
    assert item["postRetainedOnly"] is True
    assert item["actorName"] == "消失帖作者"

    located = sns.list_sns_timeline(account=ACCOUNT, post_id=disappeared_u64)
    assert located["snapshotVersion"] == ev_list["snapshotVersion"]
    assert len(located["timeline"]) == 1
    assert located["timeline"][0]["id"] == disappeared_u64
    assert located["timeline"][0]["retainedOnly"] is True
    assert located["timeline"][0]["retainedLabel"] == "本地留存 · 当前快照不可见"

    # Turning retention OFF hides the disappeared post from interactions jump again.
    sns.api_update_sns_retention(sns.SnsRetentionSettingsRequest(account=ACCOUNT, enabled=False))
    item_off, = sns.list_sns_interactions(ACCOUNT, kind="mention")["items"]
    assert item_off["postState"] == "missing"
    assert item_off["postRetainedOnly"] is False
    assert sns.list_sns_timeline(account=ACCOUNT, post_id=disappeared_u64)["timeline"] == []
    require_account_idle(account_dir)
