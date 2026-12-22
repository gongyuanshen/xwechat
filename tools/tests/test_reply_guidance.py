"""One set of opt-in guidance for D1 previews and the actual D3 review/send boundary."""
import asyncio
import json

import pytest

from test_chat_export_formats import ACCOUNT, PEER, SECOND, rig
from test_contact_memory import env, environment, request
from test_reply_assist import fx, message, AutoReplyError
from test_reply_context import api, setup, BODY, Models, PREVIEW
from wechat_decrypt_tool.ai import agent_studio, knowledge_packs, reply_context

QUESTION = '能发一份报价吗？'
PREFERENCE = dict(category='preference', label='喜好', text='我喜欢无糖乌龙茶。')


def guidance(store, approval, account=ACCOUNT):
    with store.connection() as db:
        item = agent_studio.save(db, account, agent_studio.Specialist(
            title='客户沟通', relationship='合作伙伴', goal='确定所需范围', boundaries='不得给出折扣', approval=approval))
    with store.connection() as db:
        knowledge_packs.snapshot(db, account, 0, knowledge_packs.Toggle(action='enable', id='pricing'))
    return dict(specialist_id=item['id'], pack_ids=['pricing'])


def withdraw(store):
    with store.connection() as db:
        knowledge_packs.snapshot(db, ACCOUNT, 1, knowledge_packs.Toggle(action='withdraw', id='pricing:1'))


def test_optional_guidance_uses_current_verified_cards_and_specialist_only(setup):
    client, store, models = setup
    body = BODY | dict(guidance=guidance(store, 'preview'), question=QUESTION)
    data = client.post(PREVIEW, json=body)
    assert data.status_code == 200, data.text
    prompt = json.loads(models.calls[0][1])
    assert prompt['specialist'] == dict(relationship='合作伙伴', goal='确定所需范围', boundaries='不得给出折扣')
    card, = prompt['strategies']
    assert card['id'] == 'pricing:1' and 'source' not in card
    assert data.json()['knowledge'] == {'revision': 1, 'titles': [card['title']]}
    withdraw(store)
    assert client.post(PREVIEW, json=body).json()['knowledge'] == {'revision': 2, 'titles': []}
    assert not json.loads(models.calls[-1][1])['strategies']


def test_guidance_does_not_accept_other_accounts_or_client_approval(setup):
    client, store, models = setup
    other = guidance(store, 'manual', SECOND)
    for choice in (other, dict(specialist_id=None, pack_ids=['pricing']), other | {'approval': 'review'},
                   dict(specialist_id=None, pack_ids=[]), dict(specialist_id=None, pack_ids=['pricing'] * 2)):
        assert client.post(PREVIEW, json=BODY | dict(guidance=choice)).status_code == 422
    assert not models.calls


def test_preview_distinguishes_two_questions_from_a_single_product_inquiry(env):
    models = env.service.models = Models(env.ai)
    request(env, 'add', entry=PREFERENCE)
    body = BODY | dict(guidance=guidance(env.ai, 'manual'), use_memory=True)
    for question, separate in [('这次活动能发份报价吗？另外，还记得我喜欢什么茶吗？', True),
                               ('无糖乌龙茶多少钱？？', False)]:
        response = env.client.post(PREVIEW, json=body | dict(question=question))
        assert response.is_success, response.text
        _, raw, options = models.calls[-1]
        prompt = json.loads(raw)
        assert list(prompt)[-1] == 'reply_to' and prompt['reply_to'][0]['text'] == question
        assert prompt['memory'][0]['text'] == PREFERENCE['text']
        assert prompt['strategies'][0]['id'] == 'pricing:1'
        assert ('若同时询价' in options['system_prompt']) is separate
        assert '乌龙' not in options['system_prompt'] and '乌龙' not in response.text


def test_merged_questions_share_scope_but_approval_still_rechecks_the_card(fx, env):
    async def run():
        request(env, 'add', entry=PREFERENCE)
        await fx.start(use_memory=True, guidance=guidance(fx.store, 'manual'))
        fx.consume(message(2, QUESTION), message(3, '还记得我喜欢什么茶吗?'))
        fx.schedule()
        item = await fx.awaiting()
        _, prompt, system = fx.calls[0]
        assert len(prompt['reply_to']) == 2 and '若同时询价' in system
        assert '若同时询价' not in reply_context.draft_guidance(prompt | dict(reply_to=[]))
        assert '若同时询价' not in reply_context.draft_guidance(prompt | dict(memory=[]))
        assert '若同时询价' not in reply_context.draft_guidance(prompt | dict(strategies=[]))
        assert fx.calls[1][1]['materials'] == prompt and '若同时询价' not in fx.calls[1][2]
        assert 'specialist_manual' in item['draft_review']['issues'] and not fx.sent
        withdraw(fx.store)
        fx.ar.approve(ACCOUNT, item['id'], PEER, item['draft_digest'], 'approve')
        await fx.finish()
        assert fx.attempts()[0]['status'] == 'cancelled' and not fx.sent
    asyncio.run(run())


def test_preview_discards_draft_if_pack_changes_during_generation(setup):
    client, store, models = setup
    body = BODY | dict(guidance=guidance(store, 'review'), question=QUESTION)

    async def changing(*args, **kwargs):
        withdraw(store)
        return dict(body='stale-draft')

    models.invoke = changing
    result = client.post(PREVIEW, json=body)
    assert result.status_code == 409 and 'stale-draft' not in result.text


def test_preview_only_specialist_cannot_start_auto_replies(fx):
    with pytest.raises(AutoReplyError, match='仅试写'):
        asyncio.run(fx.start(guidance=guidance(fx.store, 'preview')))
    assert not fx.sent and not fx.calls


@pytest.mark.parametrize('mode,change', [('manual', False), ('manual', True), ('review', False)])
def test_assisted_reply_keeps_reviewer_and_honors_withdrawal_at_approval(fx, mode, change):
    async def run():
        await fx.start(guidance=guidance(fx.store, mode))
        fx.draft = '想先了解一下具体的范围。'
        fx.consume(message(2, QUESTION))
        fx.schedule()
        if mode == 'manual':
            item = await fx.awaiting()
            assert not fx.sent and item['draft_review']['issues'] == ['specialist_manual']
            assert item['guidance']['card_ids'] == ['pricing:1']
            if change:
                withdraw(fx.store)
            fx.ar.approve(ACCOUNT, item['id'], PEER, item['draft_digest'], 'approve')
        await fx.finish()
        assert [row[0] for row in fx.calls] == ['writer', 'reader']
        writer = fx.calls[0][1]
        assert writer['strategies'][0]['id'] == 'pricing:1' and writer['specialist']['goal'] == '确定所需范围'
        assert fx.calls[1][1]['materials'] == writer
        assert fx.sent == ([] if change else [fx.draft])
        assert fx.attempts()[0]['status'] == ('cancelled' if change else 'completed')
    asyncio.run(run())
