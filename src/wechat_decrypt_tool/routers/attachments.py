import asyncio
import sqlite3
import sys
import threading
from pathlib import Path
from typing import Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field

from ..access_control import local_only
from ..account_workers import AccountFileResponse, account_to_thread
from ..app_paths import get_output_dir
from ..attachment_service import (
    authoritative_message,
    browse_attachments,
    export_voice_batch,
    extract_document,
    inspect_media_path,
    load_voice_audio_for_message,
    read_extracted_text,
    resolve_attachment,
    resolve_voice_export_archive,
)
from ..chat_accounts import resolve_chat_account_context
from ..chat_helpers import _resolve_account_dir
from ..credential_vault import get_credential_vault
from ..snapshot_registry import account_work


router = APIRouter(prefix='/api/attachments', dependencies=[Depends(local_only)])


def account_name(account: str) -> str:
    return _resolve_account_dir(account).name


def _get_ai_service():
    from ..ai.service import get_ai_service
    return get_ai_service()


def _resolve_ai_store_or_path():
    # Avoid importing the full AI service stack on read-only attachment browsing
    # while still honoring any already-initialized service/store instance.
    mod = sys.modules.get('wechat_decrypt_tool.ai.service')
    if mod is not None:
        svc = getattr(mod, '_service', None)
        if svc is not None and getattr(svc, 'store', None) is not None:
            return svc.store
    return get_output_dir() / 'ai' / 'ai.sqlite3'


class AttachmentSource(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    username: str = Field(min_length=1)
    anchor: str = Field(min_length=1)


class AttachmentExtraction(AttachmentSource):
    ocr: bool = False


class VoiceBatchExportRequest(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    format: Literal['wav', 'mp3'] = 'wav'
    include_transcript: bool = True
    items: list[AttachmentSource] = Field(min_length=1, max_length=200)
    snapshot_generation: str = ''
    export_id: str | None = None
    privacy_mode: bool = False


async def _watch_disconnect(request: Request, cancel_event: threading.Event) -> None:
    while not cancel_event.is_set():
        if await request.is_disconnected():
            cancel_event.set()
            return
        await asyncio.sleep(0.05)


@router.get('')
async def attachments(account: str, kind: Literal['all', 'file', 'image', 'video', 'voice'] = 'all', q: str = '',
                      search_in: Literal['name', 'body', 'all'] = 'name', username: str = '', sender: str = '',
                      start_time: int | None = Query(None, ge=0), end_time: int | None = Query(None, ge=0),
                      min_duration: int | None = Query(None, ge=0), max_duration: int | None = Query(None, ge=0),
                      has_local_transcript: bool | None = Query(None),
                      offset: int = Query(0, ge=0), limit: int = Query(40, ge=1, le=200)):
    if start_time is not None and end_time is not None and start_time > end_time:
        raise HTTPException(422, '开始时间不能晚于结束时间')
    if min_duration is not None and max_duration is not None and min_duration > max_duration:
        raise HTTPException(422, '最小时长不能大于最大时长')
    if (min_duration is not None or max_duration is not None or has_local_transcript is not None) and kind != 'voice':
        raise HTTPException(422, '时长和本地转写筛选仅在语音消息（kind=voice）下可用')
    if len(q.split()) > 8:
        raise HTTPException(422, '每次最多搜索 8 个词，空格分隔的词需全部命中。')
    owner = account_name(account)
    try:
        store = _resolve_ai_store_or_path() if kind != 'voice' else None
        return await account_to_thread(
            _resolve_account_dir(owner),
            browse_attachments,
            store,
            owner,
            kind=kind,
            q=q.strip(),
            search_in=search_in,
            username=username,
            sender=sender,
            start_time=start_time,
            end_time=end_time,
            min_duration=min_duration,
            max_duration=max_duration,
            has_local_transcript=has_local_transcript,
            offset=offset,
            limit=limit,
        )
    except (ValueError, sqlite3.Error, OSError) as error:
        raise HTTPException(500, f'附件数据读取失败：{error}') from error


@router.get('/filters')
async def filters(account: str, kind: Literal['all', 'file', 'image', 'video', 'voice'] = 'all'):
    owner = account_name(account)
    try:
        return await account_to_thread(
            _resolve_account_dir(owner),
            browse_attachments,
            None,
            owner,
            kind=kind,
            filters=True,
        )
    except (ValueError, sqlite3.Error, OSError) as error:
        raise HTTPException(500, f'附件筛选项读取失败：{error}') from error


@router.post('/local-path')
async def local_path(body: AttachmentSource, response: Response, account: str = Query(min_length=1, pattern=r'\S')):
    context = resolve_chat_account_context(account, persist_source=False)
    if context.name != account:
        raise HTTPException(409, '当前账号与消息来源不一致')
    response.headers['Cache-Control'] = 'no-store'
    with account_work(context.account_dir):
        return await account_to_thread(context.account_dir, inspect_media_path, context.account_dir, body)


@router.get('/file-check')
async def file_check(response: Response, account: str = Query(min_length=1, pattern=r'\S'),
                     username: str = Query(min_length=1), anchor: str = Query(min_length=1)):
    context = resolve_chat_account_context(account, persist_source=False)
    if context.name != account:
        raise HTTPException(409, '当前账号与消息来源不一致')
    response.headers['Cache-Control'] = 'no-store'
    source = AttachmentSource(username=username, anchor=anchor)
    with account_work(context.account_dir):
        return await account_to_thread(context.account_dir, inspect_media_path, context.account_dir, source, file_check=True)


@router.get('/content')
async def content(request: Request, account: str, username: str = Query(min_length=1), anchor: str = Query(min_length=1), download: bool = True):
    owner = account_name(account)
    account_dir = _resolve_account_dir(owner)
    with account_work(account_dir):
        message = await authoritative_message(request, owner, AttachmentSource(username=username, anchor=anchor))
        resolved = await resolve_attachment(request, owner, username, message)
        disposition = 'attachment' if download or resolved['kind'] == 'file' else 'inline'
        headers = {'Content-Disposition': f"{disposition}; filename*=UTF-8''{quote(resolved['name'])}", 'X-Content-Type-Options': 'nosniff'}
        if resolved['kind'] == 'image':
            headers['X-Image-Variant'] = resolved['image_variant']
        if resolved['path'] is not None:
            return AccountFileResponse(resolved['path'], account_dir=account_dir, media_type=resolved['media_type'], headers=headers)
        return Response(resolved['data'], media_type=resolved['media_type'], headers=headers)


@router.post('/extract')
async def extract(body: AttachmentExtraction, request: Request, account: str):
    owner = account_name(account)
    account_dir = _resolve_account_dir(owner)
    with account_work(account_dir):
        message = await authoritative_message(request, owner, body)
        resolved = await resolve_attachment(request, owner, body.username, message)
        return await account_to_thread(account_dir, extract_document, _get_ai_service(), owner, body.username, message, resolved, ocr=body.ocr)


@router.get('/text')
async def extracted_text(request: Request, account: str, username: str = Query(min_length=1), anchor: str = Query(min_length=1)):
    owner = account_name(account)
    account_dir = _resolve_account_dir(owner)
    with account_work(account_dir):
        message = await authoritative_message(request, owner, AttachmentSource(username=username, anchor=anchor))
        def read():
            with _get_ai_service().store.connection() as db:
                return read_extracted_text(db, owner, username, message)
        return await account_to_thread(account_dir, read)


@router.get('/voice/audio')
async def voice_audio(
    account: str,
    username: str = Query(min_length=1),
    anchor: str = Query(min_length=1),
    format: Literal['browser', 'wav', 'mp3'] = 'browser',
    download: bool = False,
):
    owner = account_name(account)
    account_dir = _resolve_account_dir(owner)
    source = AttachmentSource(username=username, anchor=anchor)
    with account_work(account_dir):
        try:
            resolved = await account_to_thread(
                account_dir,
                load_voice_audio_for_message,
                account_dir,
                source,
                fmt=format,
            )
        except HTTPException:
            raise
        except (ValueError, sqlite3.Error, OSError) as error:
            raise HTTPException(500, f'读取语音音频失败：{error}') from error
    disposition = 'attachment' if download else 'inline'
    headers = {
        'Content-Disposition': f"{disposition}; filename*=UTF-8''{quote(resolved['filename'])}",
        'X-Content-Type-Options': 'nosniff',
        'Cache-Control': 'no-store',
    }
    return Response(resolved['data'], media_type=resolved['media_type'], headers=headers)


@router.post('/voice/export')
async def voice_export(body: VoiceBatchExportRequest, request: Request, response: Response, account: str):
    owner = account_name(account)
    account_dir = _resolve_account_dir(owner)
    response.headers['Cache-Control'] = 'no-store'
    request_epoch = getattr(request.state, 'app_lock_request_epoch', None)
    vault = get_credential_vault()

    def check_lock() -> None:
        if getattr(request.app.state, 'desktop_app_lock_draining', False):
            raise HTTPException(
                423,
                {'code': 'APP_LOCK_LOCKED', 'detail': '应用正在锁定，已立即中止未开始的语音导出'},
            )
        if request_epoch is not None and not vault.request_epoch_is_current(request_epoch):
            raise HTTPException(
                423,
                {'code': 'APP_LOCK_LOCKED', 'detail': '应用已锁定，已立即中止未开始的语音导出'},
            )

    cancel_event = threading.Event()
    watcher = asyncio.create_task(_watch_disconnect(request, cancel_event))
    try:
        with account_work(account_dir):
            try:
                return await account_to_thread(
                    account_dir,
                    export_voice_batch,
                    owner,
                    items=body.items,
                    fmt=body.format,
                    include_transcript=body.include_transcript,
                    snapshot_generation_expected=body.snapshot_generation,
                    export_id=body.export_id,
                    privacy_mode=body.privacy_mode,
                    check_lock=check_lock,
                    is_cancelled=cancel_event.is_set,
                )
            except HTTPException:
                raise
            except (ValueError, sqlite3.Error, OSError) as error:
                raise HTTPException(500, f'批量导出语音失败：{error}') from error
    finally:
        cancel_event.set()
        watcher.cancel()
        try:
            await watcher
        except asyncio.CancelledError:
            pass


@router.get('/voice/export/{export_id}/download')
async def voice_export_download(export_id: str, account: str):
    owner = account_name(account)
    account_dir = _resolve_account_dir(owner)
    with account_work(account_dir):
        resolved_account_dir, zip_path, filename = await account_to_thread(
            account_dir,
            resolve_voice_export_archive,
            owner,
            export_id,
        )
        headers = {
            'Content-Disposition': f"attachment; filename*=UTF-8''{quote(filename)}",
            'X-Content-Type-Options': 'nosniff',
            'Cache-Control': 'no-store',
        }
        return AccountFileResponse(
            zip_path,
            account_dir=resolved_account_dir,
            media_type='application/zip',
            headers=headers,
        )
