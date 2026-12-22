"""Opt-in Windows browser test with the real local callback and scripted identity provider."""
import asyncio
import json
import os
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx

from test_ai_plan_entries import app, label
from test_chat_export_formats import ACCOUNT, rig
from test_chat_minutes import _client
from test_chatgpt_plan import context
from wechat_decrypt_tool.ai import chatgpt
from wechat_decrypt_tool.routers import ai, ai_chatgpt


def test_rendered_plan(rig, context, monkeypatch):
    models, state = context
    state['catalog'].append(dict(slug='reviewer', display_name='Reviewer', visibility='list', input_modalities=['text']))
    api = app(models, monkeypatch)
    monkeypatch.setattr(ai_chatgpt, 'get_ai_service', ai.get_ai_service)
    monkeypatch.setattr(models.metadata, 'refresh_in_background', lambda: None)
    out = Path(os.environ['XWECHAT_PLAN_OUTPUT'])
    out.mkdir()
    authorizations, attempts = [], []
    lifetime = chatgpt.LIFETIME

    def browser(link):
        assert link.startswith('http://127.0.0.1:')
        with httpx.Client(trust_env=False, follow_redirects=False, timeout=5) as client:
            page = client.get(link)
            assert page.status_code == 303
            location = page.headers['location']
            assert location.startswith(chatgpt.AUTHORIZE + '?')
            query = {k: v[0] for k,v in parse_qs(urlsplit(location).query).items()}
            assert query['state'] not in attempts
            attempts.append(query['state'])
            if len(attempts) in (1, 3):
                return  # Web page closed without a callback; restart and expiry are separate cases.
            if len(attempts) == 2:
                error = client.get(query['redirect_uri'], params=dict(state=query['state'], error='timeout',
                                   error_description='private-text'))
                assert error.status_code == 200
                return
            index = len(authorizations)
            assert index < 3
            client_id = 'oaiapp_fake' if index < 2 else 'oaiapp_fake_two'
            if index == 1:
                assert query.get('prompt') == 'consent' and query['client_id'] == client_id
            else:
                assert query['client_id'] == chatgpt.INITIAL
            assert len(query['state']) > 30 and query['redirect_uri'] == models.login.redirect
            state.update(client=client_id, login=query, verifier=models.login.verifier,
                grants=chatgpt.SCOPE if index else 'openid profile email offline_access',
                claims={'email': ('other' if index == 2 else 'synthetic') + '@example.invalid'})
            state['respond'] = label
            if index == 2:
                state['revoke_status'] = 503
                state['catalog'] = [dict(slug='other-only', visibility='list', display_name='Second account')]
            authorizations.append(dict(synthetic=True, granted=index > 0, reconsent=index == 1, second=index == 2))
            result = client.get(query['redirect_uri'], params=dict(state=query['state'], iss=chatgpt.ISSUER, code='synthetic', client_id=client_id))
            assert result.status_code == 200
    monkeypatch.setattr(os, 'startfile', browser)

    async def run():
        script = Path(__file__).resolve().parents[2] / 'frontend/tests/fixtures/verify-plan-browser.cjs'
        process = await asyncio.create_subprocess_exec('node', str(script),
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        ledger = []
        try:
            async with _client(api) as client, asyncio.TaskGroup() as tasks:
                async def dispatch(call):
                    path = call['path']
                    assert path.startswith('/api/ai/')
                    if path == '/api/ai/test/recognition' and len(state['requests']) == 1:
                        state['mode'] = 'stream_limit'
                    response = await client.request(call['method'], path, content=call['body'],headers={'Content-Type':'application/json'})
                    assert not any(key in response.text for key in ['fixture-bearer','fixture-rotate','id_token_hint','code_verifier','private-text'])
                    endpoint = urlsplit(path).path
                    if endpoint.startswith('/api/ai/chatgpt/login/'):
                        endpoint = '/api/ai/chatgpt/login/attempt'
                    ledger.append([call['method'], endpoint, response.status_code])
                    process.stdin.write((json.dumps(dict(id=call['id'],status=response.status_code,content=response.text))+'\n').encode())
                    await process.stdin.drain()

                # A pending callback must not block the DELETE that releases it.
                while raw := await asyncio.wait_for(process.stdout.readline(), timeout=50):
                    call = json.loads(raw)
                    if call['path'] == '/api/ai/chatgpt/login':
                        monkeypatch.setattr(chatgpt, 'LIFETIME', 2 if len(attempts) == 2 else lifetime)
                    if call['method'] == 'POST' and call['path'].startswith('/api/ai/chatgpt/login/'):
                        tasks.create_task(dispatch(call))
                    else:
                        await dispatch(call)
            assert await asyncio.wait_for(process.wait(), timeout=10) == 0, (await process.stderr.read()).decode()
        finally:
            if process.returncode is None:
                process.kill()
                await process.wait()
            usage = [{k:v for k,v in row.items() if k in {'feature','account','role','status','model','usage','source','connection_id','error_code','request_id'}} for row in models.store.list('usage')]
            (out/'protocol.json').write_text(json.dumps(dict(synthetic=True, logins=authorizations, ledger=ledger,
                usage=usage, calls=len(state['requests']), revokes=state.get('revokes')),indent=2))
        assert len(attempts) == 6 and len(authorizations) == 3 and state.get('revokes') == 2
        assert ledger.count(['POST', '/api/ai/chatgpt/login/attempt', 422]) == 3
        assert ledger.count(['POST', '/api/ai/chatgpt/login/attempt', 200]) == 3
        features = {'auto_reply', 'recognition', 'portrait', 'followup', 'referral'}
        bindings = models.store.get('model_routing', 'global')['bindings']
        profiles = {p['model']: p for p in models.store.list('profile')}
        assert set(profiles) == {'listed', 'reviewer'} and set(bindings) == features | {'review'}
        assert all(p['provider'] == 'chatgpt' for p in profiles.values())
        assert profiles['listed']['connection_id'] == profiles['reviewer']['connection_id']
        for feature, ref in bindings.items():
            slug = 'reviewer' if feature == 'review' else 'listed'
            assert ref['model_id'] == slug and ref['profile_id'] == profiles[slug]['id']
        grants = models.store.list('model_consent', ACCOUNT)
        assert {row['feature'] for row in grants} == features | {'trial'}
        assert len(state['requests']) == len(usage) == 2
        assert all(r['model'] == 'listed' and r['store'] is False and r['stream'] is True for r in state['requests'])
        assert all(r['account'] == ACCOUNT and r['feature'] == 'trial' for r in usage)
        assert sorted(r['status'] for r in usage) == ['failed', 'success']
        failed, = [r for r in usage if r['status'] == 'failed']
        assert failed['request_id'] == 'fixture-late'
        assert failed['error_code'] == 'subscription_sharing_usage_limit_exceeded'
        assert not models.store.list('insight_task') and not models.store.list('insight_message')
    asyncio.run(run())
