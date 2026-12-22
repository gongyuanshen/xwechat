"""Synthetic routing, revocation and observable wire boundary tests."""
import asyncio
import json

import httpx
import pytest

from wechat_decrypt_tool.ai import model_access as access
from wechat_decrypt_tool.ai import model_switch as change
from wechat_decrypt_tool.ai.insights import trial_labels
from wechat_decrypt_tool.ai.model_selection import SelectedModel, reference, settings_view
from wechat_decrypt_tool.ai.providers import ModelService, ProviderFailure, public_profile
from wechat_decrypt_tool.ai.schemas import ProviderInput
from wechat_decrypt_tool.ai.storage import AIStore


@pytest.fixture
def models(tmp_path):
    service = ModelService(AIStore(tmp_path / 'ai'))
    for i in (1, 2):
        service.store.put('profile', dict(name='Same label', provider='custom', protocol='openai',
            base_url=f'http://127.0.0.1:{8500+i}/v1', api_key='private-fixture', revision=1,
            model='first', saved_models=['second'], vision=True, context_window=32768), id=f'p{i}')
    return service


def choice(pid='p1', model='first', revision=1):
    return SelectedModel(profile_id=pid, model_id=model, revision=revision)


def save(models, **bindings):
    proposed = change.Change(version=settings_view(models)['version'], bindings=bindings)
    preview = change.switch(models, proposed, preview=True)
    return change.switch(models, proposed.model_copy(update={'proof': preview['proof']}), preview=False)


def grant(models, feature, account='a', pid='p1'):
    profile = models.resolve(pid)
    return access.consent(models.store, account, feature, profile, access.recipient(profile))


def test_one_registry_fixed_following_revision_and_restart(models):
    view = settings_view(models)
    assert view['effective'] == {} and 'agent' in view['errors']
    save(models, default=choice(), recognition=choice(model='second'))
    save(models, default=choice('p2'))
    view = settings_view(ModelService(AIStore(models.store.root)))
    assert view['effective']['agent']['profile_id'] == 'p2'
    assert view['effective']['recognition']['model_id'] == 'second'
    other = models.resolve_turn('p1', 'second')
    assert other['context_window'] is None and not other['vision']
    with pytest.raises(ProviderFailure, match='未保存'):
        models.resolve_turn('p1', 'injected')
    with pytest.raises(ProviderFailure, match='版本'):
        save(models, agent=choice(revision=3))
    with pytest.raises(ProviderFailure, match='图片'):
        save(models, vision=choice(model='second'))
    with pytest.raises(ProviderFailure, match='更新'):
        change.switch(models, change.Change(version=0, bindings={'agent': choice()}), preview=True)
    save(models, recognition=None)
    assert settings_view(models)['effective']['recognition']['profile_id'] == 'p2'
    models.store.delete('profile', 'p2')
    assert 'agent' in settings_view(models)['errors']


def test_existing_conflicting_selections_need_explicit_choice(models):
    models.store.put('selected_model', choice().model_dump(), id='global')
    models.store.put('defaults', {'text': 'p2'}, id='global')
    assert not settings_view(models)['effective']
    save(models, default=choice())
    assert not models.store.get('selected_model', 'global')
    assert not models.store.get('defaults', 'global')


def test_missing_legacy_vision_is_not_permission_to_reuse_the_writer(models):
    models.store.put('defaults', {'text': 'p1', 'vision': 'removed'}, id='global')
    grant(models, 'agent')
    text = access.target(models, 'a', 'agent')
    assert text['vision']
    with pytest.raises(ProviderFailure, match='重新选择'):
        access.vision_target(models, text)
    save(models, minutes=choice('p2'))
    reopened = ModelService(AIStore(models.store.root))
    assert 'agent.vision' in settings_view(reopened)['errors']
    with pytest.raises(ProviderFailure, match='重新选择'):
        access.vision_target(reopened, text)
    assert not reopened.store.list('usage')
    save(reopened, vision=None)
    assert access.vision_target(reopened, text)['id'] == 'p1'


def test_returning_model_id_does_not_restore_a_stale_pin(models):
    save(models, default=choice(), minutes=choice(model='second'))
    for revision, other in [(1, []), (2, ['second'])]:
        proposal = change.Change(version=revision, profile_id='p1', revision=revision, profile=ProviderInput(
            provider='custom', base_url='http://127.0.0.1:8501/v1', name='Same label',
            model='first', saved_models=other))
        preview = change.switch(models, proposal, preview=True)
        change.switch(models, proposal.model_copy(update={'proof': preview['proof']}), preview=False)
        view = settings_view(models)
        assert view['effective']['agent']['revision'] == revision + 1
        assert 'minutes' in view['errors'] and 'minutes' not in view['effective']
    save(models, minutes=choice(model='second', revision=3))
    assert settings_view(models)['effective']['minutes']['revision'] == 3


def test_consent_binds_recipient_account_operation_and_revocation_epoch(models):
    save(models, default=choice())
    granted = grant(models, 'draft')
    resolved = access.target(models, 'a', 'draft')
    assert 'private-fixture' not in json.dumps(public_profile(resolved))
    for account, feature, pid in [('b', 'draft', 'p1'), ('a', 'summary', 'p1'), ('a', 'draft', 'p2')]:
        with pytest.raises(ProviderFailure, match='获准'):
            access.target(models, account, feature, explicit=choice(pid))
    models.store.delete('model_consent', granted['id'])
    grant(models, 'draft')
    with pytest.raises(ProviderFailure, match='获准'):
        access.check(models.store, resolved, 'a')
    fresh = access.target(models, 'a', 'draft')
    save(models, default=choice('p2'))
    with pytest.raises(ProviderFailure, match='选择已变化'):
        access.check(models.store, fresh, 'a')


def test_explicit_plan_routes_require_separate_grants_and_honor_background_pauses(models, monkeypatch):
    from wechat_decrypt_tool.ai import chatgpt
    monkeypatch.setattr(chatgpt, 'session_for', lambda *_: {'generation': 'isolated'})
    p = dict(provider='chatgpt', protocol='responses', base_url='https://api.openai.com/v1',
             connection_id='synthetic', revision=1, model='listed', name='Plan')
    models.store.put('profile', p, id='plan')
    for feature in ('auto_reply', 'recognition', 'referral', 'portrait', 'followup'):
        with pytest.raises(ProviderFailure) as missing:
            access.target(models, 'a', feature, explicit=choice('plan', 'listed'))
        assert missing.value.reason == 'consent_required'
        grant(models, feature, 'a', 'plan')
        bound = access.target(models, 'a', feature, explicit=choice('plan', 'listed'))
        assert bound['route']['generation'] == 'isolated'
        with pytest.raises(ProviderFailure) as other:
            access.check(models.store, bound, 'b')
        assert other.value.reason == 'scope_changed'
        if feature != 'portrait':
            models.store.put('model_pause', dict(scopes=['']), id=access.pause_id('a', feature))
            with pytest.raises(ProviderFailure) as paused:
                access.check(models.store, bound, 'a')
            assert paused.value.reason == 'paused'
    assert not models.store.list('usage')


def test_openai_api_portrait_is_distinct_from_the_plan(models):
    for url in ('https://api.openai.com/v1', 'https://API.OPENAI.COM.:443/v1'):
        profile = dict(provider='custom', base_url=url)
        with pytest.raises(ProviderFailure, match='人物分类'):
            access.consent(models.store, 'a', 'portrait', profile, access.recipient(profile))
    assert not models.store.list('usage')


def test_stale_preview_and_held_queue_survive_restart(models):
    save(models, default=choice())
    store = models.store
    for i in range(11):
        store.put('task', dict(account='a' if i < 10 else 'b', rule_id='timer', status='queued',
            kind='summary', media=False, profile_id='' if i < 10 else 'p1'), id=str(i))
    grant(models, 'schedule', pid='p2')
    action = change.Change(version=1, bindings={'default': choice('p2')})
    preview = change.switch(models, action, preview=True)
    impact, = preview['impacts']
    assert (impact['account'], impact['count'], impact['can_resume']) == ('a', 10, True)
    assert len(store.tasks_in_status(['queued'])) == 11
    assert settings_view(models)['version'] == 1
    store.put('task', store.get('task', '0') | {'status': 'running'})
    with pytest.raises(ProviderFailure, match='预览'):
        change.switch(models, action.model_copy(update={'proof': preview['proof']}), preview=False)
    assert settings_view(models)['version'] == 1
    store.put('task', store.get('task', '0') | {'status': 'queued'})
    preview = change.switch(models, action, preview=True)
    change.switch(models, action.model_copy(update={'proof': preview['proof'], 'resume': [impact['id']]}), preview=False)
    restarted = AIStore(store.root)
    assert len(restarted.tasks_in_status([change.WAITING])) == 10
    other, = restarted.tasks_in_status(['queued'])
    assert other['id'] == '10' and other['account'] == 'b'


def test_profile_edit_duplicate_name_requires_new_consent(models):
    save(models, default=choice())
    grant(models, 'minutes')
    old = access.target(models, 'a', 'minutes')
    edit = change.Change(version=1, profile_id='p1', revision=1, profile=ProviderInput(
        provider='custom', base_url='https://example.invalid/v1', api_key='', name='Same label', model='first'))
    preview = change.switch(models, edit, preview=True)
    assert models.resolve('p1')['revision'] == 1
    change.switch(models, edit.model_copy(update={'proof': preview['proof']}), preview=False)
    with pytest.raises(ProviderFailure, match='版本'):
        access.check(models.store, old, 'a')
    with pytest.raises(ProviderFailure, match='获准'):
        access.target(models, 'a', 'minutes')


@pytest.mark.parametrize('sample,issue', [('合成短句', ''), ('Another example', ''), ('无效', 'bad-source'),
                                          ('拒绝', 'refusal'), ('断流', 'truncated')])
def test_trial_uses_official_label_parser_without_analysis_records(models, monkeypatch, sample, issue):
    calls = []
    grant(models, 'trial')
    profile = access.target(models, 'a', 'trial', explicit=choice())
    def receive(request):
        body = json.loads(request.content)
        assert request.url == 'http://127.0.0.1:8501/v1/chat/completions'
        prompt = body['messages'][1]['content'][0]['text']
        data = json.loads(prompt.split('DATA\n', 1)[1])
        message, = data['messages']
        assert message['text'] == sample and not data['context'] and not data['portraits']
        calls.append(request.url.path)
        source = 'unknown' if issue == 'bad-source' else message['source']
        label = dict(source=source, sources=[source], emotion=None, intent='询问', reason='合成理由')
        delta = {'content': json.dumps({'labels': [label]})}
        if issue == 'refusal':
            delta = {'refusal': 'refused'}
        packet = dict(id='fixture', object='chat.completion.chunk', created=1, model='first',
                      choices=[dict(index=0, delta=delta, finish_reason=None if issue == 'truncated' else 'stop')])
        return httpx.Response(200, headers={'content-type': 'text/event-stream'},
                              text='data: ' + json.dumps(packet) + '\n\ndata: [DONE]\n\n')
    monkeypatch.setattr(httpx.AsyncHTTPTransport, 'handle_async_request',
                        httpx.MockTransport(receive).handle_async_request)
    if issue:
        with pytest.raises(ProviderFailure):
            asyncio.run(trial_labels(models, profile, 'a', sample))
    else:
        result = asyncio.run(trial_labels(models, profile, 'a', sample))
        assert result['emotion'] is None and result['reason'] == '合成理由'
    assert len(calls) == 1
    audit, = models.store.list('usage')
    assert audit['feature'] == 'trial' and sample not in json.dumps(audit, ensure_ascii=False)
    for kind in ('insight_message', 'insight_task', 'insight_live_label', 'insight_live_scope', 'insight_live_batch'):
        assert not models.store.list(kind)


def test_catalog_capabilities_stay_with_the_exact_service_and_selected_model(models):
    endpoint = dict(provider='custom', base_url='https://fixture.invalid/v1', protocol='openai', api_key='secret')
    records = [dict(id='text', vision=False, limit={'context': 8192}),
               dict(id='photo', vision=True, limit={'context': 65536}, tool_call=True)]
    listing = models.metadata.preview(endpoint, records)
    assert listing['models'] == ['text', 'photo'] and 'secret' not in json.dumps(listing)
    assert models.store.list('model_capabilities') == []
    body = ProviderInput(name='Custom', **endpoint, model='text', saved_models=['photo'], catalog_id=listing['catalog_id'])
    for extra in ({'base_url': 'https://different.invalid/v1'}, {'api_key': 'other'}, {'saved_models': ['missing']}):
        with pytest.raises(ValueError, match='列表'), models.store.transaction():
            change.write_profile(models, body.model_copy(update=extra))
    assert len(models.store.list('profile')) == 2
    with models.store.transaction():
        saved = change.write_profile(models, body)
    assert 'catalog_id' not in saved
    again = ModelService(AIStore(models.store.root))
    assert again.resolve(saved['id'])['context_window'] == 8192
    image = again.resolve_turn(saved['id'], 'photo')
    assert image['vision'] and image['context_window'] == 65536 and image['model_metadata']['tool_call']
    partial = again.metadata.preview(endpoint, records[1:])
    manual = body.model_copy(update={'catalog_id': partial['catalog_id']})
    with pytest.raises(ValueError, match='列表'), again.store.transaction():
        change.write_profile(again, manual, saved)
    with again.store.transaction():
        saved = change.write_profile(again, manual.model_copy(update={'manual_model': True}), saved)
    assert 'manual_model' not in saved
    assert not again.store.get('model_capabilities', again.metadata.upstream_key(saved, 'text'))
    assert again.resolve_turn(saved['id'], 'photo')['vision']
    with again.store.transaction():
        change.write_profile(again, body.model_copy(update={'api_key': 'changed', 'catalog_id': None}), saved)
    assert not again.resolve_turn(saved['id'], 'photo')['vision']
    assert not again.store.list('model_capabilities')


@pytest.mark.parametrize('mode,reason', [('list', ''), ('offline', 'connection_failed'), ('denied', '鉴权失败'),
                                         ('empty', 'empty_catalog'), ('redirect', 'HTTP 307')])
def test_discovery_only_reads_the_configured_service_without_inference(models, monkeypatch, mode, reason):
    calls = []
    endpoint = 'https://fixture.invalid/v1'

    def send(request):
        calls.append(str(request.url))
        if str(request.url) == 'https://models.dev/api.json':
            raise httpx.ConnectError('offline public metadata')
        assert request.method == 'GET' and str(request.url) == endpoint + '/models'
        assert request.headers['authorization'] == 'Bearer key'
        if mode == 'offline':
            raise httpx.ConnectError('synthetic offline')
        if mode == 'denied':
            return httpx.Response(401)
        if mode == 'redirect':
            return httpx.Response(307, headers={'location': 'https://second.invalid/models'})
        return httpx.Response(200, json={'data': [] if mode == 'empty' else [{'id': 'first'}]})

    monkeypatch.setattr(httpx.AsyncHTTPTransport, 'handle_async_request', httpx.MockTransport(send).handle_async_request)
    fetch = models.catalog(dict(base_url=endpoint, api_key='key', protocol='openai', provider='custom'))
    if reason:
        with pytest.raises(ProviderFailure) as failure:
            asyncio.run(fetch)
        assert reason in {failure.value.reason, str(failure.value)} or reason in str(failure.value)
    else:
        assert [entry['id'] for entry in asyncio.run(fetch)] == ['first']
    assert '更新失败' in models.metadata.notice
    assert calls == ['https://models.dev/api.json', endpoint + '/models'] and not models.store.list('usage')


def test_anthropic_sdk_cannot_follow_redirects_or_reuse_revoked_grants(models, monkeypatch):
    import httpx2
    calls = []
    def send(request):
        assert request.headers['x-api-key'] == 'synthetic-key'
        calls.append(str(request.url))
        if len(calls) > 1:
            return httpx2.Response(307, headers={'location': 'https://elsewhere.invalid/v1/messages'})
        return httpx2.Response(200, json=dict(id='msg_test', type='message', role='assistant', model='synthetic',
            content=[{'type': 'text', 'text': 'ok'}], stop_reason='end_turn', stop_sequence=None,
            usage={'input_tokens': 3, 'output_tokens': 1}))

    monkeypatch.setattr(httpx2.AsyncHTTPTransport, 'handle_async_request', httpx2.MockTransport(send).handle_async_request)
    saved = models.store.put('profile', dict(provider='custom', name='test', protocol='anthropic', model='synthetic',
        base_url='https://anthropic-fixture.invalid/v1', api_key='synthetic-key', revision=1, context_window=12000))
    grant(models, 'connection', pid=saved['id'])
    profile = access.target(models, 'a', 'connection', explicit=reference(saved))

    async def run():
        assert await models.invoke(profile, 'text', account='a') == 'ok'
        from wechat_decrypt_tool.ai.model_execution import model_policy
        with model_policy(strict_output=True), pytest.raises(ProviderFailure):
            await models.invoke(profile, 'redirect', account='a')
        models.store.delete('model_consent', access.access_key('a', 'connection', access.recipient(saved)))
        with pytest.raises(ProviderFailure, match='获准'):
            await models.invoke(profile, 'revoked', account='a')

    asyncio.run(run())
    assert calls == ['https://anthropic-fixture.invalid/v1/messages'] * 2


def test_disconnection_after_middleware_checkpoint_closes_the_active_operation():
    from fastapi import HTTPException
    from starlette.requests import Request
    from wechat_decrypt_tool.routers.ai_request import watch_request

    async def run():
        started, stopped = asyncio.Event(), asyncio.Event()
        async def receive():
            await started.wait()
            await asyncio.sleep(0)
            return {'type': 'http.disconnect'}

        async def work():
            try:
                started.set()
                await asyncio.Future()
            finally:
                stopped.set()

        request = Request({'type': 'http'}, receive=receive)
        with pytest.raises(HTTPException) as error:
            await asyncio.wait_for(watch_request(request, work(), lambda: None), timeout=1)
        assert error.value.status_code == 499 and stopped.is_set()
    asyncio.run(run())
