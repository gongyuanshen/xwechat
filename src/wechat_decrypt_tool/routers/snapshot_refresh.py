"""Explicit controls for the independent snapshot refresh service."""
import json
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from ..access_control import require_strict_local_request
from ..connection_key_check import SavedKeySourceChangedError, check_saved_key
from ..independent_snapshot import SnapshotBuildError
from ..logging_config import get_logger
from ..snapshot_refresh import SNAPSHOT_REFRESH, SNAPSHOT_REFRESH_ERROR_CODE, SnapshotRefreshError
from ..snapshot_events import (
    message_stream_position,
    snapshot_event_version,
    wait_account_events,
)
from ..snapshot_registry import SnapshotRegistryError, snapshot_read_scope

router = APIRouter(prefix="/api/decrypt/snapshot-refresh", tags=["snapshot-refresh"])
logger = get_logger(__name__)

_SSE_WAIT_TIMEOUT_SECONDS = 10.0


class SnapshotAccountRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    account: str = Field(..., min_length=1)


class SnapshotStartRequest(SnapshotAccountRequest):
    interval_seconds: float = Field(30, ge=1, allow_inf_nan=False, strict=True)
    resume: bool = Field(False, strict=True)


class SnapshotStopRequest(SnapshotAccountRequest):
    user_paused: bool = Field(False, strict=True)


def _call(operation, *args, **kwargs):
    try:
        return operation(*args, **kwargs)
    except SnapshotRefreshError as exc:
        raise HTTPException(status_code=exc.status_code, detail={
            "code": SNAPSHOT_REFRESH_ERROR_CODE, "stage": exc.stage, "message": str(exc),
        }) from exc
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("[snapshot-refresh] control/state request failed")
        raise HTTPException(status_code=500, detail={
            "code": SNAPSHOT_REFRESH_ERROR_CODE, "stage": "state_read", "message": str(exc),
        }) from exc


@router.get("/status")
def snapshot_refresh_status(account: str = Query(..., min_length=1)):
    return _call(SNAPSHOT_REFRESH.status, account)


@router.get("/key-check")
def snapshot_saved_key_check(request: Request):
    require_strict_local_request(request, detail="密钥校验只允许本机访问。")
    fields = request.query_params.multi_items()
    if len(fields) != 1 or fields[0][0] != "account" or not 1 <= len(fields[0][1]) <= 256:
        raise HTTPException(400, detail={"code": "saved_key_check_invalid_account", "message": "请明确选择一个资料账号。"})
    try:
        return check_saved_key(fields[0][1])
    except SavedKeySourceChangedError as exc:
        raise HTTPException(409, detail={"code": "saved_key_check_source_changed", "message": "校验期间数据来源或密钥已变更，请重试。"}) from exc
    except SnapshotRefreshError as exc:
        if exc.stage == "app_locked":
            raise HTTPException(423, detail={"code": "APP_LOCK_LOCKED", "message": "请解锁应用后再校验。"}) from exc
        if exc.status_code >= 500:
            raise HTTPException(500, detail={"code": "saved_key_check_key_store_failed", "message": "无法读取已保存的密钥。"}) from exc
        raise HTTPException(400, detail={"code": "saved_key_check_binding_unavailable", "message": "该账号没有可校验的本机来源和已保存密钥。"}) from exc
    except HTTPException as exc:
        raise HTTPException(exc.status_code, detail={"code": "saved_key_check_account_unavailable", "message": "所选资料账号不可用。"}) from exc
    except (SnapshotRegistryError, SnapshotBuildError) as exc:
        raise HTTPException(409, detail={"code": "saved_key_check_invalid_source", "message": "绑定的数据来源不满足安全读取条件。"}) from exc
    except OSError as exc:
        raise HTTPException(409, detail={"code": "saved_key_check_read_failed", "message": "无法读取已绑定的数据库首页。"}) from exc


@router.get("/events")
async def snapshot_refresh_events(
    request: Request,
    account: str = Query(..., min_length=1),
    since_message_seq: Annotated[int | None, Query(ge=0)] = None,
    include_messages: bool = False,
    since_stream_id: Annotated[str | None, Query(pattern="^[0-9a-f]{32}$")] = None,
):
    # Ordinary snapshot consumers only need wakeups, never message previews.
    with_messages = include_messages or since_message_seq is not None
    if with_messages:
        require_strict_local_request(request)
    if since_stream_id is not None and since_message_seq is None:
        raise HTTPException(status_code=422, detail="since_stream_id requires since_message_seq")
    with snapshot_read_scope(independent=True):
        status = _call(SNAPSHOT_REFRESH.status, account)
    canonical_account = str(status["account"])
    version = snapshot_event_version(canonical_account)
    initial_msg_seq = since_message_seq
    initial_stream = since_stream_id
    if with_messages:
        stream_id, latest = message_stream_position(canonical_account)
        initial_stream = since_stream_id or stream_id
        if since_message_seq is None:
            initial_msg_seq = latest

    def frame(event, data):
        return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"

    async def events():
        current = version
        current_msg_seq = initial_msg_seq
        current_stream = initial_stream
        if await request.is_disconnected():
            return
        yield frame("snapshot_changed", {"account": canonical_account, "sequence": current})
        if with_messages and since_message_seq is None:
            yield frame("message_cursor", {"account": canonical_account, "sequence": current_msg_seq,
                                          "stream_id": current_stream, "reason": "subscribed"})
        while not await request.is_disconnected():
            observed, pending_events = await wait_account_events(
                canonical_account,
                current,
                current_msg_seq,
                stream_id=current_stream,
                timeout=_SSE_WAIT_TIMEOUT_SECONDS,
            )
            if observed == current and not pending_events:
                yield ": keep-alive\n\n"
            if observed != current:
                current = observed
                yield frame("snapshot_changed", {"account": canonical_account, "sequence": current})
            for item in pending_events:
                current_msg_seq = item["sequence"]
                if item["event"] == "message_cursor":
                    current_stream = item["data"]["stream_id"]
                yield frame(item["event"], item["data"])

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.post("/start", status_code=202)
def start_snapshot_refresh(request: SnapshotStartRequest):
    return _call(SNAPSHOT_REFRESH.start, request.account, interval_seconds=request.interval_seconds,
                 resume=request.resume)


@router.post("/stop")
def stop_snapshot_refresh(request: SnapshotStopRequest):
    return _call(SNAPSHOT_REFRESH.stop, request.account, user_paused=request.user_paused)


@router.post("/once", status_code=202)
def refresh_snapshot_once(request: SnapshotAccountRequest):
    return _call(SNAPSHOT_REFRESH.once, request.account)
