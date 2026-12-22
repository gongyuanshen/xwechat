"""Windows DPAPI and a real loopback listener; the external identity and model HTTP are synthetic."""
import asyncio
import json
import os
import time
from urllib.parse import parse_qs, urlsplit, urlencode

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric.rsa import generate_private_key
from langchain_core.messages import HumanMessage, SystemMessage, ToolMessage

from wechat_decrypt_tool.ai import chatgpt, model_access
from wechat_decrypt_tool.ai.chatgpt_responses import PlanClient
from wechat_decrypt_tool.ai.model_selection import reference
from wechat_decrypt_tool.ai.providers import ModelService, ProviderFailure
from wechat_decrypt_tool.ai.storage import AIStore


pytestmark = pytest.mark.skipif(os.name != 'nt', reason='Windows account-bound credentials')


@pytest.fixture
def context(tmp_path, monkeypatch):
    models = ModelService(AIStore(tmp_path / 'ai'))
    state = dict(requests=[], grants=chatgpt.SCOPE, mode='ok', refreshes=0, catalog=[
        dict(slug='hidden', visibility='hidden', display_name='Private'),
        dict(slug='listed', visibility='list', display_name='Test model', input_modalities=['image','text'])])
    private = generate_private_key(public_exponent=65537, key_size=2048)

    def send(request):
        url = str(request.url)
        if url == chatgpt.DISCOVERY:
            return httpx.Response(200, json=dict(issuer=chatgpt.ISSUER,
                jwks_uri=chatgpt.ISSUER + '/keys', revocation_endpoint=chatgpt.ISSUER + '/revoke'))
        if url == chatgpt.ISSUER + '/keys':
            key = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(private.public_key()))
            return httpx.Response(200, json={'keys': [dict(key, kid='test')]})
        if url == chatgpt.ISSUER + '/revoke':
            assert parse_qs(request.content.decode())['token_type_hint'] == ['refresh_token']
            state['revokes'] = state.get('revokes', 0) + 1
            return httpx.Response(state.get('revoke_status', 200))
        if url == chatgpt.TOKEN:
            data = parse_qs(request.content.decode())
            client_id = state.get('client', 'oaiapp_fake')
            assert data['client_id'] == [client_id] and data['resource'] == [chatgpt.RESOURCE]
            if data['grant_type'] == ['refresh_token']:
                state['refreshes'] += 1
                if state.get('refresh_error') == 'lost':
                    raise httpx.ReadTimeout('synthetic')
                if state.get('refresh_error'):
                    return httpx.Response(400, json={'error': state['refresh_error']})
                assert data['refresh_token'] == ['fixture-rotate'] and 'scope' not in data
                return httpx.Response(200, json=dict(token_type='Bearer', expires_in=3600,
                                     access_token='fixture-new', refresh_token='fixture-rotated'))
            assert data['redirect_uri'] == [state['login']['redirect_uri']]
            assert data['code_verifier'] == [state['verifier']]
            claims = dict(iss=chatgpt.ISSUER, sub='subject', aud=[client_id], iat=int(time.time()),
                          exp=int(time.time()) + 3600,
                          nonce=state['login']['nonce'], email='synthetic@example.invalid')
            claims.update(state.get('claims', {}))
            token = jwt.encode(claims, state.get('signer', private), algorithm='RS256',
                               headers=dict(kid=state.get('kid', 'test')))
            return httpx.Response(200, json=dict(access_token='fixture-bearer', id_token=token,
                token_type='Bearer', expires_in=3600, refresh_token='fixture-rotate', scope=state['grants']))
        assert request.headers['Authorization'] == 'Bearer fixture-bearer'
        if url == chatgpt.RESOURCE + '/models':
            if 'catalog_stream' in state:
                return httpx.Response(200, stream=state['catalog_stream'])
            return httpx.Response(200, json={'models': state['catalog']})
        assert url == chatgpt.RESOURCE + '/responses'
        body = json.loads(request.content)
        state['requests'].append(body)
        assert body['model'] in {row['slug'] for row in state['catalog'] if row['visibility'] == 'list'}
        if 'stream' in state:
            return httpx.Response(200, headers={'content-type': 'text/event-stream', 'x-request-id': 'fixture-stream'},
                                  stream=state['stream'])
        mode = state['mode']
        if mode == 'limit':
            return httpx.Response(429, json={'error': {'code': 'subscription_sharing_usage_limit_exceeded'}})
        if mode in {'stream_limit', 'usage_unavailable'}:
            code = 'subscription_sharing_usage_limit_exceeded' if mode == 'stream_limit' else 'subscription_sharing_usage_unavailable'
            delta = dict(type='response.output_text.delta', delta='private partial text')
            failed = dict(type='response.failed', response=dict(status='failed', error=dict(code=code, message='private failure')))
            return httpx.Response(200, headers={'content-type': 'text/event-stream', 'x-request-id': 'fixture-late'},
                                  text=''.join('data: ' + json.dumps(event) + '\n\n' for event in (delta, failed)))
        if mode == 'policy':
            return httpx.Response(403, json={'detail': 'private response text'})
        text = state['respond'](body) if 'respond' in state else state.get('output', '合成输出')
        output = [dict(type='message', content=[dict(type='output_text', text=text)])]
        if state.get('steps'):
            name, arguments = state['steps'].pop(0)
            output = [dict(type='function_call', name=name, namespace='xwechat',
                arguments=json.dumps(arguments), call_id='step' + str(len(state['requests'])))]
        if mode == 'tool':
            output = [dict(type='function_call', name='lookup', namespace='xwechat', arguments='{}', call_id='test')]
        if mode == 'duplicate':
            output = [dict(type='function_call', name='lookup', namespace='xwechat', arguments='{}', call_id='test')] * 2
        if mode == 'refusal':
            output = [dict(type='message', content=[dict(type='refusal', refusal='private')])]
        event = dict(type='response.completed', response=dict(status='completed', output=output, model=body['model'],
                    usage=dict(input_tokens=30, output_tokens=20, total_tokens=50)))
        if mode == 'filtered':
            event['type'] = 'response.incomplete'
            event['response']['incomplete_details'] = dict(reason='content_filter')
        elif mode not in {'ok', 'tool', 'refusal', 'duplicate'}:
            event = dict(type=mode)
        return httpx.Response(200, headers={'content-type':'text/event-stream'},
                              text='data: ' + json.dumps(event) + '\n\ndata: [DONE]\n\n')

    monkeypatch.setattr(httpx.AsyncHTTPTransport, 'handle_async_request', httpx.MockTransport(send).handle_async_request)
    return models, state


async def login(context, key='', *, wrong=False, initial=True):
    models, state = context
    attempt = chatgpt.Login(models.store)
    try:
        link = await attempt.begin(key, not initial)
        start = urlsplit(link)
        assert start.hostname == '127.0.0.1' and start.path.startswith('/auth/open/') and not start.query
        for path, host, accepted in [('/auth/open/wrong', start.netloc, False), (start.path, 'other.invalid', False),
                                     (start.path, start.netloc, True), (start.path, start.netloc, False)]:
            reader, writer = await asyncio.open_connection(start.hostname, start.port)
            writer.write(f'GET {path} HTTP/1.1\r\nHost: {host}\r\n\r\n'.encode())
            response = await asyncio.wait_for(reader.read(), timeout=5)
            writer.close()
            await writer.wait_closed()
            assert b'Cache-Control: no-store' in response and b'Referrer-Policy: no-referrer' in response
            if not accepted:
                assert b'400 Bad Request' in response and b'Location:' not in response
                continue
            assert b'303 See Other' in response
            url = response.decode().split('Location: ', 1)[1].split('\r\n', 1)[0]
            assert url.startswith(chatgpt.AUTHORIZE + '?')
            args = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
        current = chatgpt._read(models.store)['accounts'].get(key, {})
        assert args.get('id_token_hint') == current.get('credentials', {}).get('id_token')
        client_id = state.get('client', 'oaiapp_fake')
        assert args['client_id'] == (chatgpt.INITIAL if initial else client_id)
        assert ('agent_name_hint' in args) == initial
        assert args['code_challenge_method'] == 'S256' and args['scope'] == chatgpt.SCOPE
        assert args['ext_agent_host_id'].startswith('urn:uuid:')
        state.update(login=args, verifier=attempt.verifier)
        url = urlsplit(args['redirect_uri'])
        assert url.hostname == '127.0.0.1'
        for token, host, issuer, valid in [('incorrect', url.netloc, chatgpt.ISSUER, False),
                (args['state'], 'other.invalid', chatgpt.ISSUER, False),
                (args['state'], url.netloc, 'https://other.invalid', False),
                (args['state'], url.netloc, chatgpt.ISSUER, True)]:
            reader, writer = await asyncio.open_connection(url.hostname, url.port)
            query = urlencode(dict(state=token, code='synthetic', iss=issuer, client_id='other' if wrong else client_id))
            writer.write(f'GET {url.path}?{query} HTTP/1.1\r\nHost: {host}\r\n\r\n'.encode())
            result = await asyncio.wait_for(reader.read(), timeout=5)
            writer.close()
            await writer.wait_closed()
            assert (b'200 OK' in result) == valid
            if valid:
                assert b'does not confirm sign-in' in result and b'synthetic' not in result
            assert attempt.expiry.cancelled() == valid
        return await attempt.finish()
    finally:
        attempt.close()


async def linked(context):
    models, state = context
    status = await login(context)
    key = status['active']
    items = await chatgpt.catalog(models.store, dict(connection_id=key))
    assert [i['id'] for i in items] == ['listed']
    assert not state['requests']
    generation = status['accounts'][0]['generation']
    with pytest.raises(ProviderFailure, match='可用列表'):
        chatgpt.save_model(models, key, 'hidden', generation)
    saved = chatgpt.save_model(models, key, 'listed', generation)
    assert 'api_key' not in saved
    model_access.consent(models.store, 'a', 'agent', saved, model_access.recipient(saved))
    return model_access.target(models, 'a', 'agent', explicit=reference(saved))


@pytest.mark.parametrize('audience', ['oaiapp_fake', ['oaiapp_fake']])
def test_login_accepts_the_issued_client_as_string_or_singleton_array(context, audience, caplog):
    models, state = context
    state['claims'] = dict(aud=audience, azp='oaiapp_fake')
    with caplog.at_level('INFO', logger='wechat_decrypt_tool.ai.diagnostics'):
        status = asyncio.run(login(context))
    assert status['active'] and status['accounts'][0]['plan']
    assert chatgpt.status(models.store)['active'] == status['active']
    mode = 'aud_array' if isinstance(audience, list) else 'aud_string'
    assert 'identity_verified' in caplog.text and mode in caplog.text
    assert not state['requests'] and 'oaiapp_fake' not in caplog.text


@pytest.mark.parametrize('claims,reason', [
    (dict(nonce='different'), 'invalid_identity'), (dict(nonce=42), 'invalid_identity'),
    (dict(exp=1), 'identity_expired'), (dict(iss='invalid'), 'identity_issuer'),
    (dict(iat=None), 'identity_incomplete'), (dict(iat=4_000_000_000), 'identity_time'),
    (dict(aud='private-app'), 'identity_audience'), (dict(aud=['private-app']), 'identity_audience'),
    (dict(aud=['oaiapp_fake', 'private-app']), 'identity_audience'),
    (dict(aud=['oaiapp_fake'], azp='private-app'), 'identity_audience'),
    (dict(sub=' '), 'invalid_identity'),
])
def test_invalid_identity_cannot_replace_local_account(context, claims, reason, caplog):
    models, state = context
    previous = asyncio.run(login(context))
    state['claims'] = claims
    with caplog.at_level('INFO', logger='wechat_decrypt_tool.ai.diagnostics'), pytest.raises(ProviderFailure) as failure:
        asyncio.run(login(context, previous['active'], initial=False))
    assert failure.value.reason == reason
    assert reason in caplog.text and '模型目录' not in str(failure.value)
    for private in ('private-app', 'oaiapp_fake', 'fixture-bearer', 'synthetic@example.invalid', state['login']['nonce']):
        assert private not in str(failure.value) + caplog.text
    assert chatgpt.status(models.store)['accounts'] == previous['accounts']
    assert not state['requests']


@pytest.mark.parametrize('kid,reason', [('unknown', 'identity_key'), ('test', 'identity_signature')])
def test_unverified_signature_never_creates_an_account(context, kid, reason, caplog):
    models, state = context
    state.update(kid=kid, signer=generate_private_key(public_exponent=65537, key_size=2048))
    with caplog.at_level('INFO', logger='wechat_decrypt_tool.ai.diagnostics'), pytest.raises(ProviderFailure) as failure:
        asyncio.run(login(context))
    assert failure.value.reason == reason and reason in caplog.text
    assert not chatgpt.status(models.store)['accounts'] and not state['requests']


def test_identity_is_not_plan_permission(context):
    models, state = context
    state['grants'] = 'openid profile email'
    result = asyncio.run(login(context))
    assert result['accounts'][0]['signed_in'] and not result['accounts'][0]['plan']
    with pytest.raises(ProviderFailure, match='授权'):
        asyncio.run(chatgpt.catalog(models.store, {'connection_id': result['active']}))
    with pytest.raises(ProviderFailure, match='标识'):
        asyncio.run(login(context, result['active'], wrong=True, initial=False))
    assert not state['requests']


def test_plan_file_is_private_after_every_atomic_replace(context, monkeypatch):
    import win32api
    import win32con
    import win32security as security

    models, _ = context
    store = models.store
    path = chatgpt._path(store)
    token = security.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_QUERY)
    try:
        user = security.GetTokenInformation(token, security.TokenUser)[0]
    finally:
        token.Close()

    asyncio.run(login(context))
    state = chatgpt._read(store)
    for _ in range(2):
        descriptor = security.GetNamedSecurityInfo(str(path), security.SE_FILE_OBJECT, security.DACL_SECURITY_INFORMATION)
        assert descriptor.GetSecurityDescriptorControl()[0] & security.SE_DACL_PROTECTED
        acl = descriptor.GetSecurityDescriptorDacl()
        assert acl.GetAceCount() == 1
        header, _, principal = acl.GetAce(0)
        assert header == (security.ACCESS_ALLOWED_ACE_TYPE, 0) and principal == user
        chatgpt._write(store, state)

    original = path.read_bytes()

    # Some file systems accept a permissions API without storing the requested ACL.
    monkeypatch.setattr(security, 'SetNamedSecurityInfo', lambda *args: None)
    with pytest.raises(ProviderFailure, match='存储'):
        chatgpt._write(store, state)
    assert path.read_bytes() == original

    def deny(filename, *args):
        assert os.path.getsize(filename) == 0
        raise OSError('permission denied')

    monkeypatch.setattr(security, 'SetNamedSecurityInfo', deny)
    with pytest.raises(ProviderFailure, match='存储'):
        chatgpt._write(store, state)
    assert path.read_bytes() == original
    assert not list(path.parent.glob('.chatgpt.dpapi.*.tmp'))


def test_loopback_login_refresh_rotation_signout(context):
    async def run():
        models, state = context
        profile = await linked(context)
        store = models.store
        state_file = chatgpt._path(store)
        private = chatgpt._read(store)
        registration = private['active']
        private['accounts'][registration]['credentials']['expires'] = 1
        chatgpt._write(store, private)
        tokens = await asyncio.gather(*(chatgpt.access_token(store, profile) for _ in range(4)))
        assert tokens == ['fixture-new'] * 4 and state['refreshes'] == 1
        assert b'fixture-' not in state_file.read_bytes()
        assert 'fixture-' not in json.dumps([store.list('profile'), chatgpt.status(store)])
        assert (await chatgpt.disconnect(store, registration))['remote_revoked']
        assert 'credentials' not in chatgpt._read(store)['accounts'][registration]
        with pytest.raises(ProviderFailure):
            model_access.check(store, profile, 'a')
        renewed = await login(context, registration, initial=False)
        assert not renewed['welcome']
        assert state['login']['ext_agent_host_id'] == private['host_id']
        with pytest.raises(ProviderFailure, match='会话'):
            model_access.check(store, profile, 'a')
    asyncio.run(run())


@pytest.mark.parametrize('mode,reason', [('ok', None), ('response.refusal.delta', 'output_refused'),
    ('filtered', 'output_filtered'), ('refusal', 'output_refused'),
    ('response.output_text.delta', 'output_truncated'), ('response.failed', 'provider_failed'),
    ('stream_limit', 'subscription_sharing_usage_limit_exceeded'), ('usage_unavailable', 'subscription_sharing_usage_unavailable'),
    ('policy', 'http_403'), ('limit', 'subscription_sharing_usage_limit_exceeded')])
def test_plan_uses_only_official_responses_and_requires_completion(context, mode, reason):
    async def run():
        models, state = context
        state['mode'] = mode
        profile = await linked(context)
        if reason:
            with pytest.raises(ProviderFailure) as caught:
                await models.invoke(profile, 'synthetic', account='a')
            assert caught.value.reason == reason and 'private response' not in str(caught.value)
        else:
            assert await models.invoke(profile, 'synthetic', account='a') == '合成输出'
        body, = state['requests']
        assert body.keys() == {'input', 'model', 'stream', 'store'}
        assert body['stream'] is True and body['store'] is False
        assert body['input'][0]['role'] == 'developer'
        audit, = models.store.list('usage')
        assert audit['status'] == ('failed' if reason else 'success')
        if not reason:
            assert audit['response_model'] == 'listed'
        if not reason or mode in {'refusal', 'filtered'}:
            assert audit['usage']['total_tokens'] == 50
        if mode in {'stream_limit', 'usage_unavailable'}:
            assert audit['request_id'] == 'fixture-late' and audit['error_code'] == reason
            assert not audit['usage_known'] and 'private' not in json.dumps(audit)
            assert 'private' not in str(caught.value)
            assert chatgpt.status(models.store)['accounts'][0]['plan'] is (mode == 'usage_unavailable')
        if mode in {'limit', 'stream_limit'}:
            detail = chatgpt.status(models.store)['accounts'][0]['blocked_detail']
            assert '当前用量限制' in detail and detail in str(caught.value)
        if mode in {'policy', 'limit', 'stream_limit'}:
            with pytest.raises(ProviderFailure, match='停止'):
                await models.invoke(profile, 'synthetic', account='a')
        assert len(state['requests']) == 1
    asyncio.run(run())


@pytest.mark.parametrize('action,code', [
    ('logout', 'plan_account_changed'), ('switch', 'plan_account_changed'),
    ('drop', 'transport_error'), ('timeout', 'timeout'), ('cancel', None),
])
def test_inflight_plan_response_stops_without_a_second_request(context, action, code):
    async def run():
        models, state = context
        profile = await linked(context)
        started, closed = asyncio.Event(), asyncio.Event()

        class Stream(httpx.AsyncByteStream):
            async def __aiter__(self):
                yield b'data: {"type":"response.output_text.delta","delta":"private text"}\n\n'
                started.set()
                if action == 'drop':
                    raise httpx.ReadError('private error')
                if action == 'timeout':
                    raise httpx.ReadTimeout('private timeout')
                await asyncio.Future()

            async def aclose(self):
                closed.set()

        state['stream'] = Stream()
        request = asyncio.create_task(models.invoke(profile, 'synthetic', account='a'))
        await asyncio.wait_for(started.wait(), timeout=5)
        if action == 'logout':
            assert (await chatgpt.disconnect(models.store, profile['connection_id']))['remote_revoked']
        elif action == 'switch':
            state['client'] = 'oaiapp_next_workspace'
            await login(context)
        elif action == 'cancel':
            request.cancel()
        with pytest.raises(ProviderFailure if code else asyncio.CancelledError) as failure:
            await asyncio.wait_for(request, timeout=2)
        assert closed.is_set() and len(state['requests']) == 1 and not models.store.plan_requests
        audit, = models.store.list('usage')
        assert not audit['usage_known'] and 'private' not in json.dumps(audit)
        if code:
            assert audit['status'] == 'failed' and audit['error_code'] == failure.value.reason == code
            assert audit['request_id'] == 'fixture-stream' and 'private' not in str(failure.value)
        else:
            assert audit['status'] == 'cancelled'
    asyncio.run(run())


def test_disconnect_only_interrupts_the_matching_catalog(context):
    async def run():
        models, state = context
        previous = (await login(context))['active']
        state['client'] = 'oaiapp_another_workspace'
        active = (await login(context))['active']
        started = asyncio.Event()

        class Catalog(httpx.AsyncByteStream):
            async def __aiter__(self):
                yield b'{"models":'
                started.set()
                await asyncio.Future()

        state['catalog_stream'] = Catalog()
        query = asyncio.create_task(chatgpt.catalog(models.store, {'connection_id': active}))
        await asyncio.wait_for(started.wait(), timeout=5)
        await chatgpt.disconnect(models.store, previous)
        assert not query.done() and chatgpt.status(models.store)['active'] == active
        await chatgpt.disconnect(models.store, active)
        with pytest.raises(ProviderFailure, match='断开'):
            await asyncio.wait_for(query, timeout=2)
        assert not state['requests'] and not models.store.plan_requests
    asyncio.run(run())


def test_namespaced_tools_only(context):
    async def run():
        models, state = context
        profile = await linked(context)
        state['mode'] = 'tool'
        async with model_access.guarded_http(models.store, profile) as http:
            client = PlanClient(models.store, profile, http)
            client.bind_tools([{'function': {'name':'lookup', 'parameters': {'type':'object'}}}], tool_choice='auto')
            result = await client.ainvoke([SystemMessage(content='system'), HumanMessage(content='query')])
            assert result.tool_calls[0]['name'] == 'lookup'
            messages = [result, ToolMessage(content='synthetic', tool_call_id='test')]
            state['mode'] = 'ok'
            await client.ainvoke(messages)
            for invalid in (messages[1:], messages[:1], messages + messages[1:]):
                with pytest.raises(ProviderFailure, match='工具'):
                    await client.ainvoke(invalid)
            state['mode'] = 'duplicate'
            with pytest.raises(ProviderFailure, match='工具'):
                await client.ainvoke(messages)
            assert len(state['requests']) == 3
        assert state['requests'][0]['tools'][0]['type'] == 'namespace'
    asyncio.run(run())


@pytest.mark.parametrize('mode', ['ok', 'limit', 'response.output_text.delta'])
def test_plan_runs_only_at_an_authorized_time_and_never_as_an_automatic_retry(context, monkeypatch, mode):
    from test_unified_ai import save, grant
    from test_ai_schedule import setup, rule, due, message
    async def run():
        models, state = context
        plan = await linked(context)
        save(models, default=reference(plan))
        ai, rows = setup(models, monkeypatch)
        rows['peer'] = [message('peer')]
        state.update(mode=mode, output=json.dumps({'overview': 'synthetic'}))
        grant(models, 'schedule', pid=plan['id'])
        for invalid in [rule(), rule(authorize_plan=True, trigger='count')]:
            with pytest.raises(ProviderFailure, match='时间表'):
                await ai.save_rule(invalid)
        saved = await ai.save_rule(rule(authorize_plan=True))
        assert not await ai.run_rule(saved)
        with pytest.raises(ProviderFailure, match='时间表'):
            await ai.run_rule(saved, force=True, version=1)
        stale = due(ai, saved)
        ai.recover_tasks()
        fresh = ai.store.get('rule', stale['id'])
        assert fresh['next_due'] > time.time() and not await ai.run_rule(fresh)
        job = await ai.run_rule(due(ai, fresh))
        assert not state['requests']
        await ai.execute(job['id'])
        result = ai.store.get('task', job['id'])
        assert result['status'] == ('completed' if mode == 'ok' else 'failed'), result['error']
        assert not result['retry_at']
        if mode != 'ok':
            with pytest.raises(ProviderFailure):
                ai.retry(job['id'], 'a', 1)
        assert len(state['requests']) == 1
        audit, = ai.store.list('usage')
        assert audit['feature'] == 'schedule' and audit['source'] == 'timer'
        assert audit['connection_id'] == plan['connection_id']
        assert audit['status'] == ('success' if mode == 'ok' else 'failed')
    asyncio.run(run())


@pytest.mark.parametrize('failure', ['lost', 'invalid_grant', 'refresh_token_reused'])
def test_unconfirmed_or_terminal_refresh_stops_without_replaying(context, failure):
    async def run():
        models, state = context
        profile = await linked(context)
        record = chatgpt._read(models.store)
        key = record['active']
        record['accounts'][key]['credentials']['expires'] = 1
        chatgpt._write(models.store, record)
        state['refresh_error'] = failure
        for _ in range(2):
            with pytest.raises(ProviderFailure):
                await models.invoke(profile, 'synthetic', account='a')
        assert state['refreshes'] == 1 and not state['requests']
        assert not chatgpt.status(models.store)['accounts'][0]['plan']
        assert ('credentials' in chatgpt._read(models.store)['accounts'][key]) == (failure == 'lost')
    asyncio.run(run())


def test_expiry_and_failed_remote_revocation_are_not_success(context):
    async def run():
        models, state = context
        profile = await linked(context)
        key = profile['connection_id']
        record = chatgpt._read(models.store)
        record['accounts'][key]['credentials'].update(expires=1, refresh=None)
        chatgpt._write(models.store, record)
        assert not chatgpt.status(models.store)['accounts'][0]['signed_in']
        with pytest.raises(ProviderFailure, match='到期'):
            await models.invoke(profile, 'synthetic', account='a')
        await login(context, key, initial=False)
        state['revoke_status'] = 503
        result = await chatgpt.disconnect(models.store, key)
        assert not result['remote_revoked'] and state['revokes'] == 2
        assert 'credentials' not in chatgpt._read(models.store)['accounts'][key] and not state['requests']
    asyncio.run(run())


def test_cancel_after_callback_and_same_subject_in_two_workspaces(context):
    async def run():
        models, state = context
        profile = await linked(context)
        key = profile['connection_id']
        attempt = chatgpt.Login(models.store)
        await attempt.begin(key, False)
        attempt.callback.set_result({'code': 'late'})
        attempt.close()
        with pytest.raises(ProviderFailure, match='失效'):
            await attempt.finish()
        state['client'] = 'oaiapp_another_workspace'
        result = await login(context)
        assert len(result['accounts']) == 2 and result['active'] != key
        with pytest.raises(ProviderFailure, match='工作区'):
            await models.invoke(profile, 'synthetic', account='a')
        assert not state['requests']
    asyncio.run(run())


def test_deleted_plan_model_does_not_resurrect_old_reference(context):
    async def run():
        models, state = context
        prior = await linked(context)
        key, generation = prior['connection_id'], prior['route']['generation']
        assert chatgpt.save_model(models, key, 'listed', generation)['id'] == prior['id']
        models.store.delete('profile', prior['id'])
        assert chatgpt.save_model(models, key, 'listed', generation)['id'] != prior['id']
        with pytest.raises(ProviderFailure):
            await models.invoke(prior, 'synthetic', account='a')
        assert not state['requests']
    asyncio.run(run())


@pytest.mark.parametrize('value', ['', ' a ', None, 123, 'duplicate'])
def test_bad_or_duplicate_slug_is_not_a_model_choice(context, value):
    async def run():
        models, state = context
        key = (await login(context))['active']
        state['catalog'] = [dict(slug=value, display_name='Not a slug', visibility='list')]
        if value == 'duplicate':
            state['catalog'] *= 2
        with pytest.raises(ProviderFailure, match='标识'):
            await chatgpt.catalog(models.store, dict(connection_id=key))
        assert not state['requests']
    asyncio.run(run())


def test_incomplete_credentials_and_corrupt_local_record_never_look_like_empty_accounts(context):
    models, state = context
    for invalid in ({}, {'id_token': 'ignored', 'access_token': 'ignored', 'token_type': 'Bearer', 'expires_in': 300}):
        with pytest.raises(ProviderFailure, match='授权'):
            chatgpt._credentials(invalid)
    asyncio.run(login(context))
    record = chatgpt._read(models.store)
    del record['accounts'][record['active']]['credentials']['scopes']
    chatgpt._write(models.store, record)
    with pytest.raises(ProviderFailure, match='损坏'):
        chatgpt.status(models.store)


def test_restart_does_not_replay_a_queued_plan_timer(context, monkeypatch):
    from test_unified_ai import save, grant
    from test_ai_schedule import setup, rule, due, message
    from wechat_decrypt_tool.ai import model_waiting

    async def run():
        models, state = context
        plan = await linked(context)
        save(models, default=reference(plan))
        ai, rows = setup(models, monkeypatch)
        rows['peer'] = [message('peer')]
        grant(models, 'schedule', pid=plan['id'])
        saved = await ai.save_rule(rule(authorize_plan=True))
        job = await ai.run_rule(due(ai, saved))
        ai.recover_tasks()
        await ai.dispatch()
        held, = model_waiting.waiting(ai, 'a')
        assert held['id'] == job['id'] and '时间表' in held['error']
        assert not state['requests'] and not ai.worker
    asyncio.run(run())


def test_login_browser_timeout_differs_from_cancellation(context, monkeypatch):
    async def run():
        models, _ = context
        monkeypatch.setattr(chatgpt, 'LIFETIME', .05)
        attempt = chatgpt.Login(models.store)
        await attempt.begin('', False)
        with pytest.raises(ProviderFailure, match='超时') as expired:
            await asyncio.wait_for(attempt.finish(), 2)
        assert expired.value.reason == 'oauth_timeout'
        assert not attempt.server.is_serving() and attempt.authorization is None
        other = chatgpt.Login(models.store)
        await other.begin('', False)
        other.close()
        with pytest.raises(ProviderFailure, match='取消') as cancelled:
            await other.finish()
        assert cancelled.value.reason == 'oauth_cancelled' and '超时' not in str(cancelled.value)
    asyncio.run(run())


@pytest.mark.parametrize('error,reason', [('access_denied', 'access_denied'), ('timeout', 'oauth_timeout'),
                                          ('private-code', 'oauth_failed')])
def test_login_browser_error_is_bound_to_attempt_and_redacted(context, error, reason):
    async def run():
        models, state = context
        attempt = chatgpt.Login(models.store)
        link = await attempt.begin('', False)

        def browser():
            with httpx.Client(trust_env=False, follow_redirects=False, timeout=3) as client:
                assert client.get(link).status_code == 303
                args = dict(state='wrong', error=error, error_description='private-text')
                assert client.get(attempt.redirect, params=args).status_code == 400
                args['state'] = attempt.state
                response = client.get(attempt.redirect, params=args)
                assert response.status_code == 200 and 'private' not in response.text
                assert 'reported a sign-in error' in response.text

        try:
            await asyncio.to_thread(browser)
            with pytest.raises(ProviderFailure) as failure:
                await attempt.finish()
            assert failure.value.reason == reason and 'private' not in str(failure.value)
            assert not state['requests'] and not chatgpt.status(models.store)['accounts']
        finally:
            attempt.close()
    asyncio.run(run())


def test_login_replacement_invalidates_old_callback_and_cancellation(context, monkeypatch):
    from fastapi import HTTPException
    from wechat_decrypt_tool.routers import ai_chatgpt as routes
    models, _ = context
    monkeypatch.setattr(routes, 'get_ai_service', lambda: type('Local', (), {'models': models, 'store': models.store}))
    launched = []
    monkeypatch.setattr(os, 'startfile', launched.append)

    async def run():
        old = await routes.begin(routes.LoginInput())
        first = models.login
        waiting = asyncio.create_task(routes.complete(old['attempt']))
        await asyncio.sleep(0)
        new = await routes.begin(routes.LoginInput())
        second = models.login
        try:
            with pytest.raises(HTTPException, match='失效'):
                await waiting
            await routes.cancel(old['attempt'])
            assert models.login is second and second.server.is_serving() and not first.server.is_serving()
            assert len(set(launched)) == 2 and first.host_id == second.host_id
            for field in ('id', 'state', 'nonce', 'verifier'):
                assert getattr(first, field) != getattr(second, field)
        finally:
            await routes.cancel(new['attempt'])
    asyncio.run(run())


@pytest.mark.parametrize('error,reason', [(httpx.ReadTimeout('private'), 'verification_timeout'),
                                          (httpx.ConnectError('private'), 'verification_network'),
                                          (403, 'verification_failed')])
def test_login_distinguishes_identity_failure_after_callback(context, monkeypatch, error, reason):
    async def identity(client, token, client_id, nonce):
        if error == 403:
            httpx.Response(error, request=httpx.Request('GET', chatgpt.DISCOVERY)).raise_for_status()
        raise error

    monkeypatch.setattr(chatgpt, '_identity', identity)
    with pytest.raises(ProviderFailure) as failure:
        asyncio.run(login(context))
    assert failure.value.reason == reason and 'private' not in str(failure.value)
    assert '回调' in str(failure.value) and not chatgpt.status(context[0].store)['accounts']


def test_chatgpt_only_uses_windows_https_settings(context, monkeypatch):
    import urllib.request
    models, _ = context
    seen = []
    original = httpx.AsyncClient.__init__

    def observe(self, **options):
        seen.append((options.get('proxy'), options['trust_env'], options['follow_redirects']))
        original(self, **options)

    monkeypatch.setattr(httpx.AsyncClient, '__init__', observe)
    monkeypatch.setenv('HTTPS_PROXY', 'http://ignored.invalid:9876')
    monkeypatch.setattr(urllib.request, 'getproxies_registry', lambda: {'https': 'http://127.0.0.1:8123'})
    monkeypatch.setattr(urllib.request, 'proxy_bypass_registry', lambda host: host == 'api.openai.com')

    async def run():
        async with chatgpt._client(), chatgpt._client(chatgpt.RESOURCE):
            assert seen == [('http://127.0.0.1:8123', False, False), (None, False, False)]
        monkeypatch.setattr(urllib.request, 'proxy_bypass_registry', lambda host: False)
        profile = dict(base_url=chatgpt.RESOURCE, protocol='responses', provider='chatgpt')
        async with model_access.guarded_http(models.store, profile):
            assert seen[-1] == seen[0]
        async with model_access.guarded_http(models.store, dict(profile, provider='openai')):
            assert seen[-1] == (None, False, False)
        monkeypatch.setattr(urllib.request, 'getproxies_registry', lambda: {'https': 'ftp://private.invalid'})
        with pytest.raises(ProviderFailure) as failure:
            chatgpt._client()
        assert failure.value.reason == 'proxy_invalid' and 'private' not in str(failure.value)
    asyncio.run(run())


def test_system_browser_receives_only_single_use_loopback_link(context, monkeypatch):
    from wechat_decrypt_tool.routers import ai_chatgpt as routes
    from fastapi import HTTPException
    models, _ = context
    monkeypatch.setattr(routes, 'get_ai_service', lambda: type('Local', (), {'models': models, 'store': models.store}))
    launched = []
    monkeypatch.setattr(os, 'startfile', launched.append)

    async def run():
        reply = await routes.begin(routes.LoginInput())
        assert set(reply) == {'attempt', 'expires_at'} and reply['attempt'] == models.login.id
        assert time.time() + 180 < reply['expires_at'] <= time.time() + chatgpt.LIFETIME
        assert len(launched) == 1 and launched[0].startswith('http://127.0.0.1:')
        assert 'state=' not in launched[0] and 'id_token_hint' not in launched[0]
        attempt = models.login
        await routes.cancel(reply['attempt'])
        assert not attempt.server.is_serving() and attempt.authorization is None
        def fail(link):
            raise OSError('synthetic ' + link)
        monkeypatch.setattr(os, 'startfile', fail)
        with pytest.raises(HTTPException) as failed:
            await routes.begin(routes.LoginInput())
        assert failed.value.status_code == 503 and 'synthetic' not in failed.value.detail
        assert models.login is None
    asyncio.run(run())


def test_plan_refresh_cannot_reuse_unlisted_image_capacity_or_old_snapshot(context):
    async def run():
        models, state = context
        previous = await linked(context)
        key = previous['connection_id']
        assert previous['vision']
        state['catalog'] = [dict(slug='listed', visibility='list', display_name='Same model',
                                 input_modalities=['text'], context_window=8192)]
        await chatgpt.catalog(models.store, dict(connection_id=key))
        with pytest.raises(ProviderFailure, match='能力'):
            model_access.check(models.store, previous, 'a')
        with pytest.raises(ProviderFailure, match='能力'):
            model_access.target(models, 'a', 'agent', explicit=reference(previous))
        with pytest.raises(ProviderFailure, match='能力'):
            chatgpt.save_model(models, key, 'listed', previous['route']['generation'])
        assert not state['requests']
    asyncio.run(run())


def test_revocation_holds_unclaimed_work_even_after_sign_out(context, monkeypatch):
    from test_unified_ai import save, grant
    from test_ai_schedule import setup, rule, due, message
    from wechat_decrypt_tool.ai import model_switch

    async def run():
        models, state = context
        plan = await linked(context)
        save(models, default=reference(plan))
        ai, rows = setup(models, monkeypatch)
        rows['peer'] = [message('peer')]
        access = grant(models, 'schedule', pid=plan['id'])
        saved = await ai.save_rule(rule(authorize_plan=True))
        job = await ai.run_rule(due(ai, saved))
        await chatgpt.disconnect(ai.store, plan['connection_id'])
        with ai.store.transaction() as db:
            model_switch.revoke(models, db, ai.store.get('model_consent', access['id']))
        assert ai.store.get('task', job['id'])['status'] == model_switch.WAITING
        assert model_access.paused(ai.store, 'a', 'schedule', saved['id'])
        assert not state['requests']
    asyncio.run(run())
