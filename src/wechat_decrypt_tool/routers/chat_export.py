import asyncio
import json
import logging
import sqlite3
import time
from typing import Any, Literal, Optional

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, SecretStr

from ..access_control import local_only
from ..chat_export_schedule import (
    ChatExportScheduleError,
    get_chat_export_schedule_service,
)
from ..chat_export_service import (
    CHAT_EXPORT_MANAGER,
    build_chat_export_targets_preview,
    get_chat_export_targets_preview,
)
from ..chat_export_formats import ExportFormat, validate_chat_export_format
from ..chat_export_layout import DirectoryLayout
from ..chat_export_queue import ChatExportQueueConflict, ChatExportQueueSettingsError, result_path
from ..chat_helpers import _load_contact_rows, _pick_display_name, _resolve_account_dir
from ..contact_labels import ContactLabelError, resolve_contact_label_members_for_export_validation
from ..account_workers import export_file_response
from ..chat_incremental_export import ChatIncrementalError
from ..export_crypto import decode_export_content_key, erase_export_content_key
from ..snapshot_registry import SnapshotRegistryError, account_work, resolve_account_database_dir
from ..voice_transcription import VoiceTranscriptionError, get_voice_transcription_service

router = APIRouter()
logger = logging.getLogger(__name__)
QUEUE_RECORD_ERROR = "无法读写后台导出任务记录，请检查本地导出目录后重试。"


def _queue_settings_http_error(error: ChatExportQueueSettingsError) -> HTTPException:
    logger.exception("Cannot read chat export queue settings")
    if error.invalid:
        return HTTPException(status_code=409, detail={
            "code": "chat_export_queue_settings_invalid",
            "message": "后台导出并发设置已损坏，请在聊天导出任务中选择新的并发数。",
        })
    return HTTPException(status_code=500, detail={
        "code": "chat_export_queue_settings_unreadable",
        "message": "无法读取后台导出并发设置，请检查本地导出目录后刷新。",
    })

ExportScope = Literal["selected", "all", "groups", "singles"]
ExportOutputMode = Literal["zip", "folder"]
ChatSource = Literal["auto", "decrypted"]
MediaKind = Literal["image", "emoji", "video", "video_thumb", "voice", "file"]
MessageType = Literal[
    "text",
    "image",
    "emoji",
    "video",
    "voice",
    "chatHistory",
    "file",
    "link",
    "transfer",
    "redPacket",
    "system",
    "quote",
    "voip",
]


class ChatExportCreateRequest(BaseModel):
    account: Optional[str] = Field(None, description="账号目录名（可选，默认使用第一个）")
    source: ChatSource = Field("auto", description="数据源：auto/decrypted 使用已解密快照")
    scope: ExportScope = Field("selected", description="导出范围：selected=指定会话；all=全部；groups=仅群聊；singles=仅单聊")
    usernames: list[str] = Field(default_factory=list, description="会话 username 列表（scope=selected 时使用）")
    format: ExportFormat = Field("json", description="导出格式（WeClone CSV、精简 JSON 和 JSONL（流式）只支持 ZIP 全量导出）")
    start_time: Optional[int] = Field(None, description="起始时间（Unix 秒，含）")
    end_time: Optional[int] = Field(None, description="结束时间（Unix 秒，含）")
    include_hidden: bool = Field(False, description="是否包含隐藏会话（scope!=selected 时）")
    include_official: bool = Field(False, description="是否包含公众号/官方账号会话（scope!=selected 时）")
    include_media: bool = Field(True, description="是否允许打包离线媒体（最终仍受 message_types 与 privacy_mode 约束）")
    media_kinds: list[MediaKind] = Field(
        default_factory=lambda: ["image", "emoji", "video", "video_thumb", "voice", "file"],
        description="允许打包的媒体类型（最终仍受 message_types 勾选约束）",
    )
    message_types: list[MessageType] = Field(
        default_factory=list,
        description="导出消息类型（renderType）过滤：为空=导出全部类型；不为空时，仅导出勾选类型",
    )
    output_dir: Optional[str] = Field(None, description="导出目录绝对路径（可选；不填时使用默认目录）")
    allow_process_key_extract: bool = Field(
        False,
        description="显式允许导出前只读扫描微信内存获取并验证图片密钥；已有有效密钥不重复扫描",
    )
    download_remote_media: bool = Field(
        False,
        description="HTML 导出时允许联网下载链接/引用缩略图等远程媒体（提高离线完整性）",
    )
    html_page_size: int = Field(
        1000,
        description="HTML 导出分页大小（每页消息数）；<=0 表示禁用分页（单文件，打开大聊天可能很卡）",
    )
    privacy_mode: bool = Field(
        False,
        description="隐私模式导出：隐藏会话/用户名/内容，不打包头像与媒体",
    )
    file_name: Optional[str] = Field(None, description="导出 zip 文件名（可选，不含/含 .zip 都可）")
    encrypt: bool = Field(False, description="是否使用 WEC1 加密最终导出文件")
    content_key_base64: Optional[SecretStr] = Field(
        None,
        description="WEC1 的 32 字节 Base64 内容密钥；仅 encrypt=true 时使用",
    )
    transcribe_voice: bool = Field(False, description="使用已配置的本地语音模型转写并写入导出文件；隐私模式不转写")
    output_mode: ExportOutputMode = Field("zip", description="输出方式：zip=全量压缩包；folder=可持续更新目录")
    folder_name: Optional[str] = Field(None, description="增量导出根目录名")
    baseline: Optional[dict[str, Any]] = Field(None, description="浏览器端读取的上轮聊天增量基线")
    baseline_sha256: Optional[str] = Field(None, description="后台增量任务读取的原始基线字节 SHA-256")
    directory_layout: DirectoryLayout | None = None
    missing_files: list[str] = Field(default_factory=list, description="浏览器端发现缺失的受管理文件")
    reset_baseline: bool = Field(False, description="明确重置基线并完整重建")
    repair_usernames: list[str] = Field(default_factory=list, description="需要重建的可恢复差异会话")
    recheck_media: bool = Field(False, description="明确重新探测待补媒体；不会把源端不可用项当成可修复差异")
    background: bool = Field(False, description="在当前账号后台生成本地 ZIP 或处理增量目录")
    label_id: Optional[str] = Field(None, description="按微信标签筛选导出时的标签稳定 ID")
    label_preview_version: Optional[str] = Field(None, description="标签成员预览版本摘要")
    label_selection_mode: Literal["replace", "add"] = Field(
        "replace",
        description="标签筛选应用模式：replace=仅保留标签匹配私聊；add=追加到既有选择",
    )
    label_filter_query: Optional[str] = Field(None, description="标签预览时使用的搜索关键词")
    label_chat_type: Literal["all", "singles", "groups"] = Field(
        "all",
        description="标签预览时使用的会话类型筛选",
    )
    label_preview_complete: bool = Field(
        True,
        description="标签成员分页预览是否完整读取（任一页失败时必须为 false 并阻止入队）",
    )


def _validate_selected_and_label_scope(req: ChatExportCreateRequest) -> list[str]:
    """Revalidate account, scope, label preview version, and membership BEFORE create_job."""
    cleaned_usernames = list(
        dict.fromkeys(str(u or "").strip() for u in (req.usernames or []) if str(u or "").strip())
    )
    has_label_context = (
        req.label_id is not None
        or req.label_preview_version is not None
        or req.label_preview_complete is False
    )
    if req.scope == "selected" and not cleaned_usernames:
        raise HTTPException(
            status_code=400,
            detail={
                "code": "empty_export_selection",
                "message": "请选择至少一个可导出的会话；空选择不会扩大为全部导出。",
            },
        )
    if not has_label_context:
        if req.scope == "selected" and not req.repair_usernames and not req.recheck_media:
            try:
                account_dir = _resolve_account_dir(req.account)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            with account_work(account_dir):
                preview = build_chat_export_targets_preview(
                    account_dir=account_dir,
                    source="decrypted",
                    include_hidden=True,
                    include_official=True,
                )
            valid_targets = {
                str(item["username"])
                for item in (preview.get("targets") or [])
                if item.get("username")
            }
            foreign_or_invalid = [u for u in cleaned_usernames if u not in valid_targets]
            if foreign_or_invalid:
                raise HTTPException(
                    status_code=409,
                    detail={
                        "code": "export_selection_invalid_targets",
                        "message": "提交的会话名单包含当前账号不存在或无权导出的会话，请刷新后重试。",
                    },
                )
        return cleaned_usernames

    if req.scope != "selected":
        raise HTTPException(
            status_code=400,
            detail={
                "code": "label_export_requires_selected_scope",
                "message": "按标签导出必须使用指定会话范围（selected），不能扩大为全部会话。",
            },
        )
    if not req.label_preview_complete:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "label_preview_incomplete",
                "message": "标签成员列表未完整加载（存在分页失败或中断），请重新预览后再导出。",
            },
        )
    label_id_clean = str(req.label_id or "").strip()
    preview_version_clean = str(req.label_preview_version or "").strip()
    if not label_id_clean or not preview_version_clean:
        raise HTTPException(
            status_code=400,
            detail={
                "code": "label_preview_required",
                "message": "按标签导出必须提供完整的标签 ID 与预览版本。",
            },
        )
    try:
        account_dir = _resolve_account_dir(req.account)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    try:
        validation = resolve_contact_label_members_for_export_validation(
            account_dir=account_dir,
            label_id=label_id_clean,
            include_hidden=req.include_hidden,
            include_official=req.include_official,
            q=req.label_filter_query,
            chat_type=req.label_chat_type,
        )
    except ContactLabelError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.to_http_detail()) from exc

    if validation["labelPreviewVersion"] != preview_version_clean:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "label_preview_stale",
                "message": "标签成员或快照已变化，当前预览版本已过期，请重新预览后再导出。",
            },
        )
    eligible_usernames = validation["eligibleUsernames"]
    excluded_usernames = validation["excludedUsernames"]
    account_targets = validation["accountTargetUsernames"]

    if req.label_selection_mode == "replace":
        invalid = [u for u in cleaned_usernames if u not in eligible_usernames]
        if invalid:
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "label_selection_mismatch",
                    "message": "提交的会话包含非当前标签合格私聊、被排除成员或跨账号会话，请重新预览。",
                },
            )
    else:
        invalid = [
            u
            for u in cleaned_usernames
            if u not in account_targets or u in excluded_usernames
        ]
        if invalid:
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "label_selection_invalid_targets",
                    "message": "提交的会话包含无效、被标签筛选排除或属于其他账号的会话。",
                },
            )
    return cleaned_usernames


@router.post("/api/chat/exports", summary="创建聊天记录导出任务（ZIP 全量或增量目录）")
async def create_chat_export(req: ChatExportCreateRequest, request: Request):
    source = "decrypted"
    if req.background:
        local_only(request)
        if not req.account or (req.output_dir and req.output_mode != "folder") or req.encrypt or req.transcribe_voice or (
            req.allow_process_key_extract or req.download_remote_media or req.content_key_base64 is not None
        ):
            raise HTTPException(status_code=400, detail="后台任务需要指定账号，只使用本地数据；仅原生增量目录接受本地输出路径。")
    try:
        validate_chat_export_format(req.format, req.output_mode, allow_process_key_extract=req.allow_process_key_extract,
                                    directory_layout=req.directory_layout)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if req.baseline is not None:
        baseline_size = len(json.dumps(req.baseline, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
        if baseline_size > 128 * 1024 * 1024:
            raise HTTPException(status_code=413, detail={"code": "incremental_baseline_too_large", "message": "增量基线过大。"})
    if len(req.missing_files) > 100_000:
        raise HTTPException(status_code=413, detail={"code": "incremental_missing_files_too_many", "message": "缺失文件清单过大。"})
    if req.output_mode == "folder" and req.encrypt:
        raise HTTPException(status_code=400, detail={"code": "incremental_encryption_unsupported", "message": "增量目录不支持整包加密，请使用 ZIP 全量导出。"})
    validated_usernames = _validate_selected_and_label_scope(req)
    if req.transcribe_voice and not req.privacy_mode:
        try:
            await asyncio.to_thread(get_voice_transcription_service().ensure_available)
        except VoiceTranscriptionError as exc:
            raise HTTPException(
                status_code=503,
                detail={"code": exc.code, "message": exc.user_message},
            ) from exc
    try:
        content_key = decode_export_content_key(
            req.content_key_base64.get_secret_value() if req.content_key_base64 else None,
            enabled=bool(req.encrypt),
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    try:
        job = CHAT_EXPORT_MANAGER.create_job(
            account=req.account,
            source=source,
            scope=req.scope,
            usernames=validated_usernames,
            export_format=req.format,
            start_time=req.start_time,
            end_time=req.end_time,
            include_hidden=req.include_hidden,
            include_official=req.include_official,
            include_media=req.include_media,
            media_kinds=req.media_kinds,
            message_types=req.message_types,
            output_dir=req.output_dir,
            allow_process_key_extract=req.allow_process_key_extract,
            download_remote_media=req.download_remote_media,
            html_page_size=req.html_page_size,
            privacy_mode=req.privacy_mode,
            file_name=req.file_name,
            encrypt=bool(req.encrypt),
            content_key=content_key,
            transcribe_voice=req.transcribe_voice,
            output_mode=req.output_mode,
            folder_name=req.folder_name,
            baseline=req.baseline,
            missing_files=req.missing_files,
            reset_baseline=bool(req.reset_baseline),
            repair_usernames=req.repair_usernames,
            recheck_media=bool(req.recheck_media),
            background=req.background,
            authorization_epoch=request.state.app_lock_request_epoch if req.background else None,
            baseline_sha256=req.baseline_sha256,
            directory_layout=req.directory_layout,
        )
    except (ChatExportQueueConflict, SnapshotRegistryError) as e:
        erase_export_content_key(content_key)
        raise HTTPException(status_code=409, detail=str(e)) from e
    except ChatIncrementalError as e:
        erase_export_content_key(content_key)
        raise HTTPException(status_code=409, detail={"code": e.code, "message": str(e)}) from e
    except ChatExportQueueSettingsError as e:
        erase_export_content_key(content_key)
        raise _queue_settings_http_error(e) from e
    except ValueError as e:
        erase_export_content_key(content_key)
        raise HTTPException(status_code=400, detail=str(e))
    except Exception:
        erase_export_content_key(content_key)
        raise
    return {"status": "success", "job": job.to_public_dict()}


@router.get("/api/chat/exports", summary="列出导出任务")
def list_chat_exports(request: Request, account: Optional[str] = None, background: bool = False):
    if background:
        local_only(request)
    try:
        concurrency = CHAT_EXPORT_MANAGER.get_queue_concurrency() if background else None
        jobs = CHAT_EXPORT_MANAGER.list_jobs(account=account, background=background)
    except ChatExportQueueSettingsError as e:
        raise _queue_settings_http_error(e) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    payload = {"status": "success", "jobs": [job.to_public_dict() for job in sorted(jobs, key=lambda j: j.created_at, reverse=True)]}
    if background:
        payload["concurrency"] = concurrency
    return payload


class ChatExportQueueSettings(BaseModel):
    concurrency: int = Field(strict=True, ge=1, le=5)


@router.patch("/api/chat/exports/queue", summary="设置后台聊天导出并发数")
def set_chat_export_queue(settings: ChatExportQueueSettings, request: Request):
    local_only(request)
    try:
        concurrency = CHAT_EXPORT_MANAGER.set_queue_concurrency(
            settings.concurrency, authorization_epoch=request.state.app_lock_request_epoch,
        )
    except ChatExportQueueConflict as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    except ChatExportQueueSettingsError as e:
        raise _queue_settings_http_error(e) from e
    except (OSError, SnapshotRegistryError) as e:
        logger.exception("Cannot save chat export queue settings")
        raise HTTPException(status_code=500, detail="无法保存后台导出并发设置，请检查本地导出目录后重试。") from e
    return {"concurrency": concurrency}


def _job_for_request(request: Request, export_id: str, account: Optional[str]):
    if account is not None:
        local_only(request)
    try:
        job = CHAT_EXPORT_MANAGER.get_job(export_id.strip(), account=account)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    if job is None:
        raise HTTPException(status_code=404, detail="Export not found.")
    return job


@router.get("/api/chat/exports/targets", summary="获取聊天记录导出目标预览")
def preview_chat_export_targets(
    request: Request,
    account: Optional[str] = None,
    source: ChatSource = "auto",
    include_hidden: bool = True,
    include_official: bool = False,
):
    source = "decrypted"
    base_url = str(request.base_url).rstrip("/")
    try:
        return get_chat_export_targets_preview(
            account=account,
            source=source,
            include_hidden=bool(include_hidden),
            include_official=bool(include_official),
            base_url=base_url,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


class ChatExportScheduleCreateRequest(BaseModel):
    account: str = Field(..., min_length=1, description="账号目录名")
    source: ChatSource = Field("decrypted", description="数据源：固定为 decrypted")
    scope: ExportScope = Field("selected", description="固定为 selected，不自动展开标签")
    usernames: list[str] = Field(..., min_length=1, description="已确认的固定会话 username 列表")
    format: ExportFormat = Field("json", description="导出格式（仅支持增量目录格式）")
    start_time: Optional[int] = None
    end_time: Optional[int] = None
    include_hidden: bool = True
    include_official: bool = False
    include_media: bool = True
    media_kinds: list[MediaKind] = Field(
        default_factory=lambda: ["image", "emoji", "video", "video_thumb", "voice", "file"]
    )
    message_types: list[MessageType] = Field(default_factory=list)
    html_page_size: int = 1000
    privacy_mode: bool = False
    directory_layout: DirectoryLayout | None = None
    output_dir: str = Field(..., min_length=1, description="已验证的本地目标目录绝对路径")
    folder_name: Optional[str] = None
    schedule_time: str = Field(..., description="每日本地执行时间 HH:MM")
    enabled: bool = True
    download_remote_media: bool = False
    transcribe_voice: bool = False
    allow_process_key_extract: bool = False
    encrypt: bool = False
    reset_baseline: bool = False
    source_export_id: Optional[str] = Field(None, description="可选：用于核对的手动增量导出任务 ID")


class ChatExportScheduleUpdateRequest(BaseModel):
    account: str = Field(..., min_length=1)
    schedule_time: Optional[str] = None
    enabled: Optional[bool] = None
    usernames: Optional[list[str]] = None
    output_dir: Optional[str] = None
    folder_name: Optional[str] = None
    format: Optional[ExportFormat] = None
    start_time: Optional[int] = None
    end_time: Optional[int] = None
    include_hidden: Optional[bool] = None
    include_official: Optional[bool] = None
    include_media: Optional[bool] = None
    media_kinds: Optional[list[MediaKind]] = None
    message_types: Optional[list[MessageType]] = None
    html_page_size: Optional[int] = None
    privacy_mode: Optional[bool] = None
    directory_layout: DirectoryLayout | None = None
    preview_confirmed: bool = False
    source_export_id: Optional[str] = None


class ChatExportScheduleResolveRequest(BaseModel):
    account: str = Field(..., min_length=1)
    action: Literal["run_now", "skip", "verify", "rebind"]


class ChatExportScheduleReconcileRequest(BaseModel):
    account: str = Field(..., min_length=1)


def _schedule_http_error(exc: ChatExportScheduleError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=exc.to_http_detail())


@router.get("/api/chat/exports/schedules", summary="列出当前账号的定时增量导出计划")
def list_chat_export_schedules(request: Request, account: str = Query(..., min_length=1)):
    local_only(request)
    try:
        plans = get_chat_export_schedule_service().list_plans(account=account)
    except ChatExportScheduleError as exc:
        raise _schedule_http_error(exc) from exc
    return {"status": "success", "account": account, "schedules": plans}


@router.post("/api/chat/exports/schedules", summary="创建定时增量导出计划（需已验证本地基线）")
def create_chat_export_schedule(req: ChatExportScheduleCreateRequest, request: Request):
    local_only(request)
    try:
        plan = get_chat_export_schedule_service().create_plan(
            account=req.account,
            output_dir=req.output_dir,
            folder_name=req.folder_name,
            usernames=req.usernames,
            export_format=req.format,
            start_time=req.start_time,
            end_time=req.end_time,
            include_hidden=req.include_hidden,
            include_official=req.include_official,
            include_media=req.include_media,
            media_kinds=list(req.media_kinds),
            message_types=list(req.message_types),
            html_page_size=req.html_page_size,
            privacy_mode=req.privacy_mode,
            directory_layout=req.directory_layout,
            schedule_time=req.schedule_time,
            enabled=req.enabled,
            download_remote_media=req.download_remote_media,
            transcribe_voice=req.transcribe_voice,
            allow_process_key_extract=req.allow_process_key_extract,
            encrypt=req.encrypt,
            reset_baseline=req.reset_baseline,
            source=req.source,
            scope=req.scope,
            source_export_id=req.source_export_id,
        )
    except ChatExportScheduleError as exc:
        raise _schedule_http_error(exc) from exc
    return {"status": "success", "schedule": plan}


@router.put("/api/chat/exports/schedules/{plan_id}", summary="更新定时增量导出计划")
def update_chat_export_schedule(plan_id: str, req: ChatExportScheduleUpdateRequest, request: Request):
    local_only(request)
    try:
        plan = get_chat_export_schedule_service().update_plan(
            plan_id,
            account=req.account,
            schedule_time=req.schedule_time,
            enabled=req.enabled,
            usernames=req.usernames,
            output_dir=req.output_dir,
            folder_name=req.folder_name,
            export_format=req.format,
            start_time=req.start_time,
            end_time=req.end_time,
            include_hidden=req.include_hidden,
            include_official=req.include_official,
            include_media=req.include_media,
            media_kinds=list(req.media_kinds) if req.media_kinds is not None else None,
            message_types=list(req.message_types) if req.message_types is not None else None,
            html_page_size=req.html_page_size,
            privacy_mode=req.privacy_mode,
            directory_layout=req.directory_layout,
            preview_confirmed=req.preview_confirmed,
            source_export_id=req.source_export_id,
        )
    except ChatExportScheduleError as exc:
        raise _schedule_http_error(exc) from exc
    return {"status": "success", "schedule": plan}


@router.post("/api/chat/exports/schedules/{plan_id}/pause", summary="暂停定时增量导出计划")
def pause_chat_export_schedule(plan_id: str, request: Request, account: str = Query(..., min_length=1)):
    local_only(request)
    try:
        plan = get_chat_export_schedule_service().set_plan_enabled(plan_id, account=account, enabled=False)
    except ChatExportScheduleError as exc:
        raise _schedule_http_error(exc) from exc
    return {"status": "success", "schedule": plan}


@router.post("/api/chat/exports/schedules/{plan_id}/resume", summary="恢复定时增量导出计划")
def resume_chat_export_schedule(plan_id: str, request: Request, account: str = Query(..., min_length=1)):
    local_only(request)
    try:
        plan = get_chat_export_schedule_service().set_plan_enabled(plan_id, account=account, enabled=True)
    except ChatExportScheduleError as exc:
        raise _schedule_http_error(exc) from exc
    return {"status": "success", "schedule": plan}


@router.delete("/api/chat/exports/schedules/{plan_id}", summary="删除定时增量导出计划（不删除已导出文件）")
def delete_chat_export_schedule(plan_id: str, request: Request, account: str = Query(..., min_length=1)):
    local_only(request)
    try:
        get_chat_export_schedule_service().delete_plan(plan_id, account=account)
    except ChatExportScheduleError as exc:
        raise _schedule_http_error(exc) from exc
    return {"status": "success", "planId": plan_id}


@router.get("/api/chat/exports/schedules/{plan_id}/runs", summary="查看定时增量导出运行历史")
def list_chat_export_schedule_runs(
    plan_id: str,
    request: Request,
    account: str = Query(..., min_length=1),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
):
    local_only(request)
    try:
        return get_chat_export_schedule_service().list_runs(
            plan_id, account=account, limit=limit, offset=offset
        )
    except ChatExportScheduleError as exc:
        raise _schedule_http_error(exc) from exc


@router.post("/api/chat/exports/schedules/{plan_id}/runs/{run_id}/resolve", summary="处理错过时点或核对结果未知的定时运行")
def resolve_chat_export_schedule_run(
    plan_id: str,
    run_id: str,
    req: ChatExportScheduleResolveRequest,
    request: Request,
):
    local_only(request)
    try:
        epoch = getattr(request.state, "app_lock_request_epoch", None)
        return get_chat_export_schedule_service().resolve_run(
            plan_id,
            run_id,
            account=req.account,
            action=req.action,
            authorization_epoch=epoch,
        )
    except ChatExportScheduleError as exc:
        raise _schedule_http_error(exc) from exc


@router.post("/api/chat/exports/schedules/{plan_id}/reconcile", summary="对账并刷新定时计划运行状态")
def reconcile_chat_export_schedule(
    plan_id: str,
    req: ChatExportScheduleReconcileRequest,
    request: Request,
):
    local_only(request)
    try:
        plan = get_chat_export_schedule_service().reconcile_plan(plan_id, account=req.account)
    except ChatExportScheduleError as exc:
        raise _schedule_http_error(exc) from exc
    return {"status": "success", "schedule": plan}


@router.get("/api/chat/exports/{export_id}", summary="获取导出任务状态")
def get_chat_export(export_id: str, request: Request, account: Optional[str] = None):
    job = _job_for_request(request, export_id, account)
    return {"status": "success", "job": job.to_public_dict()}


@router.get("/api/chat/exports/{export_id}/download", summary="下载导出 zip")
def download_chat_export(export_id: str, request: Request, account: Optional[str] = None):
    job = _job_for_request(request, export_id, account)
    if job.status != "done" or not job.zip_path or not job.zip_path.is_file():
        raise HTTPException(status_code=409, detail="Export not ready.")
    path = result_path(job.journal.parent) if job.background else job.zip_path
    return export_file_response(
        path,
        media_type="application/octet-stream" if path.suffix.lower() == ".wec" else "application/zip",
        filename=job.options["fileName"] if job.background else path.name,
    )



def _missing_rows(request, export_id, account, write_file_id):
    job = _job_for_request(request, export_id, account)
    if job.account != account or job.options.get("privacyMode"):
        raise HTTPException(403, "当前账号或隐私设置不允许查看缺件。")
    if job.status not in {"done", "error", "awaiting_save"}:
        raise HTTPException(409, "请等待任务结束后再查看缺件。")
    if not write_file_id:
        return job.media_issues
    # Browser write failures refer to a server-issued file ID, never to a client-supplied message.
    entry = next((item for item in job.change_manifest.get("files", []) if item["fileId"] == write_file_id), None)
    if entry is None:
        raise HTTPException(404, "找不到对应的增量文件。")
    return [*job.media_issues, *({**row, "stage": "write", "reasonCode": "BROWSER_WRITE_FAILED"}
                                for row in job.media_targets.get(entry["path"], []))]


@router.get("/api/chat/exports/{export_id}/missing")
def list_missing_media(export_id: str, request: Request, account: str = Query(min_length=1),
                       reason: Literal["all", "missing", "read", "write", "other"] = "all",
                       offset: int = Query(0, ge=0), write_file_id: str = ""):
    rows = _missing_rows(request, export_id, account, write_file_id)
    counts = dict(all=len(rows), missing=0, read=0, write=0, other=0)
    categories = {"SOURCE_NOT_FOUND": "missing", "READ_FAILED": "read", "WRITE_FAILED": "write",
                  "BROWSER_WRITE_FAILED": "write"}
    page = []
    for index, item in enumerate(rows):
        category = categories.get(item.get("reasonCode"), "other")
        counts[category] += 1
        if reason not in {"all", category} or len(page) == 30:
            continue
        if (index if reason == "all" else counts[reason] - 1) < offset:
            continue
        entry = {"index": index, "category": category, **{
            key: item.get(key) for key in ("conversation", "kind", "createTime", "stage", "reasonCode", "errorCode", "errorText")
        }}
        if item.get("messageSeq") is not None:
            entry["messageSeq"] = item["messageSeq"]
        if item.get("mediaRefSeq") is not None:
            entry["mediaRefSeq"] = item["mediaRefSeq"]
        page.append(entry)
    conversations = [str(row.get("conversation") or "").strip() for row in page if row.get("conversation")]
    if conversations:
        directory = _resolve_account_dir(account)
        try:
            with account_work(directory):
                contact_db = resolve_account_database_dir(directory) / "contact.db"
                contact_rows = _load_contact_rows(contact_db, conversations) if contact_db.exists() else {}
        except (OSError, sqlite3.Error) as exc:
            logger.exception("Cannot resolve missing-media conversation names for %s", account)
            raise HTTPException(500, "读取缺件会话名称失败，请检查本地联系人数据库。") from exc
        for row in page:
            conv = str(row.get("conversation") or "").strip()
            display = _pick_display_name(contact_rows.get(conv), "").replace("\xa0", " ").strip() if conv else ""
            if display and display != conv:
                row["conversationName"] = display
    return {"account": account, "exportId": export_id, "counts": counts, "items": page}


@router.get("/api/chat/exports/{export_id}/missing/{index}")
def locate_missing_media(export_id: str, index: int, request: Request, account: str = Query(min_length=1),
                         write_file_id: str = ""):
    from .library import Source
    from ..attachment_service import read_media_message
    from ..snapshot_registry import snapshot_generation

    rows = _missing_rows(request, export_id, account, write_file_id)
    if not 0 <= index < len(rows):
        raise HTTPException(404, "该缺件已不存在。")
    item = rows[index]
    username, anchor = item.get("conversation"), item.get("messageId")
    if not username or not anchor or not item.get("createTime"):
        raise HTTPException(409, "旧记录缺少定位依据，请重新探测。")
    directory = _resolve_account_dir(account)
    with account_work(directory):
        try:
            _, _, source = read_media_message(directory, Source(username=username, anchor=anchor))
        except PermissionError as exc:
            raise HTTPException(403, "无权读取原消息。") from exc
        if (source["create_time"] != item["createTime"] or str(source["server_id"] or "") != item.get("serverId")
                or (int(source["local_type"]) & 0xffffffff) == 10000):
            raise HTTPException(409, "原消息已删除或来源已变化，未打开其他消息。")
        return {"account": account, "username": username, "anchor": anchor,
                "snapshotGeneration": snapshot_generation(directory)}


@router.get("/api/chat/exports/{export_id}/files", summary="获取聊天增量目录变化文件清单")
def list_chat_export_files(export_id: str, request: Request, account: Optional[str] = None):
    job = _job_for_request(request, export_id, account)
    if job.status != ("awaiting_save" if job.background_folder else "done") or not job.change_manifest or not job.staged_files:
        raise HTTPException(status_code=409, detail="Incremental export not ready.")
    return {"status": "success", "manifest": job.change_manifest}


@router.get("/api/chat/exports/{export_id}/files/{file_id}", summary="下载单个聊天增量变化文件")
def download_chat_export_file(export_id: str, file_id: str, request: Request, account: Optional[str] = None):
    if account is not None:
        local_only(request)
    try:
        path = CHAT_EXPORT_MANAGER.get_staged_file(export_id.strip(), file_id.strip(), account=account)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    if path is None:
        raise HTTPException(status_code=404, detail="Export file not found.")
    return export_file_response(path, media_type="application/octet-stream", filename=path.name)


class ChatExportFolderReceipt(BaseModel):
    state_sha256: str


@router.post("/api/chat/exports/{export_id}/commit", summary="确认浏览器已完成聊天增量目录写入")
def commit_chat_export_files(export_id: str, request: Request, receipt: Optional[ChatExportFolderReceipt] = None,
                             account: Optional[str] = None):
    if account is not None:
        local_only(request)
    try:
        accepted = CHAT_EXPORT_MANAGER.commit_staged_files(
            export_id.strip(), account=account, state_sha256=receipt.state_sha256 if receipt else None,
            authorization_epoch=request.state.app_lock_request_epoch if account is not None else None,
        )
    except ChatExportQueueConflict as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    if not accepted:
        raise HTTPException(status_code=404, detail="Export not found.")
    return {"status": "success"}


@router.get("/api/chat/exports/{export_id}/events", summary="导出任务进度 SSE")
async def stream_chat_export_events(export_id: str, request: Request, account: Optional[str] = None):
    export_id = str(export_id or "").strip()
    _job_for_request(request, export_id, account)

    async def gen():
        last_payload = ""
        last_heartbeat = 0.0

        while True:
            if await request.is_disconnected():
                break

            job = CHAT_EXPORT_MANAGER.get_job(export_id, account=account)
            if not job:
                yield "event: error\ndata: " + json.dumps({"error": "Export not found."}, ensure_ascii=False) + "\n\n"
                break

            payload = json.dumps(job.to_public_dict(), ensure_ascii=False)
            if payload != last_payload:
                last_payload = payload
                yield f"data: {payload}\n\n"

            now = time.time()
            if now - last_heartbeat > 15:
                last_heartbeat = now
                yield ": ping\n\n"

            if job.status in {"done", "error", "cancelled", "awaiting_save"}:
                break

            await asyncio.sleep(0.6)

    headers = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
    return StreamingResponse(gen(), media_type="text/event-stream", headers=headers)


@router.delete("/api/chat/exports/{export_id}", summary="取消导出任务")
def cancel_chat_export(export_id: str, request: Request, account: Optional[str] = None):
    if account is not None:
        local_only(request)
    try:
        ok = CHAT_EXPORT_MANAGER.cancel_job(
            export_id.strip(), account=account,
            authorization_epoch=request.state.app_lock_request_epoch if account is not None else None,
        )
    except ChatExportQueueConflict as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except OSError as e:
        logger.exception("Chat export cancellation could not access the job record: %s", export_id)
        raise HTTPException(status_code=500, detail=QUEUE_RECORD_ERROR) from e
    if not ok:
        raise HTTPException(status_code=404, detail="Export not found.")
    return {"status": "success"}


@router.post("/api/chat/exports/{export_id}/pause", summary="暂停后台聊天导出任务")
def pause_chat_export(export_id: str, request: Request, account: str):
    return _change_chat_export_job_state(export_id, request, account, paused=True)


@router.post("/api/chat/exports/{export_id}/resume", summary="恢复后台聊天导出任务")
def resume_chat_export(export_id: str, request: Request, account: str):
    return _change_chat_export_job_state(export_id, request, account, paused=False)


def _change_chat_export_job_state(export_id: str, request: Request, account: str, *, paused: bool):
    local_only(request)
    control = CHAT_EXPORT_MANAGER.pause_job if paused else CHAT_EXPORT_MANAGER.resume_job
    try:
        ok = control(export_id.strip(), account=account, authorization_epoch=request.state.app_lock_request_epoch)
    except ChatExportQueueConflict as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    except ChatExportQueueSettingsError as e:
        raise _queue_settings_http_error(e) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except OSError as e:
        logger.exception("Chat export state change could not access the job record: %s (pause=%s)", export_id, paused)
        raise HTTPException(status_code=500, detail=QUEUE_RECORD_ERROR) from e
    if not ok:
        raise HTTPException(status_code=404, detail="Export not found.")
    return {"status": "success"}
