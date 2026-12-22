from __future__ import annotations

import asyncio
import json
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from ..access_control import require_strict_local_request
from ..ai.providers import PRESETS, ProviderFailure, diagnose_network_connectivity, public_profile, validate_url
from ..ai.schemas import ModelListInput, ProviderInput, RuleInput, TaskInput
from ..ai.service import get_ai_service
from . import ai_chatgpt
from .ai_request import watch_request
from ..ai.model_selection import SelectedModel, profile_choices, reference, settings_view
from ..ai import chat_sets, chatgpt, model_access, model_switch, model_waiting, usage_trends
from ..ai.diagnostics import event as diagnostic_event
import logging
from ..chat_helpers import _resolve_account_dir


def local_only(request: Request) -> None:
    require_strict_local_request(request, detail="AI 服务仅允许本机应用访问")


router = APIRouter(prefix="/api/ai", dependencies=[Depends(local_only)])
router.include_router(ai_chatgpt.router)


@router.post('/diagnostics/events')
async def diagnostic_events(request: Request):
    from ..ai.diagnostics_http import ingest
    return await ingest(request)


class NetworkDiagnosticInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    profile_id: str | None = Field(default=None, max_length=128)
    base_url: str | None = Field(default=None, max_length=1024)


@router.post('/diagnostics/network')
async def network_diagnostics(body: NetworkDiagnosticInput, request: Request):
    """Strictly read-only loopback, system proxy / TUN, and target endpoint connectivity pre-check."""
    profile_public = None
    target_url = (body.base_url or '').strip() or None
    extra_secrets: list[str] = []

    if body.profile_id:
        saved = get_record('profile', body.profile_id)
        if saved.get('api_key'):
            extra_secrets.append(str(saved['api_key']))
        profile_public = public_profile(saved)
        if not target_url:
            target_url = str(saved.get('base_url') or '').strip() or None

    if target_url:
        try:
            validate_url(target_url)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None

    req_host = (request.url.hostname or '').lower()
    req_port = request.url.port
    is_live_loopback = req_host in {'127.0.0.1', 'localhost', '::1'} and bool(req_port)
    loopback_url = f'http://127.0.0.1:{req_port}/api/health' if is_live_loopback else None

    try:
        return await watch_request(
            request,
            diagnose_network_connectivity(
                loopback_url=loopback_url,
                target_url=target_url,
                profile=profile_public,
                probe_loopback_direct=is_live_loopback,
                extra_secrets=tuple(extra_secrets),
            ),
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None


def account_name(account):
    return _resolve_account_dir(account).name


def get_record(kind, id, account=None):
    record = get_ai_service().store.get(kind, id)
    if record is None or (account is not None and record.get("account") != account_name(account)):
        raise HTTPException(404, "记录不存在")
    return record


@router.get("/settings")
async def settings():
    service = get_ai_service()
    service.models.metadata.refresh_in_background()
    with service.store.lock:
        choices, inactive = profile_choices(service.store)
        return {"presets": PRESETS, "catalog_notice": service.models.metadata.notice,
                "profiles": [public_profile(service.models.metadata.enrich(p)) for p in choices],
                "unavailable_profiles": inactive, "routing": settings_view(service.models)}


@router.post('/settings/preview')
def preview_settings(body: model_switch.Change):
    return change_settings(body, preview=True)


@router.put('/settings')
def commit_settings(body: model_switch.Change):
    return change_settings(body, preview=False)


def change_settings(body, preview):
    try:
        return model_switch.switch(get_ai_service().models, body, preview=preview)
    except (ValueError, ProviderFailure) as exc:
        raise HTTPException(409 if getattr(exc, 'reason', '') == 'stale_configuration' else 422, str(exc)) from None


class ConsentInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    account: str = Field(min_length=1)
    feature: str
    profile_id: str
    revision: int
    recipient: str


@router.get('/permissions')
def permissions(account: str, feature: str):
    from ..application_accounts import application_account_name
    account = application_account_name(account)
    store = get_ai_service().store
    if feature not in model_access.FEATURES:
        raise HTTPException(422, '未知模型功能')
    with store.lock:
        targets = [model_access.disclosure(store, account, feature, p) | dict(profile_id=p['id'],
                   revision=p['revision'], name=p['name']) for p in profile_choices(store)[0]]
        grants = [dict(id=g['id'], recipient=g['recipient']) for g in store.list('model_consent', account)
                  if g['feature'] == feature]
        return dict(account=account, feature=feature, targets=targets, grants=grants,
                    paused=store.get('model_pause', model_access.pause_id(account, feature)) is not None)


@router.post('/permissions')
def authorize(body: ConsentInput):
    from ..application_accounts import application_account_name
    owner = application_account_name(body.account)
    store = get_ai_service().store
    with store.transaction():
        profile = get_record('profile', body.profile_id)
        if profile['revision'] != body.revision:
            raise HTTPException(409, '服务已更新，请重新确认接收方。')
        try:
            return model_access.consent(store, owner, body.feature, profile, body.recipient)
        except (ValueError, ProviderFailure) as exc:
            raise HTTPException(422, str(exc)) from None


@router.delete('/permissions/{id}')
def revoke(id: str, account: str):
    from ..application_accounts import application_account_name
    owner = application_account_name(account)
    store = get_ai_service().store
    with store.transaction() as db:
        item = store.get('model_consent', id)
        if not item or item['account'] != owner:
            raise HTTPException(404, '未找到此账号的授权。')
        model_switch.revoke(get_ai_service().models, db, item)
        return {'revoked': True}


@router.post('/resume')
def resume_background(body: model_waiting.Resume):
    from ..application_accounts import application_account_name
    account = application_account_name(body.account)
    try:
        return model_switch.resume(get_ai_service().models, account, body.feature, body.version)
    except (ValueError, ProviderFailure) as exc:
        raise HTTPException(409, str(exc)) from None


@router.get('/waiting')
def waiting(account: str):
    from ..application_accounts import application_account_name
    return model_waiting.waiting(get_ai_service(), application_account_name(account))


@router.post('/waiting/confirm')
async def confirm_waiting(body: model_waiting.Confirmation):
    from ..application_accounts import application_account_name
    from ..ai.insight_live import LiveCancelled
    body.account = application_account_name(body.account)
    try:
        return await model_waiting.confirm(get_ai_service(), body)
    except LiveCancelled:
        raise HTTPException(409, '原会话识别设置已变化。') from None
    except (ValueError, ProviderFailure, model_waiting.AutoReplyError) as exc:
        raise HTTPException(409, str(exc)) from None


@router.get('/model-metadata')
async def model_metadata(provider: str, model: str, base_url: str = '', protocol: str = 'openai'):
    catalog = get_ai_service().models.metadata
    await catalog.refresh()
    return {'metadata': catalog.automatic({'provider': provider, 'model': model, 'base_url': base_url, 'protocol': protocol})}


@router.get('/profiles/{id}/model-capabilities')
async def selected_model_capabilities(id: str, model_id: str = Query(min_length=1, max_length=200)):
    service = get_ai_service()
    try:
        profile = get_record('profile', id)
        if profile.get('provider') == 'chatgpt':
            chatgpt.session_for(service.store, profile)
        else:
            await service.models.metadata.refresh()
        return {'metadata': service.models.resolve_turn(id, model_id)['model_metadata']}
    except ProviderFailure as exc:
        raise HTTPException(422, str(exc)) from None


@router.post("/profiles")
async def create_profile(body: ProviderInput):
    models = get_ai_service().models
    await models.metadata.refresh()
    try:
        with models.store.transaction():
            return public_profile(models.metadata.enrich(model_switch.write_profile(models, body)))
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None


@router.post("/models")
async def draft_models(body: ModelListInput):
    profile = body.model_dump()
    try:
        validate_url(profile["base_url"])
        if body.provider == 'chatgpt':
            raise ValueError('请使用独立的 ChatGPT 连接。')
        if profile["api_key"] is None and body.profile_id:
            saved = get_record("profile", body.profile_id)
            if saved.get('provider') == 'chatgpt' or profile["base_url"].rstrip("/") != saved["base_url"].rstrip("/") or profile["protocol"] != saved["protocol"]:
                raise HTTPException(422, "修改服务地址或协议后，请重新输入密钥再获取模型")
            profile["api_key"] = saved.get("api_key", "")
        models = get_ai_service().models
        details = await models.catalog(profile)
        return models.metadata.preview(profile, details)
    except (ValueError, ProviderFailure) as exc:
        raise HTTPException(400, str(exc)) from None


class TestInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    account: str = Field(min_length=1)
    selected_model: SelectedModel
    follow: bool = Field(False, strict=True)


def test_target(models, owner, feature, body, role='text'):
    profile = model_access.target(models, owner, feature, explicit=None if body.follow else body.selected_model,
                                  role=role)
    if (body.selected_model.revision != profile['revision'] or
            body.follow and body.selected_model != reference(profile)):
        raise ProviderFailure('测试模型已变化，请刷新后重新确认。', reason='scope_changed')
    return profile


class ConnectionTest(TestInput):
    image: bool = False


class RecognitionTest(TestInput):
    text: str = Field(min_length=1, max_length=4000)


@router.post('/test')
async def test_profile(body: ConnectionTest, request: Request):
    from ..application_accounts import application_account_name
    owner = application_account_name(body.account)
    service = get_ai_service()
    try:
        profile = test_target(service.models, owner, 'connection', body, 'vision' if body.image else 'text')
        images = None
        if body.image:
            import io
            from PIL import Image
            from ..ai.media import image_url
            buffer = io.BytesIO()
            Image.new('RGB', (32, 32), 'green').save(buffer, 'PNG')
            images = [image_url(buffer.getvalue())]
        prompt = '连接测试，请回答：连接成功' + ('，并说明图片的颜色' if images else '')
        result = await watch_request(request, service.models.invoke(profile, prompt, images=images, account=owner))
        if not result.strip():
            raise ProviderFailure('模型未返回测试结果。')
        return dict(account=owner, revision=profile['revision'], message='连接成功，模型已正常响应。' + ('本次也测试了图片输入。' if images else ''),
                    test_type='image' if images else 'text', model=profile['model'], profile_id=profile['id'])
    except ProviderFailure as exc:
        raise HTTPException(422, str(exc)) from None


@router.post('/test/recognition')
async def test_recognition(body: RecognitionTest, request: Request):
    from ..application_accounts import application_account_name
    from ..ai.insights import trial_labels
    owner = application_account_name(body.account)
    service = get_ai_service()
    if not body.text.strip():
        raise HTTPException(422, '请输入测试文本。')
    try:
        profile = test_target(service.models, owner, 'trial', body)
        label = await watch_request(request, trial_labels(service.models, profile, owner, body.text))
        return dict(account=owner, profile_id=profile['id'], revision=profile['revision'], model=profile['model'],
                    name=profile['name'], text=body.text, label=label)
    except ProviderFailure as exc:
        raise HTTPException(422, str(exc)) from None


@router.get("/usage")
def usage():
    records = get_ai_service().store.list("usage")
    return {"calls": len(records), "input_tokens": sum(x["usage"].get("input_tokens", 0) for x in records),
            "output_tokens": sum(x["usage"].get("output_tokens", 0) for x in records),
            "failed_calls": sum(x.get("status") == "failed" for x in records),
            "unknown_usage_calls": sum(not x.get("usage_known", bool(x.get("usage"))) for x in records)}


@router.get("/usage/records")
def usage_records(limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0)):
    return get_ai_service().store.list_usage_records(limit=limit, offset=offset)


@router.get('/usage/trends')
def trends(request: Request, account: str = Query(min_length=1, max_length=256), days: int = 7,
           day: str | None = Query(None, pattern=r'^\d{4}-\d{2}-\d{2}$'),
           feature: str | None = Query(None, min_length=1, max_length=64),
           model: str | None = Query(None, min_length=1, max_length=200),
           service: usage_trends.Service | None = None,
           offset: int = Query(0, ge=0), limit: int = Query(10, ge=1, le=50)):
    from ..application_accounts import application_account_name, application_account_work
    keys = request.query_params
    if (days not in (7, 30) or len(keys.multi_items()) != len(keys)
            or set(keys) - {'account', 'days', 'day', 'feature', 'model', 'service', 'offset', 'limit'}):
        raise HTTPException(422, '请选择 7 天或 30 天，并使用有效且唯一的筛选条件')
    with application_account_work(account):
        if application_account_name(account) != account:
            raise HTTPException(409, 'AI 用量账号已变化，请重新选择')
        try:
            return usage_trends.trends(get_ai_service().store, account, days, day=day, feature=feature,
                                       model=model, service=service, offset=offset, limit=limit)
        except usage_trends.UsageError as exc:
            raise HTTPException(422, str(exc)) from exc


@router.delete("/usage/records/{id}")
def remove_usage_record(id: str):
    store = get_ai_service().store
    record = store.get("usage", id)
    if record is None:
        raise HTTPException(404, "调用明细不存在")
    if record.get("status") == "running":
        raise HTTPException(409, "运行中的调用明细不能移除")
    return {"removed": store.hide_usage_records(id)}


@router.delete("/usage/records")
def clear_usage_records():
    return {"removed": get_ai_service().store.hide_usage_records()}


@router.get("/conversations")
def conversations(account: str):
    from ..chat_export_service import get_chat_export_targets_preview
    try:
        return get_chat_export_targets_preview(account=account_name(account), include_hidden=True, include_official=False)["targets"]
    except Exception as error:
        diagnostic_event('conversations.failed', level=logging.ERROR, error=error)
        raise HTTPException(400, "获取完整会话列表失败，请检查账号数据源") from None


def _chat_set_account(account: str) -> str:
    if not isinstance(account, str) or not account.strip() or account != account.strip():
        raise HTTPException(422, "请选择有效账号")
    return account_name(account)


def _chat_set_error(exc: chat_sets.ChatSetError) -> HTTPException:
    if isinstance(exc, chat_sets.ChatSetNotFoundError):
        return HTTPException(404, str(exc))
    if isinstance(exc, chat_sets.ChatSetConflictError):
        return HTTPException(409, str(exc))
    if isinstance(exc, chat_sets.ChatSetCorruptError):
        return HTTPException(500, str(exc))
    return HTTPException(422, str(exc))


@router.get("/chat-sets")
def list_chat_sets(account: str = Query(..., max_length=256)):
    owner = _chat_set_account(account)
    try:
        return chat_sets.list_chat_sets(get_ai_service().store, owner)
    except chat_sets.ChatSetError as exc:
        raise _chat_set_error(exc) from None


@router.post("/chat-sets")
def create_chat_set(body: chat_sets.ChatSetCreateInput):
    service = get_ai_service()
    with service.account_lifecycle_lock:
        owner = _chat_set_account(body.account)
        service.deleted_accounts.discard(owner)
        service.store.revoked_accounts.discard(owner)
        try:
            return chat_sets.create_chat_set(
                service.store,
                owner,
                name=body.name,
                usernames=body.usernames,
            )
        except chat_sets.ChatSetError as exc:
            raise _chat_set_error(exc) from None


@router.put("/chat-sets/{set_id}")
def update_chat_set(set_id: str, body: chat_sets.ChatSetUpdateInput):
    service = get_ai_service()
    with service.account_lifecycle_lock:
        owner = _chat_set_account(body.account)
        service.deleted_accounts.discard(owner)
        service.store.revoked_accounts.discard(owner)
        try:
            return chat_sets.update_chat_set(
                service.store,
                owner,
                set_id,
                name=body.name,
                usernames=body.usernames,
                revision=body.revision,
            )
        except chat_sets.ChatSetError as exc:
            raise _chat_set_error(exc) from None


@router.delete("/chat-sets/{set_id}")
def delete_chat_set(set_id: str, account: str = Query(..., max_length=256)):
    owner = _chat_set_account(account)
    try:
        return chat_sets.delete_chat_set(get_ai_service().store, owner, set_id)
    except chat_sets.ChatSetError as exc:
        raise _chat_set_error(exc) from None


@router.post("/tasks")
def create_task(body: TaskInput):
    service = get_ai_service()
    with service.account_lifecycle_lock:
        data = body.model_dump()
        data["account"] = account_name(body.account)
        service.deleted_accounts.discard(data["account"])
        service.store.revoked_accounts.discard(data["account"])
        try:
            return service.create_task(data)
        except ProviderFailure as exc:
            raise HTTPException(422, str(exc)) from None


@router.get("/tasks")
def tasks(account: str, limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0)):
    return get_ai_service().store.list("task", account_name(account), limit=limit, offset=offset, compact=True)


@router.get("/tasks/{id}")
def task(id: str, account: str):
    return get_record("task", id, account)


@router.post("/tasks/{id}/cancel")
async def cancel_task(id: str, account: str):
    record = get_record("task", id, account)
    if record["status"] not in {"queued", "running"}:
        return record
    await get_ai_service().cancel_task(id)
    return get_record("task", id, account)


@router.post("/tasks/{id}/retry")
async def retry_task(id: str, account: str, version: int = Query(ge=0)):
    try:
        return get_ai_service().retry(id, account_name(account), version)
    except (ValueError, ProviderFailure) as exc:
        raise HTTPException(409, str(exc)) from None


@router.delete("/tasks/{id}")
async def delete_task(id: str, account: str):
    service = get_ai_service()
    record = get_record("task", id, account)
    if record["status"] in {"running", "queued", model_switch.WAITING}:
        raise HTTPException(409, "请先取消任务")
    await service.reset_graph(id)
    service.store.delete("task", id)
    service.store.delete("prepared", id)
    with service.store.connection() as db:
        db.execute("DELETE FROM records WHERE kind='partial' AND id LIKE ?", (id + ":%",))
        db.execute("DELETE FROM events WHERE json_extract(body,'$.target.task_id')=? OR json_extract(body,'$.task_id')=?", (id, id))
    return {"status": "success"}


@router.get("/rules")
def rules(account: str):
    return get_ai_service().store.list("rule", account_name(account))


async def write_rule(body, id=None, *, preview=False):
    data = body.model_dump()
    data["account"] = account_name(body.account)
    if id:
        get_record("rule", id, body.account)
    try:
        return await get_ai_service().save_rule(data, id, preview=preview)
    except (ValueError, ProviderFailure) as exc:
        raise HTTPException(422, str(exc)) from None


@router.post("/rules")
async def create_rule(body: RuleInput):
    return await write_rule(body)


@router.post("/rules/{id}/preview")
async def preview_rule(id: str, body: RuleInput):
    return await write_rule(body, id, preview=True)


@router.put("/rules/{id}")
async def update_rule(id: str, body: RuleInput):
    return await write_rule(body, id)


@router.delete("/rules/{id}")
def delete_rule(id: str, account: str):
    service = get_ai_service()
    with service.store.transaction():
        get_record("rule", id, account)
        if any(t.get("rule_id") == id for t in service.store.tasks_in_status(["running", "queued", model_switch.WAITING])):
            raise HTTPException(409, "请先处理或取消此规则的未完成任务")
        service.store.delete("rule", id)
    return {"status": "success"}


@router.post("/rules/{id}/run")
async def run_rule(id: str, account: str, version: int = Query(ge=0)):
    try:
        return {"task": await get_ai_service().run_rule(get_record("rule", id, account), force=True, version=version)}
    except (ProviderFailure, ValueError) as exc:
        raise HTTPException(422, str(exc)) from None


@router.get("/alerts")
def alerts(account: str):
    return get_ai_service().store.list("alert", account_name(account))


@router.delete("/alerts")
def clear_alerts(account: str):
    service = get_ai_service()
    for alert in service.store.list("alert", account_name(account)):
        # 保留已命中的去重标记，避免清空历史后旧消息重新提醒。
        service.store.put("alert", {"hidden": True}, id=alert["id"], account=account_name(account))
    return {"status": "success"}


@router.get("/events")
async def events(request: Request, after: int = 0, account: str | None = None, notifications: bool = False):
    account = account_name(account) if account else None
    service = get_ai_service()
    try:
        after = max(after, int(request.headers.get("last-event-id", "0")))
    except ValueError:
        raise HTTPException(422, "无效事件位置") from None
    initial_cursor = after if notifications or after else service.store.latest_event_id()
    async def stream():
        cursor = max(0, initial_cursor)
        while not await request.is_disconnected():
            for event in service.store.events(cursor, account, notifications):
                cursor = event["id"]
                yield f"id: {cursor}\ndata: {json.dumps(event, ensure_ascii=False)}\n\n"
            yield ": heartbeat\n\n"
            await asyncio.sleep(2)
    return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


class NotificationAck(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    account: str = Field(min_length=1, max_length=256, pattern=r"\S")
    unique_key: str = Field(min_length=1, max_length=1024, pattern=r"\S")


@router.post("/events/{id}/ack")
def acknowledge(id: Annotated[int, Path(gt=0, le=2**63 - 1)], body: NotificationAck):
    if not get_ai_service().store.acknowledge(id, body.account, body.unique_key):
        raise HTTPException(409, {"code": "notification_ack_conflict", "message": "提醒已失效或确认信息不匹配"})
    return {"status": "success"}
