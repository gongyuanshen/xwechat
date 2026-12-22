"""Mounted below the local-only AI router. Only opaque registration handles leave the backend."""
import asyncio
import functools
import os

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field
import httpx
import jwt
from filelock import Timeout

from ..ai import chatgpt
from ..ai.providers import ProviderFailure, public_profile
from ..ai.service import get_ai_service

router = APIRouter(prefix='/chatgpt')


class LoginInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    connection_id: str = ''
    reconsent: bool = False


class PlanModel(BaseModel):
    model_config = ConfigDict(extra='forbid')
    connection_id: str
    generation: str
    slug: str = Field(min_length=1, max_length=200)


def _errors(function):
    @functools.wraps(function)
    async def call(*args, **kwargs):
        try:
            return await function(*args, **kwargs)
        except ProviderFailure as exc:
            raise HTTPException(422, str(exc)) from None
        except (httpx.HTTPError, Timeout):
            raise HTTPException(502, '连接 OpenAI 或等待本机会话失败，请检查连接。') from None
        except (jwt.PyJWTError, KeyError, TypeError, ValueError):
            raise HTTPException(422, 'OpenAI 的身份、授权或模型目录校验失败。') from None
    return call


@router.get('')
@_errors
async def status():
    return chatgpt.status(get_ai_service().store)


@router.post('/login')
@_errors
async def begin(body: LoginInput):
    models = get_ai_service().models
    if models.login:
        models.login.close('stale_login')
    attempt = models.login = chatgpt.Login(models.store)
    try:
        link = await attempt.begin(body.connection_id, body.reconsent)
        try:
            await asyncio.to_thread(os.startfile, link)
        except (OSError, NotImplementedError):
            raise HTTPException(503, '无法打开系统浏览器，请检查 Windows 默认浏览器。') from None
        return {'attempt': attempt.id, 'expires_at': attempt.expires_at}
    except BaseException:
        attempt.close()
        if models.login is attempt:
            models.login = None
        raise


@router.post('/login/{id}')
@_errors
async def complete(id: str):
    models = get_ai_service().models
    attempt = models.login
    if not attempt or attempt.id != id or attempt.finishing:
        raise HTTPException(409, '登录请求已失效。')
    attempt.finishing = True
    try:
        return await attempt.finish()
    finally:
        attempt.close()
        if models.login is attempt:
            models.login = None


@router.delete('/login/{id}')
@_errors
async def cancel(id: str):
    models = get_ai_service().models
    if models.login and models.login.id == id:
        models.login.close()
        models.login = None
    return chatgpt.status(models.store)


@router.get('/{id}/models')
@_errors
async def models(id: str):
    return await chatgpt.catalog(get_ai_service().store, {'connection_id': id})


@router.post('/profiles')
@_errors
async def save(body: PlanModel):
    return public_profile(chatgpt.save_model(get_ai_service().models, body.connection_id, body.slug, body.generation))


@router.delete('/{id}')
@_errors
async def disconnect(id: str):
    models = get_ai_service().models
    if models.login:
        models.login.close()
    return await chatgpt.disconnect(models.store, id)
