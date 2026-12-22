"""
src/wechat_decrypt_tool/routers/chat_send.py
============================================
FastAPI Router for native-hook WeChat message sending, read-only status/probe,
and AI reply suggestion.

All legacy UIA / minimized-silent send modes and `/chat/send/mode` routes have
been removed. `/chat/send/image` and `/chat/send/file` fail fast with HTTP 422
(`WECHAT_NATIVE_ATTACHMENT_UNSUPPORTED`).
"""
from __future__ import annotations

from datetime import datetime
import inspect
import time
from typing import Any, Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request
from fastapi.routing import APIRoute
from pydantic import AliasChoices, BaseModel, ConfigDict, Field, ValidationError, field_validator

from ..access_control import local_only
from ..ai.messages import read_messages
from .ai_request import watch_request
from ..ai.model_access import target
from ..ai.model_selection import SelectedModel, reference
from ..ai.providers import ProviderFailure
from ..ai.service import AIService, get_ai_service
from ..ai.diagnostics import event
from ..native_send.errors import NativeAttachmentUnsupportedError, NativeValidationError
from ..native_send.models import (
    MESSAGE_LEDGER_STATUSES,
    AbiStatusKind,
    ConfirmationKind,
    MessageLedgerEntry,
    MessageLedgerStatus,
    MessageReviewResolution,
    NativeMentionTarget,
    NativeProbeReport,
    NativeQuoteAction,
    NativeSendAction,
    NativeSendReceipt,
    validate_intent_id,
    validate_review_note,
    validate_send_receipt,
)
from ..wechat_ui_bridge import WeChatBridge


router = APIRouter(route_class=APIRoute)


# ---------------------------------------------------------------------------
# Request & Response Schemas (Spec Section 7.1)
# ---------------------------------------------------------------------------
class QuoteInput(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    message_key: str = Field(..., min_length=1, max_length=1024, validation_alias=AliasChoices("message_key", "messageKey"))
    server_id: str = Field(..., validation_alias=AliasChoices("server_id", "serverId"))
    local_id: int = Field(..., gt=0, validation_alias=AliasChoices("local_id", "localId"))
    create_time: int = Field(..., gt=0, validation_alias=AliasChoices("create_time", "createTime"))
    local_type: int = Field(default=1, ge=0, validation_alias=AliasChoices("local_type", "localType"))
    author_id: str = Field(..., min_length=1, max_length=256, validation_alias=AliasChoices("author_id", "authorId"))
    display_name: str = Field(..., min_length=1, max_length=200, validation_alias=AliasChoices("display_name", "displayName"))
    text: str = Field(..., min_length=1, max_length=12000)
    fingerprint: str = Field(..., min_length=64, max_length=64)

    @field_validator("server_id", mode="before")
    @classmethod
    def coerce_server_id(cls, value: Any) -> str:
        if isinstance(value, bool) or value is None:
            raise ValueError("server_id 无效")
        return str(value).strip()


class MentionInput(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    member_id: str = Field(..., min_length=1, max_length=256, validation_alias=AliasChoices("member_id", "memberId"))
    display_name: str = Field(..., min_length=1, max_length=200, validation_alias=AliasChoices("display_name", "displayName"))


class SendChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    account: str = Field(..., min_length=1, description="当前登录微信账号/目录名")
    username: str = Field(..., min_length=1, description="目标联系人或群聊 username (如 wxid_xxx 或 xxx@chatroom)")
    display_name: Optional[str] = Field(None, description="目标联系人或群聊展示名称（仅作展示，原生发送按 username 定向）")
    content: str = Field(..., min_length=1, description="待发送的消息正文")
    intent_id: Optional[str] = Field(None, min_length=1, max_length=128, description="可选幂等意图 ID")
    quote: Optional[QuoteInput] = Field(None, description="可选私聊原生引用消息元数据")
    mentions: Optional[list[MentionInput]] = Field(None, description="可选群聊 @成员列表（禁止 notify@all）")

    @field_validator("account", "username", "content")
    @classmethod
    def validate_non_empty(cls, v: str) -> str:
        raw = v.replace("\\r", " ").replace("\\n", " ").replace("\\t", " ").strip()
        if not raw:
            raise ValueError("字段不能为空或纯空白字符")
        return v

    @field_validator("intent_id")
    @classmethod
    def validate_optional_intent_id(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        try:
            return validate_intent_id(v)
        except NativeValidationError as exc:
            raise ValueError(exc.detail) from exc


class SendChatResponse(BaseModel):
    success: bool
    account: str
    session: str
    operation_id: str
    intent_id: str
    status: MessageLedgerStatus
    content_length: int
    duration_ms: float
    timestamp: float
    confirmation: ConfirmationKind
    server_message_id: Optional[str] = None
    local_id: Optional[int] = None


class SendOperationItem(BaseModel):
    operation_id: str
    intent_id: str
    account: str
    username: str
    status: MessageLedgerStatus
    attempted: bool
    needs_review: bool
    confirmation: Optional[ConfirmationKind] = None
    local_id: Optional[int] = None
    server_message_id: Optional[str] = None
    error_code: Optional[str] = None
    retry_count: int = 0
    created_at: float
    updated_at: float
    review_resolution: Optional[MessageReviewResolution] = None
    review_note: str = ""
    reviewed_at: Optional[float] = None


class SendOperationsListResponse(BaseModel):
    status: str = "success"
    total: int
    needs_review_count: int
    operations: list[SendOperationItem]


class ReviewSendOperationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    resolution: MessageReviewResolution
    note: str = Field(default="", max_length=1024)

    @field_validator("note")
    @classmethod
    def _validate_note(cls, value: str) -> str:
        try:
            return validate_review_note(value)
        except NativeValidationError as exc:
            raise ValueError(exc.detail) from exc


class ReviewSendOperationResponse(BaseModel):
    status: str = "success"
    operation: SendOperationItem


class SendImageRequest(BaseModel):
    account: Optional[str] = Field(None, description="当前登录微信账号/目录名")
    username: Optional[str] = Field(None, description="目标联系人或群聊 username")
    display_name: Optional[str] = Field(None, description="目标展示名称")
    image_path: Optional[str] = Field(None, description="图片路径（原生注入版本暂不支持）")


class SendFileRequest(BaseModel):
    account: Optional[str] = Field(None, description="当前登录微信账号/目录名")
    username: Optional[str] = Field(None, description="目标联系人或群聊 username")
    display_name: Optional[str] = Field(None, description="目标展示名称")
    file_path: Optional[str] = Field(None, description="文件路径（原生注入版本暂不支持）")


class NativeChannelStatusResponse(BaseModel):
    ready: bool
    wechat_version: Optional[str] = None
    abi_status: AbiStatusKind
    account_matched: Optional[bool]
    quarantined: bool
    can_quote: bool
    can_mention_members: bool
    can_send_group: bool
    can_accept_friend: bool
    detail: str = ""
    error_code: Optional[str] = None


class WeChatStatusResponse(BaseModel):
    running: bool
    pid: Optional[int] = None
    window_found: bool
    hwnd: Optional[int] = None
    locked: bool
    native: NativeChannelStatusResponse


class NativeProbeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    account: Optional[str] = Field(None, description="要执行只读自检的微信账号标识")


class SuggestReplyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    account: str = Field(..., min_length=1, description="微信账号标识")
    username: str = Field(..., min_length=1, description="联系人或群聊 username")
    display_name: Optional[str] = Field(None, description="联系人或群聊展示名")
    selected_model: SelectedModel
    count: int = Field(default=10, ge=1, le=20, description="读取最近消息数量上下文 (1-20)")

    @field_validator("account", "username")
    @classmethod
    def validate_non_empty(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("字段不能为空或纯空白字符")
        return v


class SuggestReplyResponse(BaseModel):
    suggestion: str
    context_count: int
    model_used: str


# ---------------------------------------------------------------------------
# Bridge Dependency
# ---------------------------------------------------------------------------
_wechat_bridge: Optional[WeChatBridge] = None


def get_wechat_bridge() -> WeChatBridge:
    """Retrieve shared WeChatBridge facade instance."""
    global _wechat_bridge
    if _wechat_bridge is None:
        _wechat_bridge = WeChatBridge()
    return _wechat_bridge


def _build_native_action(req: SendChatRequest) -> Optional[NativeSendAction]:
    if req.quote is None and not req.mentions:
        return None
    quote_obj = (
        NativeQuoteAction(
            message_key=req.quote.message_key,
            server_id=req.quote.server_id,
            local_id=req.quote.local_id,
            create_time=req.quote.create_time,
            local_type=req.quote.local_type,
            author_id=req.quote.author_id,
            display_name=req.quote.display_name,
            text=req.quote.text,
            fingerprint=req.quote.fingerprint,
        )
        if req.quote is not None
        else None
    )
    mentions_tuple = tuple(
        NativeMentionTarget(member_id=m.member_id, display_name=m.display_name)
        for m in (req.mentions or [])
    )
    return NativeSendAction(quote=quote_obj, mentions=mentions_tuple)


def _probe_report_to_response(report: NativeProbeReport | dict) -> WeChatStatusResponse:
    payload = report.to_dict() if isinstance(report, NativeProbeReport) else report
    try:
        return WeChatStatusResponse.model_validate(payload, strict=True)
    except ValidationError as exc:
        # Do not expose raw diagnostic input or turn missing checks into negative results.
        raise HTTPException(502, "原生通道返回了不完整或无效的状态，无法确认就绪") from exc


# ---------------------------------------------------------------------------
# Endpoints (Spec Section 7.1)
# ---------------------------------------------------------------------------
@router.post(
    "/chat/send",
    response_model=SendChatResponse,
    dependencies=[Depends(local_only)],
    summary="通过原生通道向指定微信会话发送文字消息",
)
async def send_chat_message(
    req: SendChatRequest,
    bridge: WeChatBridge = Depends(get_wechat_bridge),
) -> SendChatResponse:
    """Send text (or native quote / group @mention) directly by `username`."""
    action = _build_native_action(req)
    receipt: NativeSendReceipt = await bridge.send_message(
        account=req.account.strip(),
        username=req.username.strip(),
        content=req.content,
        display_name=req.display_name,
        intent_id=req.intent_id,
        action=action,
    )
    validate_send_receipt(
        receipt, account=req.account.strip(), session=req.username.strip(), content=req.content, intent_id=req.intent_id
    )
    return SendChatResponse(
        success=receipt.success,
        account=receipt.account,
        session=receipt.session,
        operation_id=receipt.operation_id,
        intent_id=receipt.intent_id,
        status=receipt.status,
        content_length=receipt.content_length,
        duration_ms=receipt.duration_ms,
        timestamp=receipt.timestamp,
        confirmation=receipt.confirmation,
        server_message_id=receipt.server_message_id,
        local_id=receipt.local_id,
    )


def _entry_to_operation_item(entry: MessageLedgerEntry) -> SendOperationItem:
    return SendOperationItem(**entry.to_api_dict())


@router.get(
    "/chat/send/operations",
    response_model=SendOperationsListResponse,
    dependencies=[Depends(local_only)],
    summary="查询本地原生发送账本操作记录与待人工核实项",
)
def list_send_operations(
    account: Optional[str] = Query(default=None, description="按账号筛选"),
    username: Optional[str] = Query(default=None, description="按会话 username 筛选"),
    intent_id: Optional[str] = Query(default=None, description="按客户端 intent_id 精确筛选"),
    needs_review: Optional[bool] = Query(default=None, description="是否仅返回待人工核实操作"),
    status: Optional[str] = Query(default=None, description="按状态筛选（支持逗号分隔多值）"),
    limit: int = Query(default=50, ge=1, le=200, description="返回数量上限 (1-200)"),
    bridge: WeChatBridge = Depends(get_wechat_bridge),
) -> SendOperationsListResponse:
    statuses: Optional[tuple[MessageLedgerStatus, ...]] = None
    if status is not None and status.strip():
        parsed: list[MessageLedgerStatus] = []
        for part in status.split(","):
            token = part.strip()
            if not token:
                continue
            if token not in MESSAGE_LEDGER_STATUSES:
                raise NativeValidationError(f"无效的发送状态筛选值: {token}")
            parsed.append(token)  # type: ignore[arg-type]
        if not parsed:
            raise NativeValidationError("状态筛选参数不能为空")
        statuses = tuple(dict.fromkeys(parsed))

    entries, total, needs_review_count = bridge.service.list_operations(
        account=account,
        username=username,
        intent_id=intent_id,
        needs_review=needs_review,
        statuses=statuses,
        limit=limit,
    )
    return SendOperationsListResponse(
        status="success",
        total=total,
        needs_review_count=needs_review_count,
        operations=[_entry_to_operation_item(e) for e in entries],
    )


@router.post(
    "/chat/send/operations/{operation_id}/review",
    response_model=ReviewSendOperationResponse,
    dependencies=[Depends(local_only)],
    summary="对结果不确定的发送操作执行人工核销（绝不自动重发）",
)
def review_send_operation(
    operation_id: str,
    req: ReviewSendOperationRequest,
    bridge: WeChatBridge = Depends(get_wechat_bridge),
) -> ReviewSendOperationResponse:
    entry = bridge.service.review_operation(
        operation_id,
        resolution=req.resolution,
        note=req.note,
    )
    return ReviewSendOperationResponse(
        status="success",
        operation=_entry_to_operation_item(entry),
    )


@router.post(
    "/chat/send/image",
    dependencies=[Depends(local_only)],
    summary="图片发送（当前原生注入版本暂不支持）",
)
def send_chat_image(
    _req: Optional[SendImageRequest] = Body(default=None),
) -> None:
    """Fail fast with HTTP 422 WECHAT_NATIVE_ATTACHMENT_UNSUPPORTED (no fallback, never drop)."""
    raise NativeAttachmentUnsupportedError()


@router.post(
    "/chat/send/file",
    dependencies=[Depends(local_only)],
    summary="文件发送（当前原生注入版本暂不支持）",
)
def send_chat_file(
    _req: Optional[SendFileRequest] = Body(default=None),
) -> None:
    """Fail fast with HTTP 422 WECHAT_NATIVE_ATTACHMENT_UNSUPPORTED (no fallback, never drop)."""
    raise NativeAttachmentUnsupportedError()


@router.get(
    "/chat/send/status",
    response_model=WeChatStatusResponse,
    dependencies=[Depends(local_only)],
    summary="探测微信客户端及原生发送通道状态",
)
@router.get(
    "/chat/status",
    response_model=WeChatStatusResponse,
    dependencies=[Depends(local_only)],
    include_in_schema=False,
)
def get_send_status(
    account: Optional[str] = Query(default=None, description="可选账号标识，用于查询已缓存的原生自检状态"),
    bridge: WeChatBridge = Depends(get_wechat_bridge),
) -> WeChatStatusResponse:
    """Non-injecting probe of WeChat process, window, lock, quarantine, and native capabilities."""
    sig = inspect.signature(bridge.probe_status)
    if "account" in sig.parameters:
        report = bridge.probe_status(account=account)
    else:
        report = bridge.probe_status()
    return _probe_report_to_response(report)


@router.post(
    "/chat/send/native/probe",
    response_model=WeChatStatusResponse,
    dependencies=[Depends(local_only)],
    summary="执行只读原生通道自检（不发送消息、不通过好友）",
)
async def probe_native_send(
    req: Optional[NativeProbeRequest] = Body(default=None),
    bridge: WeChatBridge = Depends(get_wechat_bridge),
) -> WeChatStatusResponse:
    """Local-only read-only self-test: identity_probe -> resolve_abi -> dryProbe + friendDry -> detach."""
    account = req.account if req is not None else None
    report = await bridge.probe_native(account=account, include_friend=True)
    return _probe_report_to_response(report)


@router.post("/chat/suggest_reply", dependencies=[Depends(local_only)], response_model=SuggestReplyResponse, summary="基于会话最近上下文生成智能回复建议")
async def suggest_chat_reply(
    req: SuggestReplyRequest,
    request: Request,
    service: AIService = Depends(get_ai_service),
) -> SuggestReplyResponse:
    """Generate an AI reply suggestion based on recent chat history."""
    try:
        profile = target(service.models, req.account, 'draft')
        if req.selected_model != reference(profile):
            raise ProviderFailure('回复草稿模型已变化，请重新获取建议。', reason='scope_changed')
    except ProviderFailure as exc:
        raise HTTPException(
            status_code=422,
            detail={"code": exc.reason or "AI_MODEL_NOT_CONFIGURED", "message": str(exc)},
        ) from exc
    except Exception as exc:
        event('draft.failed', error=exc, phase='selection')
        raise HTTPException(
            status_code=500,
            detail={"code": "AI_MODEL_RESOLVE_FAILED", "message": "读取 AI 模型配置失败，请查看后端日志"},
        ) from exc

    now_ts = int(time.time())
    try:
        raw_result = read_messages(
            account=req.account,
            username=req.username,
            start=0,
            end=now_ts,
            count=req.count,
        )
    except Exception as exc:
        event('draft.failed', error=exc, phase='read')
        raise HTTPException(
            status_code=500,
            detail={"code": "CHAT_HISTORY_READ_FAILED", "message": "读取会话历史记录失败，请查看后端日志"},
        ) from exc

    messages = raw_result['messages']
    if not messages:
        raise HTTPException(
            status_code=400,
            detail={"code": "NO_CHAT_HISTORY", "message": "该会话暂无历史消息，无法生成回复建议"},
        )

    transcript_lines: list[str] = []
    peer_name = (
        req.display_name.strip()
        if req.display_name and req.display_name.strip()
        else req.username.strip()
    )

    for m in messages:
        media = m.get("media") if isinstance(m.get("media"), dict) else {}
        is_sent = m.get("isSent")
        if is_sent is None:
            is_sent = media.get("isSent", False)

        if is_sent:
            sender = "我"
        else:
            sender = m.get("sender") or peer_name

        text = m.get("text") or media.get("content") or ""
        if not text and m.get("kind"):
            text = f"[{m['kind']}]"

        msg_time = m.get("time")
        if msg_time:
            try:
                time_str = datetime.fromtimestamp(msg_time).strftime("%Y-%m-%d %H:%M:%S")
            except Exception:
                time_str = str(msg_time)
            transcript_lines.append(f"[{time_str}] {sender}: {text}")
        else:
            transcript_lines.append(f"{sender}: {text}")

    transcript = "\n".join(transcript_lines)

    system_prompt = (
        "你是一个微信聊天助手。请根据提供的最近聊天记录，以“我”的口吻生成一条简短、自然、得体、贴切的回复草稿。\n"
        "要求：\n"
        "1. 直接输出回复内容本身，不要带有任何多余的寒暄、解释、问候前缀或引号。\n"
        "2. 符合中文即时聊天口语习惯，语气亲切自然，符合上下文语境。\n"
        "3. 保持简练，通常在1-3句话以内。"
    )
    user_prompt = f"以下是与【{peer_name}】的最近聊天记录：\n\n{transcript}\n\n请直接生成回复草稿："

    try:
        response_text = await watch_request(request, service.models.invoke(
            profile, user_prompt, account=req.account, system_prompt=system_prompt))
    except ProviderFailure as exc:
        raise HTTPException(502, detail={"code": exc.reason or "AI_UPSTREAM_ERROR", "message": str(exc)}) from None

    suggestion = response_text.strip()
    if (suggestion.startswith('"') and suggestion.endswith('"')) or (
        suggestion.startswith("“") and suggestion.endswith("”")
    ):
        suggestion = suggestion[1:-1].strip()

    if not suggestion:
        raise HTTPException(502, detail={"code": "AI_OUTPUT_EMPTY", "message": "模型未返回有效的草稿"})
    return SuggestReplyResponse(
        suggestion=suggestion,
        context_count=len(messages),
        model_used=str(profile.get("model") or ""),
    )
