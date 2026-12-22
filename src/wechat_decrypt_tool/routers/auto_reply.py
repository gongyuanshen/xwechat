"""Local-only automatic reply configuration and explicit native run controls."""
import asyncio
from contextlib import contextmanager
from dataclasses import asdict
from typing import Annotated, Literal, Optional

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StringConstraints, field_validator, model_validator

from .ai import account_name, local_only
from .chat_send import get_wechat_bridge
from ..wechat_ui_bridge import WeChatWindowBinding
from ..ai.auto_reply import AutoReplyError
from ..ai.contact_graph import RelationGraphRequest, handle as handle_relation_graph
from ..ai.reply_assist import Assistance, followup_windows
from ..ai.reply_style import FeedbackTag, InvalidStyleRecord

router = APIRouter(prefix="/api/ai/auto-reply", dependencies=[Depends(local_only)])
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=256)]


def get_auto_reply_service():
    from ..ai.auto_reply import get_auto_reply_service as get_service
    return get_service()


@contextmanager
def _translate_style_errors():
    try:
        yield
    except InvalidStyleRecord as exc:
        raise AutoReplyError(str(exc), code="AUTO_REPLY_STYLE_RECORD_CORRUPT", status_code=409) from exc


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SessionInput(Input):
    session_id: Name
    target_name: Name
    enabled: StrictBool = False
    group_trigger: Literal["mentions", "all", "members"] = "mentions"
    group_members: list[str] = Field(default_factory=list)
    reuse_summary: StrictBool = False
    assist: Assistance | None = None

    @field_validator("session_id", "target_name")
    @classmethod
    def single_line(cls, value):
        if any(char in value for char in ("\n", "\r", "\x00")):
            raise ValueError("会话 ID 和定位名称必须为单行文本")
        return value


class ConfigInput(Input):
    proof: str = ""
    resume: list[str] = Field(default_factory=list)
    account: Name
    version: int = Field(ge=0)
    profile_id: str = ""
    model_id: str = ""
    profile_revision: int | None = Field(None, gt=0)
    system_prompt: str = Field(default="", max_length=16000)
    reasoning_effort: str | None = None
    thinking_mode: str | None = None
    thinking_budget: int | None = Field(default=None, gt=0)
    sessions: list[SessionInput] = Field(default_factory=list)

    @field_validator("sessions")
    @classmethod
    def unique_sessions(cls, values):
        if len({item.session_id for item in values}) != len(values):
            raise ValueError("会话名单不能包含重复的会话 ID")
        return values


class BindingInput(Input):
    pid: int = Field(gt=0, strict=True)
    process_created_at: float = Field(gt=0, allow_inf_nan=False)
    hwnd: int = Field(gt=0, strict=True)
    tid: int = Field(default=0, ge=0, strict=True)
    module_sha256: str = Field(default="", max_length=64)
    native_account_id: str = Field(default="", max_length=256)
    wechat_version: str = Field(default="", max_length=64)


class ConfirmedInput(Input):
    account: Name
    confirmed: StrictBool

    @field_validator("confirmed")
    @classmethod
    def account_confirmed(cls, value):
        if not value:
            raise ValueError("启用前请确认数据账号与当前微信登录账号一致")
        return value


class StartInput(ConfirmedInput):
    binding: BindingInput


class StopInput(Input):
    account: Name


class ResumeInput(ConfirmedInput):
    session_id: Name
    reset_baseline: StrictBool = False


class ReviewInput(Input):
    account: Name
    attempt_id: Name
    conclusion: Literal["sent", "not_sent", "uncertain"]


class DraftInput(Input):
    account: Name
    attempt_id: Name
    session_id: Name


class DraftVersion(DraftInput):
    draft_digest: str = Field(pattern=r'^[0-9a-f]{64}$')


class ApprovalInput(DraftVersion):
    decision: Literal['approve', 'reject']


class SourceInput(DraftVersion):
    kind: Literal['memory', 'session', 'knowledge', 'specialist', 'post'] | None = None
    source_id: Name | None = None
    disable: StrictBool = False

    @model_validator(mode='after')
    def check_source(self):
        if bool(self.kind) != bool(self.source_id) or (self.disable and self.kind != 'memory'):
            raise ValueError('请同时指定资料类型与标识，只有联系人记忆可停用')
        return self


class FeedbackInput(DraftInput):
    tag: FeedbackTag
    undo: StrictBool = False


@router.get("/config")
async def config(account: Name):
    return get_auto_reply_service().config(account_name(account))


async def save_config(body, preview):
    return await get_auto_reply_service().configure(account_name(body.account),
        body.model_dump(exclude={"account", "proof", "resume"}), preview=preview, proof=body.proof, resume=body.resume)


@router.post("/config/preview")
async def preview_config(body: ConfigInput):
    return await save_config(body, True)


@router.put("/config")
async def configure(body: ConfigInput):
    return await save_config(body, False)


@router.get("/windows")
async def windows(account: Optional[str] = Query(default=None)):
    bridge = get_wechat_bridge()
    resolved_account = account_name(account) if account else None
    candidates = await asyncio.to_thread(bridge.list_send_windows, resolved_account)
    return {"windows": [asdict(window) for window in candidates]}


@router.post("/start")
async def start(body: StartInput):
    return await get_auto_reply_service().start(
        account_name(body.account),
        WeChatWindowBinding(**body.binding.model_dump()),
        body.confirmed,
    )


@router.post("/stop")
async def stop(body: StopInput):
    return await get_auto_reply_service().stop(expected_account=account_name(body.account))


@router.get("/status")
async def status(account: Name):
    return get_auto_reply_service().status(account_name(account))


@router.get("/follow-windows")
async def follow_windows(
    account: Name,
    year: int | None = Query(default=None, ge=1971, le=9998),
    month: int | None = Query(default=None, ge=1, le=12),
):
    if (year is None) != (month is None):
        raise AutoReplyError("年份和月份须同时提供或同时省略", code="AUTO_REPLY_FOLLOW_WINDOW_INVALID", status_code=422)
    try:
        return followup_windows(get_auto_reply_service(), account_name(account), year=year, month=month)
    except ValueError as exc:
        raise AutoReplyError(str(exc), code="AUTO_REPLY_FOLLOW_WINDOW_CORRUPT", status_code=409) from exc


@router.get('/inbox')
async def inbox(account: Name, status: Literal['awaiting_approval', 'needs_review', 'paused'] | None = None,
                page: int = Query(1, ge=1, le=100000000)):
    return get_auto_reply_service().inbox(account_name(account), status, page)


@router.get("/history")
async def history(account: Name, session_id: str | None = None, status: str | None = None, approval_id: Name | None = None,
                  review_id: Name | None = None, draft_digest: str | None = Query(None, pattern=r'^[0-9a-f]{64}$'),
                  page: int = Query(default=1, ge=1), page_size: int = Query(default=5, ge=1, le=5)):
    service, account = get_auto_reply_service(), account_name(account)
    with _translate_style_errors():
        if approval_id and approval_id in service.approvals:
            item = service.store.get('auto_reply_attempt', approval_id)
            if item and item['account'] == account and item['status'] == 'awaiting_approval':
                await service.check_draft(account, approval_id, session_id or item['session_id'], draft_digest or item['draft_digest'])
        return service.history(account, session_id=session_id, status=status, approval_id=approval_id,
                               review_id=review_id, page=page, page_size=page_size)


@router.delete("/history")
async def delete_all_history(account: Name):
    return get_auto_reply_service().delete_history(account_name(account))


@router.delete("/history/{attempt_id}")
async def delete_history(attempt_id: Name, account: Name):
    return get_auto_reply_service().delete_history(account_name(account), attempt_id)


@router.post("/review")
async def review(body: ReviewInput):
    service = get_auto_reply_service()
    account = account_name(body.account)
    await service.review(account, body.attempt_id, body.conclusion)
    return service.status(account)


@router.post('/approval')
async def approval(body: ApprovalInput):
    service, account = get_auto_reply_service(), account_name(body.account)
    with _translate_style_errors():
        if body.decision == 'approve':
            await service.check_draft(account, body.attempt_id, body.session_id, body.draft_digest)
        receipt = service.approve(account, body.attempt_id, body.session_id, body.draft_digest, body.decision)
        return service.status(account) | {'receipt': receipt}


@router.post('/reevaluate')
async def reevaluate(body: DraftInput):
    service, account = get_auto_reply_service(), account_name(body.account)
    with _translate_style_errors():
        child = await service.reevaluate(account, body.attempt_id, body.session_id)
        return service.status(account) | {'receipt': dict(account=account, id=body.attempt_id, reevaluation_id=child)}


@router.post('/draft-sources')
async def draft_sources(body: SourceInput):
    with _translate_style_errors():
        return await get_auto_reply_service().check_draft(
            account_name(body.account), body.attempt_id, body.session_id, body.draft_digest,
            sources=True, selected=(body.kind, body.source_id) if body.kind else None, disable=body.disable)


@router.post('/feedback')
async def feedback(body: FeedbackInput):
    service, account = get_auto_reply_service(), account_name(body.account)
    with _translate_style_errors():
        receipt = service.feedback(account, body.attempt_id, body.session_id, body.tag, undo=body.undo)
        return service.status(account) | {'receipt': receipt}


@router.post("/resume")
async def resume(body: ResumeInput):
    return await get_auto_reply_service().resume(
        account_name(body.account),
        body.session_id,
        body.confirmed,
        reset_baseline=body.reset_baseline,
    )


@router.post('/relation-graph')
async def relation_graph(request: Request, body: RelationGraphRequest):
    return await handle_relation_graph(request, body, get_auto_reply_service())
