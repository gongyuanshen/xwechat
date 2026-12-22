"""Tests for Item 16: per-account local reusable chat sets."""
from __future__ import annotations

import asyncio
from contextlib import closing
import hashlib
import json
import sqlite3
import time

from fastapi.testclient import TestClient
import pytest

from wechat_decrypt_tool import application_accounts
from wechat_decrypt_tool.ai import chat_sets, model_access
from wechat_decrypt_tool.ai.agent_service import AgentService
from wechat_decrypt_tool.ai.model_selection import SelectedModel
from wechat_decrypt_tool.ai.providers import ModelService
from wechat_decrypt_tool.ai.service import AIService
from wechat_decrypt_tool.ai.storage import AIStore
from wechat_decrypt_tool.api import app
from wechat_decrypt_tool.routers import ai as ai_router
from wechat_decrypt_tool.routers import ai_agent as ai_agent_router

ACCOUNT_A = "wxid_chat_set_alpha"
ACCOUNT_B = "wxid_chat_set_beta"
GROUP_1 = "10001@chatroom"
GROUP_2 = "10002@chatroom"
FRIEND_1 = "wxid_friend_lin"
FRIEND_2 = "wxid_friend_chen"
BASE_URL = "/api/ai/chat-sets"


def _create_synthetic_account(output_dir, account: str, contacts: list[tuple[str, str]]) -> dict[str, str]:
    account_dir = output_dir / "databases" / account
    account_dir.mkdir(parents=True, exist_ok=True)
    (account_dir / "account.json").write_text(
        json.dumps({"username": account, "nickname": f"Self {account}"}),
        encoding="utf-8",
    )
    (account_dir / "_source.json").write_text('{"import_mode":"manual_import"}', encoding="utf-8")
    with closing(sqlite3.connect(account_dir / "session.db")) as db, db:
        db.execute(
            "CREATE TABLE SessionTable(username TEXT PRIMARY KEY, is_hidden INTEGER, "
            "sort_timestamp INTEGER, last_timestamp INTEGER)"
        )
        db.executemany(
            "INSERT INTO SessionTable VALUES (?, 0, ?, ?)",
            [(username, 1_780_000_000 + idx, 1_780_000_000 + idx) for idx, (username, _) in enumerate(contacts)],
        )
    with closing(sqlite3.connect(account_dir / "contact.db")) as db, db:
        db.execute(
            "CREATE TABLE contact(username TEXT PRIMARY KEY, remark TEXT, nick_name TEXT, alias TEXT, "
            "big_head_url TEXT, small_head_url TEXT)"
        )
        db.executemany(
            "INSERT INTO contact VALUES (?, '', ?, '', '', '')",
            [(account, f"Self {account}"), *contacts],
        )
    return {
        "session.db": hashlib.sha256((account_dir / "session.db").read_bytes()).hexdigest(),
        "contact.db": hashlib.sha256((account_dir / "contact.db").read_bytes()).hexdigest(),
    }


class _SyntheticAgentDirectory:
    def __init__(self, directories: dict[str, list[dict[str, str]]]):
        self._directories = directories

    async def conversations(self, account: str):
        return list(self._directories.get(account, []))


@pytest.fixture
def env(tmp_path, monkeypatch):
    data_dir = tmp_path / "profile"
    output_dir = data_dir / "output"
    monkeypatch.setenv("WECHAT_TOOL_DATA_DIR", str(data_dir))
    monkeypatch.setenv("WECHAT_TOOL_OUTPUT_DIR", str(output_dir))

    hashes_a = _create_synthetic_account(
        output_dir,
        ACCOUNT_A,
        [(GROUP_1, "项目一群"), (GROUP_2, "项目二群"), (FRIEND_1, "小林"), (FRIEND_2, "小陈")],
    )
    hashes_b = _create_synthetic_account(
        output_dir,
        ACCOUNT_B,
        [("20001@chatroom", "B群"), ("wxid_b_peer", "B好友")],
    )

    def _synthetic_reader(account, username, start, end, count, checkpoint=None):
        return {
            "username": username,
            "name": username,
            "messages": [],
            "source": "decrypted",
            "warning": "",
        }

    store = AIStore(output_dir / "ai")
    models = ModelService(store)
    ai_service = AIService(store=store, models=models, reader=_synthetic_reader)
    agent_service = AgentService(
        ai_service,
        tools=_SyntheticAgentDirectory(
            {
                ACCOUNT_A: [
                    {"username": GROUP_1, "name": "项目一群"},
                    {"username": GROUP_2, "name": "项目二群"},
                    {"username": FRIEND_1, "name": "小林"},
                    {"username": FRIEND_2, "name": "小陈"},
                ],
                ACCOUNT_B: [
                    {"username": "20001@chatroom", "name": "B群"},
                    {"username": "wxid_b_peer", "name": "B好友"},
                ],
            }
        ),
    )
    monkeypatch.setattr(ai_router, "get_ai_service", lambda: ai_service)
    monkeypatch.setattr(ai_agent_router, "get_agent_service", lambda: agent_service)
    monkeypatch.setattr(application_accounts, "get_ai_service", lambda: ai_service)

    client = TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 8123))
    return {
        "client": client,
        "store": store,
        "ai": ai_service,
        "agent": agent_service,
        "output_dir": output_dir,
        "hashes_a": hashes_a,
        "hashes_b": hashes_b,
    }


def test_crud_deduplication_mixed_groups_and_private_chats_without_modifying_wechat_dbs(env):
    client = env["client"]
    store = env["store"]

    assert client.get(BASE_URL, params={"account": ACCOUNT_A}).json() == []

    created_resp = client.post(
        BASE_URL,
        json={
            "account": ACCOUNT_A,
            "name": "  核心项目组  ",
            "usernames": [GROUP_1, FRIEND_1, GROUP_1, GROUP_2, FRIEND_1],
        },
    )
    assert created_resp.status_code == 200, created_resp.text
    created = created_resp.json()
    assert created["account"] == ACCOUNT_A
    assert created["name"] == "核心项目组"
    assert created["usernames"] == [GROUP_1, FRIEND_1, GROUP_2]
    assert created["revision"] == 1
    assert isinstance(created["updated"], (int, float)) and created["updated"] > 0
    assert created["id"]

    # Stored directly in AIStore with kind='chat_set' and account column matching owner.
    with store.connection() as db:
        row = db.execute(
            "SELECT kind, id, account FROM records WHERE kind='chat_set' AND id=?",
            (created["id"],),
        ).fetchone()
    assert row is not None and row["account"] == ACCOUNT_A

    listed = client.get(BASE_URL, params={"account": ACCOUNT_A}).json()
    assert listed == [created]

    # Rename only -> increments revision, preserves members.
    renamed_resp = client.put(
        f"{BASE_URL}/{created['id']}",
        json={"account": ACCOUNT_A, "name": "交付重点组", "revision": 1},
    )
    assert renamed_resp.status_code == 200, renamed_resp.text
    renamed = renamed_resp.json()
    assert renamed["name"] == "交付重点组"
    assert renamed["usernames"] == [GROUP_1, FRIEND_1, GROUP_2]
    assert renamed["revision"] == 2

    # Stale revision is rejected explicitly with 409.
    stale_resp = client.put(
        f"{BASE_URL}/{created['id']}",
        json={"account": ACCOUNT_A, "name": "过期改名", "revision": 1},
    )
    assert stale_resp.status_code == 409

    # Update members with deduplication -> increments revision, preserves name.
    updated_resp = client.put(
        f"{BASE_URL}/{created['id']}",
        json={
            "account": ACCOUNT_A,
            "usernames": [GROUP_1, FRIEND_2, GROUP_1],
            "revision": 2,
        },
    )
    assert updated_resp.status_code == 200, updated_resp.text
    updated = updated_resp.json()
    assert updated["name"] == "交付重点组"
    assert updated["usernames"] == [GROUP_1, FRIEND_2]
    assert updated["revision"] == 3

    # Delete set.
    deleted_resp = client.delete(f"{BASE_URL}/{created['id']}", params={"account": ACCOUNT_A})
    assert deleted_resp.status_code == 200
    assert deleted_resp.json()["deleted"] is True
    assert client.get(BASE_URL, params={"account": ACCOUNT_A}).json() == []
    assert client.delete(f"{BASE_URL}/{created['id']}", params={"account": ACCOUNT_A}).status_code == 404

    # Source WeChat DBs remain byte-for-byte untouched (never creates or edits WeChat groups).
    acc_a_dir = env["output_dir"] / "databases" / ACCOUNT_A
    assert hashlib.sha256((acc_a_dir / "session.db").read_bytes()).hexdigest() == env["hashes_a"]["session.db"]
    assert hashlib.sha256((acc_a_dir / "contact.db").read_bytes()).hexdigest() == env["hashes_a"]["contact.db"]


def test_strict_cross_account_isolation_and_local_only_access(env):
    client = env["client"]

    # Non-local request is rejected by local_only dependency.
    remote = TestClient(app, base_url="http://127.0.0.1", client=("192.0.2.5", 8123))
    assert remote.get(BASE_URL, params={"account": ACCOUNT_A}).status_code == 403
    assert (
        remote.post(
            BASE_URL,
            json={"account": ACCOUNT_A, "name": "远程尝试", "usernames": [GROUP_1]},
        ).status_code
        == 403
    )

    set_a = client.post(
        BASE_URL,
        json={"account": ACCOUNT_A, "name": "A 专属组合", "usernames": [GROUP_1, GROUP_2, FRIEND_1]},
    ).json()

    # Account B cannot see, update, or delete Account A's set.
    assert client.get(BASE_URL, params={"account": ACCOUNT_B}).json() == []
    assert (
        client.put(
            f"{BASE_URL}/{set_a['id']}",
            json={"account": ACCOUNT_B, "name": "跨号篡改"},
        ).status_code
        == 404
    )
    assert client.delete(f"{BASE_URL}/{set_a['id']}", params={"account": ACCOUNT_B}).status_code == 404

    # Account A's set remains intact.
    assert client.get(BASE_URL, params={"account": ACCOUNT_A}).json() == [set_a]

    # Blank or whitespace account must never fall back to first account.
    assert client.get(BASE_URL, params={"account": ""}).status_code == 422
    assert client.get(BASE_URL, params={"account": "   "}).status_code == 422
    assert client.delete(f"{BASE_URL}/{set_a['id']}", params={"account": ""}).status_code == 422
    assert client.get(BASE_URL, params={"account": f"../{ACCOUNT_A}"}).status_code in (400, 422)


def test_validation_errors_on_create_and_update(env):
    client = env["client"]

    # Max length 48 is accepted; 49 is rejected.
    ok_48 = client.post(
        BASE_URL,
        json={"account": ACCOUNT_A, "name": "名" * 48, "usernames": [GROUP_1]},
    )
    assert ok_48.status_code == 200
    set_id = ok_48.json()["id"]

    invalid_creates = [
        {"account": ACCOUNT_A, "name": "", "usernames": [GROUP_1]},
        {"account": ACCOUNT_A, "name": "   ", "usernames": [GROUP_1]},
        {"account": ACCOUNT_A, "name": "超" * 49, "usernames": [GROUP_1]},
        {"account": ACCOUNT_A, "name": "换行\n名称", "usernames": [GROUP_1]},
        {"account": ACCOUNT_A, "name": "空成员", "usernames": []},
        {"account": ACCOUNT_A, "name": "空白ID", "usernames": ["   "]},
        {"account": ACCOUNT_A, "name": "含空格ID", "usernames": ["wxid bad"]},
        {"account": ACCOUNT_A, "name": "路径穿越ID", "usernames": ["../secret"]},
        {"account": ACCOUNT_A, "name": "裸群后缀", "usernames": ["@chatroom"]},
        {"account": ACCOUNT_A, "name": "非字符串ID", "usernames": [123]},
        {"account": ACCOUNT_A, "name": "多余字段", "usernames": [GROUP_1], "extra": True},
        {"account": "", "name": "无账号", "usernames": [GROUP_1]},
    ]
    for payload in invalid_creates:
        resp = client.post(BASE_URL, json=payload)
        assert resp.status_code == 422, f"Expected 422 for {payload}, got {resp.status_code}"

    # Update with neither name nor usernames, or empty usernames, or blank name -> 422.
    for payload in (
        {"account": ACCOUNT_A},
        {"account": ACCOUNT_A, "name": "   "},
        {"account": ACCOUNT_A, "name": "x" * 49},
        {"account": ACCOUNT_A, "usernames": []},
        {"account": ACCOUNT_A, "usernames": ["@chatroom"]},
        {"account": ACCOUNT_A, "name": "有效", "revision": 0},
        {"account": ACCOUNT_A, "name": "有效", "unknown": 1},
    ):
        resp = client.put(f"{BASE_URL}/{set_id}", json=payload)
        assert resp.status_code == 422, f"Expected 422 for PUT {payload}, got {resp.status_code}"


@pytest.mark.parametrize(
    "corrupt_body",
    [
        "[]",
        json.dumps({"id": "bad1", "account": ACCOUNT_A, "name": "缺成员"}),
        json.dumps(
            {
                "id": "bad1",
                "account": ACCOUNT_A,
                "name": "空成员",
                "usernames": [],
                "revision": 1,
                "updated": 100.0,
            }
        ),
        json.dumps(
            {
                "id": "bad1",
                "account": ACCOUNT_A,
                "name": "重复成员",
                "usernames": [GROUP_1, GROUP_1],
                "revision": 1,
                "updated": 100.0,
            }
        ),
        json.dumps(
            {
                "id": "bad1",
                "account": ACCOUNT_B,
                "name": "账号不匹配",
                "usernames": [GROUP_1],
                "revision": 1,
                "updated": 100.0,
            }
        ),
        json.dumps(
            {
                "id": "bad1",
                "account": ACCOUNT_A,
                "name": "版本损坏",
                "usernames": [GROUP_1],
                "revision": 0,
                "updated": 100.0,
            }
        ),
    ],
)
def test_corrupt_stored_records_fail_explicitly_without_silent_empty_fallback(env, corrupt_body):
    client = env["client"]
    store = env["store"]

    # Insert one healthy record on Account A and one on Account B.
    healthy_a = client.post(
        BASE_URL,
        json={"account": ACCOUNT_A, "name": "正常组合A", "usernames": [GROUP_1]},
    ).json()
    healthy_b = client.post(
        BASE_URL,
        json={"account": ACCOUNT_B, "name": "正常组合B", "usernames": ["wxid_b_peer"]},
    ).json()

    # Inject corrupt record into Account A's AIStore rows.
    with store.connection() as db:
        db.execute(
            "INSERT INTO records(kind, id, account, body, updated) VALUES(?,?,?,?,?)",
            (chat_sets.KIND, "bad1", ACCOUNT_A, corrupt_body, time.time()),
        )

    # Reading Account A MUST fail explicitly with 500 (never silently return [] or skip bad row).
    list_resp = client.get(BASE_URL, params={"account": ACCOUNT_A})
    assert list_resp.status_code == 500
    assert "本地会话组合存储数据已损坏" in list_resp.json()["detail"]

    # Updating or deleting the corrupt record also fails explicitly.
    assert (
        client.put(
            f"{BASE_URL}/bad1",
            json={"account": ACCOUNT_A, "name": "覆盖损坏"},
        ).status_code
        == 500
    )
    assert client.delete(f"{BASE_URL}/bad1", params={"account": ACCOUNT_A}).status_code == 500

    # Account B remains completely unaffected.
    assert client.get(BASE_URL, params={"account": ACCOUNT_B}).json() == [healthy_b]
    # Account A's healthy record is still stored intact in SQLite.
    assert chat_sets.get_chat_set(store, ACCOUNT_A, healthy_a["id"]) == healthy_a


def test_corrupt_malformed_json_and_nan_rejected_by_decoder():
    for raw in ("{not-valid-json", '{"id":"x","account":"a","name":"n","usernames":["u"],"revision":1,"updated":NaN}'):
        with pytest.raises(chat_sets.ChatSetCorruptError, match="本地会话组合存储数据已损坏"):
            chat_sets._decode_row({"id": "x", "account": "a", "body": raw}, "a")


def test_editing_or_deleting_chat_set_never_alters_existing_tasks_rules_threads_or_permissions(env):
    client = env["client"]
    store = env["store"]
    ai = env["ai"]
    agent = env["agent"]

    # Configure a synthetic local model profile, routing, and consent grants.
    profile = store.put(
        "profile",
        {
            "name": "本地测试模型",
            "provider": "custom",
            "protocol": "openai",
            "base_url": "http://127.0.0.1:8911/v1",
            "api_key": "fixture-key",
            "revision": 1,
            "model": "fixture-text",
            "saved_models": [],
            "vision": False,
            "context_window": 32768,
        },
        id="prof1",
    )
    from wechat_decrypt_tool.ai import model_switch
    from wechat_decrypt_tool.ai.model_selection import settings_view

    selected = SelectedModel(profile_id="prof1", model_id="fixture-text", revision=1)
    proposal = model_switch.Change(version=settings_view(ai.models)["version"], bindings={"default": selected})
    preview = model_switch.switch(ai.models, proposal, preview=True)
    model_switch.switch(ai.models, proposal.model_copy(update={"proof": preview["proof"]}), preview=False)

    consent_summary = model_access.consent(
        store, ACCOUNT_A, "summary", profile, model_access.recipient(profile)
    )
    consent_schedule = model_access.consent(
        store, ACCOUNT_A, "schedule", profile, model_access.recipient(profile)
    )
    stored_consent_summary = store.get("model_consent", consent_summary["id"])
    stored_consent_schedule = store.get("model_consent", consent_schedule["id"])

    # Save a chat set with 2 groups + 1 friend.
    original_members = [GROUP_1, GROUP_2, FRIEND_1]
    saved_set = client.post(
        BASE_URL,
        json={"account": ACCOUNT_A, "name": "工作组合", "usernames": original_members},
    ).json()
    assert saved_set["usernames"] == original_members

    # Create a batch summary task, a batch rule, and a standalone Agent thread using frozen explicit IDs.
    task = ai.create_task(
        {
            "account": ACCOUNT_A,
            "conversations": list(saved_set["usernames"]),
            "media": False,
            "routing_version": settings_view(ai.models)["version"],
        }
    )
    rule = asyncio.run(
        ai.save_rule(
            {
                "account": ACCOUNT_A,
                "conversations": list(saved_set["usernames"]),
                "name": "项目每日汇总",
                "media": False,
                "enabled": True,
                "range": {"mode": "since"},
                "trigger": "interval",
                "routing_version": settings_view(ai.models)["version"],
            }
        )
    )
    thread = asyncio.run(
        agent.create_thread(
            ACCOUNT_A,
            "",
            title="组合问答",
            origin="agent",
            chat_scope=list(saved_set["usernames"]),
        )
    )
    # Also store an unrelated auto-reply scope record in the same store to confirm zero side effects.
    auto_reply_scope = store.put(
        "auto_reply_config",
        {"account": ACCOUNT_A, "enabled": False, "usernames": [FRIEND_1]},
        id=f"ar:{ACCOUNT_A}",
        account=ACCOUNT_A,
    )

    # Now edit the saved set: remove GROUP_2, add FRIEND_2, and rename it.
    edited = client.put(
        f"{BASE_URL}/{saved_set['id']}",
        json={
            "account": ACCOUNT_A,
            "name": "精简工作组合",
            "usernames": [GROUP_1, FRIEND_1, FRIEND_2],
            "revision": saved_set["revision"],
        },
    ).json()
    assert edited["usernames"] == [GROUP_1, FRIEND_1, FRIEND_2]

    # Existing task, rule, thread, model consents, and auto-reply scope remain completely frozen.
    assert store.get("task", task["id"])["conversations"] == original_members
    assert store.get("rule", rule["id"])["conversations"] == original_members
    assert store.get("agent_thread", thread["id"])["chat_scope"] == original_members
    assert store.get("model_consent", consent_summary["id"]) == stored_consent_summary
    assert store.get("model_consent", consent_schedule["id"]) == stored_consent_schedule
    assert store.get("auto_reply_config", auto_reply_scope["id"])["usernames"] == [FRIEND_1]

    # Now delete the saved set completely.
    assert client.delete(f"{BASE_URL}/{saved_set['id']}", params={"account": ACCOUNT_A}).status_code == 200

    # All existing tasks, rules, threads, model consents, and auto-reply scope stay untouched.
    assert store.get("task", task["id"])["conversations"] == original_members
    assert store.get("rule", rule["id"])["conversations"] == original_members
    assert store.get("agent_thread", thread["id"])["chat_scope"] == original_members
    assert store.get("model_consent", consent_summary["id"]) == stored_consent_summary
    assert store.get("model_consent", consent_schedule["id"]) == stored_consent_schedule
    assert store.get("auto_reply_config", auto_reply_scope["id"])["usernames"] == [FRIEND_1]
