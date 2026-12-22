"""Tests for Task #22: Agent answers and Local Library reports exported to DOCX & structured PDF."""
from __future__ import annotations

from io import BytesIO
from urllib.parse import unquote
from xml.etree import ElementTree
from zipfile import ZipFile

from docx import Document
from docx.oxml.ns import qn
from docx.shared import Mm
from fastapi.testclient import TestClient
import pytest

from tools.seed_ui_search import A, EPOCH, OTHER, PEER, seed
from wechat_decrypt_tool import credential_vault
from wechat_decrypt_tool.ai import agent_service, providers, service
from wechat_decrypt_tool.ai.storage import AIStore
from wechat_decrypt_tool.api import app
from wechat_decrypt_tool.library_service import LibraryService

SRC_1 = "111111111111111111111111"
SRC_2 = "222222222222222222222222"
SRC_3 = "333333333333333333333333"
PERSON_1 = "aaaaaaaaaaaaaaaaaaaaaaaa"


@pytest.fixture
def export_env(tmp_path, monkeypatch):
    root = tmp_path / "output"
    monkeypatch.setenv("WECHAT_TOOL_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("WECHAT_TOOL_OUTPUT_DIR", str(root))
    seed(root)
    store = AIStore(root / "ai")
    ai_svc = service.AIService(store=store)
    ag_svc = agent_service.AgentService(ai_svc)
    monkeypatch.setattr(service, "_service", ai_svc)
    monkeypatch.setattr(agent_service, "_agent", ag_svc)

    # Guard: exporting DOCX/PDF must NEVER invoke any LLM model client.
    model_calls: list[tuple] = []

    def forbid_model_call(*args, **kwargs):
        model_calls.append((args, kwargs))
        raise AssertionError("Export must execute with 0 model calls")

    monkeypatch.setattr(providers.ModelService, "client", forbid_model_call)
    monkeypatch.setattr(providers.ModelService, "invoke", forbid_model_call)
    monkeypatch.setattr(providers.ModelService, "models", forbid_model_call)
    monkeypatch.setattr(providers.ModelService, "catalog", forbid_model_call)

    client = TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 8080))
    try:
        yield client, store, ag_svc, model_calls
    finally:
        client.close()


def _seed_completed_run(store: AIStore, ag_svc: agent_service.AgentService, *, account: str = A, run_id: str = "run-export-1"):
    thread_id = f"thread-{run_id}"
    answer_text = (
        f"经核对，[[person:{PERSON_1}]]已确认三项关键进度："
        f"方案定稿 [[{SRC_1}]]、接口联调 [[{SRC_2}]] 以及风险复核 [[{SRC_3}]]。"
    )
    thread = {
        "id": thread_id,
        "account": account,
        "username": PEER,
        "title": "项目进度与风险核对",
        "scope": [PEER, OTHER],
        "scope_revision": 1,
        "messages": [
            {"id": "u1", "role": "user", "text": "请汇总项目进度与风险并附上原文出处", "run_id": run_id},
            {"id": f"answer:{run_id}", "role": "assistant", "text": answer_text, "run_id": run_id},
        ],
        "latest_run": run_id,
        "created": EPOCH,
        "updated_at": EPOCH + 30,
    }
    store.put("agent_thread", thread)

    evidence_rows = [
        {
            "source": SRC_1,
            "username": PEER,
            "name": "林舟",
            "sender": "林舟",
            "sender_id": PEER,
            "time": EPOCH - 300,
            "text": "第一条原文：架构方案已在周三例会定稿。",
            "anchor": "message_0:Msg_peer:101",
            "kind": "chat",
        },
        {
            "source": SRC_2,
            "username": OTHER,
            "name": "设计小组",
            "sender": "陈青",
            "sender_id": "wxid_chen",
            "time": EPOCH - 180,
            "text": "第二条原文：后端接口联调预计周五下午完成。",
            "anchor": "message_0:Msg_other:202",
            "kind": "chat",
        },
        {
            "source": SRC_3,
            "username": PEER,
            "name": "林舟",
            "sender": "我",
            "sender_id": account,
            "time": EPOCH - 60,
            "text": "第三条原文：需补充跨账号权限与锁屏回归测试 <script>alert(1)</script>。",
            "anchor": "message_0:Msg_peer:303",
            "kind": "chat",
        },
    ]
    ev = ag_svc.workspace.evidence(run_id)
    for row in evidence_rows:
        ev[row["source"]] = row

    run = {
        "id": run_id,
        "account": account,
        "thread_id": thread_id,
        "status": "completed",
        "engine_version": 3,
        "version": 1,
        "input_digest": "项目进度与风险汇总",
        "answer": answer_text,
        "created": EPOCH,
        "started_at": EPOCH,
        "finished_at": EPOCH + 25,
        "updated_at": EPOCH + 25,
        "query_scope": [PEER, OTHER],
        "query_filters": {"keyword": "进度"},
        "time_range": {"start": EPOCH - 3600, "end": EPOCH},
        "timezone_offset": 28800,
        "read_count": 24,
        "coverage_state": "partial",
        "observations": [
            {"warning": "设计小组近 30 天消息超出单次读取上限，部分早期记录未纳入。"},
            {"username": OTHER, "has_more": True},
        ],
        "timeline": [],
        "references": {
            PERSON_1: {
                "id": PERSON_1,
                "kind": "person",
                "name": "林舟",
                "username": PEER,
                "sources": [SRC_1],
            },
            "bbbbbbbbbbbbbbbbbbbbbbbb": {
                "id": "bbbbbbbbbbbbbbbbbbbbbbbb",
                "kind": "public_web",
                "title": "外部行业参考报告",
                "source": "公开研报",
                "published_date": "2026-12-01",
                "url": "https://example.test/public-report",
                "snippet": "仅供待核实参考，不应成为可点击外链。",
            },
        },
        "public_references": [
            {
                "id": "bbbbbbbbbbbbbbbbbbbbbbbb",
                "kind": "public_web",
                "title": "外部行业参考报告",
                "source": "公开研报",
                "published_date": "2026-12-01",
                "url": "https://example.test/public-report",
                "snippet": "仅供待核实参考，不应成为可点击外链。",
            }
        ],
        "profile": {"name": "本地分析服务", "provider": "local", "model": "qwen-local", "model_id": "qwen-local"},
    }
    store.put("agent_run", run)
    return run


def _assert_valid_offline_docx(raw_bytes: bytes) -> tuple[Document, str]:
    assert raw_bytes.startswith(b"PK\x03\x04")
    with ZipFile(BytesIO(raw_bytes)) as archive:
        names = set(archive.namelist())
        assert "word/document.xml" in names
        for rel_name in names:
            if rel_name.endswith(".rels"):
                rel_tree = ElementTree.fromstring(archive.read(rel_name))
                assert all(rel.get("TargetMode") != "External" for rel in rel_tree)
        xml_root = ElementTree.fromstring(archive.read("word/document.xml"))
        assert not xml_root.findall(".//" + qn("w:hyperlink"))
        assert not xml_root.findall(".//" + qn("w:instrText"))
        assert not xml_root.findall(".//" + qn("w:pageBreakBefore"))
        xml_text = "".join(xml_root.itertext())

    doc = Document(BytesIO(raw_bytes))
    assert doc.core_properties.author == "xwechat"
    page = doc.sections[0]
    assert abs(page.page_width - Mm(210)) <= 635
    assert abs(page.page_height - Mm(297)) <= 635
    for style_name in {p.style.name for p in doc.paragraphs}:
        rfonts = doc.styles[style_name].element.rPr.rFonts
        assert rfonts.get(qn("w:eastAsia")) == "Microsoft YaHei"
        assert not any(attr.lower().endswith("theme") for attr in rfonts.attrib)
    return doc, xml_text


def test_saved_edited_report_exports_docx_and_pdf_with_3_citations_and_zero_model_calls(export_env) -> None:
    client, store, ag_svc, model_calls = export_env
    _seed_completed_run(store, ag_svc)
    params = {"account": A}

    folder_id = client.post("/api/library/folders", params=params, json={"name": "专题汇报"}).json()["id"]
    created = client.post(
        "/api/library/items",
        params=params,
        json={
            "folder_id": folder_id,
            "kind": "report",
            "title": "季度项目复盘报告",
            "notes": "人工补充说明：周五前再次确认联调结果。",
            "tags": ["复盘", "重点"],
            "run_id": "run-export-1",
        },
    )
    assert created.status_code == 200, created.text
    item_id = created.json()["id"]

    # Edit the saved report body so user_edited becomes True and verified becomes True.
    edited_body = (
        f"人工修订结论：确认三项里程碑均已落盘（详见 [[{SRC_1}]]、[[{SRC_2}]]、[[{SRC_3}]]）。"
    )
    patched = client.patch(
        f"/api/library/items/{item_id}",
        params=params,
        json={"content": edited_body, "verified": True},
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["user_edited"] is True

    # 1) Export as Word (.docx)
    docx_resp = client.get(f"/api/library/items/{item_id}/export", params={**params, "format": "docx"})
    assert docx_resp.status_code == 200, docx_resp.text
    assert docx_resp.headers["content-type"].startswith(
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    )
    assert docx_resp.headers.get("x-content-type-options") == "nosniff"
    assert "季度项目复盘报告.docx" in unquote(docx_resp.headers["content-disposition"])

    doc, xml_text = _assert_valid_offline_docx(docx_resp.content)
    assert doc.paragraphs[0].style.name == "Title"
    assert doc.paragraphs[0].text == "季度项目复盘报告"

    # Scope, coverage warnings, human-edited marker, edited + original body, notes, tags
    assert "林舟" in xml_text and "设计小组" in xml_text
    assert "仅覆盖部分范围 · 已读取 24 条" in xml_text
    assert "设计小组近 30 天消息超出单次读取上限，部分早期记录未纳入。" in xml_text
    assert "部分范围仍有未读取的消息，当前回答仅依据已读取资料。" in xml_text
    assert "已人工编辑" in xml_text
    assert "人工修订结论" in xml_text
    assert "原始分析回答" in xml_text
    assert "经核对，林舟已确认三项关键进度" in xml_text
    assert "人工补充说明：周五前再次确认联调结果。" in xml_text
    assert "复盘, 重点" in xml_text
    assert "本地分析服务" in xml_text and "qwen-local" in xml_text

    # 3 numbered citations with conversation, sender, time, excerpt, anchor, and literal script text
    assert "原消息引用证据（共 3 条）" in xml_text
    assert "[1] · 林舟 · 林舟" in xml_text
    assert "第一条原文：架构方案已在周三例会定稿。" in xml_text
    assert "message_0:Msg_peer:101" in xml_text
    assert "[2] · 设计小组 · 陈青" in xml_text
    assert "第二条原文：后端接口联调预计周五下午完成。" in xml_text
    assert "message_0:Msg_other:202" in xml_text
    assert "[3] · 林舟 · 我" in xml_text
    assert "第三条原文：需补充跨账号权限与锁屏回归测试 <script>alert(1)</script>。" in xml_text
    assert "message_0:Msg_peer:303" in xml_text

    # Inline citation markers are resolved to human-readable numbered labels (no raw 24-hex IDs in body text)
    assert f"[[{SRC_1}]]" not in xml_text
    assert "〔1 · 林舟 · 林舟〕" in xml_text
    assert "〔2 · 设计小组 · 陈青〕" in xml_text
    assert "〔3 · 林舟 · 我〕" in xml_text

    # Public reference preserved as unverified literal text (never hyperlink)
    assert "外部行业参考报告（公开资料依据（待核实））" in xml_text
    assert "https://example.test/public-report" in xml_text

    # 2) Export as structured PDF payload for Electron printToPDF pipeline
    pdf_resp = client.get(f"/api/library/items/{item_id}/export", params={**params, "format": "pdf"})
    assert pdf_resp.status_code == 200, pdf_resp.text
    payload = pdf_resp.json()
    assert payload["filename"] == "季度项目复盘报告.pdf"
    pdf_doc = payload["document"]
    assert pdf_doc["title"] == "季度项目复盘报告"
    assert "已由人工编辑" in pdf_doc["edit_notice"]
    assert any(m["label"] == "正文编辑状态" and "已人工编辑" in m["value"] for m in pdf_doc["metadata"])
    assert any("设计小组近 30 天消息超出单次读取上限" in w for w in pdf_doc["warnings"])
    assert any(s["title"] == "原始分析回答" for s in pdf_doc["sections"])
    assert [c["number"] for c in pdf_doc["citations"]] == [1, 2, 3]
    assert [c["conversation"] for c in pdf_doc["citations"]] == ["林舟", "设计小组", "林舟"]
    assert [c["sender"] for c in pdf_doc["citations"]] == ["林舟", "陈青", "我"]
    assert all(c["time"] and c["anchor"] and c["account"] == A for c in pdf_doc["citations"])

    assert model_calls == []


def test_unsaved_agent_run_exports_directly_without_saving_or_model_calls(export_env) -> None:
    client, store, ag_svc, model_calls = export_env
    _seed_completed_run(store, ag_svc, run_id="run-direct-1")
    params = {"account": A}

    before_item_ids = {entry["id"] for entry in client.get("/api/library/items", params=params).json()}

    # Direct DOCX export without creating any library folder or item
    docx_resp = client.get("/api/library/runs/run-direct-1/export", params={**params, "format": "docx"})
    assert docx_resp.status_code == 200, docx_resp.text
    assert "项目进度与风险汇总.docx" in unquote(docx_resp.headers["content-disposition"])

    doc, xml_text = _assert_valid_offline_docx(docx_resp.content)
    assert doc.paragraphs[0].text == "项目进度与风险汇总"
    assert "未保存的 AI 助手原始回答（未人工编辑）" in xml_text
    assert "设计小组近 30 天消息超出单次读取上限" in xml_text
    assert "原消息引用证据（共 3 条）" in xml_text
    assert "第一条原文：架构方案已在周三例会定稿。" in xml_text
    assert "第二条原文：后端接口联调预计周五下午完成。" in xml_text
    assert "第三条原文：需补充跨账号权限与锁屏回归测试 <script>alert(1)</script>。" in xml_text
    assert "原始分析回答" not in xml_text

    # Direct PDF structured payload export
    pdf_resp = client.get("/api/library/runs/run-direct-1/export", params={**params, "format": "pdf"})
    assert pdf_resp.status_code == 200, pdf_resp.text
    payload = pdf_resp.json()
    assert payload["filename"] == "项目进度与风险汇总.pdf"
    assert payload["document"]["title"] == "项目进度与风险汇总"
    assert "未人工编辑" in payload["document"]["edit_notice"]
    assert [c["number"] for c in payload["document"]["citations"]] == [1, 2, 3]

    # Verify zero new library items were persisted and zero model calls occurred
    after_item_ids = {entry["id"] for entry in client.get("/api/library/items", params=params).json()}
    assert after_item_ids == before_item_ids
    assert model_calls == []


def test_export_enforces_account_isolation_lock_status_and_validation_boundaries(export_env, monkeypatch) -> None:
    client, store, ag_svc, model_calls = export_env
    _seed_completed_run(store, ag_svc, run_id="run-iso-1")

    folder_id = client.post("/api/library/folders", params={"account": A}, json={"name": "隔离夹"}).json()["id"]
    item_id = client.post(
        "/api/library/items",
        params={"account": A},
        json={"folder_id": folder_id, "kind": "report", "title": "账号甲报告", "run_id": "run-iso-1"},
    ).json()["id"]

    # Cross-account isolation: another account cannot export account A's run or item
    other_account = "wxid_other_account"
    with store.transaction() as db:
        LibraryService(service.get_ai_service(), lambda value: value).put(
            db,
            "library_folder",
            {"id": "other-folder", "account": other_account, "name": "乙夹", "created_at": 1, "updated_at": 1},
        )
    assert client.get(f"/api/library/items/{item_id}/export", params={"account": other_account, "format": "docx"}).status_code == 404
    assert client.get("/api/library/runs/run-iso-1/export", params={"account": other_account, "format": "pdf"}).status_code == 404

    # Incomplete run returns 409
    store.put(
        "agent_run",
        {"id": "run-pending", "account": A, "thread_id": "thread-run-iso-1", "status": "running", "answer": ""},
    )
    assert client.get("/api/library/runs/run-pending/export", params={"account": A, "format": "docx"}).status_code == 409

    # Unsupported format returns 422
    assert client.get(f"/api/library/items/{item_id}/export", params={"account": A, "format": "exe"}).status_code == 422

    # Control characters in report content fail explicitly with 422 instead of corrupt DOCX
    svc = LibraryService(service.get_ai_service(), lambda value: value)
    with store.transaction() as db:
        bad_item = svc.get(db, "library_item", item_id, A)
        bad_item["content"] = "含非法空字节\x00正文"
        svc.put(db, "library_item", bad_item)
    assert client.get(f"/api/library/items/{item_id}/export", params={"account": A, "format": "docx"}).status_code == 422
    assert client.get(f"/api/library/items/{item_id}/export", params={"account": A, "format": "pdf"}).status_code == 422

    # App lock blocks both item and run exports with HTTP 423
    vault = credential_vault.get_credential_vault()
    orig_authorize = vault.authorize_request
    monkeypatch.setattr(vault, "authorize_request", lambda: (0, "APP_LOCK_LOCKED"))
    assert client.get(f"/api/library/items/{item_id}/export", params={"account": A, "format": "docx"}).status_code == 423
    assert client.get("/api/library/runs/run-iso-1/export", params={"account": A, "format": "pdf"}).status_code == 423

    # Missing original citation evidence between public_run and workspace read fails explicitly with 409
    monkeypatch.setattr(vault, "authorize_request", orig_authorize)
    orig_evidence = ag_svc.workspace.evidence
    first_call = True

    class _MissingSecondEvidence:
        def __init__(self, inner):
            self._inner = inner

        def get_many(self, keys):
            nonlocal first_call
            data = self._inner.get_many(keys)
            if first_call:
                first_call = False
                return data
            return {k: v for k, v in data.items() if k != SRC_2}

        def __len__(self):
            return len(self._inner)

        def __getattr__(self, name):
            return getattr(self._inner, name)

    monkeypatch.setattr(ag_svc.workspace, "evidence", lambda rid: _MissingSecondEvidence(orig_evidence(rid)))
    assert client.get("/api/library/runs/run-iso-1/export", params={"account": A, "format": "docx"}).status_code == 409
    monkeypatch.setattr(ag_svc.workspace, "evidence", orig_evidence)

    # Unresolved citation ID in answer is explicitly marked rather than silently stripped
    del ag_svc.workspace.evidence("run-iso-1")[SRC_2]
    unresolved_resp = client.get("/api/library/runs/run-iso-1/export", params={"account": A, "format": "docx"})
    assert unresolved_resp.status_code == 200
    _, unresolved_xml = _assert_valid_offline_docx(unresolved_resp.content)
    assert f"〔来源待核实：{SRC_2}〕" in unresolved_xml
    assert model_calls == []


def test_non_report_saved_ocr_item_exports_docx_with_ocr_warning_and_source(export_env) -> None:
    client, store, _ag_svc, model_calls = export_env
    svc = LibraryService(service.get_ai_service(), lambda value: value)
    with store.transaction() as db:
        svc.put(db, "library_folder", {"id": "f-ocr", "account": A, "name": "OCR夹", "created_at": 1, "updated_at": 1})
        svc.put(
            db,
            "library_item",
            {
                "id": "item-ocr",
                "account": A,
                "folder_id": "f-ocr",
                "kind": "extracted_text",
                "title": "合同扫描件",
                "content": "甲方与乙方确认交付时间。",
                "notes": "已抽检第二页",
                "tags": ["合同"],
                "verified": True,
                "user_edited": False,
                "source": {
                    "username": PEER,
                    "anchor": "message_0:Msg_peer:501",
                    "text": "[图片]",
                    "sender": "林舟",
                    "create_time": EPOCH,
                    "render_type": "image",
                },
                "extraction": {
                    "status": "complete",
                    "complete": True,
                    "extraction_method": "local_ocr",
                    "ocr_units": 2,
                    "file_hash": "a" * 64,
                    "version": 1,
                    "ocr_engine": "rapidocr",
                    "cache_token": "b" * 64,
                    "updated": EPOCH,
                },
                "report": None,
                "created_at": 1,
                "updated_at": 1,
            },
        )
    resp = client.get("/api/library/items/item-ocr/export", params={"account": A, "format": "docx"})
    assert resp.status_code == 200, resp.text
    _, xml_text = _assert_valid_offline_docx(resp.content)
    assert "合同扫描件" in xml_text
    assert "甲方与乙方确认交付时间。" in xml_text
    assert "OCR 文字可能有误，请核对原图" in xml_text
    assert "message_0:Msg_peer:501" in xml_text
    assert model_calls == []


def test_restored_only_account_report_exports_without_chat_database(export_env) -> None:
    client, store, _ag_svc, model_calls = export_env
    orphan = "wxid_restored_only_export"
    svc = LibraryService(service.get_ai_service(), lambda value: value)
    with store.transaction() as db:
        svc.put(
            db,
            "library_folder",
            {"id": "f-orphan", "account": orphan, "name": "恢复专题", "created_at": 1, "updated_at": 1},
        )
        svc.put(
            db,
            "library_item",
            {
                "id": "item-orphan",
                "account": orphan,
                "folder_id": "f-orphan",
                "kind": "report",
                "title": "恢复账号报告",
                "content": f"离线恢复结论 [[{SRC_1}]]",
                "notes": "",
                "tags": ["恢复"],
                "verified": False,
                "user_edited": False,
                "source": None,
                "report": {
                    "id": "old-run",
                    "answer": f"离线恢复结论 [[{SRC_1}]]",
                    "query_scope": ["wxid_friend_offline"],
                    "coverage_state": "complete",
                    "coverage_warnings": [],
                    "citations": [
                        {
                            "source": SRC_1,
                            "username": "wxid_friend_offline",
                            "sender": "离线好友",
                            "time": EPOCH,
                            "text": "恢复副本中的引用消息",
                            "anchor": "message_0:Msg_x:1",
                        }
                    ],
                    "evidence": [
                        {
                            "source": SRC_1,
                            "username": "wxid_friend_offline",
                            "sender": "离线好友",
                            "time": EPOCH,
                            "text": "恢复副本中的引用消息",
                            "anchor": "message_0:Msg_x:1",
                        }
                    ],
                    "references": [],
                    "model_metadata": {"profile": {"model": "offline-model"}},
                },
                "created_at": 1,
                "updated_at": 1,
            },
        )

    docx_resp = client.get("/api/library/items/item-orphan/export", params={"account": orphan, "format": "docx"})
    assert docx_resp.status_code == 200, docx_resp.text
    _, xml_text = _assert_valid_offline_docx(docx_resp.content)
    assert "恢复账号报告" in xml_text
    assert "未人工编辑" in xml_text
    assert "恢复副本中的引用消息" in xml_text

    pdf_resp = client.get("/api/library/items/item-orphan/export", params={"account": orphan, "format": "pdf"})
    assert pdf_resp.status_code == 200, pdf_resp.text
    assert pdf_resp.json()["document"]["citations"][0]["text"] == "恢复副本中的引用消息"
    assert model_calls == []
