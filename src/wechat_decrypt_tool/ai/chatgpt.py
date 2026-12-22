"""Windows public-client OAuth. Credentials never enter profiles, task records or renderer state."""
from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import os
import secrets
import time
import uuid
from contextlib import contextmanager
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
import jwt
from anyio import CancelScope
from filelock import AsyncFileLock

from ..credential_vault import _write_text_atomic, get_credential_vault
from .diagnostics import event
from .providers import ProviderFailure, parse_model_catalog

ISSUER = 'https://auth.openai.com'
RESOURCE = 'https://api.openai.com/v1'
AUTHORIZE = ISSUER + '/api/accounts/authorize'
TOKEN = ISSUER + '/api/accounts/oauth/token'
DISCOVERY = ISSUER + '/.well-known/openid-configuration'
INITIAL = 'dynamic_agent_client'
PLAN = 'chatgpt.tokens.use.direct'
SCOPE = 'openid profile email offline_access resource.invoke ' + PLAN
CALLBACK = '/auth/callback'
LIFETIME = 600  # Local callback window only; the browser session has its own deadline.
INVALID_REFRESH = {'invalid_grant', 'invalid_refresh_token', 'token_expired', 'refresh_token_expired',
                   'refresh_token_invalidated', 'refresh_token_reused'}


PLAN_ERRORS = {
    'login_expired': '登录已过期，请重新登录。',
    'subscription_sharing_usage_limit_exceeded': '请求达到当前用量限制，请检查 ChatGPT 用量。',
    'subscription_sharing_user_not_eligible': '此账号或工作区暂不可使用 ChatGPT 套餐。',
    'subscription_sharing_usage_unavailable': '暂时无法查询 ChatGPT 用量，未自动重试。',
    'subscription_sharing_user_unavailable': '暂时无法查询 ChatGPT 账号或工作区，未自动重试。',
    'subscription_sharing_invalid_user': '无法验证所选 ChatGPT 账号，请检查登录状态。',
    'chatpass_v2_scope_not_authorized': '本次操作未获得 ChatGPT 套餐授权。',
    'chatpass_v2_invalid_authorization_context': 'ChatGPT 授权上下文失效，请检查所选账号与授权。',
    'http_429': '用量或请求速率受限，请检查 ChatGPT 用量。',
    'http_401': '登录已失效，请重新登录。',
    'http_403': '访问受限，请检查账号或工作区权限。',
    'refresh_interrupted': '续期中断，请重新登录。',
    'refresh_unconfirmed': '未确认续期结果，请重新登录。',
}


def _account_id(client_id, subject):
    return hashlib.sha256((client_id + '\0' + subject).encode()).hexdigest()[:24]


def _path(store):
    return store.root / 'chatgpt.dpapi'


def _lock(store):
    return AsyncFileLock(str(_path(store)) + '.lock', timeout=50, fallback_to_soft=False)


def _read(store):
    if os.name != 'nt':
        raise ProviderFailure('使用 ChatGPT 登录需要 Windows 的本机加密存储。', reason='platform')
    import win32crypt
    import pywintypes
    try:
        data = _path(store).read_bytes()
    except FileNotFoundError:
        return None
    try:
        raw = win32crypt.CryptUnprotectData(base64.b64decode(data, validate=True), None, None, None, 1)[1]
        state = json.loads(raw)
        accounts = state['accounts']
        if (not isinstance(accounts, dict) or not state['host_id'].startswith('urn:uuid:')
                or type(state['welcomed']) is not bool or state['active'] is not None and state['active'] not in accounts):
            raise ValueError
        for key, entry in accounts.items():
            if (key != _account_id(entry['client_id'], entry['sub']) or not isinstance(entry['models'], dict)
                    or not isinstance(entry['label'], str) or not isinstance(entry['generation'], str)):
                raise ValueError
            if 'credentials' in entry:
                auth = entry['credentials']
                if (not all(isinstance(auth[k], str) and auth[k] for k in ('access', 'id_token'))
                        or auth['refresh'] is not None and not isinstance(auth['refresh'], str)
                        or not isinstance(auth['scopes'], list) or not all(isinstance(v, str) for v in auth['scopes'])
                        or type(auth['expires']) not in (float, int)):
                    raise ValueError
        return state
    except (pywintypes.error, KeyError, TypeError, ValueError, AttributeError):
        raise ProviderFailure('本机 ChatGPT 连接存储损坏或属于其他 Windows 用户。', reason='credential_storage') from None


def _protect_file(path):
    import ntsecuritycon
    import win32api
    import win32con
    import win32security as security

    # The output directory can be shared. Restrict the temporary file before writing even sealed data.
    token = security.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_QUERY)
    try:
        user = security.GetTokenInformation(token, security.TokenUser)[0]
    finally:
        token.Close()
    acl = security.ACL()
    acl.AddAccessAllowedAce(security.ACL_REVISION, ntsecuritycon.FILE_ALL_ACCESS, user)
    flags = security.DACL_SECURITY_INFORMATION | security.PROTECTED_DACL_SECURITY_INFORMATION
    security.SetNamedSecurityInfo(str(path), security.SE_FILE_OBJECT, flags, None, None, acl, None)
    descriptor = security.GetNamedSecurityInfo(str(path), security.SE_FILE_OBJECT, security.DACL_SECURITY_INFORMATION)
    actual = descriptor.GetSecurityDescriptorDacl()
    if (not descriptor.GetSecurityDescriptorControl()[0] & security.SE_DACL_PROTECTED
            or actual is None or actual.GetAceCount() != 1 or actual.GetAce(0) != acl.GetAce(0)):
        raise OSError('The session file does not have private Windows permissions')


def _write(store, state):
    import pywintypes
    import win32crypt
    try:
        sealed = win32crypt.CryptProtectData(json.dumps(state).encode(), 'xwechat ChatGPT', None, None, None, 1)
        _write_text_atomic(_path(store), base64.b64encode(sealed).decode('ascii'), protect=_protect_file)
    except (pywintypes.error, OSError) as exc:
        raise ProviderFailure('无法安全存储 ChatGPT 连接，请检查本机目录和文件权限。', reason='credential_storage') from exc


def _unlocked(store):
    if get_credential_vault().get_status(store.root.parent)['locked']:
        raise ProviderFailure('应用已锁定，请解锁后再连接。', reason='locked')


def status(store):
    _unlocked(store)
    state = _read(store)
    if state is None:
        return dict(active=None, accounts=[])
    accounts = []
    for key, entry in state['accounts'].items():
        credentials = entry.get('credentials')
        expired = credentials and not credentials['refresh'] and credentials['expires'] <= time.time()
        signed = bool(credentials) and not expired
        blocked = 'login_expired' if expired else entry.get('blocked', '')
        accounts.append(dict(id=key, account=entry['label'], signed_in=signed,
                             plan=signed and not blocked and PLAN in credentials['scopes'], blocked=blocked,
                             blocked_detail=PLAN_ERRORS.get(blocked, '已暂停：' + blocked) if blocked else '',
                             generation=entry['generation']))
    return dict(active=state['active'], accounts=accounts)


def _capabilities(item):
    return {k: v for k, v in item.items() if k not in {'name', 'description'}}


def session_for(store, profile):
    _unlocked(store)
    state = _read(store)
    key = profile['connection_id']
    if not state or state['active'] != key:
        raise ProviderFailure('请登录此模型绑定的 ChatGPT 账号和工作区。', reason='plan_account_changed')
    entry = state['accounts'][key]
    if entry.get('blocked'):
        raise ProviderFailure('此 ChatGPT 连接已停止：' + PLAN_ERRORS.get(entry['blocked'], entry['blocked']), reason='plan_blocked')
    if not entry.get('credentials') or PLAN not in entry['credentials']['scopes']:
        raise ProviderFailure('尚未授权使用 ChatGPT 套餐。', reason='plan_permission')
    credentials = entry['credentials']
    if not credentials['refresh'] and credentials['expires'] <= time.time():
        raise ProviderFailure('ChatGPT 登录已到期，请重新登录。', reason='login_expired')
    route = profile.get('route')
    if route is not None and entry['generation'] != route.get('generation'):
        raise ProviderFailure('ChatGPT 登录会话已变化，请重新确认。', reason='plan_account_changed')
    if 'model' in profile and profile['model'] not in entry.get('models', {}):
        raise ProviderFailure('该模型不在此账号的可用列表，请刷新后重选。', reason='unknown_model')
    if 'id' in profile:
        from .model_catalog import ModelCatalog
        slug = profile['model']
        saved = store.get('model_capabilities', ModelCatalog.upstream_key(profile, slug))
        if not saved or _capabilities(saved['metadata']) != _capabilities(entry['models'][slug]):
            raise ProviderFailure('套餐模型能力已变化，请移除该模型后重新保存并指定用途。', reason='stale_configuration')
    return entry


@contextmanager
def request_scope(store, key):
    # A stalled SSE stream may never yield another event on which to notice logout.
    with CancelScope() as scope:
        store.plan_requests[scope] = key, asyncio.get_running_loop()
        try:
            yield
        finally:
            del store.plan_requests[scope]
    if scope.cancel_called:
        raise ProviderFailure('ChatGPT 连接已切换或断开，请求已停止。', reason='plan_account_changed')


def _stop_requests(store, key):
    for scope, (connection, loop) in tuple(store.plan_requests.items()):
        if connection == key:
            loop.call_soon_threadsafe(scope.cancel)


def _client(origin=ISSUER, *, timeout=15, event_hooks=None):
    # Use the Windows HTTPS route, not arbitrary process proxy or CA overrides.
    proxy = None
    if os.name == 'nt':
        from urllib.request import getproxies_registry, proxy_bypass_registry
        proxy = getproxies_registry().get('https')
        if proxy and proxy_bypass_registry(urlsplit(origin).hostname):
            proxy = None
    try:
        return httpx.AsyncClient(proxy=proxy, timeout=timeout, trust_env=False, follow_redirects=False,
                                 event_hooks=event_hooks)
    except (ValueError, httpx.InvalidURL, ImportError):
        raise ProviderFailure('无法使用 Windows 的 HTTPS 代理设置，请检查系统网络配置。', reason='proxy_invalid') from None


async def _endpoint(client, key):
    doc = (await client.get(DISCOVERY)).raise_for_status().json()
    if not isinstance(doc, dict) or not isinstance(doc.get(key), str):
        raise ProviderFailure('OpenAI 身份服务配置格式无效。', reason='invalid_issuer')
    endpoint = doc[key]
    if doc.get('issuer') != ISSUER or not endpoint.startswith(ISSUER + '/'):
        raise ProviderFailure('OpenAI 身份服务地址不匹配。', reason='invalid_issuer')
    return endpoint


async def _identity(client, token, client_id, nonce):
    header = jwt.get_unverified_header(token)
    kid = header.get('kid')
    if header.get('alg') != 'RS256' or not isinstance(kid, str) or not kid:
        raise jwt.InvalidKeyError('Invalid ID token signing header')
    jwks = await _endpoint(client, 'jwks_uri')
    keys = (await client.get(jwks)).raise_for_status().json()['keys']
    if not isinstance(keys, list) or not all(isinstance(k, dict) for k in keys):
        raise jwt.InvalidKeyError('Invalid signing key set')
    matches = [k for k in keys if k.get('kid') == kid and k.get('kty') == 'RSA'
               and k.get('use', 'sig') == 'sig' and k.get('alg', 'RS256') == 'RS256']
    if len(matches) != 1:
        raise jwt.InvalidKeyError('Expected one matching signing key')
    claims = jwt.decode(token, jwt.PyJWK.from_dict(matches[0], algorithm='RS256').key,
                        algorithms=['RS256'], audience=client_id, issuer=ISSUER,
                        options={'require': ['exp', 'iat', 'iss', 'aud', 'sub']})
    # OIDC allows a singleton array; PyJWT's strict_aud rejects arrays, while its default also accepts extra clients.
    if claims['aud'] not in (client_id, [client_id]) or ('azp' in claims and claims['azp'] != client_id):
        raise jwt.InvalidAudienceError('Unexpected ID token audience or authorized party')
    if not isinstance(claims['sub'], str) or not claims['sub'].strip():
        raise ProviderFailure('OpenAI 身份凭据中的账号标识无效。', reason='invalid_identity')
    actual = claims.get('nonce')
    if nonce is not None and (not isinstance(actual, str) or not hmac.compare_digest(actual.encode(), nonce.encode())):
        raise ProviderFailure('OpenAI 身份凭据与本次登录请求不匹配。', reason='invalid_identity')
    return claims


def _credentials(data, previous=None):
    if not isinstance(data, dict) or 'scope' in data and not isinstance(data['scope'], str):
        raise ProviderFailure('OpenAI 的授权范围格式无效。', reason='token_invalid')
    scopes = data['scope'].split() if 'scope' in data else previous['scopes'] if previous else []
    identity = data.get('id_token', previous['id_token'] if previous else None)
    refresh = data.get('refresh_token')
    if (not scopes or not isinstance(data.get('token_type'), str) or data['token_type'].lower() != 'bearer'
            or type(data.get('expires_in')) is not int or data['expires_in'] <= 0
            or not all(isinstance(v, str) and v.strip() for v in (data.get('access_token'), identity))
            or ('offline_access' in scopes or previous or refresh is not None)
            and not (isinstance(refresh, str) and refresh.strip())):
        raise ProviderFailure('OpenAI 返回的授权信息不完整。', reason='token_invalid')
    return dict(access=data['access_token'], refresh=refresh, scopes=scopes,
                id_token=identity, expires=time.time() + data['expires_in'])


async def _exchange(client, fields):
    response = await client.post(TOKEN, data={**fields, 'resource': RESOURCE})
    if response.status_code != 200:
        try:
            body = response.json()
        except ValueError:
            body = {}
        error = body.get('error') if isinstance(body, dict) else None
        code = error.get('code') if isinstance(error, dict) else error
        reason = code if isinstance(code, str) and code in INVALID_REFRESH | {'invalid_client'} else 'oauth_failed'
        raise ProviderFailure(f'OpenAI 授权失败（HTTP {response.status_code}，{reason}），请重新登录。', reason=reason)
    return response.json()


class Login:
    """One isolated, expiring loopback listener for one system-browser attempt."""
    def __init__(self, store):
        self.store = store
        self.id = uuid.uuid4().hex
        self.state, self.nonce, self.verifier = (secrets.token_urlsafe(48) for _ in range(3))
        self.callback = asyncio.get_running_loop().create_future()
        self.finishing = self.closed = False
        self.server = self.expiry = self.authorization = None

    async def begin(self, connection_id, reconsent):
        _unlocked(self.store)
        self.epoch, code = get_credential_vault().authorize_request()
        if code:
            raise ProviderFailure('应用已锁定。', reason='locked')
        async with _lock(self.store):
            state = _read(self.store)
            if state is None:
                state = dict(host_id='urn:uuid:' + str(uuid.uuid4()), accounts={}, active=None, welcomed=False)
                _write(self.store, state)
            if connection_id and connection_id not in state['accounts']:
                raise ProviderFailure('没有对应的本机 ChatGPT 注册记录。', reason='unknown_registration')
            selected = state['accounts'].get(connection_id, {})
            self.client_id = selected.get('client_id', INITIAL)
            self.expected = selected.get('sub')
            self.generation = selected.get('generation')
            self.host_id = state['host_id']
            self.active = state['active']
            self.active_generation = state['accounts'].get(self.active, {}).get('generation')
        self.server = await asyncio.start_server(self._receive, '127.0.0.1', 0, limit=16384)
        if self.closed:
            self.server.close()
            raise ProviderFailure('登录请求已失效。', reason='stale_login')
        self.expires_at = time.time() + LIFETIME
        self.expiry = asyncio.get_running_loop().call_later(LIFETIME, self.close, 'oauth_timeout')
        origin = f'http://127.0.0.1:{self.server.sockets[0].getsockname()[1]}'
        self.redirect = origin + CALLBACK
        challenge = base64.urlsafe_b64encode(hashlib.sha256(self.verifier.encode()).digest()).decode().rstrip('=')
        params = dict(client_id=self.client_id, ext_agent_host_id=self.host_id, response_type='code',
                      redirect_uri=self.redirect, scope=SCOPE, resource=RESOURCE, state=self.state, nonce=self.nonce,
                      code_challenge_method='S256', code_challenge=challenge)
        if self.client_id == INITIAL:
            params['agent_name_hint'] = 'xwechat'
        else:
            if 'credentials' in selected:
                params['id_token_hint'] = selected['credentials']['id_token']
            if reconsent:
                params['prompt'] = 'consent'
        # A retained identity hint must not pass through renderer IPC, command-line arguments or logs.
        self.authorization = AUTHORIZE + '?' + urlencode(params)
        self.launch_path = '/auth/open/' + secrets.token_urlsafe(32)
        return origin + self.launch_path

    def close(self, reason='oauth_cancelled'):
        if not self.callback.done():
            self.close_reason = reason
            event('chatgpt.login.interrupted', phase='browser' if self.authorization else 'callback',
                  reason_code=reason)
            self.callback.set_result(None)
        self.authorization = None
        if self.server:
            self.server.close()
        if self.expiry:
            self.expiry.cancel()
        self.closed = True

    async def _receive(self, reader, writer):
        location = ''
        code = '400 Bad Request'
        text = 'Invalid or expired callback.'
        try:
            async with asyncio.timeout(5):
                request = await reader.readuntil(b'\r\n\r\n')
            line, *headers = request.decode('ascii').split('\r\n')
            method, path, _ = line.split()
            hosts = [h.split(':', 1)[1].strip() for h in headers if h.lower().startswith('host:')]
            url = urlsplit(path)
            args = parse_qs(url.query, keep_blank_values=True, max_num_fields=20)
            if (method != 'GET' or hosts != [urlsplit(self.redirect).netloc] or url.scheme or url.netloc
                    or url.fragment or self.callback.done()):
                return
            if self.authorization and hmac.compare_digest(path, self.launch_path):
                self._pending()
                location = 'Location: ' + self.authorization + '\r\n'
                self.authorization = None
                event('chatgpt.login.state', phase='browser_redirect')
                code, text = '303 See Other', ''
            elif self.authorization is None and (url.path == CALLBACK
                    and ('iss' not in args or args['iss'] == [ISSUER])
                    and all(len(v) == 1 for v in args.values()) and 'state' in args
                    and hmac.compare_digest(args['state'][0], self.state)):
                event('chatgpt.login.state', phase='callback_error' if 'error' in args else 'callback_received')
                self.expiry.cancel()
                self.callback.set_result({k: v[0] for k, v in args.items()})
                receipt = ('The browser reported a sign-in error.' if 'error' in args else
                           'Browser response received. This does not confirm sign-in.')
                code, text = '200 OK', receipt + ' Return to xwechat to check the result. You may close this window.'
                self.server.close()
        except ProviderFailure:
            self.close('stale_login')
            text = 'Sign-in is no longer active.'
        except (TimeoutError, asyncio.IncompleteReadError, asyncio.LimitOverrunError, UnicodeError, ValueError, TypeError):
            text = 'Invalid callback request.'
        finally:
            writer.write((f'HTTP/1.1 {code}\r\n{location}Cache-Control: no-store\r\nReferrer-Policy: no-referrer\r\n'
                          f'Content-Type: text/plain\r\nConnection: close\r\nContent-Length: {len(text)}\r\n\r\n{text}').encode())
            writer.close()

    def _pending(self):
        state = _read(self.store)
        if (self.closed or not get_credential_vault().request_epoch_is_current(self.epoch)
                or not state or state['host_id'] != self.host_id or state['active'] != self.active
                or state['accounts'].get(self.active, {}).get('generation') != self.active_generation):
            raise ProviderFailure('登录请求已失效。', reason='stale_login')
        return state

    async def finish(self):
        result = await self.callback
        if result is None:
            if self.close_reason == 'oauth_timeout':
                raise ProviderFailure('本机等待浏览器回调超时。请关闭旧网页，回到应用重新登录。', reason='oauth_timeout')
            if self.close_reason == 'stale_login':
                raise ProviderFailure('旧登录请求已失效，请使用最新打开的网页。', reason='stale_login')
            raise ProviderFailure('已取消登录。', reason='oauth_cancelled')
        self._pending()
        if 'error' in result:
            # Only show fixed messages, never the browser's raw error or error_description.
            if result['error'] == 'access_denied':
                raise ProviderFailure('未同意 ChatGPT 授权，本次登录已结束。', reason='access_denied')
            if result['error'] in {'timeout', 'login_timeout', 'expired_token'}:
                raise ProviderFailure('ChatGPT 网页授权超时。请关闭旧网页，回到应用重新登录。', reason='oauth_timeout')
            raise ProviderFailure('ChatGPT 网页授权失败。请关闭旧网页，回到应用重新登录。', reason='oauth_failed')
        cid = result.get('client_id', self.client_id)
        if (not cid or cid == INITIAL or not result.get('code') or
                (self.client_id != INITIAL and self.client_id != cid)):
            raise ProviderFailure('登录注册标识不匹配。', reason='invalid_registration')
        phase = 'exchange'
        try:
            async with asyncio.timeout(60), _client() as client:
                data = await _exchange(client, dict(grant_type='authorization_code', client_id=cid,
                                        code=result['code'], code_verifier=self.verifier, redirect_uri=self.redirect))
                credentials = _credentials(data)
                phase = 'identity'
                claims = await _identity(client, credentials['id_token'], cid, self.nonce)
        except ProviderFailure as exc:
            event('chatgpt.login.failed', phase=phase, reason_code=exc.reason)
            raise
        except jwt.PyJWTError as exc:
            reason, message = {
                jwt.InvalidAudienceError: ('identity_audience', '身份凭据与本次应用注册不匹配。'),
                jwt.InvalidIssuerError: ('identity_issuer', '身份凭据的签发方不匹配。'),
                jwt.ExpiredSignatureError: ('identity_expired', '身份凭据已过期，请重新登录。'),
                jwt.ImmatureSignatureError: ('identity_time', '身份凭据尚未生效，请检查系统时间。'),
                jwt.InvalidKeyError: ('identity_key', '找不到唯一匹配的身份签名公钥。'),
                jwt.InvalidSignatureError: ('identity_signature', '身份凭据签名校验失败。'),
                jwt.MissingRequiredClaimError: ('identity_incomplete', '身份凭据缺少必要字段。'),
            }.get(type(exc), ('invalid_identity', '身份凭据格式无效。'))
            event('chatgpt.login.failed', phase=phase, reason_code=reason, error=exc)
            raise ProviderFailure('已收到回调，但 OpenAI ' + message, reason=reason) from None
        except (KeyError, TypeError, ValueError) as exc:
            event('chatgpt.login.failed', phase=phase, reason_code='invalid_response', error=exc)
            stage = '授权交换' if phase == 'exchange' else '身份校验'
            raise ProviderFailure(f'已收到回调，但 OpenAI {stage}响应格式无效。', reason='invalid_response') from None
        except (TimeoutError, httpx.TimeoutException):
            raise ProviderFailure('已收到浏览器回调，但 OpenAI 身份验证超时。请检查网络后重新登录。', reason='verification_timeout') from None
        except httpx.HTTPStatusError as exc:
            raise ProviderFailure(f'已收到回调，但 OpenAI 身份验证失败（HTTP {exc.response.status_code}）。',
                                  reason='verification_failed') from None
        except httpx.HTTPError:
            raise ProviderFailure('已收到浏览器回调，但无法连接 OpenAI 身份服务。请检查系统网络设置。',
                                  reason='verification_network') from None
        if self.expected is not None and self.expected != claims['sub']:
            raise ProviderFailure('返回账号与所选注册不一致。', reason='invalid_identity')
        event('chatgpt.login.state', phase='identity_verified',
              mode='aud_array' if isinstance(claims['aud'], list) else 'aud_string')
        key = _account_id(cid, claims['sub'])
        async with _lock(self.store):
            state = self._pending()
            if state['accounts'].get(key, {}).get('generation') != self.generation:
                raise ProviderFailure('登录请求已失效。', reason='stale_login')
            state['accounts'][key] = dict(sub=claims['sub'], client_id=cid, credentials=credentials,
                generation=uuid.uuid4().hex, label=claims.get('email') or 'ChatGPT ' + key[:8], models={})
            state['active'] = key
            welcome = PLAN in credentials['scopes'] and not state['welcomed']
            state['welcomed'] |= welcome
            _write(self.store, state)
            _stop_requests(self.store, self.active)
        return status(self.store) | {'welcome': welcome}


async def access_token(store, profile):
    async with _lock(store):
        entry = session_for(store, profile)
        current = entry['credentials']
        if current['expires'] > time.time() + 60 or not current['refresh']:
            return current['access']
        state = _read(store)
        async with _client() as client:
            try:
                data = await _exchange(client, dict(grant_type='refresh_token', client_id=entry['client_id'],
                                                     refresh_token=current['refresh']))
                replacement = _credentials(data, current)
                if 'id_token' in data:
                    claims = await _identity(client, data['id_token'], entry['client_id'], None)
                    if claims['sub'] != entry['sub']:
                        raise ProviderFailure('续期账号不匹配。', reason='invalid_identity')
                entry['credentials'] = replacement
                if PLAN not in replacement['scopes']:
                    entry.update(models={}, generation=uuid.uuid4().hex)
            except ProviderFailure as exc:
                entry['blocked'] = exc.reason
                if exc.reason in INVALID_REFRESH:
                    del entry['credentials']
                    entry.update(models={}, generation=uuid.uuid4().hex)
                raise
            except asyncio.CancelledError:
                entry['blocked'] = 'refresh_interrupted'
                raise
            except (httpx.HTTPError, jwt.PyJWTError, ValueError, KeyError, TypeError):
                # A lost rotation response does not prove the previous token is still usable.
                entry['blocked'] = 'refresh_unconfirmed'
                raise ProviderFailure('未能验证 ChatGPT 续期结果，请重新登录。', reason='refresh_unconfirmed') from None
            finally:
                state['accounts'][profile['connection_id']] = entry
                _write(store, state)
        return session_for(store, profile)['credentials']['access']


async def block(store, key, generation, reason):
    async with _lock(store):
        state = _read(store)
        entry = state['accounts'][key]
        if entry['generation'] == generation:
            entry['blocked'] = reason
            _write(store, state)


async def catalog(store, profile):
    from .chatgpt_responses import http_error
    key = profile['connection_id']
    generation = session_for(store, {'connection_id': key})['generation']
    with request_scope(store, key):
        token = await access_token(store, {'connection_id': key, 'route': {'generation': generation}})
        async with _client(RESOURCE) as client:
            result = await client.get(RESOURCE + '/models', headers={'Authorization': 'Bearer ' + token})
            if result.status_code != 200:
                raise await http_error(result, store, key, generation)
            entries = result.json()['models']
    if not isinstance(entries, list):
        raise ProviderFailure('ChatGPT 模型列表格式无效。', reason='invalid_catalog')
    visible = {}
    for item in entries:
        if not isinstance(item, dict) or not isinstance(item.get('visibility'), str):
            raise ProviderFailure('ChatGPT 模型条目格式无效。', reason='invalid_catalog')
        if item['visibility'] != 'list':
            continue
        slug, name = item.get('slug'), item.get('display_name')
        if (not isinstance(slug, str) or not 0 < len(slug) <= 200 or slug.strip() != slug or slug in visible
                or not isinstance(name, str) or not name.strip()):
            raise ProviderFailure('ChatGPT 模型标识缺失、重复或名称无效。', reason='invalid_catalog')
        visible[slug] = dict(item, id=slug, name=name)
    items = parse_model_catalog(list(visible.values()))
    for item in items:
        item['name'] = visible[item['id']]['name']
        for modalities in item.get('modalities', {}).values():
            modalities.sort()
    async with _lock(store):
        state = _read(store)
        if session_for(store, {'connection_id': key})['generation'] != generation:
            raise ProviderFailure('ChatGPT 账号已切换。', reason='plan_account_changed')
        state['accounts'][key]['models'] = {item['id']: item for item in items}
        _write(store, state)
    if not items:
        raise ProviderFailure('此账号没有可选的 ChatGPT 模型。', reason='empty_catalog')
    return items


def save_model(models, connection_id, slug, generation):
    store = models.store
    entry = session_for(store, {'connection_id': connection_id, 'model': slug})
    if generation != entry['generation']:
        raise ProviderFailure('登录会话已变化，请刷新模型列表。', reason='plan_account_changed')
    detail = entry['models'][slug]
    with store.transaction():
        current = next((p for p in store.list('profile') if p.get('provider') == 'chatgpt'
                        and p['connection_id'] == connection_id and p['model'] == slug), None)
        if current:
            session_for(store, current)
            return current
        profile = store.put('profile', dict(name='ChatGPT · ' + connection_id[:8], provider='chatgpt',
            connection_id=connection_id, protocol='responses', base_url=RESOURCE, model=slug,
            vision=detail.get('vision') is True, revision=1))
        models.metadata.remember(profile, [detail])
        return profile


async def disconnect(store, key):
    async with _lock(store):
        state = _read(store)
        if not state or key not in state['accounts']:
            raise ProviderFailure('该连接已不存在。', reason='unknown_registration')
        entry = state['accounts'][key]
        credentials = entry.pop('credentials', None)
        if state['active'] == key:
            state['active'] = None
        entry.update(generation=uuid.uuid4().hex, models={}, blocked='')
        _write(store, state)
        _stop_requests(store, key)
    confirmed = False
    if credentials and credentials['refresh']:
        for delay in (0, 1):
            if delay:
                await asyncio.sleep(delay)
            try:
                async with _client() as client:
                    endpoint = await _endpoint(client, 'revocation_endpoint')
                    result = await client.post(endpoint, data=dict(token=credentials['refresh'],
                        token_type_hint='refresh_token', client_id=entry['client_id']))
                    confirmed = result.status_code == 200 and not result.content
                    if result.status_code < 500:
                        break
            except (httpx.HTTPError, ValueError, KeyError, ProviderFailure):
                confirmed = False
    return {'disconnected': True, 'remote_revoked': confirmed}
