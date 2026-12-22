"""Exercise the minutes route with isolated SQLite and an actual scripted loopback model endpoint."""

from __future__ import annotations

import asyncio
from contextlib import closing, contextmanager
from hashlib import md5
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
import json
import os
import re
import sqlite3
import threading
from types import SimpleNamespace

from docx import Document
from fastapi import FastAPI
import httpx
import pytest

from test_chat_export_formats import ACCOUNT, BASE, PEER, SECOND, SID, rig
from test_chat_export_queue import OTHER, _copy_account
from wechat_decrypt_tool.ai.agent_budget import input_limit, request_size
from wechat_decrypt_tool.ai import diagnostics
from wechat_decrypt_tool.ai.providers import ModelService
from wechat_decrypt_tool.ai.storage import AIStore
from wechat_decrypt_tool.app_lock_access import AppLockAccessMiddleware
from wechat_decrypt_tool.ai.model_access import consent, recipient
from wechat_decrypt_tool.chat_search_index import _build_worker, get_chat_search_index_status
from wechat_decrypt_tool.credential_vault import get_credential_vault
from wechat_decrypt_tool.routers.chat import search_chat_messages
from wechat_decrypt_tool.routers import chat_minutes


_API = "/api/chat/minutes"
_PROFILE = "minutes-local-fixture"
_KEY = "fixture-token-not-a-real-secret"
_OVERVIEW = "中文合成纪要：仅测试传输和文档生成"


def test_real_minutes_fixture_requires_only_the_two_supported_facts_and_sources():
    from tools.serve_snapshot_chat_acceptance import assess_minutes_artifact

    text = ("当前会话选中的筛选结果，共 2 条消息\n已确定的结论\n采用松针方案\n来源：第 1 条，王某\n"
            "待办事项\n林舟周五前提交清单\n来源：第 2 条，刘某")
    checks = ("scope", "decision", "todo", "decisionCitation", "todoCitation")
    assert all(assess_minutes_artifact(text, 2)[check] for check in checks)
    for bad in (
        text.replace("采用松针方案", "采用松针方案，拍摄地点在河岸"),
        text.replace("待办事项", "合同已签订\n来源：第 1 条，王某\n待办事项"),
        text.replace("提交清单", "无需提交清单"),
        text.replace("刘某", "刘某；第 1 条，王某"),
        text.replace("第 1 条", "第 2 条"),
        text + "\n新的待办没有来源",
    ):
        assert not all(assess_minutes_artifact(bad, 2)[check] for check in checks)


def test_undecided_minutes_fixture_requires_a_cited_question_and_no_assignment():
    from tools.serve_snapshot_chat_acceptance import assess_minutes_artifact

    text = ("当前会话选中的筛选结果，共 1 条消息\n概览\n是否改成星期一？还没有决定。\n"
            "主要话题\n是否改期\n来源：第 1 条，某人")
    checks = ("scope", "topicCitation", "undecided")
    assert all(assess_minutes_artifact(text, undecided=True)[check] for check in checks)
    for bad in (
        text.replace("还没有决定", "已经决定"),
        text.replace("第 1 条", "第 2 条"),
        text.replace("是否改期", "已经决定改在星期一"),
        text.replace("是否改期", "是否更换供应商"),
        text + "\n下周跟进",
        text + "\n新增话题\n来源：第 1 条，某人",
        text + "\n已确定的结论\n改在星期一",
        text + "\n待办事项\n下周跟进",
    ):
        assert not all(assess_minutes_artifact(bad, undecided=True)[check] for check in checks)


def _profile(base="http://127.0.0.1:18943/v1", **kwargs):
    return {
        "id": _PROFILE,
        "revision": 1,
        "name": "Isolated local fixture",
        "provider": "ollama",
        "model": "synthetic-test-model",
        "protocol": "openai",
        "base_url": base,
        "api_key": _KEY,
        **kwargs,
    }


@pytest.fixture
def app(rig, monkeypatch):
    root = rig[0].parents[1]
    store = AIStore(root / "ai")
    service = SimpleNamespace(store=store, models=ModelService(store))
    monkeypatch.setattr(chat_minutes, "get_ai_service", lambda: service)
    api = FastAPI()
    api.add_middleware(AppLockAccessMiddleware)
    api.include_router(chat_minutes.router)
    api.get("/api/chat/search")(search_chat_messages)
    return api, store, root


def _client(api, ip="127.0.0.1"):
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=api, client=(ip, 50000)),
        base_url="http://127.0.0.1:6300",
    )


def _request(**kwargs):
    expected = {"profile_id": _PROFILE, "model_id": "synthetic-test-model", "revision": 1}
    return {"account": ACCOUNT, "username": PEER, "selected_model": expected, "follow": False, "format": "docx", **kwargs}


def _save(store, profile):
    if metadata := profile.get("model_metadata"):
        profile["model_overrides"] = {"structured_output": metadata["structured_output"]}
        if "limit" in metadata:
            profile["model_overrides"]["max_output_tokens"] = metadata["limit"]["output"]
    store.put("profile", profile, id=_PROFILE)
    consent(store, ACCOUNT, "minutes", profile, recipient(profile))


def _artifact_dir(root):
    return root / "exports" / ACCOUNT / "minutes"


def _input_chunks(request):
    content = request["messages"][-1]["content"]
    text = content if isinstance(content, str) else content[0]["text"]
    return json.loads(text.split("\n资料：", 1)[1])


def _passage_text(request):
    return request["messages"][-1]["content"][0]["text"].split("\n", 1)[1].rsplit("\n\n", 1)[0]


def _summary(request, *, source=None, finish="stop"):
    chunks = _input_chunks(request)
    prompt = request["messages"][-1]["content"]
    prompt = prompt if isinstance(prompt, str) else prompt[0]["text"]
    topics = [{"text": "讨论本地导出", "sources": [source or chunks[0]["source"]]}]
    if "最终概览由合并阶段写" in prompt:
        response = {"overview": "", "topics": topics, "conclusions": [], "todos": []}
    else:
        response = {"概览": _OVERVIEW, "讨论话题": topics, "已确认的决定": [], "明确交办的任务": []}
    return _completion(request, response, finish)


def _completion(request, response, finish="stop"):
    return 200, {}, {
        "id": "chatcmpl-minutes-fixture",
        "object": "chat.completion",
        "created": 100,
        "model": request["model"],
        "choices": [{
            "index": 0, "message": {"role": "assistant", "content": json.dumps(response, ensure_ascii=False)},
            "finish_reason": finish,
        }],
        "usage": {"prompt_tokens": 100, "completion_tokens": 35, "total_tokens": 135},
    }


@contextmanager
def _loopback(respond, *, catalog=None):
    requests = []

    class Endpoint(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def do_GET(self):
            if self.path != '/v1/models' or catalog is None:
                self.send_error(404)
                return
            self.reply(200, {}, {'data': catalog})

        def do_POST(self):
            incoming = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            requests.append((self.path, self.headers.get("Authorization"), incoming))
            self.reply(*respond(incoming))

        def reply(self, status, headers, response):
            data = response if isinstance(response, bytes) else json.dumps(response, ensure_ascii=False).encode("utf-8")
            try:
                self.send_response(status)
                self.send_header("Content-Type", "text/event-stream" if isinstance(response, bytes) else "application/json")
                self.send_header("Content-Length", str(len(data)))
                for name, value in headers.items():
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                # Deliberate client cancellation can close the isolated scripted socket.
                self.close_connection = True

    with ThreadingHTTPServer(("127.0.0.1", 0), Endpoint) as server:
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.025}, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/v1", requests
        finally:
            server.shutdown()
            thread.join(timeout=3)
            assert not thread.is_alive()


@pytest.mark.parametrize("base", [
    "http://remote.invalid/v1", "http://127.0.0.1.remote.invalid/v1",
    "http://127.0.0.1:0/v1", "http://127.0.0.1:90000/v1", "http://user@127.0.0.1/v1",
    "http://127.0.0.1/v1?redirect=example", "http://127.0.0.1\\@remote.invalid/v1",
])
def test_model_profile_rejects_insecure_or_ambiguous_destinations(base):
    with pytest.raises(ValueError):
        recipient(_profile(base))


def test_lists_saved_services_but_blocks_unapproved_cloud_and_nonlocal_clients(app):
    api, store, root = app
    store.put("profile", _profile(), id=_PROFILE)
    store.put("profile", _profile("https://remote.invalid/v1", id="fixture-cloud"), id="fixture-cloud")
    store.put("profile", _profile(id="fixture-other-protocol", protocol="anthropic"), id="fixture-other-protocol")
    store.put("profile", _profile("http://[::1]:18943/v1", id="fixture-ipv6"), id="fixture-ipv6")

    async def exercise():
        async with _client(api) as client, _client(api, "192.0.2.25") as remote:
            response = await client.get(f"{_API}/models")
            assert response.status_code == 200, response.text
            profiles = response.json()["profiles"]
            assert {p["id"] for p in profiles} == {_PROFILE, "fixture-ipv6", "fixture-cloud", "fixture-other-protocol"}
            assert all(set(p) == {"id", "name", "model", "revision", "saved_models", "plan"} for p in profiles)
            assert not any(p["plan"] for p in profiles)
            assert _KEY not in response.text
            assert (await remote.get(f"{_API}/models")).status_code == 403
            assert (await remote.post(_API, json=_request())).status_code == 403
            rejected = await client.post(_API, json=_request(selected_model={**_request()["selected_model"], "profile_id": "fixture-cloud"}))
            assert rejected.status_code == 502 and "尚未获准" in rejected.text
            assert not _artifact_dir(root).exists()

    asyncio.run(exercise())


def test_download_rejects_an_unowned_hardlink_and_a_wrong_file_signature(app):
    api, _, root = app
    directory = _artifact_dir(root)
    directory.mkdir(parents=True)
    id = "e" * 32
    path = directory / (id + ".docx")
    unrelated = root / "synthetic-owned-elsewhere.docx"
    content = b"PK\x03\x04ignored fixture"
    unrelated.write_bytes(content)
    os.link(unrelated, path)

    async def exercise():
        async with _client(api) as client:
            assert (await client.get(f"{_API}/{id}/download", params={"account": ACCOUNT})).status_code == 409
            path.unlink()
            path.write_bytes(b"not a Word file")
            assert (await client.get(f"{_API}/{id}/download", params={"account": ACCOUNT})).status_code == 409
            assert unrelated.read_bytes() == content

    asyncio.run(exercise())


def test_recent_uses_only_latest_80_sqlite_rows_in_current_account_and_generates_real_word(app, rig, monkeypatch):
    api, store, root = app
    table = "Msg_" + md5(PEER.encode()).hexdigest()
    with closing(sqlite3.connect(rig[0] / "message_0.db")) as db, db:
        db.executemany(f"INSERT INTO {table} VALUES (?, ?, 1, ?, 2, ?, ?, NULL)", [
            (number + 100, SID + 100 + number, number + 100, BASE + 100 + number, f"合成对话 {number:03}")
            for number in range(1, 96)
        ])
    _copy_account(rig[0])
    with closing(sqlite3.connect(rig[0].with_name(OTHER) / "message_0.db")) as db, db:
        db.execute(f"UPDATE {table} SET message_content = 'OTHER-ACCOUNT-MARKER'")

    async def exercise():
        async with _client(api) as client:
            response = await client.post(_API, json=_request())
            assert response.status_code == 200, response.text
            id = response.json()["id"]
            assert re.fullmatch(r"[0-9a-f]{32}", id)
            assert response.json() == {"id": id, "filename": id + ".docx"}
            path = _artifact_dir(root) / (id + ".docx")
            found = await client.get(f"{_API}/{id}/download", params={"account": ACCOUNT})
            assert found.status_code == 200, found.text
            assert found.content == path.read_bytes()
            assert "filename*=utf-8''" in found.headers["content-disposition"].lower()
            doc = Document(BytesIO(found.content))
            paragraphs = [paragraph.text for paragraph in doc.paragraphs]
            assert any("共 80 条消息" in paragraph for paragraph in paragraphs)
            assert _OVERVIEW in paragraphs
            assert "讨论本地导出" in paragraphs
            assert any("第 1 条" in paragraph for paragraph in paragraphs)
            other = await client.get(f"{_API}/{id}/download", params={"account": OTHER})
            assert other.status_code == 404

            pdf = await client.post(_API, json=_request(format="pdf"))
            assert pdf.status_code == 200, pdf.text
            data = pdf.json()
            assert data["filename"] == data["id"] + ".pdf"
            assert data["document"]["overview"] == _OVERVIEW
            assert "共 80 条消息" in data["document"]["scope"]
            assert list(_artifact_dir(root).iterdir()) == [path]

    with _loopback(_summary) as model, _loopback(_summary) as proxy:
        for key in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
            monkeypatch.setenv(key, proxy[0].removesuffix("/v1"))
        monkeypatch.setenv("NO_PROXY", "")
        _save(store, _profile(model[0]))
        asyncio.run(exercise())
        assert len(model[1]) == 2
        assert not proxy[1]
        for path, authorization, request in model[1]:
            assert path == "/v1/chat/completions"
            assert authorization == "Bearer " + _KEY
            assert not request.get("tools")
            chunks = _input_chunks(request)
            assert [message["text"] for message in chunks] == [f"合成对话 {i:03}" for i in range(16, 96)]


@pytest.mark.parametrize("keyword", [None, "", "order"])
def test_minutes_same_second_uses_snapshot_sequence_not_server_id_or_selection_order(app, rig, keyword):
    api, store, _ = app
    table = "Msg_" + md5(PEER.encode()).hexdigest()
    with closing(sqlite3.connect(rig[0] / "message_0.db")) as db, db:
        db.execute(f"DELETE FROM {table}")
        db.executemany(f"INSERT INTO {table} VALUES (?, ?, 1, ?, 2, ?, ?, NULL)", [
            (3, SID + 3, 1, BASE, "order 暂定蓝色"),
            (1, SID + 2, 2, BASE, "order 提议红色"),
            (2, SID + 1, 2, BASE, "order 确定红色"),
        ])
    if keyword is not None:
        _build_worker(rig[0], rebuild=True)

    async def exercise():
        async with _client(api) as client:
            scope = None
            if keyword is not None:
                search = await client.get("/api/chat/search", params={
                    "account": ACCOUNT, "username": PEER, "q": keyword, "render_types": "text",
                })
                assert search.status_code == 200, search.text
                hits = search.json()["hits"]
                scope = {"keyword": keyword, "render_types": "text",
                         "hits": [{"username": PEER, "id": hits[i]["id"]} for i in (1, 2, 0)]}
            response = await client.post(_API, json=_request(format="pdf", search=scope))
            assert response.status_code == 200, response.text

    with _loopback(_summary) as (base, calls):
        _save(store, _profile(base))
        asyncio.run(exercise())
        (_, _, request), = calls
        assert [(row["source"], row["text"]) for row in _input_chunks(request)] == [
            ("m1", "order 暂定蓝色"), ("m2", "order 提议红色"), ("m3", "order 确定红色"),
        ]


def test_minutes_rejects_invalid_json_escapes_without_repair_or_model_calls(app):
    api, store, _ = app

    async def exercise():
        async with _client(api) as client:
            body = json.dumps(_request()).replace(_PROFILE, r"invalid\qprofile")
            response = await client.post(_API, content=body, headers={"Content-Type": "application/json"})
            assert response.status_code == 422, response.text
            assert response.json()["detail"][0]["type"] == "json_invalid"

    with _loopback(_summary) as (base, calls):
        _save(store, _profile(base))
        asyncio.run(exercise())
        assert not calls


def test_minutes_search_selection_is_not_written_to_the_path_log(app, caplog):
    api, _, _ = app
    caplog.set_level("INFO", logger="wechat_decrypt_tool.path_fix")
    marker = "private-search-fixture-do-not-log"

    async def exercise():
        async with _client(api) as client:
            search = {"keyword": marker, "hits": []}
            response = await client.post(_API, json=_request(search=search))
            assert response.status_code == 422

    asyncio.run(exercise())
    assert marker not in caplog.text


def test_replays_real_keyword_index_and_rejects_missing_or_other_conversation_anchors(app, rig, caplog):
    api, store, root = app
    caplog.set_level("INFO", logger="wechat_decrypt_tool.routers.chat")
    caplog.set_level("INFO", logger="wechat_decrypt_tool.ai.diagnostics")
    _build_worker(rig[0], rebuild=True)
    assert get_chat_search_index_status(rig[0])["index"]["ready"]

    async def exercise():
        async with _client(api) as client:
            search = await client.get("/api/chat/search", params={
                "q": "identical", "account": ACCOUNT, "username": PEER, "render_types": "text",
                "start_time": BASE + 2, "end_time": BASE + 3,
            })
            assert search.status_code == 200, search.text
            hits = search.json()["hits"]
            assert len(hits) == 2
            scope = {
                "keyword": "identical", "render_types": "text", "start_time": BASE + 2, "end_time": BASE + 3,
                "hits": [{"username": PEER, "id": hits[1]["id"]}],
            }
            body = json.dumps(_request(format="pdf", search=scope)).replace('"identical"', r'"\u0069dentical"')
            valid = await client.post(_API, content=body, headers={"Content-Type": "application/json"})
            assert valid.status_code == 200, valid.text
            assert "共 1 条消息" in valid.json()["document"]["scope"]
            stale = await client.post(_API, json=_request(search={**scope, "start_time": BASE + 8, "end_time": BASE + 9}))
            assert stale.status_code == 409, stale.text
            wrong_scope = {**scope, "hits": [{"username": SECOND, "id": hits[1]["id"]}]}
            rejected = await client.post(_API, json=_request(search=wrong_scope))
            assert rejected.status_code == 422, rejected.text
            assert not _artifact_dir(root).exists()

    with _loopback(_summary) as (base, calls):
        _save(store, _profile(base))
        asyncio.run(exercise())
        assert len(calls) == 1
        assert [message["text"] for message in _input_chunks(calls[0][2])] == ["identical content, distinct messages"]
    logs = [r.getMessage() for r in caplog.records if "chat search " in r.getMessage()
            or r.name == "wechat_decrypt_tool.ai.diagnostics"]
    assert any("chat search done" in line for line in logs)
    assert any("ai.minutes.summarize.finished" in line and "trace_id" in line for line in logs)
    assert all(ACCOUNT not in line and PEER not in line and "identical" not in line for line in logs)


def test_ai_diagnostic_context_omits_chat_identity_and_search_tickets(caplog):
    caplog.set_level("DEBUG", logger="wechat_decrypt_tool.ai.diagnostics")
    trace = diagnostics.new_id()
    with diagnostics.bind(trace_id=trace, account=ACCOUNT, username=PEER):
        diagnostics.event("search.ticket.hit", ticket_id="private-ticket", cached=True, offset=10)
    line = caplog.records[-1].getMessage()
    assert trace in line and "search.ticket.hit" in line and '"offset":10' in line
    assert all(marker not in line for marker in (ACCOUNT, PEER, "private-ticket"))


def test_keyword_minutes_keep_distinct_citations_for_selected_rows_with_one_server_id(app, rig):
    api, store, _ = app
    table = "Msg_" + md5(PEER.encode()).hexdigest()
    with closing(sqlite3.connect(rig[0] / "message_0.db")) as db, db:
        db.executemany(f"UPDATE {table} SET server_id=?, message_content=? WHERE local_id=?", [
            (SID + 1, "identical first selected source", 3), (SID + 1, "identical second selected source", 4),
        ])
    _build_worker(rig[0], rebuild=True)
    assert get_chat_search_index_status(rig[0])["index"]["ready"]

    def respond(request):
        chunks = _input_chunks(request)
        code, headers, result = _summary(request, source=chunks[0]["source"])
        message = result["choices"][0]["message"]
        summary = json.loads(message["content"])
        summary["讨论话题"].append({"text": "核对第二条来源", "sources": [chunks[1]["source"]]})
        message["content"] = json.dumps(summary, ensure_ascii=False)
        return code, headers, result

    async def exercise():
        async with _client(api) as client:
            params = {"q": "identical", "account": ACCOUNT, "username": PEER, "render_types": "text",
                      "start_time": BASE + 2, "end_time": BASE + 3}
            response = await client.get("/api/chat/search", params=params)
            assert response.status_code == 200, response.text
            hits = response.json()["hits"]
            assert len(hits) == len({hit["id"] for hit in hits}) == 2
            scope = {"keyword": params["q"], "render_types": params["render_types"],
                     "start_time": params["start_time"], "end_time": params["end_time"],
                     "hits": [{"username": PEER, "id": hit["id"]} for hit in hits]}

            pdf = await client.post(_API, json=_request(format="pdf", search=scope))
            assert pdf.status_code == 200, pdf.text
            first, second = pdf.json()["document"]["sections"][0]["points"]
            assert first["sources"][0].startswith("第 1 条，")
            assert second["sources"][0].startswith("第 2 条，")

            word = await client.post(_API, json=_request(search=scope))
            assert word.status_code == 200, word.text
            file_id = word.json()["id"]
            download = await client.get(f"{_API}/{file_id}/download", params={"account": ACCOUNT})
            assert download.status_code == 200, download.text
            paragraphs = [paragraph.text for paragraph in Document(BytesIO(download.content)).paragraphs]
            citations = [text.split("，", 1)[0] for text in paragraphs if text.startswith("来源：")]
            assert citations == ["来源：第 1 条", "来源：第 2 条"]

    with _loopback(respond) as (base, calls):
        _save(store, _profile(base))
        asyncio.run(exercise())
        assert len(calls) == 2
        for _, _, request in calls:
            material = _input_chunks(request)
            assert [row["text"] for row in material] == ["identical first selected source", "identical second selected source"]
            assert len({row["source"] for row in material}) == 2


def test_type_only_minutes_replays_filters_without_widening_the_selected_rows(app, rig):
    api, store, root = app
    table = "Msg_" + md5(PEER.encode()).hexdigest()
    selected_text = "selected fixture message without a shared keyword"
    with closing(sqlite3.connect(rig[0] / "message_0.db")) as db, db:
        db.execute(f"UPDATE {table} SET message_content=? WHERE local_id=3", (selected_text,))
    _build_worker(rig[0], rebuild=True)

    async def exercise():
        async with _client(api) as client:
            criteria = {"render_types": "text", "sender": ACCOUNT, "start_time": BASE + 1, "end_time": BASE + 4}
            search = await client.get("/api/chat/search", params={"q": "", "account": ACCOUNT, "username": PEER, **criteria})
            assert search.status_code == 200, search.text
            hits = search.json()["hits"]
            assert len(hits) == 2
            chosen = next(hit for hit in hits if hit["content"] == selected_text)
            scope = {"keyword": "", **criteria, "hits": [{"username": PEER, "id": chosen["id"]}]}

            without_type = dict(scope, render_types=None)
            invalid = await client.post(_API, json=_request(search=without_type))
            assert invalid.status_code == 422, invalid.text
            unsupported = await client.post(_API, json=_request(search=dict(scope, render_types="not-a-type")))
            assert unsupported.status_code == 400, unsupported.text
            wrong_type = await client.post(_API, json=_request(search=dict(scope, render_types="system")))
            assert wrong_type.status_code == 409, wrong_type.text
            assert not _artifact_dir(root).exists()

            pdf = await client.post(_API, json=_request(format="pdf", search=scope))
            assert pdf.status_code == 200, pdf.text
            document = pdf.json()["document"]
            assert "筛选结果，共 1 条消息" in document["scope"]
            assert document["sections"][0]["points"][0]["sources"][0].startswith("第 1 条，")

            word = await client.post(_API, json=_request(search=scope))
            assert word.status_code == 200, word.text
            file_id = word.json()["id"]
            downloaded = await client.get(f"{_API}/{file_id}/download", params={"account": ACCOUNT})
            assert downloaded.status_code == 200, downloaded.text
            paragraphs = [paragraph.text for paragraph in Document(BytesIO(downloaded.content)).paragraphs]
            assert any("筛选结果，共 1 条消息" in paragraph for paragraph in paragraphs)
            assert _OVERVIEW in paragraphs

    with _loopback(_summary) as (base, calls):
        _save(store, _profile(base))
        asyncio.run(exercise())
        assert len(calls) == 2
        assert all([row["text"] for row in _input_chunks(request)] == [selected_text] for _, _, request in calls)


def test_large_recent_material_is_split_and_summarized_with_bound_sources(app, rig):
    api, store, root = app
    table = "Msg_" + md5(PEER.encode()).hexdigest()
    with closing(sqlite3.connect(rig[0] / "message_0.db")) as db, db:
        db.execute(f"DELETE FROM {table}")
        db.executemany(f"INSERT INTO {table} VALUES (?, ?, 1, ?, 2, ?, ?, NULL)", [
            (number, SID + number, number, BASE + number, str(number) * 7_900)
            for number in range(1, 6)
        ])

    def respond(request):
        chunk = _input_chunks(request)
        source = (chunk[-1]["topics"][0]["sources"][0] if "topics" in chunk[-1] else chunk[-1]["source"])
        return _summary(request, source=source)

    async def exercise():
        async with _client(api) as client:
            pdf = await client.post(_API, json=_request(format="pdf"))
            assert pdf.status_code == 200, pdf.text
            sections = pdf.json()["document"]["sections"]
            assert sections[0]["points"][0]["sources"][0].startswith("第 5 条")
            assert not _artifact_dir(root).exists()

    with _loopback(respond) as (base, calls):
        _save(store, _profile(base))
        asyncio.run(exercise())
        chunks = [_input_chunks(request) for _, _, request in calls]
        raw = [message["text"] for group in chunks[:-1] for message in group]
        assert raw == [str(number) * 7_900 for number in range(1, 6)]
        assert len(chunks[:-1]) > 1 and all("topics" in part for part in chunks[-1])


@pytest.mark.parametrize("format,long_replies", [("docx", False), ("pdf", False), ("docx", True)])
def test_dense_recent_minutes_share_the_saved_window_without_dropping_sources(app, rig, format, long_replies):
    api, store, root = app
    table = "Msg_" + md5(PEER.encode()).hexdigest()
    reply = "已收到本次会务安排及日程通知，感谢各位的提醒。" if long_replies else "收到。"
    notes = [
        f"请第{n}组在周五前复核展板数量、现场座次和设备清单，并将核对结果发给读书会筹备组。" if n % 8 == 0 else reply
        for n in range(1, 81)
    ]
    with closing(sqlite3.connect(rig[0] / "message_0.db")) as db, db:
        db.executemany(f"INSERT INTO {table} VALUES (?, ?, 1, ?, 2, ?, ?, NULL)", [
            (n, SID + n, n, BASE + n, note) for n, note in enumerate(notes, 100)
        ])

    def respond(request):
        material = _input_chunks(request)
        if "source" in material[0]:
            todos = [{"text": row["text"], "sources": [row["source"]]} for row in material if row["text"].startswith("请")]
        else:
            todos = [point for part in material for point in part["todos"]]
        if request["response_format"]["json_schema"]["name"] == "MinutesFragment":
            return _completion(request, {"overview": "", "topics": [], "conclusions": [], "todos": todos})
        return _completion(request, {"概览": _OVERVIEW, "讨论话题": [], "已确认的决定": [], "明确交办的任务": todos})

    async def exercise():
        async with _client(api) as client:
            result = await client.post(_API, json=_request(format=format))
            assert result.status_code == 200, result.text
            if format == "pdf":
                text = json.dumps(result.json()["document"], ensure_ascii=False)
            else:
                doc = Document(_artifact_dir(root) / result.json()["filename"])
                text = "\n".join(p.text for p in doc.paragraphs)
            assert "共 80 条消息" in text
            for n in range(8, 81, 8):
                assert notes[n - 1] in text and f"第 {n} 条，" in text

    with _loopback(respond) as (base, calls):
        profile = _profile(base, context_window=8192, model_metadata={
            "structured_output": True, "limit": {"context": 8192, "output": 3072},
        })
        _save(store, profile)
        asyncio.run(exercise())
        inputs = [_input_chunks(req) for _, _, req in calls]
        raw = [group for group in inputs if "source" in group[0]]
        assert [r["text"] for group in raw for r in group] == notes
        if long_replies:
            assert len(raw) > 4
        # No second extraction pass if all the cited points fit in one final request.
        assert len(inputs) == len(raw) + 1
        assert len(inputs[-1]) == len(raw)
        final = calls[-1][2]
        assert final["response_format"]["json_schema"]["name"] == "MinutesSummary"
        budget = final["max_completion_tokens"]
        messages = [SimpleNamespace(content=m["content"]) for m in final["messages"]]
        size = request_size(messages, final["response_format"])
        assert input_limit(profile, output_tokens=3072) < size <= input_limit(profile, output_tokens=budget)
        assert 1536 <= budget < 3072


@pytest.mark.parametrize("merge_fits", [True, False])
def test_long_minutes_uses_the_saved_window_for_original_rows_and_merges(app, rig, merge_fits):
    api, store, root = app
    notes = {
        "m1": '已确定采用松针方案。' + '背景含中文和引号"以及反斜线\\。' * 330,
        "m2": '待办是林舟在周五前提交清单。' + '只有背景资料，编号不代表行动。' * 330,
    }
    table = "Msg_" + md5(PEER.encode()).hexdigest()
    with closing(sqlite3.connect(rig[0] / "message_0.db")) as db, db:
        db.execute(f"DELETE FROM {table}")
        db.executemany(f"INSERT INTO {table} VALUES (?, ?, 1, ?, 2, ?, ?, NULL)", [
            (number, SID + number, number, BASE + number, note)
            for number, note in enumerate(notes.values(), start=1)
        ])

    def respond(request):
        if request["response_format"]["json_schema"]["name"] == "MinutesPassage":
            return _completion(request, {"type": "讨论内容"})
        material = _input_chunks(request)
        if "source" in material[0]:
            sources = {row["source"] for row in material}
        else:
            sources = {source for part in material for section in ("conclusions", "todos")
                       for point in part[section] for source in point["sources"]}
        def points(source, text):
            if source not in sources:
                return []
            if merge_fits:
                # Require an intermediate merge by content size, not an arbitrary fragment count.
                excerpt = notes[source][:180] if "source" in material[0] else text
                return [{"text": excerpt, "sources": [source]}]
            return [{"text": f"不同的待合并纪要要点 {i}。" + "实" * 180, "sources": [source]} for i in range(4)]

        decisions = points("m1", "采用松针方案")
        actions = points("m2", "林舟在周五前提交清单")
        if request["response_format"]["json_schema"]["name"] == "MinutesFragment":
            return _completion(request, {"overview": "", "topics": [], "conclusions": decisions, "todos": actions})
        return _completion(request, {"概览": _OVERVIEW, "讨论话题": [], "已确认的决定": decisions, "明确交办的任务": actions})

    async def exercise():
        async with _client(api) as client:
            result = await client.post(_API, json=_request(format="pdf"))
            if merge_fits:
                assert result.status_code == 200, result.text
                decision, todo = result.json()["document"]["sections"]
                assert [decision["title"], todo["title"]] == ["已确定的结论", "待办事项"]
                assert decision["points"][0]["sources"][0].startswith("第 1 条")
                assert todo["points"][0]["sources"][0].startswith("第 2 条")
            else:
                assert result.status_code == 400 and "无法合并分段纪要" in result.text
            assert not _artifact_dir(root).exists()

    with _loopback(respond) as (base, calls):
        profile = _profile(base, context_window=8192, model_metadata={
            "structured_output": True, "limit": {"context": 8192, "output": 3072},
        })
        _save(store, profile)
        asyncio.run(exercise())
        usage = store.list("usage", account=ACCOUNT)
        assert len(usage) == len(calls)
        trace_ids = {record["trace_id"] for record in usage}
        assert len(trace_ids) == 1 and all(trace_ids)
        assert len({record["operation_id"] for record in usage}) == len(usage)
        rejoined = dict.fromkeys(notes, "")
        classified = []
        merge_schemas = []
        for _, _, request in calls:
            messages = [SimpleNamespace(content=message["content"]) for message in request["messages"]]
            schema = request["response_format"]["json_schema"]["name"]
            cap = {"MinutesPassage": 128, "MinutesFragment": 1536, "MinutesSummary": 3072}[schema]
            assert request["max_completion_tokens"] == cap
            assert request_size(messages, request["response_format"]) <= input_limit(profile, output_tokens=cap)
            if schema == "MinutesPassage":
                classified.append(_passage_text(request))
                continue
            material = _input_chunks(request)
            if "source" not in material[0]:
                merge_schemas.append(schema)
                continue
            for row in material:
                rejoined[row["source"]] += row["text"]
        assert rejoined == notes
        assert "".join(classified) == "".join(notes.values())
        if merge_fits:
            assert "MinutesFragment" in merge_schemas
            assert merge_schemas.count("MinutesSummary") == 1 and merge_schemas[-1] == "MinutesSummary"
        else:
            assert not merge_schemas


@pytest.mark.parametrize("case", [
    "selected", "all_reference", "forged_source", "rewritten", "lost_decision", "lost_task", "wrong_task_row",
])
def test_long_passages_use_original_remarks_and_only_their_sources(app, rig, case):
    api, store, root = app
    lead = "方案已确定为蓝图。"
    postscript = "待办：李茜周三前核对合同。"
    background = '附件编号及观察资料，含换行标记、反斜线\\和引号"。' * 180
    notes = [lead + " " + background, background, background + "\n" + postscript]
    table = "Msg_" + md5(PEER.encode()).hexdigest()
    with closing(sqlite3.connect(rig[0] / "message_0.db")) as db, db:
        db.execute(f"DELETE FROM {table}")
        db.executemany(f"INSERT INTO {table} VALUES (?, ?, 1, ?, 2, ?, ?, NULL)", [
            (number, SID + number, number, BASE + number, note)
            for number, note in enumerate(notes, start=1)
        ])

    def respond(request):
        if request["response_format"]["json_schema"]["name"] == "MinutesPassage":
            if case == "rewritten":
                return _completion(request, {"type": "明确决定", "text": "invented fact", "source": "m1"})
            original = _passage_text(request).strip()
            roles = {lead: "明确决定", postscript: "明确待办"} if case != "all_reference" else {}
            return _completion(request, {"type": roles.get(original, "参考资料")})
        return _completion(request, {
            "概览": "核对蓝图合同。", "讨论话题": [],
            "已确认的决定": [] if case == "lost_decision" else [
                {"text": lead, "sources": ["m2" if case == "forged_source" else "m1"]},
            ],
            "明确交办的任务": [] if case == "lost_task" else [
                {"text": postscript, "sources": ["m1" if case == "wrong_task_row" else "m3"]},
            ],
        })

    async def exercise():
        async with _client(api) as client:
            result = await client.post(_API, json=_request(format="pdf" if case == "selected" else "docx"))
            if case == "selected":
                assert result.status_code == 200, result.text
                document = result.json()["document"]
                assert "共 3 条消息" in document["scope"] and "段参考资料" in document["scope"]
                decision, action = document["sections"]
                assert decision["points"][0]["sources"][0].startswith("第 1 条，")
                assert action["points"][0]["sources"][0].startswith("第 3 条，")
            else:
                reason = {
                    "all_reference": "全部判为参考资料", "forged_source": "无效消息来源", "rewritten": "output_invalid",
                    "lost_decision": "明确决定", "lost_task": "明确待办", "wrong_task_row": "明确待办",
                }
                assert result.status_code == 502 and reason[case] in result.text
            assert not _artifact_dir(root).exists()

    with _loopback(respond) as (base, calls):
        _save(store, _profile(base, context_window=8192, model_metadata={
            "structured_output": True, "limit": {"output": 3072},
        }))
        asyncio.run(exercise())
        if case == "rewritten":
            assert len(calls) == 1
            return
        scans = [request for _, _, request in calls if request["response_format"]["json_schema"]["name"] == "MinutesPassage"]
        assert "".join(map(_passage_text, scans)) == "".join(notes)
        if case == "all_reference":
            assert len(scans) == len(calls)
        else:
            assert len(scans) == len(calls) - 1
            assert [(row["source"], row["category"], row["text"].strip()) for row in _input_chunks(calls[-1][2])] == [
                ("m1", "明确决定", lead), ("m3", "明确待办", postscript),
            ]


@pytest.mark.parametrize("promoted", [None, "已确认的决定", "明确交办的任务"])
@pytest.mark.parametrize("repetitions", [64, 70])
def test_merge_keeps_topics_separate_from_conclusions_and_todos(app, rig, promoted, repetitions):
    api, store, root = app
    note = "Open discussion with no decision or action. " * repetitions
    table = "Msg_" + md5(PEER.encode()).hexdigest()
    with closing(sqlite3.connect(rig[0] / "message_0.db")) as db, db:
        db.execute(f"DELETE FROM {table}")
        db.execute(f"INSERT INTO {table} VALUES (1, ?, 1, 1, 2, ?, ?, NULL)", (SID + 1, BASE + 1, note))

    def respond(request):
        if request["response_format"]["json_schema"]["name"] == "MinutesPassage":
            return _completion(request, {"type": "讨论内容"})
        if promoted and request["response_format"]["json_schema"]["name"] == "MinutesSummary":
            return _completion(request, {
                "概览": _OVERVIEW, "讨论话题": [], "已确认的决定": [], "明确交办的任务": [],
                promoted: [{"text": "下周一提交方案", "sources": ["m1"]}],
            })
        return _summary(request, source="m1")

    async def exercise():
        async with _client(api) as client:
            result = await client.post(_API, json=_request(format="docx" if promoted else "pdf"))
            if promoted:
                assert result.status_code == 502 and "分段" in result.text
                assert not _artifact_dir(root).exists()
                return
            assert result.status_code == 200, result.text
            document = result.json()["document"]
            assert document["overview"] == _OVERVIEW
            assert document["sections"][0]["points"][0]["sources"][0].startswith("第 1 条")

    with _loopback(respond) as (base, calls):
        _save(store, _profile(base, context_window=8192, model_metadata={
            "structured_output": True, "limit": {"output": 3072},
        }))
        asyncio.run(exercise())
    fragments = [req for _, _, req in calls if req["response_format"]["json_schema"]["name"] == "MinutesFragment"]
    if repetitions == 64:
        assert len(calls) == 2 and len(fragments) == 1
    for fragment in fragments:
        assert list(fragment["response_format"]["json_schema"]["schema"]["properties"]) == [
            "overview", "todos", "conclusions", "topics",
        ]
    final = calls[-1][2]
    assert final["response_format"]["json_schema"]["name"] == "MinutesSummary"
    assert "".join(row["text"] for req in fragments for row in _input_chunks(req)) == note.strip()
    assert [part["topics"][0]["sources"] for part in _input_chunks(final)] == [["m1"]] * len(fragments)


def test_no_source_material_does_not_call_the_model(app):
    api, store, root = app

    async def exercise():
        async with _client(api) as client:
            response = await client.post(_API, json=_request(username="fixture-conversation-not-found"))
            assert response.status_code == 400, response.text
            assert not _artifact_dir(root).exists()

    with _loopback(_summary) as (base, calls):
        _save(store, _profile(base))
        asyncio.run(exercise())
        assert not calls


def test_does_not_follow_provider_redirect_even_to_another_loopback_service(app):
    api, store, root = app

    async def exercise():
        async with _client(api) as client:
            failed = await client.post(_API, json=_request())
            assert failed.status_code == 502, failed.text
            assert not _artifact_dir(root).exists()

    with _loopback(_summary) as target:
        with _loopback(lambda _: (307, {"Location": target[0] + "/chat/completions"}, {})) as direct:
            _save(store, _profile(direct[0]))
            asyncio.run(exercise())
            assert len(direct[1]) == 1
            assert not target[1]


@pytest.mark.parametrize("use_wrong_source", [True, False])
def test_refuses_unmatched_model_references_and_truncated_replies_without_a_file(app, use_wrong_source):
    api, store, root = app

    async def exercise():
        async with _client(api) as client:
            failed = await client.post(_API, json=_request())
            assert failed.status_code == 502, failed.text
            assert ("无效消息来源" if use_wrong_source else "output_truncated") in failed.text
            assert not _artifact_dir(root).exists()

    def respond(request):
        return _summary(request, source="forged-source" if use_wrong_source else None,
                        finish="stop" if use_wrong_source else "length")

    with _loopback(respond) as (base, calls):
        _save(store, _profile(base))
        asyncio.run(exercise())
        assert len(calls) == 1


@pytest.mark.parametrize("format", ["docx", "pdf"])
def test_same_statement_from_one_source_cannot_be_both_decision_and_action(app, format):
    api, store, root = app

    def respond(request):
        source = _input_chunks(request)[0]["source"]
        return _completion(request, {
            "概览": "已确定采用蓝色封面；方彤明天发图。",
            "讨论话题": [],
            "已确认的决定": [{"text": "方彤明天发图。", "sources": [source]}],
            "明确交办的任务": [{"text": "方彤明天发图", "sources": [source]}],
        })

    async def exercise():
        async with _client(api) as client:
            res = await client.post(_API, json=_request(format=format))
            assert res.status_code == 502, res.status_code
            assert "结论与待办" in res.json()["detail"]
            assert not _artifact_dir(root).exists()

    with _loopback(respond) as (base, calls):
        _save(store, _profile(base))
        asyncio.run(exercise())
        assert len(calls) == 1


@pytest.mark.parametrize("format", ["docx", "pdf"])
def test_overview_alone_cannot_publish_minutes_without_a_citation(app, format):
    api, store, root = app

    def respond(request):
        return _completion(request, {
            "概览": "是否改期尚未确定。", "讨论话题": [], "已确认的决定": [], "明确交办的任务": [],
        })

    async def exercise():
        async with _client(api) as client:
            response = await client.post(_API, json=_request(format=format))
            assert response.status_code == 502, response.text
            assert "没有提供带来源的要点" in response.json()["detail"]
            assert not _artifact_dir(root).exists()

    with _loopback(respond) as (base, calls):
        _save(store, _profile(base))
        asyncio.run(exercise())
        assert len(calls) == 1


def test_reports_missing_model_sections_instead_of_treating_them_as_empty(app):
    api, store, root = app

    def respond(request):
        schema = request["response_format"]["json_schema"]["schema"]
        assert list(schema["properties"]) == schema["required"] == ["概览", "明确交办的任务", "已确认的决定", "讨论话题"]
        status, headers, response = _summary(request)
        message = response["choices"][0]["message"]
        summary = json.loads(message["content"])
        del summary["已确认的决定"]
        message["content"] = json.dumps(summary)
        return status, headers, response

    async def exercise():
        async with _client(api) as client:
            result = await client.post(_API, json=_request())
            assert result.status_code == 502 and "output_invalid" in result.text
            assert not _artifact_dir(root).exists()

    with _loopback(respond) as (base, calls):
        _save(store, _profile(base, model_metadata={"structured_output": True}))
        asyncio.run(exercise())
        assert len(calls) == 1
    usage, = store.list("usage", account=ACCOUNT)
    assert usage["validation_errors"] == [{"path": ["已确认的决定"], "type": "missing"}]


@pytest.mark.parametrize("long", [False, True])
def test_application_lock_revocation_while_waiting_for_model_never_publishes_word(app, rig, long):
    api, store, root = app
    request_arrived = threading.Event()
    release_response = threading.Event()
    if long:
        table = "Msg_" + md5(PEER.encode()).hexdigest()
        with closing(sqlite3.connect(rig[0] / "message_0.db")) as db, db:
            db.execute(f"DELETE FROM {table}")
            db.execute(f"INSERT INTO {table} VALUES (1, ?, 1, 1, 2, ?, ?, NULL)",
                       (SID + 1, BASE + 1, "等待中。\n" + "备查材料。" * 3000))

    def respond(request):
        request_arrived.set()
        assert release_response.wait(timeout=5)
        if long:
            return _completion(request, {"type": "讨论内容"})
        return _summary(request)

    async def exercise():
        async with _client(api) as client:
            request = asyncio.create_task(client.post(_API, json=_request()))
            try:
                assert await asyncio.to_thread(request_arrived.wait, 4)
                get_credential_vault().lock_session(output_dir=root)
                interrupted = await asyncio.wait_for(request, timeout=4)
                assert interrupted.status_code == 423, interrupted.text
                assert not _artifact_dir(root).exists()
            finally:
                release_response.set()

    with _loopback(respond) as (base, calls):
        _save(store, _profile(base))
        asyncio.run(exercise())
        assert len(calls) == 1
        if long:
            assert _passage_text(calls[0][2]) == "等待中。\n"
