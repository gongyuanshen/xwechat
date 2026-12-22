"""Tests for read-only group member roster CSV/JSON export, privacy redaction, isolation, and app lock."""
from __future__ import annotations

import asyncio
import base64
from contextlib import closing
import csv
from hashlib import md5, sha256
import io
import json
from pathlib import Path
import sqlite3
import time
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
import httpx
import pytest

from wechat_decrypt_tool import credential_vault as vault_module
from wechat_decrypt_tool import runtime_caches
from wechat_decrypt_tool.api import app as full_app
from wechat_decrypt_tool.routers import chat_contacts
from wechat_decrypt_tool.snapshot_registry import (
    OUTPUT_FINGERPRINT_VERSION,
    SnapshotRegistryError,
    publish_snapshot,
)

ACCOUNT_A = "wxid_account_a"
ACCOUNT_B = "wxid_account_b"
GROUP_A = "10001@chatroom"
GROUP_B = "20002@chatroom"
GROUP_A_NAME = "产品研发群"
BASE_TS = 1_780_000_000
DEK_B64 = base64.b64encode(b"k" * 32).decode("ascii")


def _encode_varint(value: int) -> bytes:
    out = bytearray()
    n = int(value)
    while True:
        byte = n & 0x7F
        n >>= 7
        if n:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return bytes(out)


def _encode_len_delim(field_no: int, payload: bytes) -> bytes:
    tag = (field_no << 3) | 2
    return _encode_varint(tag) + _encode_varint(len(payload)) + payload


def _encode_varint_field(field_no: int, value: int) -> bytes:
    tag = (field_no << 3) | 0
    return _encode_varint(tag) + _encode_varint(value)


def _build_ext_buffer(entries: list[tuple[str, str, int]]) -> bytes:
    """Build a protobuf-like chat_room.ext_buffer containing (username, group_nickname, flag) items."""
    parts: list[bytes] = []
    for username, group_nick, flag in entries:
        sub = bytearray()
        sub.extend(_encode_len_delim(1, username.encode("utf-8")))
        if group_nick:
            sub.extend(_encode_len_delim(2, group_nick.encode("utf-8")))
        if flag:
            sub.extend(_encode_varint_field(3, flag))
        parts.append(_encode_len_delim(1, bytes(sub)))
    return b"".join(parts)


def _seed_group_account(
    output_dir: Path,
    *,
    account: str,
    group_username: str,
    group_name: str,
    owner_username: str,
    members: list[dict[str, object]],
    messages: list[tuple[str, int, int]] | None = None,
) -> Path:
    account_dir = output_dir / "databases" / account
    account_dir.mkdir(parents=True, exist_ok=True)
    (account_dir / "account.json").write_text(
        json.dumps({"username": account, "nickname": f"Self-{account}"}),
        encoding="utf-8",
    )
    (account_dir / "_source.json").write_text('{"import_mode":"manual_import"}', encoding="utf-8")

    with closing(sqlite3.connect(account_dir / "session.db")) as db, db:
        db.execute(
            "CREATE TABLE SessionTable (username TEXT PRIMARY KEY, is_hidden INTEGER DEFAULT 0, "
            "sort_timestamp INTEGER DEFAULT 0, last_timestamp INTEGER DEFAULT 0)"
        )
        db.execute(
            "INSERT INTO SessionTable (username, sort_timestamp, last_timestamp) VALUES (?, ?, ?)",
            (group_username, BASE_TS + 100, BASE_TS + 100),
        )

    ext_entries = [
        (
            str(m["username"]),
            str(m.get("groupNickname") or ""),
            int(m.get("flag") or 0),
        )
        for m in members
    ]
    ext_blob = _build_ext_buffer(ext_entries)

    with closing(sqlite3.connect(account_dir / "contact.db")) as db, db:
        db.execute(
            "CREATE TABLE contact ("
            "username TEXT PRIMARY KEY, remark TEXT DEFAULT '', nick_name TEXT DEFAULT '', "
            "alias TEXT DEFAULT '', big_head_url TEXT DEFAULT '', small_head_url TEXT DEFAULT '', "
            "local_type INTEGER DEFAULT 1, verify_flag INTEGER DEFAULT 0, flag INTEGER DEFAULT 3)"
        )
        db.execute(
            "CREATE TABLE chat_room (id INTEGER PRIMARY KEY, username TEXT UNIQUE, owner TEXT DEFAULT '', ext_buffer BLOB)"
        )
        db.execute("CREATE TABLE name2id (username TEXT)")
        db.execute("CREATE TABLE chatroom_member (room_id INTEGER, member_id INTEGER, flag INTEGER DEFAULT 0)")

        db.execute(
            "INSERT INTO contact (username, nick_name, local_type) VALUES (?, ?, 2)",
            (group_username, group_name),
        )
        db.execute(
            "INSERT INTO chat_room (id, username, owner, ext_buffer) VALUES (1, ?, ?, ?)",
            (group_username, owner_username, ext_blob),
        )
        for idx, member in enumerate(members, start=1):
            uname = str(member["username"])
            db.execute(
                "INSERT INTO contact (username, remark, nick_name, alias) VALUES (?, ?, ?, ?)",
                (
                    uname,
                    str(member.get("remark") or ""),
                    str(member.get("nickname") or ""),
                    str(member.get("alias") or ""),
                ),
            )
            db.execute("INSERT INTO name2id (rowid, username) VALUES (?, ?)", (idx, uname))
            db.execute(
                "INSERT INTO chatroom_member (room_id, member_id, flag) VALUES (1, ?, ?)",
                (idx, int(member.get("member_table_flag") or 0)),
            )

    msg_table = f"Msg_{md5(group_username.encode('utf-8')).hexdigest()}"
    with closing(sqlite3.connect(account_dir / "message_0.db")) as db, db:
        db.execute("CREATE TABLE Name2Id (rowid INTEGER PRIMARY KEY, user_name TEXT)")
        db.execute(
            f"CREATE TABLE {msg_table} ("
            "local_id INTEGER PRIMARY KEY, server_id INTEGER, local_type INTEGER, "
            "sort_seq INTEGER, real_sender_id INTEGER, create_time INTEGER, "
            "message_content TEXT, compress_content BLOB)"
        )
        sender_id_map: dict[str, int] = {}
        for idx, member in enumerate(members, start=1):
            uname = str(member["username"])
            sender_id_map[uname] = idx
            db.execute("INSERT INTO Name2Id (rowid, user_name) VALUES (?, ?)", (idx, uname))
        for msg_idx, (sender, local_type, ts) in enumerate(messages or [], start=1):
            db.execute(
                f"INSERT INTO {msg_table} VALUES (?, ?, ?, ?, ?, ?, 'hello', NULL)",
                (msg_idx, 10_000 + msg_idx, local_type, msg_idx, sender_id_map[sender], ts),
            )

    return account_dir


def _rich_members() -> list[dict[str, object]]:
    return [
        {
            "username": "wxid_owner",
            "groupNickname": "群主, 老王",
            "remark": '老板 "王总"',
            "nickname": "王大明",
            "alias": "boss_wang",
        },
        {
            "username": "wxid_admin",
            "groupNickname": "运营小李",
            "remark": "李四",
            "nickname": "Lee",
            "alias": "admin_li",
            "flag": 0x800,
        },
        {
            "username": "wxid_dup_1",
            "groupNickname": "张伟",
            "remark": "",
            "nickname": "张伟",
            "alias": "zw_one",
        },
        {
            "username": "wxid_dup_2",
            "groupNickname": "张伟",
            "remark": "",
            "nickname": "张伟",
            "alias": "zw_two",
        },
        {
            "username": "wxid_formula",
            "groupNickname": "=CMD|' /C calc'!A0",
            "remark": "+8613800138000",
            "nickname": "-2+3",
            "alias": "@SUM(A1:A2)",
        },
    ]


def _rich_messages() -> list[tuple[str, int, int]]:
    return [
        # Recent window messages (window lower bound = BASE_TS)
        ("wxid_owner", 1, BASE_TS + 10),
        ("wxid_owner", 1, BASE_TS + 20),
        ("wxid_owner", 1, BASE_TS + 30),
        ("wxid_admin", 1, BASE_TS + 40),
        ("wxid_dup_1", 1, BASE_TS + 50),
        ("wxid_dup_1", 1, BASE_TS + 60),
        # Outside 30d window -> must NOT be counted
        ("wxid_dup_2", 1, BASE_TS - 10),
        # System message inside window -> must NOT be counted
        ("wxid_formula", 10000, BASE_TS + 70),
    ]


@pytest.fixture
def export_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    output_dir = tmp_path / "output"
    monkeypatch.setenv("WECHAT_TOOL_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("WECHAT_TOOL_OUTPUT_DIR", str(output_dir))
    monkeypatch.setattr(
        chat_contacts,
        "time",
        SimpleNamespace(time=lambda: BASE_TS + 30 * 86400, monotonic=time.monotonic),
    )
    chat_contacts.clear_group_members_panel_cache()

    account_a_dir = _seed_group_account(
        output_dir,
        account=ACCOUNT_A,
        group_username=GROUP_A,
        group_name=GROUP_A_NAME,
        owner_username="wxid_owner",
        members=_rich_members(),
        messages=_rich_messages(),
    )
    account_b_dir = _seed_group_account(
        output_dir,
        account=ACCOUNT_B,
        group_username=GROUP_B,
        group_name="账号B群聊",
        owner_username="wxid_b_owner",
        members=[
            {
                "username": "wxid_b_owner",
                "groupNickname": "乙群主",
                "remark": "",
                "nickname": "乙群主",
                "alias": "b_owner",
            }
        ],
    )

    app = FastAPI()
    app.include_router(chat_contacts.router)
    client = TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 8080))
    try:
        yield client, tmp_path, output_dir, account_a_dir, account_b_dir
    finally:
        client.close()
        chat_contacts.clear_group_members_panel_cache()


def test_csv_export_utf8_bom_formula_escape_special_chars_duplicates_zero_stats_and_checksum(
    export_env,
) -> None:
    client, tmp_path, _output_dir, account_a_dir, _ = export_env
    contact_hash_before = sha256((account_a_dir / "contact.db").read_bytes()).hexdigest()
    message_hash_before = sha256((account_a_dir / "message_0.db").read_bytes()).hexdigest()

    panel_resp = client.get(
        "/api/chat/contacts/group_members",
        params={"account": ACCOUNT_A, "username": GROUP_A, "limit": 50, "include_stats": True},
    )
    assert panel_resp.status_code == 200, panel_resp.text
    panel_members = panel_resp.json()["members"]

    preview_resp = client.post(
        "/api/chat/contacts/group_members/export/preview",
        json={"account": ACCOUNT_A, "username": GROUP_A},
    )
    assert preview_resp.status_code == 200, preview_resp.text
    preview = preview_resp.json()
    assert preview["account"] == ACCOUNT_A
    assert preview["username"] == GROUP_A
    assert preview["groupName"] == GROUP_A_NAME
    assert preview["totalCount"] == 5
    assert preview["ownerCount"] == 1
    assert preview["adminCount"] == 1
    assert preview["snapshotGeneration"] == "legacy"
    assert preview["snapshotTime"].endswith("Z")
    assert len(preview["previewId"]) == 64

    desktop_dir = tmp_path / "exported_csv"
    export_resp = client.post(
        "/api/chat/contacts/group_members/export",
        json={
            "account": ACCOUNT_A,
            "username": GROUP_A,
            "format": "csv",
            "preview_id": preview["previewId"],
            "output_dir": str(desktop_dir),
        },
    )
    assert export_resp.status_code == 200, export_resp.text
    exported = export_resp.json()

    assert exported["status"] == "success"
    assert exported["format"] == "csv"
    assert exported["groupName"] == GROUP_A_NAME
    assert exported["totalCount"] == 5
    assert exported["integrityFormat"] == "xwechat-sha256"

    raw_bytes = base64.b64decode(exported["contentBase64"])
    assert raw_bytes.startswith(b"\xef\xbb\xbf")
    assert exported["content"].startswith("\ufeff")
    assert exported["content"].encode("utf-8") == raw_bytes
    assert sha256(raw_bytes).hexdigest() == exported["sha256"]

    # Desktop file & SHA-256 sidecar must match bytes exactly.
    disk_file = Path(exported["outputPath"])
    disk_checksums = Path(exported["integrityManifestPath"])
    assert disk_file.read_bytes() == raw_bytes
    manifest = json.loads(disk_checksums.read_text(encoding="utf-8"))
    assert manifest["format"] == "xwechat-sha256"
    assert manifest["files"] == [
        {"path": disk_file.name, "size": len(raw_bytes), "sha256": exported["sha256"]}
    ]

    # Direct file response mode must also match bytes and include SHA-256/snapshot headers.
    file_resp = client.post(
        "/api/chat/contacts/group_members/export",
        json={
            "account": ACCOUNT_A,
            "username": GROUP_A,
            "format": "csv",
            "preview_id": preview["previewId"],
            "response_mode": "file",
        },
    )
    assert file_resp.status_code == 200
    assert file_resp.content == raw_bytes
    assert file_resp.headers["X-Export-SHA256"] == exported["sha256"]
    assert file_resp.headers["X-Export-Integrity-Format"] == "xwechat-sha256"
    assert file_resp.headers["X-Snapshot-Generation"] == "legacy"
    assert file_resp.headers["X-Privacy-Mode"] == "false"

    # Parse CSV after UTF-8 BOM decoding and verify every column & edge case.
    rows = list(csv.reader(io.StringIO(raw_bytes.decode("utf-8-sig"))))
    assert rows[0] == ["wxid", "显示名称", "群昵称", "通讯录备注", "微信昵称", "微信号", "群身份", "近30天发言数"]
    data_rows = rows[1:]
    assert len(data_rows) == 5

    # Order and wxids match GET /api/chat/contacts/group_members exactly.
    assert [r[0] for r in data_rows] == [m["username"] for m in panel_members]

    # Owner with commas and double quotes in Chinese fields.
    assert data_rows[0] == ["wxid_owner", "群主, 老王", "群主, 老王", '老板 "王总"', "王大明", "boss_wang", "群主", "3"]
    # Admin detected via ext_buffer flag 0x800.
    assert data_rows[1] == ["wxid_admin", "运营小李", "运营小李", "李四", "Lee", "admin_li", "管理员", "1"]
    # Duplicate names preserved as distinct rows with exact 0 count for silent member.
    assert data_rows[2] == ["wxid_dup_1", "张伟", "张伟", "", "张伟", "zw_one", "成员", "2"]
    assert data_rows[3] == ["wxid_dup_2", "张伟", "张伟", "", "张伟", "zw_two", "成员", "0"]
    # Formula-injection prefixes (=, +, -, @) neutralized with leading apostrophe.
    assert data_rows[4] == [
        "wxid_formula",
        "'=CMD|' /C calc'!A0",
        "'=CMD|' /C calc'!A0",
        "'+8613800138000",
        "'-2+3",
        "'@SUM(A1:A2)",
        "成员",
        "0",
    ]

    # Source SQLite databases remained strictly read-only.
    assert sha256((account_a_dir / "contact.db").read_bytes()).hexdigest() == contact_hash_before
    assert sha256((account_a_dir / "message_0.db").read_bytes()).hexdigest() == message_hash_before


def test_json_export_contains_snapshot_metadata_sha256_and_matches_member_panel(export_env) -> None:
    client, tmp_path, *_ = export_env
    preview = client.post(
        "/api/chat/contacts/group_members/export/preview",
        json={"account": ACCOUNT_A, "username": GROUP_A},
    ).json()

    export_dir = tmp_path / "exported_json"
    resp = client.post(
        "/api/chat/contacts/group_members/export",
        json={
            "account": ACCOUNT_A,
            "username": GROUP_A,
            "format": "json",
            "preview_id": preview["previewId"],
            "output_dir": str(export_dir),
        },
    )
    assert resp.status_code == 200, resp.text
    exported = resp.json()

    raw_bytes = base64.b64decode(exported["contentBase64"])
    assert not raw_bytes.startswith(b"\xef\xbb\xbf")
    assert sha256(raw_bytes).hexdigest() == exported["sha256"]
    assert Path(exported["outputPath"]).read_bytes() == raw_bytes

    manifest = json.loads(Path(exported["integrityManifestPath"]).read_text(encoding="utf-8"))
    assert manifest["files"][0]["sha256"] == exported["sha256"]

    doc = json.loads(raw_bytes.decode("utf-8"))
    assert doc["schemaVersion"] == 1
    assert doc["exportType"] == "group_members"
    assert doc["account"] == ACCOUNT_A
    assert doc["privacyMode"] is False
    assert doc["redactedFields"] == []
    assert doc["group"] == {"username": GROUP_A, "name": GROUP_A_NAME}
    assert doc["snapshot"]["generation"] == "legacy"
    assert doc["snapshot"]["publishedAt"].endswith("Z")
    assert doc["summary"] == {"totalCount": 5, "ownerCount": 1, "adminCount": 1}
    assert doc["statsWindowDays"] == 30
    assert len(doc["members"]) == 5

    by_wxid = {m["wxid"]: m for m in doc["members"]}
    assert by_wxid["wxid_owner"]["role"] == "owner"
    assert by_wxid["wxid_owner"]["roleLabel"] == "群主"
    assert by_wxid["wxid_owner"]["recentMessageCount30d"] == 3
    assert by_wxid["wxid_admin"]["isAdmin"] is True
    assert by_wxid["wxid_dup_2"]["displayName"] == "张伟"
    assert by_wxid["wxid_dup_2"]["recentMessageCount30d"] == 0


def test_privacy_mode_redacts_display_names_and_blocks_plaintext_fields(export_env) -> None:
    client, tmp_path, *_ = export_env
    plaintext_sentinels = [
        ACCOUNT_A,
        GROUP_A,
        GROUP_A_NAME,
        "wxid_owner",
        "群主, 老王",
        '老板 "王总"',
        "王大明",
        "boss_wang",
        "wxid_admin",
        "运营小李",
        "张伟",
        "wxid_dup_1",
        "wxid_dup_2",
        "wxid_formula",
        "+8613800138000",
    ]

    # 1. Privacy preview must redact account, group username, and group name.
    preview_resp = client.post(
        "/api/chat/contacts/group_members/export/preview",
        json={"account": ACCOUNT_A, "username": GROUP_A, "privacy_mode": True},
    )
    assert preview_resp.status_code == 200, preview_resp.text
    preview = preview_resp.json()
    assert preview["privacyMode"] is True
    assert preview["account"] == "hidden"
    assert preview["username"] == ""
    assert preview["groupName"] == "已脱敏群聊"
    assert preview["totalCount"] == 5
    for sentinel in plaintext_sentinels:
        assert sentinel not in preview_resp.text

    # 2. Privacy CSV & JSON export mask display names and exclude unauthorized plaintext columns/fields.
    for fmt in ("csv", "json"):
        out_dir = tmp_path / f"privacy_{fmt}"
        resp = client.post(
            "/api/chat/contacts/group_members/export",
            json={
                "account": ACCOUNT_A,
                "username": GROUP_A,
                "format": fmt,
                "privacy_mode": True,
                "preview_id": preview["previewId"],
                "output_dir": str(out_dir),
            },
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["fileName"].startswith("group_members_redacted_")
        assert data["privacyMode"] is True
        for sentinel in plaintext_sentinels:
            assert sentinel not in resp.text
            assert sentinel not in Path(data["outputPath"]).read_text(encoding="utf-8-sig")
            assert sentinel not in Path(data["integrityManifestPath"]).read_text(encoding="utf-8")

        if fmt == "csv":
            rows = list(csv.reader(io.StringIO(Path(data["outputPath"]).read_text(encoding="utf-8-sig"))))
            assert rows[0] == ["显示名称（已脱敏）", "群身份", "近30天发言数"]
            assert rows[1:] == [
                ["成员 0001", "群主", "3"],
                ["成员 0002", "管理员", "1"],
                ["成员 0003", "成员", "2"],
                ["成员 0004", "成员", "0"],
                ["成员 0005", "成员", "0"],
            ]
        else:
            doc = json.loads(Path(data["outputPath"]).read_text(encoding="utf-8"))
            assert doc["privacyMode"] is True
            assert doc["account"] == "hidden"
            assert doc["group"] == {"username": "", "name": "已脱敏群聊"}
            assert "wxid" in doc["redactedFields"]
            assert "remark" in doc["redactedFields"]
            assert len(doc["members"]) == 5
            assert doc["members"][0] == {
                "index": 1,
                "displayName": "成员 0001",
                "role": "owner",
                "roleLabel": "群主",
                "isOwner": True,
                "isAdmin": False,
                "recentMessageCount30d": 3,
            }
            for member in doc["members"]:
                assert set(member.keys()).isdisjoint({"wxid", "username", "groupNickname", "remark", "nickname", "alias"})

    # 3. Explicitly requesting unauthorized plaintext fields under privacy mode is blocked (HTTP 403).
    blocked_dir = tmp_path / "blocked_privacy"
    for bad_payload in (
        {"account": ACCOUNT_A, "username": GROUP_A, "privacy_mode": True, "include_plaintext_fields": True},
        {"account": ACCOUNT_A, "username": GROUP_A, "privacy_mode": True, "fields": ["displayName", "wxid"]},
        {"account": ACCOUNT_A, "username": GROUP_A, "privacy_mode": True, "fields": ["username"]},
        {"account": ACCOUNT_A, "username": GROUP_A, "privacy_mode": True, "fields": ["remark"]},
        {"account": ACCOUNT_A, "username": GROUP_A, "privacy_mode": True, "fields": ["groupNickname"]},
        {"account": ACCOUNT_A, "username": GROUP_A, "privacy_mode": True, "fields": ["alias"]},
    ):
        prev_bad = client.post("/api/chat/contacts/group_members/export/preview", json=bad_payload)
        assert prev_bad.status_code == 403, prev_bad.text
        exp_bad = client.post(
            "/api/chat/contacts/group_members/export",
            json={**bad_payload, "format": "csv", "output_dir": str(blocked_dir)},
        )
        assert exp_bad.status_code == 403, exp_bad.text
    assert not blocked_dir.exists()

    # 4. Reusing a non-privacy preview_id with privacy_mode=True is rejected with 409.
    non_priv_preview = client.post(
        "/api/chat/contacts/group_members/export/preview",
        json={"account": ACCOUNT_A, "username": GROUP_A, "privacy_mode": False},
    ).json()
    mismatch = client.post(
        "/api/chat/contacts/group_members/export",
        json={
            "account": ACCOUNT_A,
            "username": GROUP_A,
            "format": "json",
            "privacy_mode": True,
            "preview_id": non_priv_preview["previewId"],
        },
    )
    assert mismatch.status_code == 409


def test_cross_account_non_group_missing_group_stale_preview_and_invalid_inputs_rejected(
    export_env,
) -> None:
    client, tmp_path, _output_dir, account_a_dir, _ = export_env
    denied_dir = tmp_path / "should_not_create"

    # Cross-account ownership check: GROUP_A does not belong to ACCOUNT_B -> 404.
    assert client.post(
        "/api/chat/contacts/group_members/export/preview",
        json={"account": ACCOUNT_B, "username": GROUP_A},
    ).status_code == 404
    assert client.post(
        "/api/chat/contacts/group_members/export",
        json={"account": ACCOUNT_B, "username": GROUP_A, "format": "csv", "output_dir": str(denied_dir)},
    ).status_code == 404

    # Nonexistent group in ACCOUNT_A -> 404.
    assert client.post(
        "/api/chat/contacts/group_members/export/preview",
        json={"account": ACCOUNT_A, "username": "99999@chatroom"},
    ).status_code == 404

    # Non-group chats rejected with 400.
    for non_group in ("wxid_owner", "filehelper", "gh_12345", "", "../10001@chatroom"):
        assert client.post(
            "/api/chat/contacts/group_members/export/preview",
            json={"account": ACCOUNT_A, "username": non_group},
        ).status_code == 400
        assert client.post(
            "/api/chat/contacts/group_members/export",
            json={"account": ACCOUNT_A, "username": non_group, "format": "json"},
        ).status_code == 400

    # Unknown account / path traversal rejected with 4xx.
    for bad_account in ("", "../wxid_account_a", "wxid_nonexistent"):
        resp = client.post(
            "/api/chat/contacts/group_members/export/preview",
            json={"account": bad_account, "username": GROUP_A},
        )
        assert 400 <= resp.status_code < 500

    # Unsupported format / relative output_dir / unknown field rejected with 4xx.
    assert client.post(
        "/api/chat/contacts/group_members/export",
        json={"account": ACCOUNT_A, "username": GROUP_A, "format": "xml"},
    ).status_code == 400
    assert client.post(
        "/api/chat/contacts/group_members/export",
        json={"account": ACCOUNT_A, "username": GROUP_A, "format": "csv", "output_dir": "relative/dir"},
    ).status_code == 400
    assert client.post(
        "/api/chat/contacts/group_members/export",
        json={"account": ACCOUNT_A, "username": GROUP_A, "format": "csv", "fields": ["unknownField"]},
    ).status_code == 422

    # output_dir pointing to a regular file fails explicitly with 400.
    regular_file = tmp_path / "not_a_dir.txt"
    regular_file.write_text("file", encoding="utf-8")
    assert client.post(
        "/api/chat/contacts/group_members/export",
        json={"account": ACCOUNT_A, "username": GROUP_A, "format": "csv", "output_dir": str(regular_file)},
    ).status_code == 400

    # Stale preview_id after DB mutation returns 409 and writes nothing.
    preview = client.post(
        "/api/chat/contacts/group_members/export/preview",
        json={"account": ACCOUNT_A, "username": GROUP_A},
    ).json()
    with closing(sqlite3.connect(account_a_dir / "contact.db")) as db, db:
        db.execute("UPDATE contact SET remark = '变更后的备注' WHERE username = 'wxid_admin'")
    stale_resp = client.post(
        "/api/chat/contacts/group_members/export",
        json={
            "account": ACCOUNT_A,
            "username": GROUP_A,
            "format": "csv",
            "preview_id": preview["previewId"],
            "output_dir": str(denied_dir),
        },
    )
    assert stale_resp.status_code == 409
    assert not denied_dir.exists()


def test_remote_client_is_denied_by_local_only(export_env) -> None:
    _, _, _, _, _ = export_env
    app = FastAPI()
    app.include_router(chat_contacts.router)
    with TestClient(app, base_url="http://127.0.0.1", client=("198.51.100.10", 54321)) as remote_client:
        resp = remote_client.post(
            "/api/chat/contacts/group_members/export/preview",
            json={"account": ACCOUNT_A, "username": GROUP_A},
        )
        assert resp.status_code == 403


def test_app_lock_returns_423_for_preview_and_export_and_clears_caches(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    output_dir = tmp_path / "output"
    monkeypatch.setenv("WECHAT_TOOL_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("WECHAT_TOOL_OUTPUT_DIR", str(output_dir))
    monkeypatch.setenv("WECHAT_TOOL_ALLOW_REMOTE_CALLS", "1")
    runtime = vault_module.CredentialVaultRuntime()
    monkeypatch.setattr(vault_module, "_VAULT_RUNTIME", runtime)
    runtime.migrate_vault(mode="seal", new_key_b64=DEK_B64, new_key_id="group-export-lock-key")
    runtime_caches.clear_runtime_caches(reason="test_reset")

    _seed_group_account(
        output_dir,
        account=ACCOUNT_A,
        group_username=GROUP_A,
        group_name=GROUP_A_NAME,
        owner_username="wxid_owner",
        members=_rich_members(),
        messages=_rich_messages(),
    )

    # Populate group members panel cache and pinyin cache before locking.
    chat_contacts._build_contact_pinyin_key("测试群成员")
    assert chat_contacts._build_contact_pinyin_key.cache_info().currsize > 0

    runtime.lock_session()
    locked_out = tmp_path / "locked_should_not_exist"

    async def exercise() -> None:
        transport = httpx.ASGITransport(app=full_app, client=("127.0.0.1", 45123))
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:10392") as http:
            prev_resp = await http.post(
                "/api/chat/contacts/group_members/export/preview",
                json={"account": ACCOUNT_A, "username": GROUP_A},
            )
            assert prev_resp.status_code == 423
            assert prev_resp.json()["code"] == "APP_LOCK_LOCKED"

            exp_resp = await http.post(
                "/api/chat/contacts/group_members/export",
                json={
                    "account": ACCOUNT_A,
                    "username": GROUP_A,
                    "format": "csv",
                    "output_dir": str(locked_out),
                },
            )
            assert exp_resp.status_code == 423
            assert exp_resp.json()["code"] == "APP_LOCK_LOCKED"

    asyncio.run(exercise())
    assert not locked_out.exists()
    assert chat_contacts._build_contact_pinyin_key.cache_info().currsize == 0
    assert len(chat_contacts._GROUP_MEMBERS_CACHE) == 0


def test_corrupt_or_incomplete_dbs_raise_explicit_errors_never_silent_empty(export_env) -> None:
    client, _tmp_path, _output_dir, account_a_dir, account_b_dir = export_env

    # 1. Corrupt message shard fails explicitly with 500 rather than silently returning 0 counts.
    (account_a_dir / "message_0.db").write_bytes(b"corrupt message sqlite bytes")
    msg_err = client.post(
        "/api/chat/contacts/group_members/export",
        json={"account": ACCOUNT_A, "username": GROUP_A, "format": "csv"},
    )
    assert msg_err.status_code == 500

    # 2. Valid SQLite contact.db missing chatroom tables fails explicitly with 400.
    with closing(sqlite3.connect(account_b_dir / "contact.db")) as db, db:
        db.execute("DROP TABLE chatroom_member")
    table_err = client.post(
        "/api/chat/contacts/group_members/export/preview",
        json={"account": ACCOUNT_B, "username": GROUP_B},
    )
    assert table_err.status_code == 400
    assert "chatroom tables" in table_err.json()["detail"]

    # 3. Unusable non-SQLite contact.db fails explicitly with 4xx (account DB rejected).
    (account_a_dir / "contact.db").write_bytes(b"not a valid sqlite database")
    prev_resp = client.post(
        "/api/chat/contacts/group_members/export/preview",
        json={"account": ACCOUNT_A, "username": GROUP_A},
    )
    assert 400 <= prev_resp.status_code < 500

    exp_resp = client.post(
        "/api/chat/contacts/group_members/export",
        json={"account": ACCOUNT_A, "username": GROUP_A, "format": "csv"},
    )
    assert 400 <= exp_resp.status_code < 500


def _publish_verified_group_snapshot(
    output_dir: Path,
    account: str,
    hex_digit: str,
    source_account_dir: Path,
) -> tuple[str, dict]:
    gen_name = f"generation-{hex_digit * 32}"
    generation = output_dir / "verified_snapshots" / gen_name
    db_dir = generation / "databases" / account
    db_dir.mkdir(parents=True, exist_ok=True)
    db_diagnostics = {}
    source_manifest = {}
    for db_name in ("contact.db", "session.db", "message_0.db"):
        src = source_account_dir / db_name
        dst = db_dir / db_name
        raw = src.read_bytes()
        dst.write_bytes(raw)
        digest = sha256(raw).hexdigest()
        db_diagnostics[db_name] = {
            "success": True,
            "key_authenticated": True,
            "output_path": str(dst),
            "diagnostics": {"integrity_check_ok": True},
            "output_fingerprint": {"size": len(raw), "sha256": digest},
        }
        source_manifest[db_name] = {"size": len(raw), "sha256": digest}

    manifest = {
        "status": "success",
        "account": account,
        "account_path": str(db_dir),
        "generation_path": str(generation),
        "guarantee": "stable_observation",
        "source_unchanged": True,
        "output_fingerprint_version": OUTPUT_FINGERPRINT_VERSION,
        "total_databases": len(db_diagnostics),
        "manifest": source_manifest,
        "db_diagnostics": db_diagnostics,
    }
    (generation / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    pointer = publish_snapshot(output_dir / "databases" / account, manifest)
    return gen_name, pointer


def test_verified_snapshot_generation_time_cache_cleanup_and_generation_drift_409(export_env) -> None:
    client, _tmp_path, output_dir, account_a_dir, _ = export_env
    gen1, pointer1 = _publish_verified_group_snapshot(output_dir, ACCOUNT_A, "1", account_a_dir)

    preview_resp = client.post(
        "/api/chat/contacts/group_members/export/preview",
        json={"account": ACCOUNT_A, "username": GROUP_A},
    )
    assert preview_resp.status_code == 200, preview_resp.text
    preview = preview_resp.json()
    assert preview["snapshotGeneration"] == gen1
    assert preview["snapshotTime"] == pointer1["published_at"]
    assert len(chat_contacts._GROUP_MEMBERS_CACHE) == 1

    # Export matches the published verified snapshot metadata.
    exp_resp = client.post(
        "/api/chat/contacts/group_members/export",
        json={
            "account": ACCOUNT_A,
            "username": GROUP_A,
            "format": "json",
            "preview_id": preview["previewId"],
        },
    )
    assert exp_resp.status_code == 200, exp_resp.text
    doc = json.loads(base64.b64decode(exp_resp.json()["contentBase64"]).decode("utf-8"))
    assert doc["snapshot"] == {"generation": gen1, "publishedAt": pointer1["published_at"]}

    # Runtime cache cleanup hook clears group_members_panel cache.
    runtime_caches.clear_runtime_caches(reason="test_verify")
    assert len(chat_contacts._GROUP_MEMBERS_CACHE) == 0

    # Publishing a new snapshot generation invalidates the earlier previewId -> HTTP 409.
    _publish_verified_group_snapshot(output_dir, ACCOUNT_A, "2", account_a_dir)
    drift_resp = client.post(
        "/api/chat/contacts/group_members/export",
        json={
            "account": ACCOUNT_A,
            "username": GROUP_A,
            "format": "json",
            "preview_id": preview["previewId"],
        },
    )
    assert drift_resp.status_code == 409


def test_corrupt_snapshot_manifest_raises_explicit_error_instead_of_mtime_fallback(
    export_env,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, _tmp_path, output_dir, account_a_dir, _ = export_env
    gen1, _pointer1 = _publish_verified_group_snapshot(output_dir, ACCOUNT_A, "3", account_a_dir)
    _gen2, _pointer2 = _publish_verified_group_snapshot(output_dir, ACCOUNT_A, "4", account_a_dir)
    gen1_dir = output_dir / "verified_snapshots" / gen1
    db1_dir = gen1_dir / "databases" / ACCOUNT_A
    contact_db1 = db1_dir / "contact.db"

    # Simulate a pinned older generation whose pointer already moved to gen2 and whose manifest.json is corrupt.
    (gen1_dir / "manifest.json").write_text("{corrupt json", encoding="utf-8")
    with pytest.raises(SnapshotRegistryError, match="manifest.json"):
        chat_contacts._resolve_group_snapshot_time(account_a_dir, db1_dir, gen1, contact_db1)

    # Non-object JSON manifest must also raise explicitly rather than falling back to mtime.
    (gen1_dir / "manifest.json").write_text("[]", encoding="utf-8")
    with pytest.raises(SnapshotRegistryError, match="manifest.json"):
        chat_contacts._resolve_group_snapshot_time(account_a_dir, db1_dir, gen1, contact_db1)

    # End-to-end API route surfaces pinned corrupt manifest as explicit HTTP 409 (never silent mtime fallback).
    with monkeypatch.context() as mp:
        mp.setattr(chat_contacts, "resolve_account_database_dir", lambda _account_dir: db1_dir)
        prev_resp = client.post(
            "/api/chat/contacts/group_members/export/preview",
            json={"account": ACCOUNT_A, "username": GROUP_A},
        )
        assert prev_resp.status_code == 409
        assert "manifest.json" in prev_resp.json()["detail"]

    # Corrupting the current generation's manifest itself also surfaces cleanly as HTTP 409.
    gen2_dir = output_dir / "verified_snapshots" / ("generation-" + "4" * 32)
    (gen2_dir / "manifest.json").write_text("{broken", encoding="utf-8")
    current_err = client.post(
        "/api/chat/contacts/group_members/export/preview",
        json={"account": ACCOUNT_A, "username": GROUP_A},
    )
    assert current_err.status_code == 409
    assert "manifest.json" in current_err.json()["detail"]
