"""Windows plan login and business schedulers with synthetic HTTP and peer I/O only."""
import asyncio
import json
import os

import pytest

import test_reply_assist as replies
from test_ai_plan_entries import text_input
from test_chat_export_formats import ACCOUNT, PEER, rig
from test_chatgpt_plan import context, linked
from test_contact_memory import env, environment
from test_referrals import AGENT, DIRECT, REQUEST, peers
from test_unified_ai import grant, save
from wechat_decrypt_tool.ai import chatgpt
from wechat_decrypt_tool.ai.model_selection import reference

pytestmark = pytest.mark.skipif(os.name != 'nt', reason='Windows account-bound credentials')


async def link_actions(models, state, *features):
    # Restore ModelService.invoke and sign in against the business fixture's own store.
    del models.invoke
    plan = await linked((models, state))
    for feature in features:
        grant(models, feature, ACCOUNT, plan['id'])
    return plan


def check_call(row, profile, feature, source, role, error=None):
    assert (row['account'], row['provider'], row['connection_id']) == (ACCOUNT, 'chatgpt', profile['connection_id'])
    assert (row['feature'], row['source'], row['role']) == (feature, source, role)
    assert (row['profile_id'], row['model'], row['attempt']) == (profile['id'], profile['model'], 1)
    assert row['status'] == ('failed' if error else 'success') and row.get('error_code') == error
    if not error or error == 'output_invalid':
        assert row['response_model'] == profile['model']
        assert row['usage_known'] and row['usage']['total_tokens'] == 50
    else:
        assert not row['usage_known'] and row['request_id'] == 'fixture-late'


@pytest.mark.parametrize('failure', [None, 'draft_limit', 'invalid_review'])
def test_plan_reply_and_quiet_followup_have_independent_reviewers(context, env, monkeypatch, failure):
    async def run():
        _, state = context
        fx = replies.Fixture(env)
        first = await link_actions(fx.models, state, 'auto_reply', 'followup')
        state['catalog'].append(dict(slug='second', display_name='Second', visibility='list', input_modalities=['text']))
        key = first['connection_id']
        await chatgpt.catalog(fx.store, dict(connection_id=key))
        second = chatgpt.save_model(fx.models, key, 'second', first['route']['generation'])
        # Remove only the fixture's local pins. Reverse the roles for the quiet follow-up.
        monkeypatch.setattr(replies, 'CONFIGURE', {})
        save(fx.models, default=reference(first), review=reference(second), followup=reference(second),
             **{'followup.review': reference(first)})
        follow = '有空再聊。'

        def respond(body):
            data = json.loads(text_input(body))
            if 'draft' in data:
                return json.dumps(fx.decision)
            return json.dumps({'body': fx.draft if data['reply_to'] else follow})

        state['respond'] = respond
        await fx.start(follow_up=True, reviewer=None)
        if failure == 'draft_limit':
            state['mode'] = 'stream_limit'
        fx.consume(replies.message(2))
        fx.schedule()
        await fx.finish()
        if failure == 'draft_limit':
            fx.consume()
            fx.wall += 6 * 3600
            fx.schedule(6 * 3600)
            await fx.finish()
            item, = fx.attempts()
            call, = fx.store.list('usage')
            assert [b['model'] for b in state['requests']] == ['listed']
            assert item['status'] == 'failed' and not item['submission_count'] and not fx.sent
            check_call(call, first, 'auto_reply', 'incoming', 'text', 'subscription_sharing_usage_limit_exceeded')
            assert item['error']['code'] == call['error_code']
            return
        assert fx.sent == [fx.draft], fx.attempts()
        invalid_review = failure == 'invalid_review'
        if invalid_review:
            fx.decision = {'safe': True, 'issues': ['fact']}
        fx.wall += 6 * 3600
        fx.schedule(6 * 3600)
        if invalid_review:
            held = await fx.awaiting()
            assert held['draft_review']['error'] == 'output_invalid' and held['submission_count'] == 0
            fx.ar.approve(ACCOUNT, held['id'], PEER, held['draft_digest'], 'reject')
        await fx.finish()
        fx.wall += 3600
        fx.schedule(3600)
        await fx.finish()
        assert fx.sent == ([fx.draft] if invalid_review else [fx.draft, follow])
        wire = state['requests']
        assert [b['model'] for b in wire] == ['listed', 'second', 'second', 'listed']
        assert all(b['stream'] and not b['store'] for b in wire)
        assert [json.loads(text_input(b))['draft'] for b in wire[1::2]] == [fx.draft, follow]
        calls = fx.store.list('usage')
        attempts = fx.attempts()
        assert len(calls) == 4 and len(attempts) == 2
        reply, followup = sorted(attempts, key=lambda item: bool(item.get('follow_up')))
        assert followup['origin'] == reply['id']
        for item, feature, source, writer, reviewer, error in (
            (reply, 'auto_reply', 'incoming', first, second, None),
            (followup, 'followup', 'followup', second, first, 'output_invalid' if invalid_review else None),
        ):
            review, = item['role_models']
            assert item['model']['route']['scope_id'] == review['route']['scope_id'] == PEER
            scoped = {c['role']: c for c in calls if c['task_id'] == item['id']}
            check_call(scoped['text'], writer, feature, source, 'text')
            check_call(scoped['review'], reviewer, feature, source, 'review', error)
            assert item['status'] == ('cancelled' if error else 'completed')
    asyncio.run(run())


@pytest.mark.parametrize('answer', [True, False, None])
def test_plan_referral_agent_decides_once_or_stops_on_stream_error(context, peers, answer):
    async def run():
        _, state = context
        plan = await link_actions(peers.ai.models, state, 'referral')
        if answer is None:
            state['mode'] = 'usage_unavailable'
        else:
            state['output'] = json.dumps({'approve': answer})
        try:
            await peers.arm(AGENT | dict(profile=dict(id=plan['id'], revision=plan['revision'])))
            status = peers.status()
            if answer is None:
                assert not status['running'] and 'ProviderFailure' in status['error'] and not status['items']
            else:
                assert status['running'] and not status['error']
                item, = status['items']
                assert item['state'] == ('icebreaker_draft' if answer else 'manual')
                await peers.tick()
            assert len(peers.accepted) == int(answer is True) and not peers.outgoing
            body, = state['requests']
            assert body['model'] == 'listed' and body['stream'] and not body['store']
            assert json.loads(text_input(body)) == dict(recommendation=DIRECT, related=[], applicant=dict(
                username=REQUEST.username, nickname=REQUEST.nickname, verification=REQUEST.verification))
            call, = peers.ai.store.list('usage')
            check_call(call, plan, 'referral', 'incoming', 'text',
                       'subscription_sharing_usage_unavailable' if answer is None else None)
        finally:
            await peers.service.stop()
    asyncio.run(run())
