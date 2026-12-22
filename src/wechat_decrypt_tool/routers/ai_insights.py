"""聊天画像任务入口；复用本机限制、账号解析和独立画像服务。"""
import asyncio
import sqlite3
import threading
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from ..account_workers import account_to_thread
from ..ai import contact_memory, reply_blind_test, reply_context, reply_style, reply_style_extract
from ..ai.insight_schemas import InsightTaskInput, InsightSelectedModel, Nonblank, LiveStateInput, LiveSettingsInput, LiveBatchInput
from ..ai.providers import ProviderFailure
from ..chat_helpers import _resolve_account_dir
from ..credential_vault import CredentialVaultError, get_credential_vault
from .ai import account_name, local_only


def get_insight_service():
    from ..ai.insights import get_insight_service as factory
    return factory()


router = APIRouter(prefix="/api/ai/insights", dependencies=[Depends(local_only)])


async def _reply_style(request, body, service, operation=None):
    from .chat_contacts import _SessionDetailCancelled

    root = _resolve_account_dir(body.account)
    if root.name != body.account:
        raise HTTPException(409, '数据账号已变化，请重新选择')
    cancelled = threading.Event()
    vault = get_credential_vault()
    epoch = request.state.app_lock_request_epoch

    def checkpoint():
        if cancelled.is_set() or service.stopping:
            raise _SessionDetailCancelled()
        if not vault.request_epoch_is_current(epoch):
            raise HTTPException(423, '应用锁状态已变化，请重新解锁')
        if root.name in service.store.revoked_accounts:
            raise reply_style.StyleConflict('账号已移除，表达偏好已失效')

    def work():
        reply_style.verify_scope(root, body, checkpoint)
        owner = body.owner
        result = {}
        checkpoint()
        if isinstance(body, reply_style.RelatedGroup):
            if body.group not in reply_style.shared_groups(root, body, cancelled):
                raise HTTPException(403, '所选群不属于当前联系人的共同群聊')
            if reply_style.verified_owner(root, body.group, checkpoint) != owner:
                raise reply_style.StyleConflict('群聊与私聊中的本人身份不一致')
            messages, more = reply_style.read_window(service.reader, root.name, body.group, owner, checkpoint)
            return result | {'group': body.group} | reply_style.excerpts(messages, body.username, more)
        if isinstance(body, reply_style.AdoptStyle):
            return result | reply_style.adopt_preferences(root, service.store, body, checkpoint)
        if isinstance(body, reply_style.RollbackStyle):
            return result | reply_style.rollback_preferences(service.store, body, checkpoint)
        if not isinstance(body, reply_style.StyleEdit):
            messages, more = reply_style.read_window(service.reader, root.name, body.username, owner, checkpoint)
            result['stats'] = reply_style.describe(messages, owner, more)
        checkpoint()
        return result | reply_style.preferences(service.store, body, checkpoint) | reply_style.rollback_status(service.store, body, checkpoint)

    worker = asyncio.create_task(operation(root, body, service, cancelled, checkpoint) if operation
                                 else account_to_thread(root, work))
    try:
        while not worker.done():
            if await request.is_disconnected():
                cancelled.set()
                worker.cancel()
                raise _SessionDetailCancelled()
            await asyncio.wait({worker}, timeout=0.1)
        return body.model_dump(include={'account', 'owner', 'username', 'snapshotGeneration'}) | await worker
    except _SessionDetailCancelled as exc:
        raise HTTPException(499, '联系人资料请求已取消') from exc
    except reply_style.StyleConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except reply_style.InvalidStyleRecord as exc:
        raise HTTPException(500, str(exc)) from exc
    except reply_context.UnsharedGroup as exc:
        raise HTTPException(403, str(exc)) from exc
    except CredentialVaultError as exc:
        raise HTTPException(exc.status_code, str(exc)) from exc
    except (ValidationError, UnicodeError) as exc:
        raise HTTPException(422, '资料格式不正确') from exc
    except (ProviderFailure, ValueError) as exc:
        raise HTTPException(422, str(exc)) from exc
    except (sqlite3.Error, OSError) as exc:
        raise HTTPException(500, '联系人资料读写失败，请检查本地数据库') from exc
    finally:
        cancelled.set()
        if not worker.done():
            worker.cancel()
            await asyncio.gather(worker, return_exceptions=True)


@router.post('/reply-style')
async def read_style(request: Request, body: reply_style.StyleScope, service=Depends(get_insight_service)):
    return await _reply_style(request, body, service)


@router.put('/reply-style')
async def edit_style(request: Request, body: reply_style.StyleEdit, service=Depends(get_insight_service)):
    return await _reply_style(request, body, service)


@router.post('/reply-style/context')
async def related_context(request: Request, body: reply_style.RelatedGroup, service=Depends(get_insight_service)):
    return await _reply_style(request, body, service)


@router.post('/reply-style/preview')
async def preview_draft(request: Request, body: reply_context.Preview, service=Depends(get_insight_service)):
    return await _reply_style(request, body, service, reply_context.preview)


@router.post('/reply-style/compare-preview')
async def compare_preview_draft(request: Request, body: reply_context.ComparePreview, service=Depends(get_insight_service)):
    return await _reply_style(request, body, service, reply_context.compare_preview)


@router.post('/reply-style/extract/preview')
async def preview_style_samples(request: Request, body: reply_style_extract.ExtractSelection, service=Depends(get_insight_service)):
    return await _reply_style(request, body, service, reply_style_extract.preview_samples)


@router.post('/reply-style/extract/state')
async def style_extraction_state(request: Request, body: reply_style_extract.ExtractStateQuery, service=Depends(get_insight_service)):
    return await _reply_style(request, body, service, reply_style_extract.get_state)


@router.post('/reply-style/extract')
async def extract_personal_style(request: Request, body: reply_style_extract.ExtractRun, service=Depends(get_insight_service)):
    return await _reply_style(request, body, service, reply_style_extract.extract_style)


@router.post('/reply-style/adopt')
async def adopt_style(request: Request, body: reply_style.AdoptStyle, service=Depends(get_insight_service)):
    return await _reply_style(request, body, service)


@router.post('/reply-style/rollback')
async def rollback_style(request: Request, body: reply_style.RollbackStyle, service=Depends(get_insight_service)):
    return await _reply_style(request, body, service)


@router.post('/reply-style/blind-test/pairs')
async def blind_test_pairs(request: Request, body: reply_blind_test.BlindTestPairsRequest, service=Depends(get_insight_service)):
    return await _reply_style(request, body, service, reply_blind_test.list_pairs)


@router.post('/reply-style/blind-test')
async def blind_test_run(request: Request, body: reply_blind_test.BlindTestRunRequest, service=Depends(get_insight_service)):
    return await _reply_style(request, body, service, reply_blind_test.run_blind_test)


@router.post('/reply-style/blind-test/reveal')
async def blind_test_reveal(request: Request, body: reply_blind_test.BlindTestRevealRequest, service=Depends(get_insight_service)):
    return await _reply_style(request, body, service, reply_blind_test.reveal_blind_test)


@router.post('/contact-memory')
async def contact_memory_command(request: Request, service=Depends(get_insight_service)):
    # FastAPI's default validation response can echo the supplied password and memory text.
    try:
        body = contact_memory.Request.model_validate_json(await request.body())
    except ValidationError:
        raise HTTPException(422, '联系人记忆请求格式无效，请核对内容、截止时间或快照口令') from None
    result = await _reply_style(request, body, service, contact_memory.handle)
    return JSONResponse(result, headers={'Cache-Control': 'no-store'})


def live_options(body):
    return body.model_dump() | {'account': account_name(body.account)}


@router.post('/live/state')
async def live_state(body: LiveStateInput, service=Depends(get_insight_service)):
    try:
        return service.live.state(live_options(body))
    except (ValueError, ProviderFailure) as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post('/live/settings')
async def live_settings(body: LiveSettingsInput, service=Depends(get_insight_service)):
    try:
        return await service.live.settings(live_options(body))
    except (ValueError, ProviderFailure) as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post('/live/batches')
async def live_batch_create(body: LiveBatchInput, service=Depends(get_insight_service)):
    try:
        return service.live.create_batch(live_options(body))
    except (ValueError, ProviderFailure) as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get('/live/batches/{id}')
async def live_batch(id: str, account: Nonblank, service=Depends(get_insight_service)):
    try:
        return service.live.get_batch(id, account_name(account))
    except KeyError as exc:
        raise HTTPException(404, '消息识别批次不存在') from exc


@router.post('/live/batches/{id}/cancel')
async def live_batch_cancel(id: str, account: Nonblank, service=Depends(get_insight_service)):
    try:
        return await service.live.cancel(id, account_name(account))
    except KeyError as exc:
        raise HTTPException(404, '消息识别批次不存在') from exc


@router.post("/tasks")
async def create_task(body: InsightTaskInput, service=Depends(get_insight_service)):
    data = body.model_dump()
    data["account"] = account_name(body.account)
    try:
        return service.create_task(data)
    except (ValueError, ProviderFailure) as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/tasks")
async def tasks(account: Nonblank, username: str = Query(min_length=1, pattern=r"\S"),
                member_username: str = Query("", pattern=r"^$|\S"),
                limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0),
                include_hidden: bool = False, selected_model: str | None = None,
                service=Depends(get_insight_service)):
    if member_username and not username.endswith("@chatroom"):
        raise HTTPException(422, "仅群聊可以选择成员画像")
    filters = {}
    if include_hidden:
        filters['include_hidden'] = True
    if selected_model is not None:
        try:
            filters['selected_model'] = InsightSelectedModel.model_validate_json(selected_model).model_dump()
        except ValidationError as exc:
            raise HTTPException(422, str(exc)) from exc
    return service.list_tasks(account_name(account), username, member_username, limit, offset, **filters)


@router.delete('/tasks/history')
async def clear_task_history(account: Nonblank, history_id: Nonblank,
                             username: str = Query(min_length=1, pattern=r'\S'),
                             member_username: str = Query('', pattern=r'^$|\S'),
                             service=Depends(get_insight_service)):
    if member_username and not username.endswith('@chatroom'):
        raise HTTPException(422, '仅群聊可以选择成员画像')
    try:
        return service.clear_task_history(account_name(account), username, member_username, history_id)
    except (KeyError, ValueError) as exc:
        raise HTTPException(409, '画像历史范围已变化，请刷新。') from exc


@router.delete('/tasks/{id}/history')
async def delete_task_history(id: str, account: Nonblank, service=Depends(get_insight_service)):
    try:
        return service.delete_task_history(id, account_name(account))
    except KeyError as exc:
        raise HTTPException(404, '画像任务不存在') from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.get("/tasks/{id}")
async def task(id: str, account: Nonblank, service=Depends(get_insight_service)):
    try:
        return service.get_task(id, account_name(account))
    except KeyError as exc:
        raise HTTPException(404, "画像任务不存在") from exc


@router.post("/tasks/{id}/cancel")
async def cancel_task(id: str, account: Nonblank, service=Depends(get_insight_service)):
    try:
        return await service.cancel(id, account_name(account))
    except KeyError as exc:
        raise HTTPException(404, "画像任务不存在") from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.get("/tasks/{id}/messages")
async def messages(id: str, account: Nonblank, limit: int = Query(100, ge=1, le=200),
                   offset: int = Query(0, ge=0), service=Depends(get_insight_service)):
    try:
        return service.messages(id, account_name(account), limit, offset)
    except KeyError as exc:
        raise HTTPException(404, "画像任务不存在") from exc


@router.get("/members")
async def members(account: Nonblank, username: str = Query(min_length=1, pattern=r"\S"),
                  service=Depends(get_insight_service)):
    if not username.endswith("@chatroom"):
        raise HTTPException(422, "仅群聊可以查询发言成员")
    try:
        return await service.members(account_name(account), username)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
