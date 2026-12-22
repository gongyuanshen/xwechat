"""D6: real local HTTP, app-lock epoch, scheduler and durable journal with synthetic peer I/O."""
import asyncio
from dataclasses import asdict, replace
import json
from types import SimpleNamespace

import httpx
import pytest

from test_chat_export_formats import ACCOUNT, PEER, ROOM, SECOND, rig
from test_contact_memory import env, environment
from test_referral_policy import DIRECT, ITEM, NOW, msg
from wechat_decrypt_tool.ai import referrals
from wechat_decrypt_tool.ai.referral_records import KIND, ReferralError, Record, records
from wechat_decrypt_tool.ai.providers import ProviderFailure
from wechat_decrypt_tool.api import app
from wechat_decrypt_tool.native_send.errors import NativeSendUnknownError
from wechat_decrypt_tool.native_send.models import FriendAcceptReceipt, MAX_FRIEND_REMARK_CHARS
from wechat_decrypt_tool.snapshot_registry import require_account_idle, SnapshotRegistryError
from wechat_decrypt_tool.wechat_ui_bridge import WeChatWindowBinding, ControlledTextReceipt

PATH = '/api/ai/referrals'
BINDING = WeChatWindowBinding(77, 101.0, 101, native_account_id=ACCOUNT)
BASE = dict(account=ACCOUNT, confirmed=True, binding=asdict(BINDING), mode='always',
            introducers=[PEER], profile=None)
AGENT = BASE | dict(mode='agent', profile={'id': 'judge', 'revision': 1})
REQUEST = replace(ITEM, account=ACCOUNT)


class Peers:
    def __init__(self, env):
        from wechat_decrypt_tool.ai.providers import ModelService
        from test_unified_ai import grant
        self.ai = SimpleNamespace(store=env.ai, models=ModelService(env.ai))
        self.ai.models.invoke = self.invoke
        env.ai.put('profile', dict(name='judge', model='judge', revision=1, protocol='openai', provider='custom',
                   base_url='https://judge.invalid/v1', api_key='', context_window=8192), id='judge')
        grant(self.ai.models, 'referral', ACCOUNT, 'judge')
        self.now = NOW
        self.rows = [REQUEST]
        self.chats = {PEER: [msg(DIRECT, sender=PEER)]}
        self.outgoing, self.accepted, self.judgments = [], [], []
        self.friend_state = 'server_accepted'
        self.member = True
        self.uncertain = False
        self.answer = True
        self.after_judge = None
        self.reads = 0
        self.service = self.new()

    def new(self):
        return referrals.ReferralService(self.ai, self, self, self, self.contact, clock=lambda: self.now)

    def contact(self, account, name):
        assert account == ACCOUNT
        return name in (PEER, SECOND) or (name == ITEM.username and self.member)

    def list_send_windows(self, account):
        assert account == ACCOUNT
        return [BINDING]

    def validate_window_binding(self, binding, *, account):
        assert binding == BINDING and account == ACCOUNT

    async def start(self, account):
        assert account == ACCOUNT

    def verify_binding(self, account, binding):
        assert account == ACCOUNT and binding == {'source_dir': 'synthetic-root'}

    async def verify(self, account, binding):
        self.verify_binding(account, binding)

    async def introductions(self, account, owner, introducers, start, binding):
        assert account == owner == ACCOUNT and start == self.now - 7 * 86400
        self.reads += 1
        return {'source_dir': 'synthetic-root'}, {n: list(self.chats[n]) for n in introducers}

    def list_pending(self, account):
        assert account == ACCOUNT
        return list(self.rows)

    async def accept(self, **data):
        self.accepted.append(data)
        assert data['remark'] == '转介绍 · ' + PEER and list(data['labels']) == ['转介绍']
        assert data['expected_native_account_id'] == ACCOUNT and data['expected_db_storage_path'] == 'synthetic-root'
        assert data['request_id'] == REQUEST.request_id and data['fingerprint'] == REQUEST.fingerprint
        assert self.status()['items'][0]['state'] == 'accepting'
        if isinstance(self.friend_state, Exception):
            raise self.friend_state
        return FriendAcceptReceipt(data['operation_id'], REQUEST.request_id, ACCOUNT,
                                   'wrong' if self.friend_state == 'wrong' else REQUEST.username, self.friend_state)

    async def send_controlled_text(self, *, check_before_send, verify_before_submit, persist_submission, **data):
        await check_before_send()
        verify_before_submit()
        persist_submission()
        assert self.status()['items'][0]['state'] == 'sending'
        self.outgoing.append(data)
        if self.uncertain:
            raise NativeSendUnknownError('合成测试：未取得回执', stage='fixture')
        return ControlledTextReceipt(account=ACCOUNT, session_id=data['session_id'], target_name=data['target_name'],
            run_id=data['run_id'], status='server_accepted', evidence=dict(status='server_accepted'), duration_ms=1,
            timestamp=self.now, operation_id='send-1', segments=[{'operation_id': 'send-1', 'confirmation': 'server_accepted'}])

    async def invoke(self, profile, prompt, **kwargs):
        self.judgments.append(json.loads(prompt))
        if self.after_judge:
            self.after_judge()
        if isinstance(self.answer, Exception):
            raise self.answer
        return {'approve': self.answer}

    def status(self):
        return self.service.status(ACCOUNT)

    async def arm(self, body=BASE):
        policy = referrals.Policy(**{k: body[k] for k in ('mode', 'introducers', 'profile')})
        epoch, blocked = referrals.get_credential_vault().authorize_request()
        assert not blocked
        data = await self.service.start(ACCOUNT, policy, BINDING, epoch)
        assert data['running']
        await self.first()

    async def first(self):
        # Let the newly scheduled watcher run, then wait for the same exclusive action queue.
        await asyncio.sleep(0)
        async with self.service.lock:
            return self.status()

    async def tick(self):
        async with self.service.lock:
            await self.service.scan(self.service.run)

    def body(self, action='approve'):
        entry, = self.status()['items']
        return dict(account=ACCOUNT, id=entry['id'], revision=entry['revision'], action=action)

    async def decide(self, action='approve'):
        return await self.service.decide(**self.body(action), epoch=self.service.run.epoch)


@pytest.fixture
def peers(env, monkeypatch):
    fx = Peers(env)
    monkeypatch.setattr(referrals, '_service', fx.service)
    return fx


def test_http_explicit_arm_then_direct_match_single_scoped_icebreaker_and_no_restart(peers, env):
    async def run():
        fx = peers
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                     base_url='http://127.0.0.1') as client:
            initial = await client.get(PATH, params={'account': ACCOUNT})
            assert initial.status_code == 200 and initial.headers['Cache-Control'] == 'no-store'
            assert initial.json() == dict(account=ACCOUNT, mode='off', running=False, items=[], saved=None,
                                          introducers=[], profile=None, error=None)
            assert not fx.reads and not fx.accepted
            for bad in (dict(confirmed=False), dict(mode='off'), dict(introducers=[]), dict(introducers=[ROOM]),
                        dict(introducers=[PEER, PEER]), dict(mode='agent'), dict(profile=AGENT['profile']),
                        dict(fingerprint='bogus'), dict(binding=asdict(BINDING) | {'native_account_id': ''})):
                result = await client.post(PATH + '/start', json=BASE | bad)
                assert result.status_code in (409, 422), result.text
            assert not fx.reads and not fx.accepted
            started = await client.post(PATH + '/start', json=BASE)
            assert started.status_code == 200, started.text
            try:
                result = await fx.first()
                assert result['running'] and result['items'][0]['state'] == 'icebreaker_draft', result
                assert len(fx.accepted) == 1 and not fx.outgoing and not fx.judgments
                with pytest.raises(SnapshotRegistryError):
                    require_account_idle(env.root)
                state = await client.get(PATH, params={'account': ACCOUNT})
                for text in [REQUEST.request_id, REQUEST.fingerprint, DIRECT, REQUEST.verification]:
                    assert text not in state.text
                assert DIRECT not in json.dumps(env.ai.list(KIND), ensure_ascii=False)
                assert (await client.post(PATH + '/start', json=BASE)).status_code == 409
                body = fx.body()
                for bad, status in [(dict(revision=body['revision'] + 1), 409), (dict(draft='替换'), 422),
                                    (dict(username=SECOND), 422), (dict(action='accept'), 422)]:
                    assert (await client.post(PATH + '/decision', json=body | bad)).status_code == status
                fx.member = False
                assert (await client.post(PATH + '/decision', json=body)).status_code == 409
                assert not fx.outgoing
                fx.member = True
                results = await asyncio.gather(*(client.post(PATH + '/decision', json=body) for _ in range(2)))
                assert sorted(r.status_code for r in results) == [200, 409]
                assert fx.status()['items'][0]['state'] == 'completed'
                assert [x['session_id'] for x in fx.outgoing] == [REQUEST.username]
                await fx.tick()
                assert len(fx.accepted) == 1
                response = await client.post(PATH + '/stop', json=dict(account=ACCOUNT))
                assert response.status_code == 200 and response.json()['mode'] == 'off'
            finally:
                await fx.service.stop()
            require_account_idle(env.root)
            fx.service = fx.new()
            assert not fx.status()['running']
            await fx.arm()
            await fx.service.stop()
            assert len(fx.outgoing) == len(fx.accepted) == 1
    asyncio.run(run())


def test_referrals_read_start_stop_and_decisions_are_all_local_only(peers):
    async def run():
        remote = httpx.ASGITransport(app=app, client=('192.0.2.100', 8123))
        async with httpx.AsyncClient(transport=remote, base_url='http://127.0.0.1') as client:
            assert (await client.get(PATH, params=dict(account=ACCOUNT))).status_code == 403
            for op, body in [('start', BASE), ('stop', dict(account=ACCOUNT)), ('trial', {}), ('save', {}), ('reception', {}),
                             ('decision', dict(account=ACCOUNT, id='f'*64, revision=1, action='dismiss'))]:
                assert (await client.post(PATH + '/' + op, json=body)).status_code == 403
            assert not peers.reads and not peers.accepted and not peers.outgoing
    asyncio.run(run())


def test_saved_rule_and_trial_never_arm_read_live_chats_or_invoke_a_model(peers, env):
    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                     base_url='http://127.0.0.1') as client:
            policy = dict(mode='always', introducers=[PEER, SECOND], profile=None)
            body = dict(account=ACCOUNT, policy=policy)
            saved = await client.post(PATH + '/save', json=body | dict(revision=0))
            assert saved.status_code == 200, saved.text
            assert saved.json()['saved'] == body | dict(revision=1)
            assert (await client.post(PATH + '/save', json=body | dict(revision=0))).status_code == 409
            for mode, chats, verdict in [
                ('always', {PEER: [DIRECT]}, 'matched'),
                ('always', {PEER: ['我让小张加你']}, 'verify'),
                ('always', {PEER: ['我让小张（wxid_other）加你']}, 'manual'),
                ('always', {PEER: [DIRECT], SECOND: ['我让小张（wxid_other）加你']}, 'manual'),
                ('always', {SECOND: ['wxid_b 不是我介绍的'], PEER: [DIRECT]}, 'manual'),
                ('agent', {PEER: [DIRECT]}, 'verify'),
            ]:
                sample = dict(username=ITEM.username, nickname=ITEM.nickname,
                              verification=ITEM.verification, conversations=chats)
                result = await client.post(PATH + '/trial', json=dict(
                    account=ACCOUNT, sample=sample, policy=policy | dict(mode=mode)))
                assert result.status_code == 200, result.text
                data = result.json()
                assert data['verdict'] == verdict and len(data['reasons']) >= 2 and data['next_step']
                if mode == 'agent':
                    assert '模型待复核' in data['next_step']
            assert (await client.post(PATH + '/trial', json=body | dict(
                sample=sample | dict(conversations={'other': [DIRECT]})))).status_code == 422
            service = peers.new()
            assert service.status(ACCOUNT) == saved.json()
            assert service.status(SECOND)['saved'] is None
            assert peers.service.run is service.run is None
            assert not peers.reads and not peers.accepted and not peers.outgoing and not peers.judgments
            assert DIRECT not in str(env.ai.list(referrals.RULES))
            env.ai.put(referrals.RULES, body | dict(policy={}), id=ACCOUNT)
            assert (await client.get(PATH, params={'account': ACCOUNT})).status_code == 409
            assert (await client.post(PATH + '/start', json=BASE)).status_code == 409
            assert not peers.reads
    asyncio.run(run())


@pytest.mark.parametrize('outcome', ['skip', 'approve', 'uncertain'])
def test_greeting_is_versioned_and_never_arms_reception(peers, env, tmp_path, outcome):
    from wechat_decrypt_tool.native_send.ledger import NativeIntentLedger
    from wechat_decrypt_tool.native_send.models import compute_native_content_sha256

    async def run():
        await peers.arm()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                     base_url='http://127.0.0.1') as client:
            before = peers.body()
            text = '你好，感谢联系！'
            assert peers.status()['items'][0]['accepted']
            for change in [dict(action='edit', greeting='  '), dict(action='approve', greeting=text)]:
                assert (await client.post(PATH + '/decision', json=before | change)).status_code == 422
            response = await client.post(PATH + '/decision', json=before | dict(action='edit', greeting=text))
            assert response.status_code == 200, response.text
            assert response.json()['items'][0]['draft'] == text
            assert (await client.post(PATH + '/decision', json=before)).status_code == 409
            assert not peers.outgoing
            if outcome == 'skip':
                await peers.decide('skip')
                assert not peers.outgoing and peers.status()['items'][0]['state'] == 'skipped'
            elif outcome == 'approve':
                await peers.decide()
                assert len(peers.outgoing) == 1 and peers.outgoing[0]['content'] == text
                assert peers.status()['items'][0]['state'] == 'completed'
            else:
                peers.uncertain = True
                with pytest.raises(NativeSendUnknownError):
                    await peers.decide()
                await peers.service.stop()
                peers.service = peers.new()
                row, = peers.status()['items']
                assert row['accepted'] and row['state'] == 'needs_review' and row['draft'] == text
                epoch, _ = referrals.get_credential_vault().authorize_request()
                ledger = peers.service.ledger = NativeIntentLedger(tmp_path / 'referral.ledger')
                for action in ['approve', 'skip', 'receipt']:
                    with pytest.raises(ReferralError):
                        await peers.service.decide(**peers.body(action), epoch=epoch)
                intent = peers.outgoing[0]['intent_id']
                op = ledger.reserve_message_intent(account=ACCOUNT, recipient=REQUEST.username, intent_id=intent,
                                                   content_sha256=compute_native_content_sha256(text)).entry.operation_id
                ledger.persist_submission(op)
                with pytest.raises(ReferralError, match='仍未确认'):
                    await peers.service.decide(**peers.body('receipt'), epoch=epoch)
                assert peers.status()['items'][0]['draft'] == text
                ledger.mark_message_server_accepted(op)
                await peers.service.decide(**peers.body('receipt'), epoch=epoch)
                assert peers.status()['items'][0]['state'] == 'completed'
                assert len(peers.outgoing) == 1
            row, = peers.status()['items']
            data = dict(account=ACCOUNT, id=row['id'], revision=row['revision'], username=REQUEST.username, confirmed=True)
            endpoint = PATH + '/reception'
            for change in [dict(confirmed=False), dict(confirmed=1), dict(username=PEER), dict(revision=1)]:
                assert (await client.post(endpoint, json=data | change)).status_code in (409, 422)
            peers.member = False
            assert (await client.post(endpoint, json=data)).status_code == 409
            peers.member = True
            assert (await client.post(endpoint, json=data)).status_code == 200
            assert not env.ai.list('auto_reply_config')
            assert len(peers.accepted) == 1 and len(peers.outgoing) == (outcome != 'skip')
        await peers.service.stop()
    asyncio.run(run())


@pytest.mark.parametrize('outcome', ['confirm', 'negative', 'withdraw', 'reject', 'revised', 'lost'])
def test_ambiguity_waits_for_manual_release_then_unique_incoming_identity(peers, outcome):
    async def run():
        fx = peers
        fx.chats[PEER] = [msg('我让小张加你', sender=PEER)]
        await fx.arm(AGENT)
        try:
            first, = fx.status()['items']
            assert first['state'] == 'confirm_draft' and REQUEST.username in first['draft']
            assert not fx.accepted and not fx.outgoing and not fx.judgments
            if outcome == 'reject':
                await fx.decide('dismiss')
                await fx.tick()
                assert not fx.outgoing and fx.status()['items'][0]['state'] == 'dismissed'
                return
            if outcome == 'revised':
                fx.rows = [replace(REQUEST, fingerprint='c' * 64)]
                with pytest.raises(ReferralError):
                    await fx.decide()
                assert not fx.outgoing
                return
            if outcome == 'lost':
                fx.uncertain = True
                with pytest.raises(NativeSendUnknownError):
                    await fx.decide()
                assert fx.status()['items'][0]['state'] == 'needs_review'
                await fx.tick()
                with pytest.raises(ReferralError):
                    await fx.decide()
                assert len(fx.outgoing) == 1 and not fx.accepted
                return
            await fx.decide()
            assert fx.status()['items'][0]['state'] == 'waiting'
            assert [x['session_id'] for x in fx.outgoing] == [PEER]
            fx.now += 3
            fx.chats[PEER][:0] = [msg('确认是 wxid_b', NOW + 1, ACCOUNT), msg('确认是 wxid_b', NOW, PEER)]
            await fx.tick()
            assert not fx.judgments and not fx.accepted
            if outcome == 'withdraw':
                fx.chats[PEER].clear()
            else:
                reply = '确认是 wxid_b' if outcome == 'confirm' else '不是 wxid_b'
                fx.chats[PEER].insert(0, msg(reply, NOW + 2, PEER))
            await fx.tick()
            if outcome != 'confirm':
                assert not fx.accepted and not fx.judgments and fx.status()['items'][0]['state'] == 'manual'
                return
            assert len(fx.accepted) == len(fx.judgments) == 1
            assert fx.status()['items'][0]['state'] == 'icebreaker_draft'
            await fx.decide()
            assert [x['session_id'] for x in fx.outgoing] == [PEER, REQUEST.username]
            assert fx.outgoing[0]['intent_id'] != fx.outgoing[1]['intent_id']
        finally:
            await fx.service.stop()
    asyncio.run(run())


@pytest.mark.parametrize('scenario', ['expired', 'future', 'conflict', 'duplicates', 'veto', 'model_error',
                                      'model_changed', 'change', 'late_retraction', 'lock', 'wrong_account'])
def test_admission_requires_fresh_unambiguous_account_bound_evidence(peers, env, scenario):
    async def run():
        fx = peers
        body = AGENT
        if scenario == 'expired':
            fx.now += 7 * 86400
        elif scenario == 'future':
            fx.rows = [replace(REQUEST, received_at=NOW + 1)]
        elif scenario == 'conflict':
            fx.chats[SECOND] = [msg(DIRECT, sender=SECOND)]
            body = AGENT | dict(introducers=[PEER, SECOND])
        elif scenario == 'duplicates':
            fx.rows.append(replace(REQUEST, request_id='again'))
        elif scenario == 'veto':
            fx.answer = False
        elif scenario == 'model_error':
            fx.answer = ProviderFailure('must not be logged')
        elif scenario == 'model_changed':
            fx.after_judge = lambda: env.ai.put('profile', env.ai.get('profile', 'judge') | {'revision': 2})
        elif scenario == 'change':
            fx.after_judge = lambda: fx.rows.clear()
        elif scenario == 'late_retraction':
            fx.after_judge = lambda: fx.chats[PEER].insert(0, msg('请勿通过', NOW, PEER))
        elif scenario == 'lock':
            fx.after_judge = env.vault.lock_session
        elif scenario == 'wrong_account':
            fx.rows = [replace(REQUEST, account=SECOND)]
        await fx.arm(body)
        try:
            assert not fx.accepted and not fx.outgoing
            data = fx.status()
            if scenario in ('conflict', 'duplicates', 'veto'):
                assert data['items'][0]['state'] == 'manual'
            elif scenario in ('expired', 'future'):
                assert data['items'] == [] and not fx.judgments
            else:
                assert not data['running'] and data['error'] and 'must not be logged' not in data['error']
        finally:
            await fx.service.stop()
    asyncio.run(run())


@pytest.mark.parametrize('body', [BASE, AGENT])
def test_applicant_denial_blocks_even_a_direct_introduction(peers, body):
    async def run():
        peers.rows = [replace(REQUEST, verification='我不是小张，我不认识你说的介绍人。')]
        await peers.arm(body)
        try:
            await peers.tick()
            item, = peers.status()['items']
            assert item['state'] == 'manual' and '矛盾' in item['detail']
            assert not peers.accepted and not peers.outgoing and not peers.judgments
        finally:
            await peers.service.stop()
    asyncio.run(run())


@pytest.mark.parametrize('segments', [
    [], [{'operation_id': 'another', 'confirmation': 'server_accepted'}],
    [{'operation_id': 'send-1', 'confirmation': 'outcome_unknown'}],
])
def test_inconsistent_greeting_receipt_retains_the_draft_and_blocks_replay(peers, segments):
    send = peers.send_controlled_text

    async def malformed(**kwargs):
        return replace(await send(**kwargs), segments=segments)

    async def run():
        peers.send_controlled_text = malformed
        await peers.arm()
        try:
            before, = peers.status()['items']
            await peers.decide()
            await peers.tick()
            after, = peers.status()['items']
            assert after['state'] == 'needs_review' and after['draft'] == before['draft']
            with pytest.raises(ReferralError):
                await peers.decide()
            assert len(peers.outgoing) == 1
        finally:
            await peers.service.stop()
    asyncio.run(run())


@pytest.mark.parametrize('state', ['outcome_unknown', 'wrong', 'not_attempted', OSError('unclear')])
def test_acceptance_is_never_replayed_even_with_different_request_and_on_restart(peers, state):
    async def run():
        fx = peers
        fx.friend_state = state
        await fx.arm()
        await fx.service.stop()
        assert fx.status()['items'][0]['state'] == ('manual' if state == 'not_attempted' else 'needs_review')
        fx.service = fx.new()
        fx.rows = [replace(REQUEST, request_id='changed', fingerprint='c' * 64)]
        await fx.arm()
        try:
            if state != 'not_attempted':
                with pytest.raises(ReferralError):
                    await fx.decide()
                await fx.decide('dismiss')
            await fx.tick()
            assert len(fx.accepted) == 1 and not fx.outgoing
        finally:
            await fx.service.stop()
    asyncio.run(run())


@pytest.mark.parametrize('stage', ['sending', 'accepting'])
def test_journal_recovers_only_to_review_without_releasing_approved_work(peers, env, stage):
    fx = peers
    row = Record.create(ACCOUNT, REQUEST, {'introducer': PEER})
    row.advance(env.ai, stage, 'interrupted', operation_id='known', draft='keep-on-recovery')
    fx.new()
    after, = records(env.ai, ACCOUNT)
    assert after.state == 'needs_review' and after.draft == 'keep-on-recovery' and after.operation_id == 'known'
    assert not fx.accepted and not fx.outgoing
    with pytest.raises(ReferralError):
        row.advance(env.ai, 'sending', 'duplicate')


def test_stopping_or_changing_owner_aborts_pending_approval_without_losing_draft(peers, env):
    async def run():
        fx = peers
        await fx.arm()
        body = fx.body()
        epoch = fx.service.run.epoch
        with pytest.raises(ReferralError):
            await fx.service.stop(SECOND)
        env.vault.lock_session()
        with pytest.raises(ReferralError):
            await fx.service.decide(**body, epoch=epoch)
        await fx.service.stop()
        assert not fx.outgoing and fx.status()['items'][0]['state'] == 'icebreaker_draft'
    asyncio.run(run())


@pytest.mark.parametrize('policy', [BASE, AGENT])
def test_only_model_judgment_calls_the_selected_recipient(peers, monkeypatch, policy):
    from test_chat_minutes import _completion
    del peers.ai.models.invoke
    wire = []

    def respond(request):
        body = json.loads(request.content)
        assert str(request.url) == 'https://judge.invalid/v1/chat/completions'
        wire.append(body['model'])
        return httpx.Response(200, json=_completion(body, {'approve': False})[2])

    monkeypatch.setattr(httpx.AsyncHTTPTransport, 'handle_async_request',
                        httpx.MockTransport(respond).handle_async_request)

    async def run():
        await peers.arm(policy)
        try:
            logs = peers.ai.store.list('usage', ACCOUNT)
            if policy['mode'] == 'always':
                assert not wire and not logs
                assert peers.accepted
            else:
                assert wire == ['judge'] and len(logs) == 1
                assert not peers.accepted and not peers.outgoing
                assert peers.status()['items'][0]['state'] == 'manual'
                assert (logs[0]['feature'], logs[0]['source'], logs[0]['role'], logs[0]['recipient_host']) == (
                    'referral', 'incoming', 'text', 'judge.invalid')
        finally:
            await peers.service.stop()
    asyncio.run(run())


def test_trial_rejects_invalid_applicant_chars_and_policy_enforces_remark_length_at_entry(peers):
    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                     base_url='http://127.0.0.1') as client:
            policy = dict(mode='always', introducers=[PEER], profile=None)
            for bad_username in ('wxid.dot', 'wxid:colon', '-wxid_dash'):
                sample = dict(username=bad_username, nickname='小张', verification='我是小张',
                              conversations={PEER: [f'我让小张（{bad_username}）加你']})
                res = await client.post(PATH + '/trial', json=dict(account=ACCOUNT, policy=policy, sample=sample))
                assert res.status_code == 422, res.text
                assert '没有与申请人一致的有效推荐' not in res.text

            max_introducer_len = MAX_FRIEND_REMARK_CHARS - len(referrals.REMARK_PREFIX)
            assert max_introducer_len == 122
            exact_introducer = 'a' * max_introducer_len
            too_long_introducer = 'a' * (max_introducer_len + 1)

            ok_policy = dict(mode='always', introducers=[exact_introducer], profile=None)
            saved = await client.post(PATH + '/save', json=dict(account=ACCOUNT, revision=0, policy=ok_policy))
            assert saved.status_code == 200, saved.text
            trial_ok = await client.post(PATH + '/trial', json=dict(
                account=ACCOUNT,
                policy=ok_policy,
                sample=dict(username=ITEM.username, nickname=ITEM.nickname,
                            verification=ITEM.verification, conversations={exact_introducer: [DIRECT]}),
            ))
            assert trial_ok.status_code == 200 and trial_ok.json()['verdict'] == 'matched', trial_ok.text

            bad_policy = dict(mode='always', introducers=[too_long_introducer], profile=None)
            assert (await client.post(PATH + '/save', json=dict(account=ACCOUNT, revision=1, policy=bad_policy))).status_code == 422
            assert (await client.post(PATH + '/start', json=BASE | dict(introducers=[too_long_introducer]))).status_code == 422
            assert (await client.post(PATH + '/trial', json=dict(
                account=ACCOUNT,
                policy=bad_policy,
                sample=dict(username=ITEM.username, nickname=ITEM.nickname,
                            verification=ITEM.verification, conversations={too_long_introducer: [DIRECT]}),
            ))).status_code == 422
            assert not peers.reads and not peers.accepted
    asyncio.run(run())


def test_stranger_trial_with_empty_conversations_returns_manual_and_keeps_strict_id_validation(peers):
    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                     base_url='http://127.0.0.1') as client:
            for mode in ('always', 'agent'):
                policy = dict(mode=mode, introducers=[PEER], profile=None)
                res = await client.post(PATH + '/trial', json=dict(
                    account=ACCOUNT,
                    policy=policy,
                    sample=dict(username='wxid_stranger', nickname='陌生人', verification='你好', conversations={}),
                ))
                assert res.status_code == 200, res.text
                data = res.json()
                assert data['verdict'] == 'manual' and len(data['reasons']) >= 2 and data['next_step']
                assert any('陌生人' in reason for reason in data['reasons'])
            policy = dict(mode='always', introducers=[PEER], profile=None)
            for bad_username in ('wxid.dot', 'wxid:colon', PEER, ACCOUNT, 'group@chatroom'):
                res = await client.post(PATH + '/trial', json=dict(
                    account=ACCOUNT,
                    policy=policy,
                    sample=dict(username=bad_username, nickname='陌生人', verification='你好', conversations={}),
                ))
                assert res.status_code == 422, res.text
            empty_lines = await client.post(PATH + '/trial', json=dict(
                account=ACCOUNT,
                policy=policy,
                sample=dict(username='wxid_stranger', nickname='陌生人', verification='你好', conversations={PEER: []}),
            ))
            assert empty_lines.status_code == 422
            assert not peers.reads and not peers.accepted and not peers.judgments
    asyncio.run(run())


@pytest.mark.parametrize('resolution,expected_state', [
    ('observed_sent', 'reviewed_sent'),
    ('confirmed_not_sent', 'dismissed'),
])
def test_greeting_receipt_reconciliation_distinguishes_reviewed_sent_from_dismissed(peers, tmp_path, resolution, expected_state):
    from wechat_decrypt_tool.native_send.ledger import NativeIntentLedger
    from wechat_decrypt_tool.native_send.models import compute_native_content_sha256

    async def run():
        await peers.arm()
        try:
            peers.uncertain = True
            with pytest.raises(NativeSendUnknownError):
                await peers.decide()
            await peers.service.stop()
            row, = peers.status()['items']
            assert row['state'] == 'needs_review' and row['accepted'] is True and row['can_confirm_accepted'] is False
            ledger = peers.service.ledger = NativeIntentLedger(tmp_path / f'{resolution}.ledger')
            intent = peers.outgoing[0]['intent_id']
            op = ledger.reserve_message_intent(account=ACCOUNT, recipient=REQUEST.username, intent_id=intent,
                                               content_sha256=compute_native_content_sha256(row['draft'])).entry.operation_id
            ledger.persist_submission(op)
            ledger.mark_message_outcome_unknown(op)
            ledger.review_message_operation(op, resolution=resolution, note='verified in WeChat')
            epoch, _ = referrals.get_credential_vault().authorize_request()
            with pytest.raises(ReferralError):
                await peers.service.decide(**peers.body('confirm_accepted'), epoch=epoch)
            await peers.service.decide(**peers.body('receipt'), epoch=epoch)
            after, = peers.status()['items']
            assert after['state'] == expected_state and after['accepted'] is True and after['draft'] == ''
        finally:
            await peers.service.stop()
    asyncio.run(run())


def test_uncertain_accept_requires_manual_confirmation_and_contact_check_to_unlock_reception(peers):
    async def run():
        peers.friend_state = 'outcome_unknown'
        await peers.arm()
        await peers.service.stop()
        row, = peers.status()['items']
        assert row['state'] == 'needs_review' and row['accepted'] is False and row['can_confirm_accepted'] is True
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                     base_url='http://127.0.0.1') as client:
            reception_body = dict(account=ACCOUNT, id=row['id'], revision=row['revision'],
                                  username=REQUEST.username, confirmed=True)
            assert (await client.post(PATH + '/reception', json=reception_body)).status_code == 409

            peers.member = False
            decision_body = dict(account=ACCOUNT, id=row['id'], revision=row['revision'], action='confirm_accepted')
            assert (await client.post(PATH + '/decision', json=decision_body)).status_code == 409
            assert peers.status()['items'][0]['state'] == 'needs_review'
            assert peers.status()['items'][0]['accepted'] is False

            peers.member = True
            confirmed = await client.post(PATH + '/decision', json=decision_body)
            assert confirmed.status_code == 200, confirmed.text
            updated, = confirmed.json()['items']
            assert updated['state'] == 'skipped' and updated['accepted'] is True and updated['can_confirm_accepted'] is False
            assert len(peers.accepted) == 1 and not peers.outgoing

            unlocked = await client.post(PATH + '/reception', json=reception_body | dict(revision=updated['revision']))
            assert unlocked.status_code == 200, unlocked.text
    asyncio.run(run())


def test_confirm_accepted_is_blocked_for_uncertain_introducer_question(peers):
    async def run():
        peers.chats[PEER] = [msg('我让小张加你', sender=PEER)]
        await peers.arm()
        try:
            peers.uncertain = True
            with pytest.raises(NativeSendUnknownError):
                await peers.decide()
            row, = peers.status()['items']
            assert row['state'] == 'needs_review' and row['accepted'] is False and row['can_confirm_accepted'] is False
            with pytest.raises(ReferralError):
                await peers.decide('confirm_accepted')
            assert not peers.accepted
        finally:
            await peers.service.stop()
    asyncio.run(run())
