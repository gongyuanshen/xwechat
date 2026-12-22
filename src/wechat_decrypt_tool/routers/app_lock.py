"""Strictly loopback-only FastAPI router for Phase B6 App Lock credential vault."""

from __future__ import annotations

import asyncio
from base64 import b64decode
from binascii import Error as Base64Error
import hmac
import os
import re
from typing import Optional

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from fastapi import APIRouter, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from ..access_control import local_only
from ..credential_vault import CredentialVaultError, get_credential_vault, has_contact_memory
from ..runtime_caches import clear_runtime_caches
from ..server_lifecycle import get_active_server


def _transport_key(secret, role):
    return hmac.digest(secret, b'xwechat-app-lock-transport:v1:' + role, 'sha256')


def _deny_control():
    return JSONResponse({'code': 'APP_LOCK_CONTROL_FORBIDDEN', 'detail': '仅桌面主进程可以操作应用锁'},
                        status_code=403, headers={'Cache-Control': 'no-store'})


class _ControlRequest(Request):
    """Expose only the authenticated plaintext to the normal FastAPI validator."""

    def __init__(self, request, plaintext):
        scope = {**request.scope, 'headers': [
            (name, value) for name, value in request.scope['headers']
            if name not in {b'content-type', b'content-length'}
        ] + [(b'content-type', b'application/json'), (b'content-length', str(len(plaintext)).encode('ascii'))]}
        super().__init__(scope, request.receive)
        self._plaintext = plaintext

    async def body(self):
        return self._plaintext


class DesktopControlRoute(APIRoute):
    def get_route_handler(self):
        handle = super().get_route_handler()

        async def checked(request: Request):
            local_only(request)
            secret_hex = os.environ.get('WECHAT_TOOL_APP_LOCK_CONTROL', '')
            submitted = request.headers.getlist('x-xwechat-app-lock-request')
            if (not re.fullmatch(r'[a-f0-9]{64}', secret_hex) or len(submitted) != 1 or
                    request.headers.getlist('origin') or request.headers.getlist('transfer-encoding') or
                    request.headers.getlist('content-length') not in ([], ['0'])):
                return _deny_control()
            packet = submitted[0]
            envelope = re.fullmatch(r'v1\.([1-9][0-9]{0,15})\.([A-Za-z0-9_-]{38,3072})', packet)
            if not envelope:
                return _deny_control()
            counter_text, sealed = envelope.groups()
            counter = int(counter_text)
            if counter <= getattr(request.app.state, 'app_lock_control_counter', 0):
                return _deny_control()
            secret = bytes.fromhex(secret_hex)
            aad = f'{request.method}\n{self.path}\n{counter_text}'.encode('ascii')
            try:
                data = b64decode(sealed + '=' * (-len(sealed) % 4), altchars=b'-_', validate=True)
                plaintext = AESGCM(_transport_key(secret, b'request')).decrypt(data[:12], data[12:], aad)
            except (InvalidTag, Base64Error, ValueError):
                return _deny_control()
            # There is no await between validation and recording this process-local high water mark.
            request.app.state.app_lock_control_counter = counter
            if getattr(request.app.state, 'desktop_app_lock_draining', False):
                response = JSONResponse({'code': 'APP_LOCK_BACKEND_DRAINING', 'detail': '后端正在停止服务'}, status_code=423)
            else:
                try:
                    response = await handle(_ControlRequest(request, plaintext))
                except RequestValidationError:
                    # Pydantic validation details can echo the submitted secret.
                    response = JSONResponse({'code': 'APP_LOCK_INVALID_REQUEST', 'detail': '应用锁请求格式无效'}, status_code=422)
            response.headers['Cache-Control'] = 'no-store'
            receipt = f'{packet}\n{response.status_code}\n'.encode('ascii') + response.body
            response.headers['X-XWechat-App-Lock-Receipt'] = hmac.digest(_transport_key(secret, b'receipt'), receipt, 'sha256').hex()
            return response

        return checked


router = APIRouter(
    prefix="/api/app-lock",
    tags=["app-lock"],
    route_class=DesktopControlRoute,
)


class SessionUnlockRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key_b64: str = Field(min_length=1, max_length=256)
    key_id: str = Field(min_length=8, max_length=64)


class SessionLockRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")


def _vault_error_response(exc: CredentialVaultError) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code,
        content={"code": exc.code, "detail": str(exc)},
    )


@router.get("/status", summary="获取后端凭据加密库状态（仅本机）")
def get_app_lock_status():
    status = get_credential_vault().get_status()
    if status['enabled'] and not status['locked']:
        try:
            status['memory_retained'] = has_contact_memory()
        except CredentialVaultError as exc:
            return _vault_error_response(exc)
    return status


@router.post("/startup/approve", summary="确认未启用应用锁的桌面后端可接收请求")
async def approve_desktop_startup(request: Request):
    if os.environ.get('WECHAT_TOOL_DESKTOP_PARENT_PID') is None:
        return JSONResponse({'code': 'APP_LOCK_STARTUP_NOT_DESKTOP', 'detail': '此后端不是桌面应用启动的'}, status_code=409)
    status = await run_in_threadpool(get_credential_vault().get_status)
    if status['enabled'] or status['locked'] or status['corrupt'] or status['key_id']:
        return JSONResponse({'code': 'APP_LOCK_STARTUP_NOT_APPROVED', 'detail': '后端凭据库未处于可放行状态'}, status_code=409)
    await request.app.state.start_desktop_services()
    request.app.state.desktop_app_lock_approved = True
    return {'ok': True, 'status': status}


@router.post("/session/unlock", summary="向后端内存注入解封后的会话加密密钥（仅本机）")
async def unlock_app_lock_session(request: Request, body: SessionUnlockRequest):
    vault = get_credential_vault()
    try:
        status, epoch = await run_in_threadpool(vault.unlock_session_with_epoch, body.key_b64, body.key_id)
    except CredentialVaultError as exc:
        return _vault_error_response(exc)
    if os.environ.get('WECHAT_TOOL_DESKTOP_PARENT_PID') is not None and not request.app.state.desktop_app_lock_approved:
        try:
            await request.app.state.start_desktop_services()
        except (Exception, asyncio.CancelledError):
            vault.revoke_session_if_current(epoch)
            raise
        if not vault.request_epoch_is_current(epoch):
            return JSONResponse({'code': 'APP_LOCK_OPERATION_SUPERSEDED', 'detail': '解锁期间后端已重新锁定'}, status_code=409)
        request.app.state.desktop_app_lock_approved = True
    return {"ok": True, "status": status}


@router.post("/session/lock", summary="立即清除后端内存中的会话加密密钥（仅本机）")
def lock_app_lock_session(_body: Optional[SessionLockRequest] = None) -> dict:
    status = get_credential_vault().lock_session()
    return {"ok": True, "status": status}


@router.post("/session/shutdown", include_in_schema=False)
async def shutdown_for_credential_maintenance(request: Request):
    server = get_active_server()
    if os.environ.get('WECHAT_TOOL_DESKTOP_PARENT_PID') is None or server is None:
        return JSONResponse({'code': 'APP_LOCK_MAINTENANCE_STOP_UNAVAILABLE', 'detail': '无法正常停止当前后端'}, status_code=409)
    request.app.state.desktop_app_lock_draining = True
    request.app.state.desktop_app_lock_approved = False
    clear_runtime_caches(reason="app_lock_shutdown")
    # Keep the DEK until accepted writers have exited. The admission gate closes immediately.
    server.should_exit = True
    return {"ok": True, "accepted": True}


@router.post("/vault/migrate", include_in_schema=False)
def refuse_live_vault_migration():
    return JSONResponse({'code': 'APP_LOCK_STARTUP_PENDING', 'detail': '凭据迁移只能在独立维护进程中执行'}, status_code=423)


@router.post("/vault/recover", summary="启动前恢复中断的凭据迁移（仅本机）")
def recover_app_lock_vault(request: Request):
    if (os.environ.get('WECHAT_TOOL_DESKTOP_PARENT_PID') is None or
            request.app.state.desktop_services_requested):
        return JSONResponse({'code': 'APP_LOCK_RECOVERY_NOT_OFFLINE', 'detail': '仅桌面后台启动服务前可恢复迁移'}, status_code=409)
    try:
        return get_credential_vault().recover_migration()
    except CredentialVaultError as exc:
        return _vault_error_response(exc)
