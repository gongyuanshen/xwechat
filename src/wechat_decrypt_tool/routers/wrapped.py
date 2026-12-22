from __future__ import annotations

import json
import sqlite3
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Path, Query

from ..access_control import local_only
from ..account_workers import account_to_thread
from ..chat_helpers import _resolve_account_dir
from ..wrapped import WrappedIdentityError
from ..wrapped.detail import WrappedDetailInputError, WrappedIndexError, build_wrapped_annual_detail
from ..wrapped.exclusions import ExclusionChange, exclusion_settings, save_exclusions
from ..wrapped.scope import list_wrapped_scope_sessions
from ..wrapped.service import build_wrapped_annual_card, build_wrapped_annual_meta, build_wrapped_annual_response

router = APIRouter()


@router.get("/api/wrapped/annual/exclusions", dependencies=[Depends(local_only)])
async def wrapped_exclusions(account: str = Query(..., min_length=1), choices: bool = False):
    directory = _resolve_account_dir(account)
    return await account_to_thread(directory, exclusion_settings, directory, choices=choices)


@router.post("/api/wrapped/annual/exclusions", dependencies=[Depends(local_only)])
async def set_wrapped_exclusions(change: ExclusionChange, account: str = Query(..., min_length=1)):
    directory = _resolve_account_dir(account)
    return await account_to_thread(directory, save_exclusions, directory, change)


@router.get("/api/wrapped/annual/sessions", dependencies=[Depends(local_only)], summary="年度总结 - 可选单聊与群聊会话名单")
async def wrapped_scope_sessions(account: str = Query(..., min_length=1)):
    directory = _resolve_account_dir(account)
    try:
        return await account_to_thread(directory, list_wrapped_scope_sessions, directory)
    except (sqlite3.DatabaseError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=500, detail=f"会话范围读取失败：{exc}") from exc


@router.get("/api/wrapped/annual/detail", summary="回声异境年度总结 - 本地消息证据")
async def wrapped_annual_detail(
    account: str = Query(..., min_length=1),
    year: int = Query(..., ge=1970, le=9998),
    kind: Literal["day", "hour", "phrase", "contact", "night", "emoji"] = Query(...),
    value: str = Query(..., min_length=1, max_length=512),
    period: Literal["all", "weekday", "weekend"] = Query("all"),
    month: Optional[int] = Query(None, ge=1, le=12),
    offset: int = Query(0, ge=0),
    limit: int = Query(40, ge=1, le=100),
    start_date: Optional[str] = Query(None, description="自定义开始日期（YYYY-MM-DD，需与 end_date 同时提供）。"),
    end_date: Optional[str] = Query(None, description="自定义结束日期（YYYY-MM-DD，含当日，需与 start_date 同时提供）。"),
    username: Optional[str] = Query(None, description="单个联系人或群聊会话 username。"),
    exclusion_version: Optional[str] = None,
    refresh: bool = Query(False, description="用户主动重试已失败的索引构建。"),
):
    account_dir = _resolve_account_dir(account)
    try:
        return await account_to_thread(
            account_dir,
            build_wrapped_annual_detail,
            account=account_dir.name,
            year=year,
            exclusion_version=exclusion_version,
            kind=kind,
            value=value,
            period=period,
            month=month,
            offset=offset,
            limit=limit,
            start_date=start_date,
            end_date=end_date,
            username=username,
            refresh=refresh,
        )
    except WrappedDetailInputError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except WrappedIdentityError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except WrappedIndexError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except (sqlite3.DatabaseError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=500, detail=f"年度详情数据读取失败：{exc}") from exc


@router.get("/api/wrapped/annual", summary="xwechat 年度总结 - 后端数据")
async def wrapped_annual(
    year: Optional[int] = Query(None, description="年份（例如 2026）。默认当前年份。"),
    account: Optional[str] = Query(None, description="解密后的账号目录名。默认取第一个可用账号。"),
    start_date: Optional[str] = Query(None, description="自定义开始日期（YYYY-MM-DD，需与 end_date 同时提供）。"),
    end_date: Optional[str] = Query(None, description="自定义结束日期（YYYY-MM-DD，含当日，需与 start_date 同时提供）。"),
    username: Optional[str] = Query(None, description="单个联系人或群聊会话 username。"),
    exclusion_version: Optional[str] = None,
    refresh: bool = Query(False, description="是否强制重新计算（忽略缓存）。"),
):
    """返回年度总结或自定义时段/单会话分析完整数据（一次性包含全部卡片，可能较慢）。"""

    # This endpoint performs blocking sqlite/file IO, so run it in a worker thread.
    account_dir = _resolve_account_dir(account)
    try:
        return await account_to_thread(
            account_dir,
            build_wrapped_annual_response,
            account=account_dir.name,
            year=year,
            start_date=start_date,
            end_date=end_date,
            username=username,
            exclusion_version=exclusion_version,
            refresh=refresh,
        )
    except WrappedIdentityError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except WrappedIndexError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except (sqlite3.DatabaseError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=500, detail=f"年度统计数据读取失败：{exc}") from exc


@router.get("/api/wrapped/annual/meta", summary="xwechat 年度总结 - 目录（轻量）")
async def wrapped_annual_meta(
    year: Optional[int] = Query(None, description="年份（例如 2026）。默认当前年份。"),
    account: Optional[str] = Query(None, description="解密后的账号目录名。默认取第一个可用账号。"),
    start_date: Optional[str] = Query(None, description="自定义开始日期（YYYY-MM-DD，需与 end_date 同时提供）。"),
    end_date: Optional[str] = Query(None, description="自定义结束日期（YYYY-MM-DD，含当日，需与 start_date 同时提供）。"),
    username: Optional[str] = Query(None, description="单个联系人或群聊会话 username。"),
    exclusion_version: Optional[str] = None,
    refresh: bool = Query(False, description="是否强制重新计算（忽略缓存）。"),
):
    """返回年度总结或自定义作用域的目录/元信息，用于前端懒加载每一页。"""

    account_dir = _resolve_account_dir(account)
    try:
        return await account_to_thread(
            account_dir,
            build_wrapped_annual_meta,
            account=account_dir.name,
            year=year,
            start_date=start_date,
            end_date=end_date,
            username=username,
            exclusion_version=exclusion_version,
            refresh=refresh,
        )
    except (sqlite3.DatabaseError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=500, detail=f"年度目录数据读取失败：{exc}") from exc


@router.get("/api/wrapped/annual/cards/{card_id}", summary="xwechat 年度总结 - 单张卡片（按页加载）")
async def wrapped_annual_card(
    card_id: int = Path(..., description="卡片ID（与前端页面一一对应）", ge=0),
    year: Optional[int] = Query(None, description="年份（例如 2026）。默认当前年份。"),
    account: Optional[str] = Query(None, description="解密后的账号目录名。默认取第一个可用账号。"),
    start_date: Optional[str] = Query(None, description="自定义开始日期（YYYY-MM-DD，需与 end_date 同时提供）。"),
    end_date: Optional[str] = Query(None, description="自定义结束日期（YYYY-MM-DD，含当日，需与 start_date 同时提供）。"),
    username: Optional[str] = Query(None, description="单个联系人或群聊会话 username。"),
    exclusion_version: Optional[str] = None,
    refresh: bool = Query(False, description="是否强制重新计算（忽略缓存）。"),
):
    """按卡片 ID 返回单页数据（避免首屏一次性计算全部卡片）。"""

    account_dir = _resolve_account_dir(account)
    try:
        return await account_to_thread(
            account_dir,
            build_wrapped_annual_card,
            account=account_dir.name,
            year=year,
            start_date=start_date,
            end_date=end_date,
            username=username,
            exclusion_version=exclusion_version,
            card_id=card_id,
            refresh=refresh,
        )
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except WrappedIdentityError as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    except WrappedIndexError as e:
        raise HTTPException(status_code=503, detail=str(e)) from e
    except (sqlite3.DatabaseError, json.JSONDecodeError) as e:
        raise HTTPException(status_code=500, detail=f"年度卡片数据读取失败：{e}") from e
