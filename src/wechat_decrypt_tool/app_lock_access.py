"""One admission boundary for lock-protected HTTP and MCP responses."""

import anyio
from starlette.responses import JSONResponse

from .access_control import _normalize_path_for_strict_match
from .credential_vault import get_credential_vault
from .runtime_caches import clear_runtime_caches


_CONTROLS = frozenset({
    ('GET', '/api/app-lock/status'),
    ('POST', '/api/app-lock/startup/approve'),
    ('POST', '/api/app-lock/session/unlock'),
    ('POST', '/api/app-lock/session/lock'),
    ('POST', '/api/app-lock/session/shutdown'),
    ('POST', '/api/app-lock/vault/migrate'),
    ('POST', '/api/app-lock/vault/recover'),
})


class LockedResponseInterrupted(RuntimeError):
    """A declared-length response must be terminated instead of completing after a lock."""


class AppLockAccessMiddleware:
    def __init__(self, app, *, require_desktop_approval=False):
        self.app = app
        self.require_desktop_approval = require_desktop_approval

    async def __call__(self, scope, receive, send):
        kind = scope['type']
        path = scope.get('path', '')
        root = scope.get('root_path', '')
        if root and (path == root or path.startswith(root + '/')):
            path = path[len(root):] or '/'
        endpoint = scope.get('method'), path
        normalized = _normalize_path_for_strict_match(path)
        if (kind not in {'http', 'websocket'} or
                normalized.split('/', 2)[1] not in {'api', 'mcp'} or
                kind == 'http' and (endpoint in _CONTROLS or endpoint == ('GET', '/api/health'))):
            await self.app(scope, receive, send)
            return

        async def deny(code):
            clear_runtime_caches(reason=f"app_lock_423:{code}")
            if kind == 'websocket':
                await send({'type': 'websocket.close', 'code': 1008})
            else:
                detail = '桌面尚未核对后端应用锁状态' if code == 'APP_LOCK_STARTUP_PENDING' else '应用已锁定，请先在桌面端解锁'
                content = {'code': code, 'detail': detail}
                await JSONResponse(content, status_code=423, headers={'Cache-Control': 'no-store'})(scope, receive, send)

        def allowed():
            return not self.require_desktop_approval or scope['app'].state.desktop_app_lock_approved

        if not allowed():
            await deny('APP_LOCK_STARTUP_PENDING')
            return

        vault = get_credential_vault()
        epoch, error_code = await anyio.to_thread.run_sync(vault.authorize_request)
        if error_code is not None:
            await deny(error_code)
            return
        scope.setdefault('state', {})['app_lock_request_epoch'] = epoch

        # FileResponse must send chunks through this boundary rather than handing off the whole file.
        extensions = scope.get('extensions', {})
        if 'http.response.pathsend' in extensions:
            scope = {**scope, 'extensions': {key: value for key, value in extensions.items() if key != 'http.response.pathsend'}}

        started = finished = fixed_length = False
        with anyio.CancelScope() as connection:
            async def guarded_send(event):
                nonlocal started, finished, fixed_length
                if finished:
                    return
                if not allowed() or not vault.request_epoch_is_current(epoch):
                    if kind == 'websocket' or not started:
                        await deny('APP_LOCK_LOCKED')
                    elif fixed_length:
                        clear_runtime_caches(reason='app_lock_interrupted')
                        raise LockedResponseInterrupted('应用锁状态变更，已中止正在下载的受保护响应')
                    else:
                        clear_runtime_caches(reason='app_lock_interrupted')
                        await send({'type': 'http.response.body', 'body': b'', 'more_body': False})
                    finished = True
                    connection.cancel()
                    return
                if event['type'] == 'http.response.start':
                    started = True
                    fixed_length = any(key.lower() == b'content-length' for key, _ in event['headers'])
                    event = {**event, 'headers': [
                        (key, value) for key, value in event['headers'] if key.lower() != b'cache-control'
                    ] + [(b'cache-control', b'no-store')]}
                elif event['type'] == 'http.response.body' and not event.get('more_body', False):
                    finished = True
                await send(event)

            await self.app(scope, receive, guarded_send)
