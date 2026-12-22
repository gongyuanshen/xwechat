"""Local direct call records from the selected account snapshot."""

import sqlite3
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query

from ..access_control import local_only
from ..call_history import read_calls
from ..chat_accounts import resolve_chat_account_context
from ..snapshot_registry import account_work

router = APIRouter(tags=['chat'])


@router.get('/api/chat/calls', dependencies=[Depends(local_only)], summary='单聊通话记录')
def chat_calls(
    account: str = Query(min_length=1, pattern=r'\S'),
    q: str = '',
    start_time: int | None = Query(None, ge=0, le=2**63 - 1),
    end_time: int | None = Query(None, ge=0, le=2**63 - 1),
    media: Literal['audio', 'video', 'unknown'] | None = None,
    direction: Literal['incoming', 'outgoing', 'unknown'] | None = None,
    result: Literal['connected', 'missed', 'cancelled', 'rejected', 'unknown'] | None = None,
    limit: int = Query(50, ge=1, le=100),
    cursor: str | None = Query(None, pattern=r'^[0-9a-f]{64}:[1-9][0-9]{0,9}$'),
):
    if start_time is not None and end_time is not None and start_time > end_time:
        raise HTTPException(422, '开始时间不能晚于结束时间。')
    context = resolve_chat_account_context(account, persist_source=False)
    if context.name != account:
        raise HTTPException(400, '请使用当前聊天账号。')
    try:
        with account_work(context.account_dir):
            return read_calls(context.account_dir, q=q.strip().casefold(), start_time=start_time, end_time=end_time,
                              media=media, direction=direction, result=result, limit=limit, cursor=cursor)
    except (ValueError, sqlite3.Error, OSError) as error:
        raise HTTPException(500, f'读取通话记录失败：{error}') from error
