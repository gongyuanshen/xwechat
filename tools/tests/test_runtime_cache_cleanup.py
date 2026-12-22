"""Tests for centralized runtime cache cleanup on app lock (HTTP 423) and account switching."""

from __future__ import annotations

import asyncio
from base64 import b64encode, urlsafe_b64encode
from functools import lru_cache
import hmac
from itertools import count
import json
from pathlib import Path
from secrets import token_bytes
import sqlite3
import sys
import types

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
import httpx
import pytest

from wechat_decrypt_tool import chat_accounts
from wechat_decrypt_tool import credential_vault as vault_module
from wechat_decrypt_tool import media_helpers
from wechat_decrypt_tool import runtime_caches
from wechat_decrypt_tool.api import app
from wechat_decrypt_tool.routers import chat_contacts, chat_media, sns

CONTROL = "9" * 64
HEADER = "X-XWechat-App-Lock-Request"
KEY_ID = "cache-lock-key-01"
DEK = b64encode(b"k" * 32).decode("ascii")
COUNTERS = count(1)

EIGHT_PLANNED_LRU_CACHES = (
    ("chat_media._fast_probe_image_path_in_chat_attach", chat_media._fast_probe_image_path_in_chat_attach),
    ("chat_media._lookup_resource_md5_by_server_id_cached", chat_media._lookup_resource_md5_by_server_id_cached),
    (
        "chat_media._lookup_image_md5_by_server_id_from_messages_cached",
        chat_media._lookup_image_md5_by_server_id_from_messages_cached,
    ),
    ("sns._resolve_sns_cached_image_path", sns._resolve_sns_cached_image_path),
    ("chat_contacts._build_contact_pinyin_key", chat_contacts._build_contact_pinyin_key),
    ("chat_contacts._build_contact_pinyin_initial", chat_contacts._build_contact_pinyin_initial),
    ("media_helpers._fallback_search_media_by_md5", media_helpers._fallback_search_media_by_md5),
    ("media_helpers._fallback_search_media_by_file_id", media_helpers._fallback_search_media_by_file_id),
)


def _control_headers(method: str, path: str, body: dict | None = None) -> dict[str, str]:
    counter = next(COUNTERS)
    key = hmac.digest(bytes.fromhex(CONTROL), b"xwechat-app-lock-transport:v1:request", "sha256")
    nonce = token_bytes(12)
    aad = f"{method}\n{path}\n{counter}".encode("ascii")
    ciphertext = AESGCM(key).encrypt(nonce, b"" if body is None else json.dumps(body).encode(), aad)
    encoded = urlsafe_b64encode(nonce + ciphertext).decode("ascii").rstrip("=")
    return {HEADER: f"v1.{counter}.{encoded}"}


def _create_minimal_account(output_dir: Path, account_name: str) -> Path:
    account_dir = output_dir / "databases" / account_name
    account_dir.mkdir(parents=True, exist_ok=True)
    for db_name in ("session.db", "contact.db"):
        db_path = account_dir / db_name
        conn = sqlite3.connect(str(db_path))
        try:
            conn.execute("CREATE TABLE IF NOT EXISTS _meta (id INTEGER PRIMARY KEY)")
            conn.commit()
        finally:
            conn.close()
    return account_dir


def _populate_all_eight_caches(tmp_path: Path, suffix: str = "a") -> dict[str, int]:
    """Populate all 8 plan-mandated @lru_cache functions and return their currsize before cleanup."""
    wxid_dir = tmp_path / f"wxid_fixture_{suffix}"
    wxid_dir.mkdir(parents=True, exist_ok=True)
    account_dir = tmp_path / f"account_fixture_{suffix}"
    account_dir.mkdir(parents=True, exist_ok=True)
    md5 = ("a" if suffix == "a" else "b") * 32

    chat_media._fast_probe_image_path_in_chat_attach(
        wxid_dir_str=str(wxid_dir),
        username=f"peer_{suffix}",
        md5=md5,
    )
    chat_media._lookup_resource_md5_by_server_id_cached(str(account_dir), 1001, 3)
    chat_media._lookup_image_md5_by_server_id_from_messages_cached(str(account_dir), 1002, f"peer_{suffix}")
    sns._resolve_sns_cached_image_path(
        account_dir_str=str(account_dir),
        create_time=1700000000,
        width=800,
        height=600,
        idx=0,
    )
    chat_contacts._build_contact_pinyin_key(f"测试联系人_{suffix}")
    chat_contacts._build_contact_pinyin_initial(f"测试联系人_{suffix}")
    media_helpers._fallback_search_media_by_md5(str(wxid_dir), md5, "image")
    media_helpers._fallback_search_media_by_file_id(
        str(wxid_dir),
        f"file_id_{suffix}",
        "image",
        f"peer_{suffix}",
        False,
    )

    before = {name: fn.cache_info().currsize for name, fn in EIGHT_PLANNED_LRU_CACHES}
    for name, size in before.items():
        assert size > 0, f"Expected {name} to be populated (>0), got {size}"
    return before


def _snapshot_sizes() -> dict[str, int]:
    return {name: fn.cache_info().currsize for name, fn in EIGHT_PLANNED_LRU_CACHES}


@pytest.fixture
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("WECHAT_TOOL_OUTPUT_DIR", str(tmp_path))
    monkeypatch.setenv("WECHAT_TOOL_APP_LOCK_CONTROL", CONTROL)
    monkeypatch.setenv("WECHAT_TOOL_ALLOW_REMOTE_CALLS", "1")
    monkeypatch.setattr(app.state, "app_lock_control_counter", 0, raising=False)
    runtime = vault_module.CredentialVaultRuntime()
    monkeypatch.setattr(vault_module, "_VAULT_RUNTIME", runtime)
    runtime_caches.clear_runtime_caches(reason="reset")
    yield tmp_path, runtime
    runtime_caches.clear_runtime_caches(reason="reset")


def test_app_lock_clears_all_eight_lru_caches_and_enforces_423(isolated_env):
    tmp_path, runtime = isolated_env
    runtime.migrate_vault(mode="seal", new_key_b64=DEK, new_key_id=KEY_ID)
    assert runtime.get_status()["locked"] is False

    before = _populate_all_eight_caches(tmp_path, "lock")
    assert all(v > 0 for v in before.values())

    async def exercise():
        transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 45001))
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:10392") as http:
            lock_resp = await http.post(
                "/api/app-lock/session/lock",
                headers=_control_headers("POST", "/api/app-lock/session/lock", {}),
            )
            assert lock_resp.status_code == 200
            assert lock_resp.json()["status"]["locked"] is True

            # Immediately after lock, all 8 planned caches must be zeroed.
            after_lock = _snapshot_sizes()
            assert after_lock == {name: 0 for name, _ in EIGHT_PLANNED_LRU_CACHES}

            # Subsequent API request must return HTTP 423.
            denied = await http.get("/api/chat/accounts")
            assert denied.status_code == 423
            assert denied.json()["code"] == "APP_LOCK_LOCKED"

    asyncio.run(exercise())


def test_http_423_middleware_denial_also_clears_all_eight_lru_caches(isolated_env):
    tmp_path, runtime = isolated_env
    runtime.migrate_vault(mode="seal", new_key_b64=DEK, new_key_id=KEY_ID)
    runtime.lock_session()

    # Even if a cache somehow got populated while locked, hitting HTTP 423 clears it.
    before = _populate_all_eight_caches(tmp_path, "423")
    assert all(v > 0 for v in before.values())

    async def exercise():
        transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 45002))
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:10392") as http:
            denied = await http.get("/api/chat/accounts")
            assert denied.status_code == 423
            assert denied.json()["code"] == "APP_LOCK_LOCKED"

    asyncio.run(exercise())
    assert _snapshot_sizes() == {name: 0 for name, _ in EIGHT_PLANNED_LRU_CACHES}


def test_account_switch_clears_all_eight_lru_caches_but_same_account_preserves_them(isolated_env):
    tmp_path, _runtime = isolated_env
    _create_minimal_account(tmp_path, "wxid_alpha")
    _create_minimal_account(tmp_path, "wxid_beta")

    # Resolving initial account sets active account without wiping subsequently populated caches.
    ctx_a = chat_accounts.resolve_chat_account_context("wxid_alpha", persist_source=False)
    assert ctx_a.name == "wxid_alpha"
    assert runtime_caches.get_tracked_active_account() == "wxid_alpha"

    before = _populate_all_eight_caches(tmp_path, "a")
    assert all(v > 0 for v in before.values())

    # Staying on the same account preserves warm LRU caches.
    ctx_a_again = chat_accounts.resolve_chat_account_context("wxid_alpha", persist_source=False)
    assert ctx_a_again.name == "wxid_alpha"
    assert _snapshot_sizes() == before

    # Switching to a different account clears all 8 caches immediately.
    ctx_b = chat_accounts.resolve_chat_account_context("wxid_beta", persist_source=False)
    assert ctx_b.name == "wxid_beta"
    assert runtime_caches.get_tracked_active_account() == "wxid_beta"
    assert _snapshot_sizes() == {name: 0 for name, _ in EIGHT_PLANNED_LRU_CACHES}


def test_sns_calendar_cache_hook_clears_without_eager_import(isolated_env, monkeypatch: pytest.MonkeyPatch):
    _tmp_path, runtime = isolated_env

    # 1) When sns is not in sys.modules, clear_runtime_caches must NOT lazily import it.
    saved_sns = sys.modules.pop("wechat_decrypt_tool.routers.sns", None)
    try:
        runtime_caches.clear_runtime_caches(reason="app_lock")
        assert "wechat_decrypt_tool.routers.sns" not in sys.modules
    finally:
        if saved_sns is not None:
            sys.modules["wechat_decrypt_tool.routers.sns"] = saved_sns

    # 2) When sns exposes perf-query's calendar cache hook, lock clears both caches.
    @lru_cache(maxsize=256)
    def fake_calendar_cache(account: str, version: str, usernames: str, keyword: str) -> int:
        return len(account) + len(version) + len(usernames) + len(keyword)

    @lru_cache(maxsize=4096)
    def fake_sns_image_cache(key: str) -> str:
        return key

    fake_sns = types.ModuleType("wechat_decrypt_tool.routers.sns")
    fake_sns._resolve_sns_cached_image_path = fake_sns_image_cache
    fake_sns._sns_calendar_daily_counts_cached = fake_calendar_cache
    fake_sns.clear_sns_calendar_cache = fake_calendar_cache.cache_clear

    monkeypatch.setitem(sys.modules, "wechat_decrypt_tool.routers.sns", fake_sns)
    fake_sns_image_cache("img-1")
    fake_calendar_cache("acc1", "v1", "", "")
    assert fake_sns_image_cache.cache_info().currsize == 1
    assert fake_calendar_cache.cache_info().currsize == 1

    runtime.lock_session()
    assert fake_sns_image_cache.cache_info().currsize == 0
    assert fake_calendar_cache.cache_info().currsize == 0


def test_cache_clearer_error_still_runs_other_clearers_and_surfaces_failure(isolated_env, monkeypatch: pytest.MonkeyPatch):
    tmp_path, _runtime = isolated_env
    _populate_all_eight_caches(tmp_path, "err")

    def broken_clearer() -> None:
        raise ValueError("synthetic clearer failure")

    monkeypatch.setitem(runtime_caches._REGISTERED_CLEARERS, "__test_broken__", broken_clearer)
    try:
        with pytest.raises(RuntimeError, match="synthetic clearer failure"):
            runtime_caches.clear_runtime_caches(reason="app_lock")
    finally:
        runtime_caches._REGISTERED_CLEARERS.pop("__test_broken__", None)

    # Even when one clearer fails, all 8 sensitive caches were still cleared.
    assert _snapshot_sizes() == {name: 0 for name, _ in EIGHT_PLANNED_LRU_CACHES}
