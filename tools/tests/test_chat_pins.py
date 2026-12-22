"""Group pin current-state and jump checks using isolated, synthetic snapshots."""

import asyncio
from contextlib import closing
from hashlib import md5
import json
import shutil
import sqlite3

import httpx
import pytest

from test_chat_export_formats import ACCOUNT, BASE, PEER, PRIVATE, REPEAT, ROOM, SID, rig
from test_snapshot_storage_history import _build
from wechat_decrypt_tool.api import app
from wechat_decrypt_tool.routers import chat
from wechat_decrypt_tool.snapshot_registry import publish_snapshot


TABLE = "Msg_" + md5(ROOM.encode()).hexdigest()
PIN = SID + 11
ANCHOR = f"message_0:{TABLE}:1"
PINS = "/api/chat/group-pins"
AROUND = "/api/chat/messages/around"


def varint(value):
    out = bytearray()
    while value > 127:
        out.append(128 | (value & 127))
        value >>= 7
    return bytes(out) + bytes([value])


def field1(content):
    return b"\x0a" + varint(len(content)) + content


def extension(*ids):
    # Synthetic shape of the verified entry. Extra metadata is not a message reference.
    identity = b"X" * 19
    entries = [
        field1(
            b"\x08\x01\x12\x13" + identity + b"\x18" + varint(sid)
            + b"\x20" + varint(BASE) + b"\x2a\x07secretx\x32\x13" + identity + b"\x3a\x00"
        )
        for sid in ids
    ]
    return field1(b"".join(entries)) + b"\x18\x01\x20" + varint(BASE) + b"\x30\x00"


def get(route=PINS, **params):
    async def request():
        transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 18080))
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
            return await client.get(route, params={"account": ACCOUNT, "username": ROOM, **params})
    return asyncio.run(request())


def jump(**params):
    arguments = {"pin_generation": "legacy", "pin_server_id": str(PIN), "anchor_id": ANCHOR, **params}
    return get(AROUND, **arguments)


def set_list(account, data):
    with closing(sqlite3.connect(account / "contact.db")) as db, db:
        db.execute("UPDATE chat_room_info_detail SET ext_buffer_ = ? WHERE username_ = ?", (data, ROOM))


@pytest.fixture
def account(rig):
    directory = rig[0]
    with closing(sqlite3.connect(directory / "contact.db")) as db, db:
        db.execute("CREATE TABLE chat_room_info_detail(username_ TEXT COLLATE NOCASE, ext_buffer_ BLOB, announcement_ TEXT)")
        db.execute("INSERT INTO chat_room_info_detail VALUES (?, ?, ?)", (ROOM, extension(PIN), PRIVATE))
    return directory


def test_large_id_and_duplicate_text_beyond_thirty_pages(account):
    with closing(sqlite3.connect(account / "message_0.db")) as db, db:
        db.execute(f"UPDATE {TABLE} SET message_content = ? WHERE local_id = 1", (REPEAT,))
        db.executemany(
            f"INSERT INTO {TABLE} VALUES (?, ?, 1, ?, 2, ?, ?, NULL)",
            ((i, SID + i + 100, i, BASE + i, REPEAT if i == 2004 else PRIVATE) for i in range(4, 2005)),
        )
    response = get()
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["account"] == ACCOUNT and data["username"] == ROOM and data["snapshotGeneration"] == "legacy"
    assert data["status"] == "success" and data["reason"] == ""
    item, = data["items"]
    assert item["serverIdStr"] == str(PIN) and item["anchorId"] == ANCHOR
    assert item["status"] == "available" and item["preview"].startswith("[文本]")
    assert not any(s in response.text for s in (PRIVATE, REPEAT, "secretx", "X" * 19))
    around = jump()
    assert around.status_code == 200, around.text
    window = around.json()
    assert window["anchorId"] == ANCHOR and window["anchorServerId"] == str(PIN)
    assert window["messages"][window["anchorIndex"]]["serverIdStr"] == str(PIN)
    assert jump(anchor_id=f"message_0:{TABLE}:2004").status_code == 409


def test_unpin_removes_reference_not_announcement_or_operation_history(account):
    with closing(sqlite3.connect(account / "message_0.db")) as db, db:
        db.execute(f"UPDATE {TABLE} SET local_type = 373662154801 WHERE local_id = 1")
        for op in (1, 2):
            content = (
                f"<sysmsg><mmchatroomtopmsg><op>{op}</op><username>{PEER}</username>"
                f"<chatroomname>{ROOM}</chatroomname><svrid>{PIN}</svrid></mmchatroomtopmsg></sysmsg>"
            )
            db.execute(f"INSERT INTO {TABLE} VALUES (?, ?, 10000, ?, 2, ?, ?, NULL)",
                       (op + 3, PIN + 20 + op, op + 3, BASE + 3 + op, content))
    assert get().json()["items"][0]["preview"].startswith("[群公告]")
    set_list(account, extension())
    data = get().json()
    assert data["status"] == "success" and data["items"] == []
    assert jump().status_code == 409
    assert get(AROUND, anchor_id=ANCHOR).status_code == 200


def test_originals_resolve_only_unique_exact_group_rows_across_shards(account):
    set_list(account, extension(PIN + 1, SID, PIN))
    with closing(sqlite3.connect(account / "message_1.db")) as db, db:
        db.execute(f"CREATE TABLE {TABLE}(server_id INTEGER, local_id INTEGER, local_type INTEGER, create_time INTEGER)")
        db.execute(f"INSERT INTO {TABLE} VALUES (?, 30, 1, ?)", (PIN, BASE))
        db.execute(f"CREATE TABLE {TABLE}_unrelated AS SELECT ?, 2, 1, ?", (SID, BASE))
    available, missing, ambiguous = get().json()["items"]
    assert available["serverIdStr"] == str(PIN + 1) and available["status"] == "available"
    assert missing["serverIdStr"] == str(SID) and missing["status"] == "missing"  # Stored only in a direct chat.
    assert ambiguous["serverIdStr"] == str(PIN) and ambiguous["status"] == "ambiguous"
    for unavailable in (missing, ambiguous):
        assert unavailable["anchorId"] is None and unavailable["reason"] and not unavailable["preview"]
        assert jump(pin_server_id=unavailable["serverIdStr"]).status_code == 409


def test_unsigned_id_is_preserved_when_stored_as_decimal_text_in_another_shard(account):
    maximum = 2**64 - 1
    set_list(account, extension(maximum))
    with closing(sqlite3.connect(account / "message_2.db")) as db, db:
        db.execute("CREATE TABLE Name2Id(user_name TEXT)")
        db.executemany("INSERT INTO Name2Id VALUES (?)", [(ACCOUNT,), (PEER,)])
        db.execute(
            f"CREATE TABLE {TABLE}(local_id INTEGER, server_id TEXT, local_type INTEGER, sort_seq INTEGER, "
            "real_sender_id INTEGER, create_time INTEGER, message_content TEXT, compress_content BLOB)"
        )
        db.execute(f"INSERT INTO {TABLE} VALUES (1, ?, 1, 1, 2, ?, ?, NULL)", (str(maximum), BASE, REPEAT))
    item, = get().json()["items"]
    assert item["serverIdStr"] == str(maximum) and item["anchorId"] == f"message_2:{TABLE}:1"
    response = jump(pin_server_id=str(maximum), anchor_id=item["anchorId"])
    assert response.status_code == 200, response.text
    assert response.json()["anchorServerId"] == str(maximum)


def test_same_room_and_message_in_another_account_are_not_a_pin(account):
    other = "wxid_another_synthetic_account"
    directory = shutil.copytree(account, account.with_name(other))
    (directory / "account.json").write_text(json.dumps({"username": other}), encoding="utf-8")
    set_list(directory, extension())
    assert get().json()["items"][0]["anchorId"] == ANCHOR
    assert get(account=other).json()["items"] == []
    assert jump(account=other).status_code == 409


def test_unrecognized_source_is_not_an_empty_list(rig):
    unsupported = get().json()
    assert unsupported["status"] == "unsupported" and unsupported["reason"]


@pytest.mark.parametrize("data", [None, b"", b"\x18\x01", field1(b"\x10\x01")])
def test_unsupported_list_does_not_replay_messages(account, data):
    set_list(account, data)
    response = get().json()
    assert response["status"] == "unsupported" and response["reason"] and response["items"] == []


@pytest.mark.parametrize("data", [
    "not a blob", b"\x0a\xff", b"\x0a\x02\x0a", extension(0), extension(PIN, PIN), extension(2**64),
    field1(field1(b"\x18\x01\x18\x02")), field1(b"") * 2,
])
def test_invalid_list_is_not_an_empty_list(account, data):
    set_list(account, data)
    response = get()
    assert response.status_code == 422 and response.json()["detail"]


def test_unreadable_shard_prevents_false_unique_match(account):
    (account / "message_1.db").write_bytes(b"not SQLite")
    response = get()
    assert response.status_code == 500 and "message_1" not in response.text and ACCOUNT not in response.text


def test_account_group_and_guard_must_be_exact(account):
    assert get(account="").status_code == 400
    assert get(account=ACCOUNT + ".backup-20261001-121212").status_code == 400
    assert get(username=PEER).status_code == 400
    assert get(username=ROOM.upper().replace("@CHATROOM", "@chatroom")).json()["status"] == "unsupported"
    assert jump(username="another@chatroom").status_code == 409
    assert jump(pin_generation="different").status_code == 409
    assert jump(pin_server_id="0").status_code == 400
    assert get(AROUND, anchor_id=ANCHOR, pin_server_id=str(PIN)).status_code == 400
    assert get(AROUND, anchor_id=ANCHOR, pin_generation="legacy").status_code == 400


def test_unpin_while_reading_window_is_rejected(account, monkeypatch):
    original = chat._postprocess_full_messages

    def remove_pin(**kwargs):
        original(**kwargs)
        set_list(account, extension())

    monkeypatch.setattr(chat, "_postprocess_full_messages", remove_pin)
    assert jump().status_code == 409


def publish(account, suffix):
    generation, manifest = _build(account.parents[1], ACCOUNT, suffix)
    for name in ("message_0.db", "contact.db", "session.db"):
        db = generation / "databases" / ACCOUNT / name
        shutil.copyfile(account / name, db)
        manifest["manifest"][name] = {"size": db.stat().st_size}
        manifest["db_diagnostics"][name] = {
            "success": True, "key_authenticated": True, "output_path": str(db), "diagnostics": {"integrity_check_ok": True},
        }
    manifest["total_databases"] = len(manifest["manifest"])
    (generation / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    publish_snapshot(account, manifest)
    return generation.name


def test_guard_rechecks_published_generation_while_reading_context(account, monkeypatch):
    generation = publish(account, "a")
    set_list(account, extension())  # Legacy copy is not authoritative after publication.
    data = get().json()
    assert data["snapshotGeneration"] == generation and data["items"][0]["anchorId"] == ANCHOR
    assert jump().status_code == 409
    assert jump(pin_generation=generation).status_code == 200
    original = chat._postprocess_full_messages

    def replace_snapshot(**kwargs):
        original(**kwargs)
        publish(account, "b")

    monkeypatch.setattr(chat, "_postprocess_full_messages", replace_snapshot)
    assert jump(pin_generation=generation).status_code == 409
    assert get().json()["items"] == []
