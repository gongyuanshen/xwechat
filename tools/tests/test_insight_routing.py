"""Synthetic messages and scripted HTTP, using the real recognition and portrait services."""
import asyncio
import hashlib
import json
import os
from types import SimpleNamespace

import httpx
import pytest

from test_ai_schedule import apply_change, message, setup
from test_chat_minutes import _completion
from test_chatgpt_plan import context, linked
from test_unified_ai import choice, grant, models, save
from wechat_decrypt_tool.ai import insight_live, insights, model_waiting
from wechat_decrypt_tool.ai.model_selection import reference
from wechat_decrypt_tool.ai.providers import ProviderFailure


def _insight_case(models, monkeypatch):
    ai, _ = setup(models, monkeypatch)
    root = models.store.root.parent / 'data'
    monkeypatch.setattr(insights, 'get_output_dir', lambda: root)
    monkeypatch.setattr(insight_live, 'get_output_dir', lambda: root)
    monkeypatch.setattr(model_waiting, 'get_output_dir', lambda: root)
    monkeypatch.setattr(insight_live, 'self_username', lambda account: 'owner')
    item = message('peer')
    item['media'] = dict(isSent=False, content=item['text'])
    ref = dict(identity=item['identity'], time=item['time'], fingerprint=hashlib.sha256(item['text'].encode()).hexdigest())

    def reader(account, username, start, end, **kwargs):
        if kwargs.get('checkpoint'):
            kwargs['checkpoint']()
        yield dict(messages=[item], source='decrypted', warning='')

    service = insights.InsightService(ai, reader=reader)
    monkeypatch.setattr(insights, 'get_insight_service', lambda: service)
    return SimpleNamespace(ai=ai, item=item, ref=ref, service=service)


def _portrait(source):
    score = dict(score=None, reason='uncertain', sources=[])
    return dict(summary=dict(text='fixture', sources=[source]), topics=[], communication=[], mood=None,
                traits={key: score for key in insights.TRAIT_KEYS}, affinity=None, mbti=None, uncertain=[])


@pytest.fixture
def case(models, monkeypatch):
    state = _insight_case(models, monkeypatch)
    state.calls, state.started = [], asyncio.Event()
    state.bad = state.blocked = False

    async def receive(request):
        body = json.loads(request.content)
        state.calls.append((request.url.port, body['model']))
        state.started.set()
        if state.blocked:
            await asyncio.Future()
        source = 'unknown' if state.bad else state.item['source']
        if body.get('stream'):
            label = dict(source=source, emotion=None, intent='询问', reason='fixture', sources=[source])
            packet = dict(id='fixture', object='chat.completion.chunk', created=1, model=body['model'],
                choices=[dict(index=0, delta={'content': json.dumps({'labels': [label]})}, finish_reason='stop')])
            return httpx.Response(200, headers={'content-type': 'text/event-stream'},
                                  text='data: ' + json.dumps(packet) + '\n\ndata: [DONE]\n\n')
        return httpx.Response(200, json=_completion(body, _portrait(source))[2])

    monkeypatch.setattr(httpx.AsyncHTTPTransport, 'handle_async_request',
                        httpx.MockTransport(receive).handle_async_request)
    save(models, default=choice(), portrait=choice('p2', 'second'))
    grant(models, 'portrait', pid='p2')
    grant(models, 'recognition')
    grant(models, 'recognition', pid='p2')
    return state


@pytest.mark.parametrize('field', ['emotion', 'intent'])
def test_unknown_label_requires_json_null_not_the_string_null(field):
    from pydantic import ValidationError
    from wechat_decrypt_tool.ai.insight_schemas import MessageLabel

    data = dict(source='msg', sources=['msg'], emotion=None, intent=None, reason='no evidence')
    assert MessageLabel.model_validate(data).model_dump() == data
    with pytest.raises(ValidationError) as error:
        MessageLabel.model_validate(data | {field: 'null'})
    assert error.value.errors()[0]['loc'] == (field,)


@pytest.mark.parametrize('protocol,streaming,structured,native', [
    ('openai', True, True, False), ('openai', False, True, False),
    ('anthropic', True, True, False), ('anthropic', False, True, True),
    ('anthropic', False, False, False), ('responses', True, True, False),
])
def test_label_preflight_budgets_only_the_transmitted_schema(case, protocol, streaming, structured, native):
    from wechat_decrypt_tool.ai.agent_budget import ContextOverflow, input_limit, request_size

    profile = insights.insight_profile(dict(protocol=protocol, context_window=8192,
        model_metadata=dict(streaming=streaming, structured_output=structured)))
    schema = insights.LabelsOutput
    data = dict(messages=[dict(text='')], context=[], portraits={})
    messages = insights.analysis_messages(insights.label_prompt(data), schema)
    size = request_size(messages, schema.model_json_schema() if native else None)
    limit = input_limit(profile)
    assert size < limit
    data['messages'][0]['text'] = 'x' * (limit - size)
    check = case.service._check_prompt
    assert check(profile, insights.LABEL_INSTRUCTION, data, schema) == limit
    data['messages'][0]['text'] += 'x'
    with pytest.raises(ContextOverflow):
        check(profile, insights.LABEL_INSTRUCTION, data, schema)


@pytest.mark.parametrize('allowed_affinity', [False, True])
@pytest.mark.parametrize('allowed_mbti', [False, True])
def test_requested_portrait_schema_requires_null_for_ineligible_fields(allowed_affinity, allowed_mbti):
    from pydantic import ValidationError
    from wechat_decrypt_tool.ai.insight_schemas import portrait_schema

    schema = portrait_schema(allow_affinity=allowed_affinity, allow_mbti=allowed_mbti)
    payload = _portrait('peer-1')
    score = dict(score=60, reason='evidence', sources=['peer-1'])
    axes = {axis: score for axis in ('EI', 'SN', 'TF', 'JP')}
    contract = schema.model_json_schema()
    assert schema.model_validate(payload).model_dump() == payload
    for field, allowed, value in [('affinity', allowed_affinity, score), ('mbti', allowed_mbti, axes)]:
        assert field in contract['required']
        assert (contract['properties'][field].get('type') == 'null') == (not allowed)
        if allowed:
            assert schema.model_validate(payload | {field: value}).model_dump()[field] == value
        else:
            with pytest.raises(ValidationError):
                schema.model_validate(payload | {field: value})


@pytest.mark.parametrize('field', ['topics', 'communication'])
def test_portrait_point_limits_reject_instead_of_truncating(field):
    from pydantic import ValidationError
    from wechat_decrypt_tool.ai.insight_schemas import Portrait

    payload = _portrait('peer-1')
    point = dict(text='observation', sources=['peer-1', 'peer-2'])
    valid = payload | {field: [point] * 4}
    assert Portrait.model_validate(valid).model_dump() == valid
    for invalid in ([point] * 5, [point | dict(sources=[])], [point | dict(sources=['a', 'b', 'c'])]):
        with pytest.raises(ValidationError):
            Portrait.model_validate(payload | {field: invalid})


def test_live_batch_waits_across_recovery_then_runs_once_on_new_service(case):
    async def run():
        live = case.service.live
        scope = dict(account='a', username='peer')
        await live.settings(dict(scope, enabled=True))
        data = dict(scope, messages=[case.ref])
        batch = live.create_batch(data)
        result = apply_change(case.ai)
        assert [(r['feature'], r['count']) for r in result['impacts']] == [('recognition', 1)]
        await live.jobs[batch['id']]
        live.start()
        assert not case.calls
        with pytest.raises(ValueError, match='等待确认'):
            live.create_batch(data)
        held, = model_waiting.waiting(case.ai, 'a')
        assert not held['error'] and '8502' in held['destination'] and '8501' in held['original']
        assert not model_waiting.waiting(case.ai, 'b')
        decision = model_waiting.Confirmation(account='a', id=batch['id'], kind=held['kind'], proof=held['proof'])
        case.item['media']['content'] = 'new'
        with pytest.raises(ValueError, match='变化'):
            await model_waiting.confirm(case.ai, decision)
        assert not case.calls
        case.item['media']['content'] = case.item['text']
        await model_waiting.confirm(case.ai, decision)
        await live.jobs[batch['id']]
        actual = live.get_batch(batch['id'], 'a')
        assert actual['status'] == 'completed', actual['error']
        assert actual['items'][0]['intent'] == '询问'
        with pytest.raises(ValueError, match='已处理'):
            await model_waiting.confirm(case.ai, decision)
        again = live.create_batch(data)
        await live.jobs[again['id']]
        assert len(live.state(data)['items']) == 1 and case.calls == [(8502, 'first')]
        assert not live.state(dict(data, account='b'))['items']
        with pytest.raises(ProviderFailure, match='尚未获准'):
            await live.settings(dict(scope, account='b', enabled=True))
        assert not live.state(dict(data, messages=[dict(case.ref, fingerprint='1'*64)]))['items']
    asyncio.run(run())


@pytest.mark.parametrize('error', ['private-self', 'group-self', 'bad-source', 'cancel'])
def test_live_recognition_cannot_fabricate_labels(case, error):
    async def run():
        live = case.service.live
        scope = dict(account='a', username='room@chatroom' if error == 'group-self' else 'peer')
        await live.settings(dict(scope, enabled=True))
        if error.endswith('self'):
            case.item['sender_id'] = 'owner'
        case.bad, case.blocked = error == 'bad-source', error == 'cancel'
        batch = live.create_batch(dict(scope, messages=[case.ref]))
        if case.blocked:
            await asyncio.wait_for(case.started.wait(), timeout=5)
            await live.cancel(batch['id'], 'a')
        else:
            await live.jobs[batch['id']]
        actual = live.get_batch(batch['id'], 'a')
        assert actual['status'] == ('cancelled' if case.blocked else 'failed')
        assert not actual['items'] and not case.ai.store.list('insight_live_label')
        assert len(case.calls) == (0 if error.endswith('self') else 1)
    asyncio.run(run())


def test_member_history_evidence_and_failed_reanalysis_keep_distinct_model_provenance(case):
    async def run():
        app = case.service
        scope = dict(account='a', username='room@chatroom', member_username='peer')
        data = dict(scope, start=0, end=200)
        first = app.create_task(data)
        await app.jobs[first['id']]
        complete = app.get_task(first['id'], 'a')
        assert complete['status'] == 'completed', complete['error']
        assert complete['portrait']['summary']['sources'] == ['peer-1']
        assert complete['references'][0]['anchor'] == case.item['anchor']
        assert app.messages(first['id'], 'a')['items'][0]['intent'] == '询问'
        assert not app.list_tasks('b', scope['username'], 'peer')
        assert not app.list_tasks('a', scope['username'], 'other')
        case.bad = True
        second = app.create_task(data)
        await app.jobs[second['id']]
        failed = app.get_task(second['id'], 'a')
        assert failed['status'] == 'failed' and failed['progress']['reused'] == 1
        assert app.get_task(first['id'], 'a') == complete
        assert case.calls == [(8502, 'second')] * 3
        assert not app.live.portraits(dict(scope, model=case.ai.models.resolve('p1')), [case.item])
    asyncio.run(run())


@pytest.mark.skipif(os.name != 'nt', reason='Windows account-bound credentials')
@pytest.mark.parametrize('pinned', [False, True])
@pytest.mark.parametrize('feature,trigger,count', [('recognition', 'incoming', 1), ('portrait', 'user', 2)])
def test_plan_insights_keep_evidence_and_usage(context, monkeypatch, pinned, feature, trigger, count):
    async def run():
        models, state = context
        plan = await linked(context)
        save(models, **{feature if pinned else 'default': reference(plan)})
        grant(models, feature, pid=plan['id'])
        case = _insight_case(models, monkeypatch)
        app, source = case.service, case.item['source']
        scope = dict(account='a', username='peer')
        label = dict(source=source, emotion='好奇', intent='询问', reason='合成提问', sources=[source])
        portrait = _portrait(source)
        portrait['traits']['initiative'] = dict(score=75, reason='主动提问', sources=[source])
        inputs = []

        def respond(body):
            prompt = body['input'][-1]['content'][0]['text']
            data = json.loads(prompt.split('\nDATA\n', 1)[1])
            inputs.append(data)
            return json.dumps(dict(labels=[label]) if 'portraits' in data else portrait)

        state['respond'] = respond
        if feature == 'recognition':
            await app.live.settings(dict(scope, enabled=True))
            assert not state['requests']
            batch = app.live.create_batch(dict(scope, messages=[case.ref]))
            await app.live.jobs[batch['id']]
            result = app.live.get_batch(batch['id'], 'a')
            assert result['status'] == 'completed', result['error']
            evidence, = result['items']
            assert result['mood']['label'] == label['emotion']
        else:
            task = app.create_task(dict(scope, start=0, end=200))
            await app.jobs[task['id']]
            result = app.get_task(task['id'], 'a')
            assert result['status'] == 'completed', result['error']
            assert result['portrait'] == portrait
            evidence, = result['references']
            assert inputs[1]['target_text_count'] == 1
            assert inputs[1]['target_sources'] == [source]
        assert evidence['label'] == label and evidence['anchor'] == case.item['anchor']
        assert evidence['source'] == source and evidence['fingerprint'] == case.ref['fingerprint']

        usage = models.store.list('usage')
        assert len(usage) == len(state['requests']) == len(inputs) == count
        assert inputs[0]['portraits'] == {}
        for body, data in zip(state['requests'], inputs, strict=True):
            assert body['model'] == 'listed' and body['stream'] is True and body['store'] is False
            message, = data['messages']
            assert message['target'] and message['sender_id'] == 'peer'
            assert message['source'] == source and message['text'] == case.item['text']
        for row in usage:
            assert row['account'] == 'a' and row['task_id'] == result['id']
            assert row['feature'] == feature and row['source'] == trigger
            assert row['provider'] == 'chatgpt' and row['connection_id'] == plan['connection_id']
            assert row['model'] == row['response_model'] == 'listed' and row['status'] == 'success'
            assert row['usage_known'] and row['usage']['total_tokens'] == 50
    asyncio.run(run())
