import asyncio
from contextlib import closing
from hashlib import md5
import sqlite3
import time
from types import SimpleNamespace

import httpx
import pytest

from test_chat_export_formats import ACCOUNT, BASE, PEER, ROOM, SECOND, SID, rig
from wechat_decrypt_tool.api import app
from wechat_decrypt_tool.chat_helpers import _parse_app_message
from wechat_decrypt_tool.routers import chat_contacts
from wechat_decrypt_tool.routers.chat_contacts import _classify_appmsg_kind


ROOM_TABLE = f"Msg_{md5(ROOM.encode()).hexdigest()}"


async def get(client, pathname, **params):
    return await client.get(pathname, params={"account": ACCOUNT, **params})


def test_text_app_message_matches_the_chat_render_type():
    card = "<msg><appmsg><type>0</type><title>Synthetic text app message</title></appmsg></msg>"
    assert _parse_app_message(card)["renderType"] == _classify_appmsg_kind(card) == "text"


@pytest.fixture
def member_panel(rig, monkeypatch):
    # Set only the sidebar clock so the lower bound of the 30-day window is exactly BASE.
    monkeypatch.setattr(chat_contacts, 'time', SimpleNamespace(time=lambda: BASE + 30 * 86400, monotonic=time.monotonic))
    with closing(sqlite3.connect(rig[0] / 'contact.db')) as db, db:
        db.execute('CREATE TABLE chat_room (id INTEGER PRIMARY KEY, username TEXT UNIQUE)')
        db.execute('CREATE TABLE name2id (username TEXT)')
        db.execute('CREATE TABLE chatroom_member (room_id INTEGER, member_id INTEGER)')
        db.execute('INSERT INTO chat_room VALUES (1, ?)', (ROOM,))
        db.executemany('INSERT INTO name2id VALUES (?)', [(ACCOUNT,), (PEER,), (SECOND,)])
        db.execute('INSERT INTO chatroom_member VALUES (1, 1), (1, 2), (1, 3)')

    async def load(include_stats=True):
        transport = httpx.ASGITransport(app=app, client=('127.0.0.1', 18080))
        async with httpx.AsyncClient(transport=transport, base_url='http://127.0.0.1') as client:
            return await get(client, '/api/chat/contacts/group_members', username=ROOM, include_stats=include_stats)
    return load


def test_member_stats_count_recent_native_video_senders_but_not_system_rows(rig, member_panel):
    with closing(sqlite3.connect(rig[0] / 'message_0.db')) as db, db:
        db.executemany(f'INSERT INTO {ROOM_TABLE} VALUES (?, ?, ?, ?, ?, ?, ?, NULL)', [
            (4, SID + 14, 43, 4, 99, BASE, f'<msg><videomsg fromusername="{PEER}"/></msg>'),
            (5, SID + 15, 43, 5, 99, BASE + 1, f'<msg><videomsg fromusername="{ACCOUNT}"/></msg>'),
            (6, SID + 16, 43, 6, 2, BASE + 2, f'<msg><videomsg fromusername="{ACCOUNT}"/></msg>'),
            (7, SID + 17, 43, 7, 99, BASE - 1, '<msg><videomsg'),
            (8, SID + 18, 10000, 8, 2, BASE + 3, 'notice'),
            (9, SID + 19, 266287972401, 9, 3, BASE + 4, 'system'),
        ])
    response = asyncio.run(member_panel())
    assert response.status_code == 200, response.text
    assert {m['username']: m['recentMessageCount30d'] for m in response.json()['members']} == {
        ACCOUNT: 2, PEER: 3, SECOND: 1,
    }


def test_legacy_member_panel_observes_wal_only_updates(rig, member_panel):
    path = rig[0] / "message_0.db"
    with closing(sqlite3.connect(path)) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA wal_autocheckpoint=0")
        before = asyncio.run(member_panel()).json()
        original = path.stat()
        db.execute(f"INSERT INTO {ROOM_TABLE} VALUES (4, ?, 1, 4, 2, ?, 'new row', NULL)", (SID + 14, BASE + 5))
        db.commit()
        assert (original.st_size, original.st_mtime_ns) == (path.stat().st_size, path.stat().st_mtime_ns)
        after = asyncio.run(member_panel()).json()
    assert [next(m["recentMessageCount30d"] for m in panel["members"] if m["username"] == PEER)
            for panel in (before, after)] == [1, 2]


def test_member_stats_surface_missing_video_sender_only_for_requested_counts(rig, member_panel):
    with closing(sqlite3.connect(rig[0] / 'message_0.db')) as db, db:
        db.execute(f"INSERT INTO {ROOM_TABLE} VALUES (4, ?, 43, 4, 99, ?, '<msg><videomsg/></msg>', NULL)",
                   (SID + 14, BASE))
    response = asyncio.run(member_panel())
    assert response.status_code == 500, response.text
    assert '视频发言人无法识别' in response.json()['detail']
    names = asyncio.run(member_panel(include_stats=False))
    assert names.status_code == 200 and len(names.json()['members']) == 3
    assert all(m['recentMessageCount30d'] is None for m in names.json()['members'])


@pytest.mark.parametrize("subtype", [4, 5, 68])
def test_summary_links_require_the_same_url_as_the_message_filter(rig, subtype):
    table = f"Msg_{md5(PEER.encode()).hexdigest()}"
    packed_type = (subtype << 32) | 49
    no_link = f'<msg><appmsg><type>{subtype}</type><title>Summary without URL</title></appmsg></msg>'
    link = (f'<msg><appmsg><type>{subtype}</type><title>Summary with URL</title>'
            '<url>https://example.com/layout-fixture</url></appmsg></msg>')
    with closing(sqlite3.connect(rig[0] / 'message_0.db')) as db, db:
        db.executemany(f'INSERT INTO {table} VALUES (?, ?, ?, ?, 2, ?, ?, NULL)', [
            (80, SID + 80, packed_type, 80, BASE + 30, no_link),
            (81, SID + 81, packed_type, 81, BASE + 31, link),
        ])

    async def load():
        transport = httpx.ASGITransport(app=app, client=('127.0.0.1', 18080))
        async with httpx.AsyncClient(transport=transport, base_url='http://127.0.0.1') as client:
            summary = await client.get(f'/api/chat/sessions/{PEER}/detail-extra', params={'account': ACCOUNT})
            messages = [await client.get('/api/chat/messages', params={
                'account': ACCOUNT, 'username': PEER, 'render_types': kind, 'limit': 50,
            }) for kind in ('link', 'text')]
        for response in (summary, *messages):
            assert response.status_code == 200, response.text
        return summary.json()['kindCounts'], *(r.json()['messages'] for r in messages)

    counts, links, texts = asyncio.run(load())
    assert [item['title'] for item in links] == ['Summary with URL']
    assert any(item['content'] == 'Summary without URL' for item in texts)
    assert (counts['link'], counts['text']) == (len(links), len(texts))


def test_sender_filter_and_around_logs_keep_counts_without_conversation_ids(rig, caplog):
    caplog.set_level("INFO", logger="wechat_decrypt_tool.routers.chat")

    async def load():
        transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 18080))
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
            filtered = await get(client, "/api/chat/messages", username=ROOM, sender_username=PEER)
            assert filtered.status_code == 200, filtered.text
            anchor = filtered.json()["messages"][0]["id"]
            around = await get(client, "/api/chat/messages/around", username=ROOM, anchor_id=anchor)
            assert around.status_code == 200 and around.json()["anchorId"] == anchor
            return anchor

    anchor = asyncio.run(load())
    lines = [r.getMessage() for r in caplog.records if r.name == "wechat_decrypt_tool.routers.chat"]
    assert any("chat messages around done" in line and "returned=" in line for line in lines)
    assert all(marker not in line for marker in (ROOM, ACCOUNT, PEER, anchor) for line in lines)


def test_private_self_video_and_shard_link_match_the_message_routes(rig):
    table = f"Msg_{md5(PEER.encode()).hexdigest()}"
    with closing(sqlite3.connect(rig[0] / 'message_0.db')) as db, db:
        db.execute(f"INSERT INTO {table} VALUES (20, ?, 43, 0, 99, ?, ?, NULL)",
                   (SID + 20, BASE, f'<msg><videomsg fromusername="{ACCOUNT}"/></msg>'))

    async def check():
        transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 18080))
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
            details = await get(client, f"/api/chat/sessions/{PEER}/detail-extra")
            assert details.status_code == 200, details.text
            data = details.json()
            assert data["myMessageCount"] == 3
            assert data["selfUsername"] == ACCOUNT
            mine = await get(client, "/api/chat/messages", username=PEER, sender_username=data["selfUsername"])
            assert {m["localId"] for m in mine.json()["messages"]} == {3, 4, 20}
            anchor = data["shardDistribution"][0]["firstAnchorId"]
            assert anchor == f"message_0:{table}:20"
            around = await get(client, "/api/chat/messages/around", username=PEER, anchor_id=anchor)
            assert around.status_code == 200 and around.json()["anchorId"] == anchor

    asyncio.run(check())


def test_progressive_sender_window_skips_other_peoples_unmapped_videos_before_paging(rig):
    with closing(sqlite3.connect(rig[0] / 'message_0.db')) as db, db:
        db.executemany(f"INSERT INTO {ROOM_TABLE} VALUES (?, ?, 43, ?, 99, ?, ?, NULL)", [
            (n, SID + n, n, BASE + n, f'<msg><videomsg fromusername="{PEER if n <= 61 else SECOND}"/></msg>')
            for n in range(10, 112)
        ])

    async def check():
        transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 18080))
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
            params = dict(username=ROOM, sender_username=PEER, render_types="video", filter_mode="progressive",
                          scan_limit=50, limit=30, order="desc")
            ids = []
            for _ in range(3):
                response = await get(client, "/api/chat/messages", **params)
                assert response.status_code == 200, response.text
                page = response.json()
                ids.extend(m["localId"] for m in page["messages"])
                params.update(scan_offset=page["nextScanOffset"], offset=page["nextFilterOffset"])
            assert ids == list(range(61, 9, -1))
            assert not page["hasMore"]

    asyncio.run(check())


def test_group_ranking_agrees_with_chat_and_sender_filter_for_native_video(rig):
    with closing(sqlite3.connect(rig[0] / 'message_0.db')) as db, db:
        # An unmapped id can represent different people; a mapped id remains authoritative.
        db.executemany(f"INSERT INTO {ROOM_TABLE} VALUES (?, ?, 43, ?, ?, ?, ?, NULL)", [
            (4, SID + 14, 4, 99, BASE + 4, f'<msg><videomsg fromusername="{PEER}"/></msg>'),
            (5, SID + 15, 5, 99, BASE + 5, f'<msg><videomsg fromusername="{ACCOUNT}"/></msg>'),
            (6, SID + 16, 6, 2, BASE + 6, f'<msg><videomsg fromusername="{ACCOUNT}"/></msg>'),
        ])
        db.execute(f"INSERT INTO {ROOM_TABLE} VALUES (7, ?, 10000, 7, 2, ?, 'notice', NULL)",
                   (SID + 17, BASE + 7))

        db.execute(f"INSERT INTO {ROOM_TABLE} VALUES (8, ?, 266287972401, 8, 2, ?, 'pat', NULL)",
                   (SID + 18, BASE + 8))

    async def load():
        transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 18080))
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
            summary = await get(client, f"/api/chat/sessions/{ROOM}/detail-extra")
            unfiltered = await get(client, "/api/chat/messages", username=ROOM)
            by_sender = [await get(client, "/api/chat/messages", username=ROOM, sender_username=sender)
                         for sender in (PEER, ACCOUNT)]
        for response in (summary, unfiltered, *by_sender):
            assert response.status_code == 200, response.text
        return summary.json(), [res.json()["messages"] for res in (unfiltered, *by_sender)]

    result, (all_messages, peer_messages, my_messages) = asyncio.run(load())
    assert {m["localId"]: (m["senderUsername"], m["isSent"]) for m in all_messages if m["localId"] in (4, 5, 6)} == {
        4: (PEER, False), 5: (ACCOUNT, True), 6: (PEER, False),
    }
    assert {m["localId"] for m in peer_messages} == {1, 4, 6}
    assert {m["localId"] for m in my_messages} == {3, 5}
    assert (result["totalMessages"], result["myMessageCount"], result["myMessageRatio"]) == (8, 2, 0.25)
    assert len(all_messages) == 8
    assert result["kindCounts"]["system"] == 2
    assert result["kindCounts"]["video"] == 3
    assert [(m["username"], m["count"], m["isSelf"]) for m in result["topSenders"]] == [
        (PEER, len(peer_messages), False), (ACCOUNT, len(my_messages), True), (SECOND, 1, False),
    ]


@pytest.mark.parametrize("video", ['<msg><videomsg/></msg>', '<msg><videomsg'])
@pytest.mark.parametrize("session", [ROOM, PEER])
def test_detail_reports_unreadable_native_video_sender(rig, video, session):
    table = f"Msg_{md5(session.encode()).hexdigest()}"
    with closing(sqlite3.connect(rig[0] / 'message_0.db')) as db, db:
        db.execute(f"INSERT INTO {table} VALUES (91, ?, 43, 91, 99, ?, ?, NULL)", (SID + 91, BASE + 4, video))

    async def load():
        transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 18080))
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
            return await get(client, f"/api/chat/sessions/{session}/detail-extra")

    response = asyncio.run(load())
    assert response.status_code == 500, response.text
    assert response.json()["detail"]["code"] == "SESSION_DETAIL_MESSAGE_DB_CORRUPT"
    assert "视频发言人无法识别" in response.json()["detail"]["message"]
