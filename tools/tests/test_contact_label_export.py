"""Tests for Roadmap Item 17: contact label filtering & verified direct-chat export."""
from __future__ import annotations

import asyncio
from contextlib import closing
from hashlib import md5
import json
from pathlib import Path
import sqlite3
import zipfile

from fastapi import FastAPI
import httpx
import pytest

from wechat_decrypt_tool import chat_export_service as exports
from wechat_decrypt_tool.app_lock_access import AppLockAccessMiddleware
from wechat_decrypt_tool.contact_labels import encode_extra_buffer_field30
from wechat_decrypt_tool.routers import chat_export, general

ACCOUNT_A = "wxid_label_account_a"
ACCOUNT_B = "wxid_label_account_b"
BASE_TS = 1_780_100_000


def _encode_varint(value: int) -> bytes:
    out = bytearray()
    while True:
        part = value & 0x7F
        value >>= 7
        if value:
            out.append(part | 0x80)
        else:
            out.append(part)
            return bytes(out)


def _extra_buffer_with_fields(*, gender: int = 1, label_ids: list[int] | None = None) -> bytes:
    # Field 2 (varint gender) + optional field 30 (UTF-8 CSV label IDs).
    buf = _encode_varint((2 << 3) | 0) + _encode_varint(gender)
    if label_ids is not None:
        buf += encode_extra_buffer_field30(label_ids)
    return buf


def _make_msg_table(db: sqlite3.Connection, username: str, text: str) -> None:
    table = "Msg_" + md5(username.encode("utf-8")).hexdigest()
    db.execute(
        f"CREATE TABLE IF NOT EXISTS {table}("
        "local_id INTEGER, server_id INTEGER, local_type INTEGER, sort_seq INTEGER, "
        "real_sender_id INTEGER, create_time INTEGER, message_content TEXT, compress_content BLOB)"
    )
    db.execute(
        f"INSERT INTO {table} VALUES (1, 9000000001, 1, 1, 2, ?, ?, NULL)",
        (BASE_TS + 10, text),
    )


def _seed_account_with_12_label_members(
    output_dir: Path,
    account: str,
    *,
    schema_mode: str = "extra_buffer",
) -> dict[str, object]:
    """Create an isolated account profile with 12 unique members in label 1:
    - 9 eligible direct chats (including 2 with identical display name '张三')
    - 3 ineligible members: 1 group (@chatroom), 1 no chat history, 1 official account (gh_)
    - Plus 1 unrelated valid preselected direct chat outside label 1
    - Plus 1 group containing VIP members (must NEVER be auto-selected)
    - Plus 1 decoy row in stranger and 1 decoy in FMessageTable.label_ids_ (must NEVER be inferred)
    """
    account_dir = output_dir / "databases" / account
    account_dir.mkdir(parents=True, exist_ok=True)
    (account_dir / "account.json").write_text(
        json.dumps({"username": account, "nickname": "Owner"}),
        encoding="utf-8",
    )
    (account_dir / "_source.json").write_text('{"import_mode":"manual_import"}', encoding="utf-8")

    eligible_9 = [
        ("wxid_vip_01", "张三", "张三A"),  # duplicate display name #1
        ("wxid_vip_02", "张三", "张三B"),  # duplicate display name #2
        ("wxid_vip_03", "李四", "LiSi"),
        ("wxid_vip_04", "王五", "WangWu"),
        ("wxid_vip_05", "赵六", "ZhaoLiu"),
        ("wxid_vip_06", "钱七", "QianQi"),
        ("wxid_vip_07", "孙八", "SunBa"),
        ("wxid_vip_08", "周九", "ZhouJiu"),
        ("wxid_vip_09", "吴十", "WuShi"),
    ]
    ineligible_3 = [
        ("vip_labeled_room@chatroom", "VIP群聊", "VIP群聊", "group_chat"),
        ("wxid_vip_no_chat", "无聊天记录好友", "NoChat", "no_chat_history"),
        ("gh_vip_official", "VIP服务号", "VipOfficial", "official_account"),
    ]
    preselected_outside = ("wxid_outside_preselect", "非标签预选好友", "Outside")
    member_group_unlabeled = ("member_shared@chatroom", "含标签成员的群", "SharedGroup")
    stranger_decoy = ("wxid_stranger_decoy", "陌生人干扰", "StrangerDecoy")
    fmsg_decoy = ("wxid_fmsg_decoy", "好友申请干扰", "FMsgDecoy")

    with closing(sqlite3.connect(account_dir / "contact.db")) as db, db:
        db.execute(
            "CREATE TABLE contact_label(label_id_ INTEGER PRIMARY KEY, label_name_ TEXT, sort_order_ INTEGER)"
        )
        db.executemany(
            "INSERT INTO contact_label VALUES (?, ?, ?)",
            [(1, "VIP客户", 1), (2, "空标签", 2)],
        )
        if schema_mode == "extra_buffer":
            # Deliberately allow duplicate username rows (no PRIMARY KEY) to prove dedup BEFORE counting/paging.
            db.execute(
                "CREATE TABLE contact(username TEXT, remark TEXT, nick_name TEXT, alias TEXT, "
                "big_head_url TEXT DEFAULT '', small_head_url TEXT DEFAULT '', extra_buffer BLOB)"
            )
            for uname, remark, nick in eligible_9:
                db.execute(
                    "INSERT INTO contact(username, remark, nick_name, alias, extra_buffer) VALUES (?, ?, ?, '', ?)",
                    (uname, remark, nick, _extra_buffer_with_fields(label_ids=[1])),
                )
            # Duplicate row for wxid_vip_01 must still count as 1 unique member (total = 12, not 13).
            db.execute(
                "INSERT INTO contact(username, remark, nick_name, alias, extra_buffer) VALUES (?, '', 'dup', '', ?)",
                ("wxid_vip_01", _extra_buffer_with_fields(label_ids=[1])),
            )
            for uname, remark, nick, _reason in ineligible_3:
                db.execute(
                    "INSERT INTO contact(username, remark, nick_name, alias, extra_buffer) VALUES (?, ?, ?, '', ?)",
                    (uname, remark, nick, _extra_buffer_with_fields(label_ids=[1])),
                )
            db.execute(
                "INSERT INTO contact(username, remark, nick_name, alias, extra_buffer) VALUES (?, ?, ?, '', ?)",
                (preselected_outside[0], preselected_outside[1], preselected_outside[2], _extra_buffer_with_fields()),
            )
            db.execute(
                "INSERT INTO contact(username, remark, nick_name, alias, extra_buffer) VALUES (?, ?, ?, '', ?)",
                (member_group_unlabeled[0], member_group_unlabeled[1], member_group_unlabeled[2], b""),
            )
            db.execute(
                "INSERT INTO contact(username, remark, nick_name, alias, extra_buffer) VALUES (?, ?, ?, '', ?)",
                (fmsg_decoy[0], fmsg_decoy[1], fmsg_decoy[2], _extra_buffer_with_fields()),
            )
            # stranger table decoy carrying label 1 must NEVER be treated as a label member.
            db.execute(
                "CREATE TABLE stranger(username TEXT, remark TEXT, nick_name TEXT, alias TEXT, "
                "big_head_url TEXT DEFAULT '', small_head_url TEXT DEFAULT '', extra_buffer BLOB)"
            )
            db.execute(
                "INSERT INTO stranger(username, remark, nick_name, alias, extra_buffer) VALUES (?, ?, ?, '', ?)",
                (stranger_decoy[0], stranger_decoy[1], stranger_decoy[2], _extra_buffer_with_fields(label_ids=[1])),
            )
        elif schema_mode == "explicit_column":
            db.execute(
                "CREATE TABLE contact(username TEXT, remark TEXT, nick_name TEXT, alias TEXT, "
                "big_head_url TEXT DEFAULT '', small_head_url TEXT DEFAULT '', label_id_list TEXT)"
            )
            for uname, remark, nick in eligible_9:
                db.execute(
                    "INSERT INTO contact(username, remark, nick_name, alias, label_id_list) VALUES (?, ?, ?, '', ?)",
                    (uname, remark, nick, "1"),
                )
            for uname, remark, nick, _reason in ineligible_3:
                db.execute(
                    "INSERT INTO contact(username, remark, nick_name, alias, label_id_list) VALUES (?, ?, ?, '', ?)",
                    (uname, remark, nick, ",1,"),
                )
            db.execute(
                "INSERT INTO contact(username, remark, nick_name, alias, label_id_list) VALUES (?, ?, ?, '', '')",
                (preselected_outside[0], preselected_outside[1], preselected_outside[2]),
            )
        elif schema_mode == "missing_columns":
            db.execute(
                "CREATE TABLE contact(username TEXT, remark TEXT, nick_name TEXT, alias TEXT, "
                "big_head_url TEXT DEFAULT '', small_head_url TEXT DEFAULT '')"
            )
            db.execute("INSERT INTO contact(username, remark, nick_name, alias) VALUES ('wxid_vip_01', '张三', '张三', '')")
        elif schema_mode == "bad_extra_buffer":
            db.execute(
                "CREATE TABLE contact(username TEXT, remark TEXT, nick_name TEXT, alias TEXT, "
                "big_head_url TEXT DEFAULT '', small_head_url TEXT DEFAULT '', extra_buffer BLOB)"
            )
            # Wire type 7 is invalid protobuf -> unsupported_schema (422)
            db.execute(
                "INSERT INTO contact(username, remark, nick_name, alias, extra_buffer) VALUES ('wxid_vip_01', '张三', '张三', '', ?)",
                (b"\x0f\xff\xff",),
            )
        elif schema_mode == "bad_field30_text":
            db.execute(
                "CREATE TABLE contact(username TEXT, remark TEXT, nick_name TEXT, alias TEXT, "
                "big_head_url TEXT DEFAULT '', small_head_url TEXT DEFAULT '', extra_buffer BLOB)"
            )
            tag = _encode_varint((30 << 3) | 2)
            payload = b"not-an-integer-label"
            bad_buf = tag + _encode_varint(len(payload)) + payload
            db.execute(
                "INSERT INTO contact(username, remark, nick_name, alias, extra_buffer) VALUES ('wxid_vip_01', '张三', '张三', '', ?)",
                (bad_buf,),
            )

    # Seed FMessageTable with label_ids_='1' to prove it is NEVER inferred as current label membership.
    with closing(sqlite3.connect(account_dir / "general.db")) as db, db:
        db.execute(
            "CREATE TABLE FMessageTable(user_name_ TEXT, label_ids_ TEXT, remark_ TEXT)"
        )
        db.execute("INSERT INTO FMessageTable VALUES (?, '1', '申请带标签')", (fmsg_decoy[0],))

    with closing(sqlite3.connect(account_dir / "session.db")) as db, db:
        db.execute(
            "CREATE TABLE SessionTable(username TEXT PRIMARY KEY, is_hidden INTEGER, sort_timestamp INTEGER, last_timestamp INTEGER)"
        )
        ts = BASE_TS + 100
        for uname, _r, _n in eligible_9:
            db.execute("INSERT INTO SessionTable VALUES (?, 0, ?, ?)", (uname, ts, ts))
            ts -= 1
        # Official account & labeled group & member group & preselected outside chat exist in sessions,
        # while wxid_vip_no_chat intentionally has NO session and NO message table.
        for uname in (
            "vip_labeled_room@chatroom",
            "gh_vip_official",
            preselected_outside[0],
            member_group_unlabeled[0],
            stranger_decoy[0],
            fmsg_decoy[0],
        ):
            db.execute("INSERT INTO SessionTable VALUES (?, 0, ?, ?)", (uname, ts, ts))
            ts -= 1

    with closing(sqlite3.connect(account_dir / "message_0.db")) as db, db:
        db.execute("CREATE TABLE Name2Id(user_name TEXT)")
        for uname, _r, _n in eligible_9:
            db.execute("INSERT INTO Name2Id VALUES (?)", (uname,))
            _make_msg_table(db, uname, f"hello from {uname}")
        for uname in (
            "vip_labeled_room@chatroom",
            "gh_vip_official",
            preselected_outside[0],
            member_group_unlabeled[0],
            stranger_decoy[0],
            fmsg_decoy[0],
        ):
            db.execute("INSERT INTO Name2Id VALUES (?)", (uname,))
            _make_msg_table(db, uname, f"hello from {uname}")

    return {
        "account_dir": account_dir,
        "eligible_9": [u for u, _, _ in eligible_9],
        "ineligible_3": {u: reason for u, _, _, reason in ineligible_3},
        "preselected_outside": preselected_outside[0],
        "member_group": member_group_unlabeled[0],
        "stranger_decoy": stranger_decoy[0],
        "fmsg_decoy": fmsg_decoy[0],
    }


def _make_app(manager: exports.ChatExportManager, monkeypatch: pytest.MonkeyPatch) -> FastAPI:
    monkeypatch.setattr(chat_export, "CHAT_EXPORT_MANAGER", manager)
    app = FastAPI()
    app.add_middleware(AppLockAccessMiddleware)
    app.include_router(general.router)
    app.include_router(chat_export.router)
    return app


def _http_client(app: FastAPI, ip: str = "127.0.0.1") -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=app, client=(ip, 5310))
    return httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:6310")


@pytest.fixture
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    data_dir = tmp_path / "profile"
    output_dir = data_dir / "output"
    monkeypatch.setenv("WECHAT_TOOL_DATA_DIR", str(data_dir))
    monkeypatch.setenv("WECHAT_TOOL_OUTPUT_DIR", str(output_dir))
    return output_dir


def test_label_12_members_3_ineligible_2_unchecked_exact_7_in_preview_request_job_and_output(
    isolated_env: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fixture = _seed_account_with_12_label_members(isolated_env, ACCOUNT_A, schema_mode="extra_buffer")
    manager = exports.ChatExportManager()
    app = _make_app(manager, monkeypatch)
    archive_dir = tmp_path / "out-zip"
    archive_dir.mkdir()

    async def exercise():
        async with _http_client(app) as client:
            # Paginate with limit=5 across 3 pages to verify dedup-before-count/page and version stability.
            all_members = []
            versions = set()
            offset = 0
            while True:
                resp = await client.get(
                    "/api/general/contact-labels/1/members",
                    params={"account": ACCOUNT_A, "include_hidden": True, "include_official": False, "limit": 5, "offset": offset},
                )
                assert resp.status_code == 200, resp.text
                body = resp.json()
                assert body["membershipStatus"] == "ok"
                assert body["totalMembers"] == 12
                assert body["eligibleTotal"] == 9
                assert body["excludedTotal"] == 3
                assert body["snapshotGeneration"]
                versions.add(body["labelPreviewVersion"])
                all_members.extend(body["members"])
                if not body["hasMore"]:
                    break
                offset += len(body["members"])

            assert len(versions) == 1
            preview_version = next(iter(versions))
            member_usernames = [m["username"] for m in all_members]
            assert len(member_usernames) == 12
            assert len(set(member_usernames)) == 12
            # Decoys from stranger / FMessageTable / unlabeled group MUST NOT appear.
            assert fixture["stranger_decoy"] not in member_usernames
            assert fixture["fmsg_decoy"] not in member_usernames
            assert fixture["member_group"] not in member_usernames

            # Duplicate display name '张三' kept distinct by stable username.
            dup_zhangsan = [m for m in all_members if m["displayName"] == "张三"]
            assert {m["username"] for m in dup_zhangsan} == {"wxid_vip_01", "wxid_vip_02"}

            # Verify per-member exclusion reasons for all 3 ineligible members.
            excluded_reasons = {m["username"]: m["excludeReason"] for m in all_members if not m["eligible"]}
            assert excluded_reasons == fixture["ineligible_3"]

            eligible_ids = [m["username"] for m in all_members if m["eligible"]]
            assert set(eligible_ids) == set(fixture["eligible_9"])
            # User unchecks 2 eligible members -> exact 7 IDs remain.
            confirmed_7 = eligible_ids[:7]
            assert len(confirmed_7) == 7

            # Replace mode rejects unrelated preselected chat if smuggled in.
            bad_replace = await client.post(
                "/api/chat/exports",
                json={
                    "account": ACCOUNT_A,
                    "scope": "selected",
                    "usernames": [*confirmed_7, fixture["preselected_outside"]],
                    "format": "json",
                    "include_hidden": True,
                    "include_official": False,
                    "include_media": False,
                    "media_kinds": [],
                    "message_types": ["text"],
                    "output_dir": str(archive_dir),
                    "label_id": "1",
                    "label_preview_version": preview_version,
                    "label_selection_mode": "replace",
                    "label_preview_complete": True,
                },
            )
            assert bad_replace.status_code == 409
            assert bad_replace.json()["detail"]["code"] == "label_selection_mismatch"

            # Valid replace submission with exact 7 confirmed IDs.
            created = await client.post(
                "/api/chat/exports",
                json={
                    "account": ACCOUNT_A,
                    "scope": "selected",
                    "usernames": confirmed_7,
                    "format": "json",
                    "include_hidden": True,
                    "include_official": False,
                    "include_media": False,
                    "media_kinds": [],
                    "message_types": ["text"],
                    "output_dir": str(archive_dir),
                    "label_id": "1",
                    "label_preview_version": preview_version,
                    "label_selection_mode": "replace",
                    "label_preview_complete": True,
                },
            )
            assert created.status_code == 200, created.text
            job_dict = created.json()["job"]
            export_id = job_dict["exportId"]
            assert job_dict["options"]["usernames"] == confirmed_7

            # Wait for job completion and inspect exported ZIP output.
            for _ in range(100):
                job = manager.get_job(export_id)
                assert job is not None
                if job.status in {"done", "error", "cancelled"}:
                    break
                await asyncio.sleep(0.05)
            assert job.status == "done", job.error
            assert job.zip_path is not None and job.zip_path.is_file()
            with zipfile.ZipFile(job.zip_path, "r") as zf:
                manifest = json.loads(zf.read("manifest.json"))
                assert manifest["stats"]["conversations"] == 7
                exported_usernames = set()
                for name in zf.namelist():
                    if name.startswith("conversations/") and name.endswith("/messages.json"):
                        conv_doc = json.loads(zf.read(name))
                        exported_usernames.add(conv_doc["conversation"]["username"])
                assert exported_usernames == set(confirmed_7)

            # Add mode allows preselected valid chat from the same account alongside label matches.
            add_ok = await client.post(
                "/api/chat/exports",
                json={
                    "account": ACCOUNT_A,
                    "scope": "selected",
                    "usernames": [*confirmed_7, fixture["preselected_outside"]],
                    "format": "json",
                    "include_hidden": True,
                    "include_official": False,
                    "include_media": False,
                    "media_kinds": [],
                    "message_types": ["text"],
                    "output_dir": str(archive_dir),
                    "label_id": "1",
                    "label_preview_version": preview_version,
                    "label_selection_mode": "add",
                    "label_preview_complete": True,
                },
            )
            assert add_ok.status_code == 200, add_ok.text
            assert set(add_ok.json()["job"]["options"]["usernames"]) == {
                *confirmed_7,
                fixture["preselected_outside"],
            }

    asyncio.run(exercise())


def test_cross_account_stale_preview_failed_page_and_empty_selection_rejected(
    isolated_env: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fixture_a = _seed_account_with_12_label_members(isolated_env, ACCOUNT_A, schema_mode="explicit_column")
    _seed_account_with_12_label_members(isolated_env, ACCOUNT_B, schema_mode="explicit_column")
    # Add a contact exclusive to account B.
    acct_b_dir = isolated_env / "databases" / ACCOUNT_B
    with closing(sqlite3.connect(acct_b_dir / "contact.db")) as db, db:
        db.execute(
            "INSERT INTO contact(username, remark, nick_name, alias, label_id_list) VALUES ('wxid_only_in_b', 'B专属', 'BOnly', '', '1')"
        )
    with closing(sqlite3.connect(acct_b_dir / "session.db")) as db, db:
        db.execute("INSERT INTO SessionTable VALUES ('wxid_only_in_b', 0, ?, ?)", (BASE_TS + 200, BASE_TS + 200))

    manager = exports.ChatExportManager()
    app = _make_app(manager, monkeypatch)

    async def exercise():
        async with _http_client(app) as client:
            preview = await client.get(
                "/api/general/contact-labels/1/members",
                params={"account": ACCOUNT_A, "include_hidden": True, "include_official": False},
            )
            assert preview.status_code == 200, preview.text
            version = preview.json()["labelPreviewVersion"]
            valid_ids = [m["username"] for m in preview.json()["eligibleTargets"]]
            assert len(valid_ids) == 9

            # 1. Cross-account ID rejected in both add and replace modes (and plain selected scope).
            for mode in ("replace", "add"):
                foreign = await client.post(
                    "/api/chat/exports",
                    json={
                        "account": ACCOUNT_A,
                        "scope": "selected",
                        "usernames": [valid_ids[0], "wxid_only_in_b"],
                        "include_hidden": True,
                        "include_official": False,
                        "label_id": "1",
                        "label_preview_version": version,
                        "label_selection_mode": mode,
                    },
                )
                assert foreign.status_code == 409, foreign.text

            plain_foreign = await client.post(
                "/api/chat/exports",
                json={"account": ACCOUNT_A, "scope": "selected", "usernames": ["wxid_only_in_b"]},
            )
            assert plain_foreign.status_code == 409
            assert plain_foreign.json()["detail"]["code"] == "export_selection_invalid_targets"

            # 2. Failed/incomplete page rejected before create_job.
            incomplete = await client.post(
                "/api/chat/exports",
                json={
                    "account": ACCOUNT_A,
                    "scope": "selected",
                    "usernames": [valid_ids[0]],
                    "include_hidden": True,
                    "include_official": False,
                    "label_id": "1",
                    "label_preview_version": version,
                    "label_preview_complete": False,
                },
            )
            assert incomplete.status_code == 409
            assert incomplete.json()["detail"]["code"] == "label_preview_incomplete"

            # 3. Empty selection blocked with 400 (NEVER widened to all).
            empty_sel = await client.post(
                "/api/chat/exports",
                json={
                    "account": ACCOUNT_A,
                    "scope": "selected",
                    "usernames": [],
                    "label_id": "1",
                    "label_preview_version": version,
                },
            )
            assert empty_sel.status_code == 400
            assert empty_sel.json()["detail"]["code"] == "empty_export_selection"

            # 4. Label scope cannot widen to 'all'.
            widened = await client.post(
                "/api/chat/exports",
                json={
                    "account": ACCOUNT_A,
                    "scope": "all",
                    "usernames": [valid_ids[0]],
                    "label_id": "1",
                    "label_preview_version": version,
                },
            )
            assert widened.status_code == 400
            assert widened.json()["detail"]["code"] == "label_export_requires_selected_scope"

            # 5. Mutating label membership invalidates stale label_preview_version -> 409.
            with closing(sqlite3.connect(fixture_a["account_dir"] / "contact.db")) as db, db:
                db.execute("UPDATE contact SET label_id_list = '' WHERE username = ?", (valid_ids[0],))
            stale = await client.post(
                "/api/chat/exports",
                json={
                    "account": ACCOUNT_A,
                    "scope": "selected",
                    "usernames": [valid_ids[1]],
                    "include_hidden": True,
                    "include_official": False,
                    "label_id": "1",
                    "label_preview_version": version,
                },
            )
            assert stale.status_code == 409
            assert stale.json()["detail"]["code"] == "label_preview_stale"
            assert manager.list_jobs(account=ACCOUNT_A) == []

    asyncio.run(exercise())


def test_empty_label_vs_unsupported_schema_vs_read_failed_and_local_only(
    isolated_env: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed_account_with_12_label_members(isolated_env, "wxid_valid", schema_mode="extra_buffer")
    _seed_account_with_12_label_members(isolated_env, "wxid_missing_cols", schema_mode="missing_columns")
    _seed_account_with_12_label_members(isolated_env, "wxid_bad_proto", schema_mode="bad_extra_buffer")
    _seed_account_with_12_label_members(isolated_env, "wxid_bad_f30", schema_mode="bad_field30_text")

    _seed_account_with_12_label_members(isolated_env, "wxid_corrupt_db", schema_mode="extra_buffer")
    corrupt_dir = isolated_env / "databases" / "wxid_corrupt_db"
    (corrupt_dir / "contact.db").write_bytes(b"definitely-not-a-sqlite-database!!")

    manager = exports.ChatExportManager()
    app = _make_app(manager, monkeypatch)

    async def exercise():
        async with _http_client(app) as local, _http_client(app, ip="192.0.2.88") as remote:
            # 1. Valid schema, 0 members -> 200 with membershipStatus='empty_label'.
            empty_resp = await local.get(
                "/api/general/contact-labels/2/members",
                params={"account": "wxid_valid"},
            )
            assert empty_resp.status_code == 200, empty_resp.text
            assert empty_resp.json()["membershipStatus"] == "empty_label"
            assert empty_resp.json()["totalMembers"] == 0
            assert empty_resp.json()["eligibleTotal"] == 0

            # 2. Unsupported schemas -> 422 with structured code='unsupported_schema'.
            for acct in ("wxid_missing_cols", "wxid_bad_proto", "wxid_bad_f30"):
                resp = await local.get(
                    "/api/general/contact-labels/1/members",
                    params={"account": acct},
                )
                assert resp.status_code == 422, f"{acct}: {resp.status_code} {resp.text}"
                assert resp.json()["detail"]["code"] == "unsupported_schema"

            # 3. Corrupt contact.db -> 500 with structured code='read_failed'.
            corrupt_resp = await local.get(
                "/api/general/contact-labels/1/members",
                params={"account": "wxid_corrupt_db"},
            )
            assert corrupt_resp.status_code == 500, corrupt_resp.text
            assert corrupt_resp.json()["detail"]["code"] == "read_failed"

            # 4. local_only enforced -> remote IP gets 403.
            remote_resp = await remote.get(
                "/api/general/contact-labels/1/members",
                params={"account": "wxid_valid"},
            )
            assert remote_resp.status_code == 403

    asyncio.run(exercise())


def test_contact_label_members_reads_readonly_snapshot_db(
    isolated_env: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify contact.db is opened strictly read-only via open_sqlite_readonly."""
    import os
    import stat

    fixture = _seed_account_with_12_label_members(isolated_env, "wxid_ro_snap", schema_mode="extra_buffer")
    db_path = fixture["account_dir"] / "contact.db"
    # Mark contact.db read-only (as sealed published snapshots are).
    os.chmod(db_path, stat.S_IREAD)
    manager = exports.ChatExportManager()
    app = _make_app(manager, monkeypatch)

    try:
        async def exercise():
            async with _http_client(app) as local:
                resp = await local.get(
                    "/api/general/contact-labels/1/members",
                    params={"account": "wxid_ro_snap"},
                )
                assert resp.status_code == 200, resp.text
                assert resp.json()["totalMembers"] == 12

        asyncio.run(exercise())
    finally:
        os.chmod(db_path, stat.S_IREAD | stat.S_IWRITE)
