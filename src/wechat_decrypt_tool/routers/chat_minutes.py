"""Chat minutes: exact source scope, authorized model invocation and managed export."""
from __future__ import annotations

import asyncio
import os
import re
import stat
import tempfile
from pathlib import Path
from typing import Literal
from urllib.parse import quote
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..access_control import local_only
from ..account_workers import account_to_thread
from ..ai.agent_tools import normalize
from ..ai.providers import ProviderFailure
from ..ai.service import get_ai_service
from ..chat_helpers import _resolve_account_dir
from ..ai.model_access import target
from ..ai.model_selection import SelectedModel, profile_choices, reference, selected_profile
from ..chat_minutes import RECENT_LIMIT, recent_minutes_messages, summarize_chat_minutes
from ..chat_minutes_docx import build_minutes_docx
from ..credential_vault import get_credential_vault
from ..export_crypto import _publish_temp_file
from ..snapshot_registry import SnapshotRegistryError, _check_ancestors, begin_account_work
from .ai_request import watch_request
from .chat import search_chat_messages


router = APIRouter(prefix="/api/chat/minutes", dependencies=[Depends(local_only)])
_DOCX_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
_MAX_DOCX_BYTES = 8 * 1024 * 1024


class MinutesHit(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    username: str = Field(min_length=1, max_length=256)
    id: str = Field(min_length=1, max_length=512)


class MinutesSearch(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    keyword: str = Field(max_length=512)
    hits: list[MinutesHit] = Field(min_length=1, max_length=RECENT_LIMIT)
    start_time: int | None = Field(None, ge=0)
    end_time: int | None = Field(None, ge=0)
    render_types: str | None = Field(None, min_length=1, max_length=250)
    sender: str | None = Field(None, min_length=1, max_length=256)

    @model_validator(mode="after")
    def validate_criteria(self):
        if not self.keyword and not any(part.strip() for part in (self.render_types or "").split(",")):
            raise ValueError("请指定关键词或消息类型。")
        if self.start_time is not None and self.end_time is not None and self.start_time > self.end_time:
            raise ValueError("开始时间不能晚于结束时间。")
        return self


class ChatMinutesRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    account: str = Field(min_length=1, max_length=160)
    username: str = Field(min_length=1, max_length=256)
    selected_model: SelectedModel
    follow: bool
    format: Literal["docx", "pdf"]
    search: MinutesSearch | None = None

    @model_validator(mode="after")
    def validate_search_identity(self):
        if self.search is not None:
            ids = {hit.id for hit in self.search.hits}
            if len(ids) != len(self.search.hits) or any(hit.username != self.username for hit in self.search.hits):
                raise ValueError("搜索纪要只能使用当前会话的不重复命中。")
        return self


def _account(requested: str) -> Path:
    try:
        path = _resolve_account_dir(requested).absolute()
        if path.name != requested:
            raise ValueError("必须指定当前账号的准确目录名。")
    except ValueError as error:
        raise HTTPException(400, str(error)) from error
    return path


def _checkpoint(epoch: int) -> None:
    if not get_credential_vault().request_epoch_is_current(epoch):
        raise HTTPException(423, "应用已锁定，请解锁后重新生成纪要。")


async def _minutes_matches(request: Request, data: ChatMinutesRequest, checkpoint) -> list[dict]:
    scope = data.search
    # Replay keyword-mode criteria, including type-only filters. A changed index
    # must not broaden the scope or cause us to trust renderer-supplied text.
    result = await search_chat_messages(
        request, q=scope.keyword, account=data.account, username=data.username, sender=scope.sender,
        render_types=scope.render_types, start_time=scope.start_time, end_time=scope.end_time, limit=200,
        source="decrypted", strict_paging=True, retrieval_mode="keyword",
    )
    checkpoint()
    if result.get("retrievalMode") != "keyword":
        raise HTTPException(409, "搜索范围已变化，请重新执行关键词搜索。")
    evidence = {
        message["anchor"]: message for raw in result["hits"]
        if (message := normalize(data.account, data.username, raw)) and message["username"] == data.username
    }
    selected = {hit.id for hit in scope.hits}
    if not selected.issubset(evidence):
        raise HTTPException(409, "搜索结果已经改变，请重新搜索后生成纪要。")
    # Keyword search returns newest first, including sort_seq and local_id ties.
    return [evidence[anchor] for anchor in reversed(evidence) if anchor in selected]


def _docx_path(account: Path, id: str) -> Path:
    if not re.fullmatch(r"[0-9a-f]{32}", id):
        raise HTTPException(404, "未找到该纪要。")
    path = account.parents[1] / "exports" / account.name / "minutes" / (id + ".docx")
    _check_ancestors(path)
    return path


def _publish_docx(path: Path, content: bytes, epoch: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(prefix=".minutes-", suffix=".part", dir=path.parent, delete=False) as stream:
        temp = Path(stream.name)
        try:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        except BaseException:
            stream.close()
            temp.unlink(missing_ok=True)
            raise
    try:
        if not get_credential_vault().run_if_request_epoch_current(
            epoch, lambda: _publish_temp_file(temp, path, overwrite=False),
        ):
            raise HTTPException(423, "应用已锁定，未保存纪要。")
    finally:
        temp.unlink(missing_ok=True)


@router.get("/models")
def get_minutes_models():
    service = get_ai_service()
    with service.store.lock:
        profiles = [dict(id=p["id"], name=p["name"], model=p["model"], revision=p["revision"],
                         saved_models=p.get("saved_models", []), plan=p.get("provider") == "chatgpt")
                    for p in profile_choices(service.store)[0]]
        try:
            effective = reference(selected_profile(service.models, "minutes"))
        except ProviderFailure as error:
            return {"profiles": profiles, "error": str(error)}
        return {"profiles": profiles, "effective": effective}


@router.post("")
async def create_chat_minutes(data: ChatMinutesRequest, request: Request):
    epoch = request.state.app_lock_request_epoch

    def checkpoint():
        _checkpoint(epoch)

    checkpoint()
    account_dir = _account(data.account)
    service = get_ai_service()
    lease = None
    try:
        profile = target(service.models, data.account, "minutes",
                         explicit=None if data.follow else data.selected_model)
        if reference(profile) != data.selected_model:
            raise ProviderFailure("纪要模型已变更，请重新选择。", reason="scope_changed")
        lease = begin_account_work(account_dir)
        async with asyncio.timeout(120):
            if data.search is None:
                messages = await watch_request(request, account_to_thread(
                    account_dir, recent_minutes_messages, data.account, data.username, checkpoint,
                ), checkpoint)
                label = "当前会话的最近消息（最多 80 条）"
            else:
                messages = await watch_request(request, _minutes_matches(request, data, checkpoint), checkpoint)
                label = "当前会话选中的关键词搜索结果" if data.search.keyword else "当前会话选中的筛选结果"
            document = await watch_request(request, summarize_chat_minutes(
                service.models, profile, messages, data.account, label, checkpoint,
            ), checkpoint)
            id = uuid4().hex
            result = {"id": id, "filename": f"{id}.{data.format}"}
            if data.format == "docx":
                bytes_ = await watch_request(request, asyncio.to_thread(build_minutes_docx, document), checkpoint)
                _publish_docx(_docx_path(account_dir, id), bytes_, epoch)
            else:
                result["document"] = document
            return result
    except ProviderFailure as error:
        raise HTTPException(502, f"{error.reason}：{error}") from error
    except TimeoutError as error:
        raise HTTPException(504, "模型生成纪要超时，未保存文件。") from error
    except SnapshotRegistryError as error:
        raise HTTPException(409, str(error)) from error
    except ValueError as error:
        raise HTTPException(400, str(error)) from error
    finally:
        if lease is not None:
            lease.release()


@router.get("/{id}/download")
def download_chat_minutes(id: str, account: str):
    directory = _account(account)
    lease = begin_account_work(directory)
    try:
        path = _docx_path(directory, id)
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or not 4 <= info.st_size <= _MAX_DOCX_BYTES:
            raise HTTPException(409, "该纪要不再是有效的受管 Word 文件。")
        # These generated documents are small. Deliver the verified bytes, not
        # another open of a pathname that might have changed after verification.
        with path.open("rb") as stream:
            opened = os.fstat(stream.fileno())
            if (opened.st_dev, opened.st_ino, opened.st_nlink) != (info.st_dev, info.st_ino, 1):
                raise HTTPException(409, "纪要文件在读取时已变更。")
            content = stream.read(_MAX_DOCX_BYTES + 1)
        if len(content) != info.st_size or not content.startswith(b"PK\x03\x04"):
            raise HTTPException(409, "该纪要不再是有效的 Word 文件。")
    except FileNotFoundError as error:
        raise HTTPException(404, "未找到该纪要。") from error
    except SnapshotRegistryError as error:
        raise HTTPException(409, "纪要目录已变更，读取已停止。") from error
    finally:
        lease.release()
    return Response(content, media_type=_DOCX_TYPE, headers={
        "Content-Disposition": "attachment; filename*=UTF-8''" + quote("聊天纪要.docx"),
    })
