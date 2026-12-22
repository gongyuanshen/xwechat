"""No real tokens, inference or sending. Exercise each HTTP route through the plan protocol."""
import asyncio
import json
import os
from io import BytesIO

from docx import Document
from fastapi import FastAPI
import pytest

from test_chat_export_formats import ACCOUNT, PEER, rig
from test_chat_minutes import _client, _request, _API, _summary, _OVERVIEW
from test_chatgpt_plan import context, linked
from test_reply_context import SCOPE, SOURCES, PREVIEW
from test_unified_ai import grant, save
from wechat_decrypt_tool import application_accounts
from wechat_decrypt_tool.ai import chatgpt, media, model_access
from wechat_decrypt_tool.ai.insights import InsightService
from wechat_decrypt_tool.ai.model_selection import reference
from wechat_decrypt_tool.ai.providers import ProviderFailure
from wechat_decrypt_tool.ai.service import AIService
from wechat_decrypt_tool.app_lock_access import AppLockAccessMiddleware
from wechat_decrypt_tool.routers import ai, ai_insights, chat_minutes, chat_send

pytestmark = pytest.mark.skipif(os.name != 'nt', reason='Windows account-bound credentials')


def app(models, monkeypatch):
    backend = AIService(models.store, models)
    service = InsightService(backend)
    for target in (ai, chat_minutes, application_accounts):
        monkeypatch.setattr(target, 'get_ai_service', lambda: backend)
    api = FastAPI()
    api.add_middleware(AppLockAccessMiddleware)
    api.include_router(chat_send.router, prefix='/api')
    for router in (ai.router, ai_insights.router, chat_minutes.router):
        api.include_router(router)
    api.dependency_overrides[chat_send.get_ai_service] = lambda: backend
    api.dependency_overrides[ai_insights.get_insight_service] = lambda: service
    return api


def text_input(request):
    content = request['input'][-1]['content']
    return content if isinstance(content, str) else content[0]['text']


def label(request):
    raw = json.JSONDecoder().raw_decode(text_input(request).split('DATA\n', 1)[1])[0]
    assert not raw['context'] and not raw['portraits']
    item, = raw['messages']
    assert item['sender_id'] == 'sample' and item['text'] == '合成提问。'
    return json.dumps(dict(labels=[dict(source=item['source'], sources=[item['source']],
                                        emotion=None, intent='询问', reason='合成理由')]))


@pytest.mark.parametrize('stage', ['read', 'selection'])
def test_draft_diagnostics_never_expose_private_exception_details(rig, context, monkeypatch, caplog, stage):
    def fail(*args, **kwargs):
        raise RuntimeError('private-message-and-test-key')
    async def run():
        models, state = context
        plan = await linked(context)
        save(models, draft=reference(plan))
        grant(models, 'draft', ACCOUNT, plan['id'])
        monkeypatch.setattr(chat_send, 'read_messages' if stage == 'read' else 'target', fail)
        body = dict(account=ACCOUNT, username=PEER, selected_model=reference(plan).model_dump())
        async with _client(app(models, monkeypatch)) as client:
            response = await client.post('/api/chat/suggest_reply', json=body)
        assert response.status_code == 500 and not state['requests']
        assert 'private-message-and-test-key' not in response.text + caplog.text
        assert 'draft.failed' in caplog.text and stage in caplog.text
    with caplog.at_level('INFO', logger='wechat_decrypt_tool.ai.diagnostics'):
        asyncio.run(run())


@pytest.mark.parametrize('follow', [False, True])
def test_route_trial_draft_preview_and_connection(rig, context, monkeypatch, follow):
    async def run():
        models, state = context
        plan = await linked(context)
        roles = ('draft', 'preview', 'trial', 'connection')
        save(models, **({'default': reference(plan)} if follow else {role: reference(plan) for role in roles}))
        selected = reference(plan).model_dump(exclude_none=True)
        test = dict(account=ACCOUNT, selected_model=selected, follow=True)
        body = dict(account=ACCOUNT, username=PEER, selected_model=selected)
        async with _client(app(models, monkeypatch)) as client:
            path = '/api/chat/suggest_reply'
            denied = await client.post(path, json=body)
            assert denied.status_code == 422 and '尚未获准' in denied.text
            for role in roles:
                grant(models, role, ACCOUNT, plan['id'])
            stale = await client.post(path, json=body | {'selected_model':selected | {'revision':99}})
            assert stale.status_code == 422 and not state['requests']
            state['output'] = '合成草稿。'
            reply = await client.post(path, json=body)
            assert reply.status_code == 200, reply.text
            assert reply.json()['suggestion'] == state['output'] and reply.json()['context_count'] > 0
            state['output'] = json.dumps(dict(body='明天见。'))
            preview = await client.post(PREVIEW, json=SCOPE | dict(sources=SOURCES, version=0,
                                         question='明天可以吗？', routing_version=1))
            assert preview.status_code == 200, preview.text
            assert preview.json()['draft'] == '明天见。'
            state['output'] = '连接成功，绿色。'
            for image in (False, True):
                response = await client.post('/api/ai/test', json=test | {'image':image})
                assert response.status_code == 200, response.text
                assert ('input_image' in json.dumps(state['requests'][-1])) == image
            state['respond'] = label
            trial = await client.post('/api/ai/test/recognition', json=test | {'text':'合成提问。'})
            assert trial.status_code == 200, trial.text
            assert trial.json()['label']['reason'] == '合成理由'
            assert not models.store.list('insight_task') and not models.store.list('insight_message')
        calls = models.store.list('usage')
        assert len(calls) == len(state['requests']) == 5
        assert {row['feature'] for row in calls} == set(roles)
        assert all(row['model'] == row['response_model'] == 'listed' and row['status'] == 'success'
                   and row['account'] == ACCOUNT and row['connection_id'] == plan['connection_id']
                   and row['usage']['total_tokens'] == 50 for row in calls)
        assert all(row['recipient_host'] == 'api.openai.com' and len(row['grant_version']) == 64 for row in calls)
        assert len({row['recipient_id'] for row in calls}) == 1
        assert len({row['grant_version'] for row in calls}) == len(roles)
        assert '合成提问' not in json.dumps(calls, ensure_ascii=False)
    asyncio.run(run())


@pytest.mark.parametrize('follow', [False, True])
def test_minutes_only_publish_complete_cited_output(rig, context, monkeypatch, follow):
    async def run():
        models, state = context
        plan = await linked(context)
        save(models, **{'default' if follow else 'minutes': reference(plan)})
        grant(models, 'minutes', ACCOUNT, plan['id'])
        body = _request(selected_model=reference(plan).model_dump(exclude_none=True), follow=True)
        async with _client(app(models, monkeypatch)) as client:
            state['mode'] = 'response.output_text.delta'
            failed = await client.post(_API, json=body)
            assert failed.is_error and 'id' not in failed.json()
            state['mode'] = 'ok'
            def response(payload):
                assert payload['model'] == 'listed' and not payload['store']
                raw = dict(model='listed', messages=[dict(content=text_input(payload))])
                return _summary(raw)[2]['choices'][0]['message']['content']
            state['respond'] = response
            generated = await client.post(_API, json=body)
            assert generated.status_code == 200, generated.text
            found = await client.get(_API + '/' + generated.json()['id'] + '/download', params=dict(account=ACCOUNT))
            assert found.status_code == 200 and len(state['requests']) == 2
            content = [p.text for p in Document(BytesIO(found.content)).paragraphs]
            assert _OVERVIEW in content and '讨论本地导出' in content
            generated = await client.post(_API, json=body | dict(format='pdf'))
            assert generated.status_code == 200, generated.text
            assert generated.json()['document']['overview'] == _OVERVIEW
        calls = models.store.list('usage')
        assert len(calls) == len(state['requests']) == 3
        assert all(row['feature'] == 'minutes' and row['account'] == ACCOUNT for row in calls)
        assert sorted(row['status'] for row in calls) == ['failed','success','success']
    asyncio.run(run())


@pytest.mark.parametrize('feature,source', [
    ('auto_reply', 'incoming'), ('followup', 'followup'), ('recognition', 'incoming'),
    ('portrait', 'user'), ('referral', 'incoming'),
])
def test_plan_feature_permissions_and_dispatch(rig, context, monkeypatch, feature, source):
    async def run():
        models, state = context
        plan = await linked(context)
        save(models, default=reference(plan))
        query = dict(account=ACCOUNT, feature=feature)
        path = '/api/ai/permissions'
        async with _client(app(models, monkeypatch)) as client:
            response = await client.get(path, params=query)
            assert response.status_code == 200, response.text
            item, = response.json()['targets']
            assert item['plan'] and not item['granted'] and not item['restriction']
            with pytest.raises(ProviderFailure) as missing:
                model_access.target(models, ACCOUNT, feature, source=source)
            assert missing.value.reason == 'consent_required' and not state['requests']
            body = query | {key: item[key] for key in ('profile_id', 'revision', 'recipient')}
            granted = await client.post(path, json=body)
            assert granted.status_code == 200 and granted.json()['granted'], granted.text

            inherited = model_access.target(models, ACCOUNT, feature, source=source)
            assert await models.invoke(inherited, '合成输入', account=ACCOUNT) == '合成输出'
            save(models, **{feature: reference(plan), 'default': None})
            pinned = model_access.target(models, ACCOUNT, feature, source=source)
            state['mode'] = 'refusal'
            with pytest.raises(ProviderFailure) as refused:
                await models.invoke(pinned, '合成输入', account=ACCOUNT)
            assert refused.value.reason == 'output_refused'

            revoked = await client.delete(path + '/' + item['id'], params=query)
            assert revoked.status_code == 200, revoked.text
            with pytest.raises(ProviderFailure) as expired:
                await models.invoke(pinned, '已撤权', account=ACCOUNT)
            assert expired.value.reason == 'consent_required'
        calls = models.store.list('usage', ACCOUNT)
        assert len(calls) == len(state['requests']) == 2
        assert {row['status'] for row in calls} == {'success', 'failed'}
        assert all(row['feature'] == feature and row['source'] == source and row['attempt'] == 1
                   and row['connection_id'] == plan['connection_id'] for row in calls)
    asyncio.run(run())


async def image_roles(context, monkeypatch, feature, pinned):
    from PIL import Image

    models, state = context
    plan = await linked(context)
    state['catalog'] = [dict(slug=slug, display_name=slug, visibility='list', input_modalities=['text', 'image'])
                        for slug in ('listed', 'eye')]
    key = plan['connection_id']
    await chatgpt.catalog(models.store, dict(connection_id=key))
    eye = chatgpt.save_model(models, key, 'eye', plan['route']['generation'])
    save(models, **{feature if pinned else 'default': reference(plan),
                    feature + '.vision' if pinned else 'vision': reference(eye)})
    photo = BytesIO()
    Image.new('RGB', (32, 32), 'red').save(photo, 'PNG')
    monkeypatch.setattr(media, 'resolve_media', lambda *_: (photo.getvalue(), '.image'))
    return plan


def check_image_roles(context, plan, account, feature):
    models, state = context
    photo, text = state['requests']
    assert photo['model'] == 'eye' and 'input_image' in json.dumps(photo)
    assert text['model'] == 'listed' and 'input_image' not in json.dumps(text)
    assert '合成红色图片' in text_input(text)
    records = models.store.list('usage')
    assert len(records) == 2
    assert {(r['role'], r['model']) for r in records} == {('text','listed'), ('vision','eye')}
    assert all(r['source'] == ('timer' if feature in ('schedule','alert') else 'user')
               and r['account'] == account and r['feature'] == feature
               and r['connection_id'] == plan['connection_id'] and r['status'] == 'success'
               and r['usage']['total_tokens'] == 50 and r['response_model'] == r['model'] for r in records)


@pytest.mark.parametrize('pinned', [False, True])
def test_preview_only_the_vision_model_sees_the_original_image(rig, context, monkeypatch, pinned):
    import sqlite3
    from contextlib import closing
    from test_chat_export_formats import BASE, SID
    from test_reply_style import TABLE

    with closing(sqlite3.connect(rig[0] / 'message_0.db')) as db, db:
        db.execute(f'INSERT INTO {TABLE} VALUES (7, ?, 3, 7, 2, ?, ?, NULL)',
                   (SID + 55, BASE + 20, '<msg><img md5="1234"/></msg>'))

    async def run():
        models, state = context
        plan = await image_roles(context, monkeypatch, 'preview', pinned)
        def reply(body):
            return json.dumps(dict(description='合成红色图片') if body['model'] == 'eye' else dict(body='合成试写'))
        state['respond'] = reply
        body = SCOPE | dict(sources=SOURCES | dict(images='vision'), version=0, question='看到了吗？', routing_version=1)
        async with _client(app(models, monkeypatch)) as client:
            denied = await client.post(PREVIEW, json=body)
            assert denied.status_code == 422 and not state['requests']
            grant(models, 'preview', ACCOUNT, plan['id'])
            result = await client.post(PREVIEW, json=body)
        assert result.status_code == 200, result.text
        assert result.json()['draft'] == '合成试写' and '合成红色图片' in result.text and 'data:image' not in result.text
        assert not models.store.list('auto_reply_attempt') and not models.store.list('media')
        check_image_roles(context, plan, ACCOUNT, 'preview')
    asyncio.run(run())


@pytest.mark.parametrize('feature', ['schedule', 'summary'])
@pytest.mark.parametrize('pinned', [False, True])
def test_only_the_authorized_role_receives_images_for_summaries(context, monkeypatch, feature, pinned):
    from test_ai_schedule import setup, message, due, rule

    async def run():
        models, state = context
        plan = await image_roles(context, monkeypatch, feature, pinned)
        ai, rows = setup(models, monkeypatch)
        rows['peer'] = [message('peer') | dict(kind='image', text='fixture')]
        grant(models, feature, 'a', plan['id'])
        if feature == 'schedule':
            schedule = await ai.save_rule(rule(media=True, authorize_plan=True))
            assert len(schedule['plan_connections']) == 2
            assert not await ai.run_rule(schedule)
            job = await ai.run_rule(due(ai, schedule))
        else:
            job = ai.create_task(dict(account='a', conversations=['peer'], media=True, routing_version=1))
        assert not state['requests']
        state['respond'] = lambda body: '合成红色图片' if body['model'] == 'eye' else json.dumps(dict(overview='合成概览'))
        await ai.execute(job['id'])
        result = ai.store.get('task', job['id'])
        assert result['status'] == 'completed', result.get('error')
        check_image_roles(context, plan, 'a', feature)
    asyncio.run(run())


@pytest.mark.parametrize('mode', ['match', 'no-match', 'refusal'])
def test_plan_alert_only_by_timer_with_separate_image_and_text_roles(context, monkeypatch, mode):
    from test_ai_schedule import setup, message, due, rule

    async def run():
        models, state = context
        plan = await image_roles(context, monkeypatch, 'alert', pinned=True)
        ai, rows = setup(models, monkeypatch)
        grant(models, 'alert', 'a', plan['id'])
        rows['peer'] = [message('peer') | dict(kind='image', text='fixture')]
        schedule = await ai.save_rule(rule(kind='alert', condition='red', media=True, authorize_plan=True))
        assert len(schedule['plan_connections']) == 2
        with pytest.raises(ProviderFailure, match='时间表'):
            await ai.run_rule(schedule, force=True, version=1)
        assert not state['requests']

        def response(body):
            if body['model'] == 'eye':
                return '合成红色图片'
            hits = [{'reason':'检测到红色', 'sources':['peer-1']}] if mode == 'match' else []
            return json.dumps(dict(matches=hits))

        state.update(respond=response, mode='refusal' if mode == 'refusal' else 'ok')
        job = await ai.run_rule(due(ai, schedule))
        await ai.execute(job['id'])
        result = ai.store.get('task', job['id'])
        assert bool(ai.store.list('alert')) == (mode == 'match')
        assert not result['retry_at']
        requests = state['requests']
        assert 'input_image' in json.dumps(requests[0]) and requests[0]['model'] == 'eye'
        usage = models.store.list('usage')
        assert all(row['source'] == 'timer' and row['feature'] == 'alert' for row in usage)
        if mode == 'refusal':
            assert len(requests) == 1 and result['status'] == 'failed' and result['reason'] == 'output_refused'
        else:
            assert result['status'] == 'completed', result.get('error')
            check_image_roles(context, plan, 'a', 'alert')
    asyncio.run(run())


@pytest.mark.parametrize('pinned', [False, True])
def test_plan_manual_segments_and_merge_do_not_use_background_consent(context, monkeypatch, pinned):
    from test_ai_schedule import setup, message

    async def run():
        models, state = context
        plan = await linked(context)
        save(models, **{'summary' if pinned else 'default': reference(plan)})
        ai, rows = setup(models, monkeypatch)
        rows['peer'] = [message('peer', text='a' * 27000)]
        grant(models, 'schedule', 'a', plan['id'])
        data = dict(account='a', conversations=['peer'], media=False, routing_version=1)
        with pytest.raises(ProviderFailure):
            ai.create_task(data)
        grant(models, 'summary', 'a', plan['id'])
        state.update(output=json.dumps(dict(overview='分段合并')))
        job = ai.create_task(data)
        await ai.execute(job['id'])
        result = ai.store.get('task', job['id'])
        assert result['status'] == 'completed', result['error']
        usage = models.store.list('usage')
        assert len(state['requests']) == len(usage) == 4
        assert all('总结资料' in text_input(body) for body in state['requests'][:3])
        assert '合并以下摘要' in text_input(state['requests'][-1])
        assert all(r['feature'] == 'summary' and r['source'] == 'user' and r['model'] == 'listed'
                   and r['status'] == 'success' for r in usage)
    asyncio.run(run())


def test_plan_lists_only_the_active_catalog_but_keeps_old_grants_revocable(rig, context, monkeypatch):
    from test_chatgpt_plan import login

    async def run():
        models, state = context
        saved = await linked(context)
        save(models, default=reference(saved))
        grant(models, 'trial', ACCOUNT, saved['id'])
        monkeypatch.setattr(models.metadata, 'refresh_in_background', lambda: None)
        async with _client(app(models, monkeypatch)) as client:
            path = '/api/ai/settings'
            access = '/api/ai/permissions'
            query = dict(account=ACCOUNT, feature='trial')
            first = (await client.get(path)).json()
            assert [p['id'] for p in first['profiles']] == [saved['id']]
            minutes, = (await client.get(f"{_API}/models")).json()['profiles']
            assert minutes['plan'] and minutes['id'] == saved['id']
            before = (await client.get(access, params=query)).json()
            assert len(before['targets']) == len(before['grants']) == 1
            state['client'] = 'oaiapp_other'
            await login(context)
            second = (await client.get(path)).json()
            assert not second['profiles']
            unavailable = (await client.get(f"{_API}/models")).json()
            assert not unavailable['profiles'] and '登录' in unavailable['error']
            meta = await client.get('/api/ai/profiles/' + saved['id'] + '/model-capabilities', params={'model_id':'listed'})
            assert meta.status_code == 422 and '登录' in meta.text
            assert second['unavailable_profiles'][0]['id'] == saved['id']
            assert 'trial' not in second['routing']['effective']
            assert '登录' in second['routing']['errors']['trial']
            after = (await client.get(access, params=query)).json()
            assert not after['targets'] and after['grants'] == before['grants']
            removed = await client.delete(access + '/' + before['grants'][0]['id'], params=query)
            assert removed.status_code == 200
            stale = await client.post(access, json=query | dict(profile_id=saved['id'],
                revision=saved['revision'], recipient=before['targets'][0]['recipient']))
            assert stale.status_code == 422 and '登录' in stale.text
            assert not (await client.get(access, params=query)).json()['grants']
            assert not state['requests']
    asyncio.run(run())
