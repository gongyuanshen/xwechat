"""Local account storage inspection, snapshot history and safe cache/index cleanup."""
import asyncio
import threading
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from ..access_control import local_only
from ..logging_config import get_logger
from ..snapshot_registry import SnapshotRegistryError
from ..storage_service import (
    cancel_storage_cleanup,
    cleanup_storage_category,
    storage_summary,
)


router = APIRouter(prefix='/api/storage', dependencies=[Depends(local_only)])
logger = get_logger(__name__)

CleanupCategory = Literal[
    'search_index',
    'snapshot_history',
    'untracked_snapshots',
    'ocr_cache',
    'voice_transcript_cache',
    'wrapped_cache',
    'export_temp_cache',
]


class CleanupRequest(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    category: CleanupCategory
    operation_id: str | None = Field(default=None, min_length=1, max_length=128)


class CancelCleanupRequest(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    operation_id: str = Field(..., min_length=1, max_length=128)


def _call(operation, account):
    try:
        return operation(account)
    except HTTPException as error:
        if error.status_code >= 500:
            logger.exception('Account storage operation failed for %s', account)
        raise
    except SnapshotRegistryError as error:
        raise HTTPException(409, {'code': 'storage_not_available', 'message': str(error),
            'removed_bytes': 0, 'removed_files': 0}) from error
    except (OSError, ValueError) as error:
        logger.exception('Account storage operation failed for %s', account)
        raise HTTPException(500, {'code': 'storage_failed', 'message': str(error),
            'removed_bytes': 0, 'removed_files': 0}) from error


@router.get('')
def get_storage(account: str = Query(..., min_length=1)):
    return _call(storage_summary, account)


@router.post('/cleanup')
async def cleanup_storage(request: Request, body: CleanupRequest, account: str = Query(..., min_length=1)):
    cancel_event = threading.Event()
    request_epoch = getattr(request.state, 'app_lock_request_epoch', None)

    def run():
        return _call(
            lambda acc: cleanup_storage_category(
                acc,
                body.category,
                operation_id=body.operation_id,
                cancel_event=cancel_event,
                request_epoch=request_epoch,
            ),
            account,
        )

    work = asyncio.create_task(asyncio.to_thread(run))

    async def watch_disconnect():
        while not work.done():
            message = await request.receive()
            if message.get('type') == 'http.disconnect':
                cancel_event.set()
                return

    watcher = asyncio.create_task(watch_disconnect())
    try:
        return await work
    finally:
        watcher.cancel()
        await asyncio.gather(watcher, return_exceptions=True)


@router.post('/cleanup/cancel')
def cancel_cleanup(body: CancelCleanupRequest, account: str = Query(..., min_length=1)):
    return _call(lambda acc: cancel_storage_cleanup(acc, body.operation_id), account)
