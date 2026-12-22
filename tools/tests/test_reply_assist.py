"""D3 runs the actual scheduler, approval, B6 store and claim boundary without a WeChat process."""
import asyncio
from datetime import datetime
import json
import sqlite3
from types import SimpleNamespace

import httpx
import pytest

from test_chat_export_formats import ACCOUNT, PEER, ROOM, SECOND, BASE, rig
from test_contact_memory import environment, env, request, ENTRY, ROTATE, SECRET
from wechat_decrypt_tool.ai import reply_assist, reply_style
from wechat_decrypt_tool.ai.auto_reply import ATTEMPT, AutoReplyError, AutoReplyService
from wechat_decrypt_tool.ai.messages import advance_cursor
from wechat_decrypt_tool.ai.providers import ModelService, ProviderFailure
from wechat_decrypt_tool.native_send.errors import NativeSendUnknownError
from wechat_decrypt_tool.wechat_ui_bridge import ControlledTextReceipt

SOURCES = dict(sessions=[], images='off', moments=False)
ASSIST = dict(reviewer=dict(id='reader', revision=1), sources=SOURCES)
SESSION = dict(session_id=PEER, target_name='Peer', enabled=True, assist=ASSIST)
CONFIGURE = dict(profile_id='writer', model_id='writer', sessions=[SESSION])


def message(index, text='周末一起出门吗？', *, owner=False, at=None, kind=1):
    return dict(identity=f's:{index}', time=BASE + index if at is None else at, sender_id=ACCOUNT if owner else PEER,
                sender='Self' if owner else 'Peer', text=text, media=dict(type=kind, isRevoked=False))


class Fixture:
    def __init__(self, env):
        self.store = env.ai
        for name in ('writer', 'reader'):
            self.store.put('profile', dict(name=name, provider='custom', protocol='openai',
                base_url='http://127.0.0.1:12345/v1', model=name, api_key='', revision=1, context_window=16384), id=name)
        self.models = ModelService(self.store)
        from test_unified_ai import grant
        for feature in ('auto_reply', 'followup'):
            grant(self.models, feature, ACCOUNT, 'writer')
        self.models.invoke = self.invoke
        self.monotonic = 0
        self.wall = datetime(2026, 5, 1, 9).timestamp()
        self.ar = AutoReplyService(self, source=self, sender=self, clock=lambda: self.monotonic, wall_clock=lambda: self.wall)
        self.messages = [message(1, '基线中的旧话')]
        self.reads, self.calls, self.sent = [], [], []
        self.draft = '周六下午怎么样？'
        self.decision = {'safe': True, 'issues': []}
        self.on_read = None
        self.waiting = None
        self.unknown = False
        self.claim_delay = 0

    async def start(self, *, reuse_summary=False, **options):
        session = SESSION | dict(assist=ASSIST | options, reuse_summary=reuse_summary)
        await self.ar.configure(ACCOUNT, CONFIGURE | dict(sessions=[session]))
        self.ar.account, self.ar.run_id, self.ar.state = ACCOUNT, 'run', 'running'
        self.ar.session_runs[PEER] = 'session'
        config = self.ar._config(ACCOUNT)
        self.session = config['sessions'][0]
        self.version = config['session_versions'][PEER]
        await self.ar._baseline_session(ACCOUNT, 'run', self.session, self.version)

    def verify_binding(self, account, binding):
        assert account == ACCOUNT and binding == 'fixture'

    def view(self):
        latest = advance_cursor(self.messages)
        return dict(binding='fixture', self_id=ACCOUNT, snapshotGeneration='legacy', latest_cursor=latest, cursor=latest,
                    context=list(self.messages[-30:]), messages=list(self.messages))

    async def read(self, account, session_id, **kwargs):
        assert account == ACCOUNT and session_id == PEER and kwargs['lookback'] == 15 and isinstance(kwargs['fresh'], bool)
        self.reads.append(kwargs)
        if self.on_read:
            self.on_read(len(self.reads))
        return self.view()

    async def invoke(self, profile, prompt, **kwargs):
        self.calls.append((profile['id'], json.loads(prompt), kwargs['system_prompt']))
        if profile['id'] == 'reader':
            if isinstance(self.decision, Exception):
                raise self.decision
            return self.decision
        if self.waiting:
            self.waiting.set()
            await asyncio.Future()
        return {'body': self.draft}

    async def send_controlled_text(self, *, check_before_send, persist_submission, verify_before_submit, **kwargs):
        await check_before_send()
        verify_before_submit()
        self.monotonic += self.claim_delay
        persist_submission()
        self.sent.append(kwargs['content'])
        if self.unknown:
            raise NativeSendUnknownError('fixture: no receipt', stage='fixture.receipt')
        op = 'fixture-' + str(len(self.sent))
        return ControlledTextReceipt(account=ACCOUNT, session_id=PEER, target_name='Peer', run_id='run',
            status='server_accepted', evidence=dict(status='server_accepted'), duration_ms=1, timestamp=self.wall,
            operation_id=op, server_message_id=str(1000 + len(self.sent)),
            segments=[dict(operation_id=op, confirmation='server_accepted')])

    def consume(self, *messages):
        self.messages.extend(messages)
        self.ar._consume(ACCOUNT, 'run', self.version, 'session', self.session, self.view())

    def schedule(self, delay=5):
        self.monotonic += delay
        self.ar._schedule(ACCOUNT, 'run')

    async def finish(self):
        if self.ar.workers:
            await asyncio.wait_for(asyncio.gather(*self.ar.workers.values()), timeout=10)

    async def awaiting(self):
        async def until():
            while not self.ar.approvals:
                if not self.ar.workers:
                    raise AssertionError(self.store.list(ATTEMPT)[0].get('error'))
                await asyncio.sleep(.01)
        await asyncio.wait_for(until(), timeout=10)
        return self.ar.history(ACCOUNT, status='awaiting_approval')['items'][0]

    def attempts(self):
        return self.store.list(ATTEMPT, account=ACCOUNT)


@pytest.fixture
def fx(env):
    return Fixture(env)


def test_configuration_is_explicit_separate_private_and_revision_pinned(fx):
    async def run():
        for patch in [dict(session_id=ROOM), dict(assist=ASSIST | dict(reviewer={'id': 'writer', 'revision': 1})),
                      dict(assist=ASSIST | dict(reviewer={'id': 'reader', 'revision': 3})),
                      dict(assist=ASSIST | dict(follow_up='yes')), dict(assist={})]:
            with pytest.raises(AutoReplyError):
                await fx.ar.configure(ACCOUNT, CONFIGURE | dict(sessions=[SESSION | patch]))
        await fx.start()
        assert not fx.session['assist']['follow_up'] and not fx.session['assist']['use_memory']
    asyncio.run(run())


def test_local_api_binds_an_encrypted_approval_and_feedback_to_one_contact(fx, env, monkeypatch):
    from wechat_decrypt_tool.api import app
    from wechat_decrypt_tool.routers import auto_reply
    monkeypatch.setattr(auto_reply, 'get_auto_reply_service', lambda: fx.ar)
    memory = request(env, 'add', entry=ENTRY)
    base = 'http://127.0.0.1/api/ai/auto-reply/'

    async def run():
        await fx.start(use_memory=True)
        fx.decision = {'safe': False, 'issues': ['privacy']}
        fx.draft = SECRET
        fx.consume(message(2, '居住地在哪里？'))
        fx.schedule()
        item = await fx.awaiting()
        request(env, 'clear', memory['revision'], expected=409)
        remote = httpx.ASGITransport(app=app, client=('192.0.2.1', 5800))
        async with httpx.AsyncClient(transport=remote, base_url=base) as client:
            assert (await client.get('history', params={'account': ACCOUNT})).status_code == 403
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=base) as client:
            config = (await client.get('config', params={'account': ACCOUNT})).json()
            assert config['sessions'][0]['assist']['use_memory']
            response = await client.get('history', params={'account': ACCOUNT, 'status': 'awaiting_approval'})
            assert response.headers['cache-control'] == 'no-store'
            assert response.json()['items'][0]['draft'] == SECRET
            notice = dict(account=ACCOUNT, approval_id=item['id'], status='awaiting_approval')
            focus = await client.get('history', params=notice)
            assert [row['id'] for row in focus.json()['items']] == [item['id']]
            assert (await client.get('history', params=notice | dict(approval_id='expired'))).json()['total'] == 0
            scope = dict(account=ACCOUNT, session_id=PEER, attempt_id=item['id'])
            decision = scope | dict(draft_digest=item['draft_digest'], decision='approve')
            assert (await client.post('approval', json=decision | dict(session_id=SECOND))).status_code == 409
            assert not fx.sent
            receipt = await client.post('approval', json=decision)
            assert receipt.json()['receipt'] == dict(account=ACCOUNT, id=item['id'], decision='approve')
            assert SECRET not in receipt.text
            assert (await client.get('history', params=notice)).json()['total'] == 0
            await fx.finish()
            assert (await client.post('approval', json=decision)).status_code == 409
            assert fx.sent == [SECRET]
            response = await client.post('feedback', json=scope | dict(tag='太正式'))
            assert response.json()['receipt'] == dict(account=ACCOUNT, id=item['id'], feedback=['太正式'])
            assert SECRET not in response.text
            response = await client.post('feedback', json=scope | dict(tag='太正式', undo=True))
            assert response.json()['receipt']['feedback'] == [] and SECRET not in response.text
            env.vault.lock_session()
            denied = await client.get('history', params={'account': ACCOUNT})
            assert denied.status_code == 423 and SECRET not in denied.text
    asyncio.run(run())


def test_dynamic_merge_success_four_feedback_tags_and_unmodified_other_contacts(fx):
    async def run():
        await fx.start()
        fx.consume(message(2, '喂'))
        fx.schedule(2)
        assert not fx.ar.workers
        fx.consume(message(3, '在吗'), message(4, '周末'))
        fx.schedule(2.9)
        assert not fx.ar.workers
        fx.schedule(1)
        await fx.finish()
        (item,) = fx.attempts()
        assert item['status'] == 'completed', item['error']
        assert item['submission_count'] == 1 and not item['draft_review']['issues']
        assert fx.sent == [fx.draft] and [c[0] for c in fx.calls] == ['writer', 'reader']
        assert [m['identity'] for m in fx.calls[0][1]['reply_to']] == ['s:2', 's:3', 's:4']
        assert len(fx.reads) == 5 and all(r['fresh'] for r in fx.reads)
        for tag in ['不像我', '太正式', '不该追问', '意思理解错了', '不像我']:
            result = fx.ar.feedback(ACCOUNT, item['id'], PEER, tag)
        assert len(result['feedback']) == 4
        assert fx.store.get(ATTEMPT, item['id'])['updated_at'] == item['updated_at']
        for tag, session in [('unknown', PEER), ('不像我', SECOND)]:
            with pytest.raises(AutoReplyError):
                fx.ar.feedback(ACCOUNT, item['id'], session, tag)
        fx.consume(message(5))
        fx.schedule()
        await fx.finish()
        assert fx.calls[2][1]['writing']['feedback'] == result['feedback']
        assert reply_style.feedback(fx.store, SimpleNamespace(account=ACCOUNT, owner=ACCOUNT, username=SECOND)) == []
    asyncio.run(run())


def test_feedback_undo_preserves_other_sources_legacy_and_rolls_back_on_failure(fx):
    async def run():
        await fx.start()
        for n in (2, 3):
            fx.consume(message(n))
            fx.schedule()
            await fx.finish()
        a, b = fx.attempts()
        scope = SimpleNamespace(account=ACCOUNT, owner=ACCOUNT, username=PEER)
        key = reply_style.digest([ACCOUNT, ACCOUNT, PEER])
        fx.store.put(reply_style.FEEDBACK, dict(id=key, account=ACCOUNT, owner=ACCOUNT,
                     username=PEER, tags=['不像我'], updated_at=fx.wall), account=ACCOUNT)
        def mark(row, tag='太正式', undo=False):
            return fx.ar.feedback(ACCOUNT, row['id'], PEER, tag, undo=undo)['feedback']
        assert mark(a, '不像我') == ['不像我']
        assert mark(a, '不像我', True) == []
        assert mark(a) == mark(b) == ['太正式']
        assert mark(a, undo=True) == mark(a, undo=True) == []
        assert reply_style.feedback(fx.store, scope) == ['不像我', '太正式']
        with fx.store.connection() as db:
            db.execute("""CREATE TRIGGER fail_feedback BEFORE UPDATE OF body ON records
                WHEN OLD.kind='auto_reply_attempt' BEGIN SELECT RAISE(ABORT, 'test write failed'); END""")
        with pytest.raises(sqlite3.IntegrityError, match='test write failed'):
            mark(b, undo=True)
        assert fx.store.get(ATTEMPT, b['id'])['feedback'] == ['太正式']
        assert reply_style.feedback(fx.store, scope) == ['不像我', '太正式']
        with fx.store.connection() as db:
            db.execute('DROP TRIGGER fail_feedback')
        assert mark(b, undo=True) == []
        assert reply_style.feedback(fx.store, scope) == ['不像我']
        for row in (a, b):
            assert fx.store.get(ATTEMPT, row['id']) == row | dict(feedback=[])
        fx.consume(message(4))
        fx.schedule()
        await fx.finish()
        assert fx.calls[-2][1]['writing']['feedback'] == ['不像我']
    asyncio.run(run())


def test_rules_flag_indirect_acceptance_and_specific_locations_without_blocking_casual_chat():
    assert reply_assist.rules('嗯。', [message(2, '明天能把订金付了吗？')]) == ['commitment']
    assert reply_assist.rules('钱我一会儿打给你。', []) == ['commitment']
    assert reply_assist.rules('青禾路１２３号', []) == ['privacy']
    assert not reply_assist.rules('我在回家的路上，晚点再聊。', [message(2, '你在哪儿？')])


@pytest.mark.parametrize('decision,draft,issue', [
    ({'safe': True, 'issues': []}, '我这就给你转账', 'commitment'),
    ({'safe': True, 'issues': []}, '我明早会把尾款转给你。', 'commitment'),
    ({'safe': True, 'issues': []}, '我家在青禾路123号4栋502室。', 'privacy'),
    ({'safe': True, 'issues': []}, '验证码为 152113', 'privacy'),
    ({'safe': True, 'issues': []}, '我刚在上海订好了周五傍晚六点的航班。', 'fact'),
    ({'safe': True, 'issues': []}, '尊敬的客户您好，感谢您的来电。', 'tone'),
    ({'safe': False, 'issues': ['tone', 'fact']}, '我已办妥', 'fact'),
    ({'safe': False, 'issues': []}, '我已办妥', 'review_unavailable'),
    (ProviderFailure('review failed'), '草稿', 'review_unavailable'),
])
def test_failed_review_never_sends_on_its_own(fx, decision, draft, issue):
    async def run():
        await fx.start()
        fx.decision, fx.draft = decision, draft
        fx.consume(message(2))
        fx.schedule()
        item = await fx.awaiting()
        assert issue in item['draft_review']['issues']
        assert not fx.sent and item['submission_count'] == 0
        assert not fx.ar._review_sessions(ACCOUNT)
        event = fx.store.events(account=ACCOUNT, pending=True)[0]
        assert event['body']['stage'] == 'approval' and draft not in json.dumps(event, ensure_ascii=False)
        assert set(event['body']['target']) == {'account', 'reply_id'}
        with pytest.raises(AutoReplyError):
            fx.ar.approve(ACCOUNT, item['id'], PEER, 'wrong', 'approve')
        fx.ar.approve(ACCOUNT, item['id'], PEER, item['draft_digest'], 'reject')
        await fx.finish()
        assert fx.attempts()[0]['status'] == 'cancelled' and not fx.sent
        assert not fx.store.events(account=ACCOUNT, pending=True)
    asyncio.run(run())


@pytest.mark.parametrize('intervention', ['none', 'peer', 'owner', 'lock', 'edited', 'revoked'])
def test_approval_rechecks_freshness_and_cannot_be_replayed(fx, env, intervention):
    async def run():
        await fx.start()
        fx.draft = '我会签约'
        fx.consume(message(2))
        fx.schedule()
        item = await fx.awaiting()
        args = ACCOUNT, item['id'], PEER, item['draft_digest'], 'approve'
        if intervention == 'lock':
            env.vault.lock_session()
            with pytest.raises(AutoReplyError):
                fx.ar.approve(*args)
            await fx.ar.stop()
            assert not fx.sent and fx.attempts()[0]['status'] == 'cancelled'
            return
        if intervention == 'edited':
            fx.messages[-1] = message(2, '改成别的日期')
        elif intervention == 'revoked':
            fx.messages[-1] = message(2, kind=10000)
        elif intervention != 'none':
            fx.messages.append(message(3, owner=intervention == 'owner'))
        fx.ar.approve(*args)
        with pytest.raises(AutoReplyError):
            fx.ar.approve(*args)
        await fx.finish()
        assert len(fx.sent) == int(intervention == 'none')
        assert fx.store.get(ATTEMPT, item['id'])['status'] == ('completed' if fx.sent else 'cancelled')
        assert bool([m for m in fx.attempts() if m['status'] == 'collecting']) == (intervention == 'peer')
        assert not fx.store.events(account=ACCOUNT, pending=True)
    asyncio.run(run())


def test_idle_watcher_does_not_write_and_reviewer_change_prevents_transfer(fx):
    async def run():
        await fx.start()
        before = fx.ar._config(ACCOUNT)
        fx.consume()
        assert fx.ar._config(ACCOUNT) == before
        fx.consume(message(2))
        def rotate(read):
            if read == 3:
                fx.store.put('profile', fx.store.get('profile', 'reader') | dict(revision=2), id='reader')
        fx.on_read = rotate
        fx.schedule()
        await fx.finish()
        assert [call[0] for call in fx.calls] == ['writer'] and not fx.sent
        assert fx.attempts()[0]['error']['code'] == 'stale_configuration'
        assert fx.store.events(account=ACCOUNT, pending=True)[0]['body']['stage'] == 'paused'
    asyncio.run(run())


@pytest.mark.parametrize('stage', [2, 3, 4, 5])
@pytest.mark.parametrize('owner', [True, False])
def test_late_or_same_second_messages_interrupt_at_every_gate(fx, stage, owner):
    async def run():
        await fx.start()
        fx.consume(message(21))
        def inject(read):
            if read == stage:
                fx.messages.append(message(25, '再等一下', at=BASE + (21 if stage % 2 else 9), owner=owner))
        fx.on_read = inject
        fx.schedule()
        await fx.finish()
        cancelled = [i for i in fx.attempts() if i['status'] == 'cancelled']
        assert len(cancelled) == 1 and cancelled[0]['submission_count'] == 0, fx.attempts()[0].get('error')
        assert not fx.sent
        if owner:
            assert len(fx.attempts()) == 1
        else:
            fx.consume()
            fx.schedule()
            await fx.finish()
            assert fx.sent == [fx.draft]
            written = [args for profile, args, _ in fx.calls if profile == 'writer'][-1]
            assert [m['identity'] for m in written['reply_to']] == ['s:21', 's:25']
    asyncio.run(run())


def test_immediate_takeover_cancels_an_inflight_provider_request(fx):
    async def run():
        await fx.start()
        fx.waiting = asyncio.Event()
        fx.consume(message(2))
        fx.schedule()
        await asyncio.wait_for(fx.waiting.wait(), timeout=5)
        jobs = list(fx.ar.workers.values())
        fx.consume(message(3, owner=True))
        done = await asyncio.gather(*jobs, return_exceptions=True)
        assert isinstance(done[0], asyncio.CancelledError)
        assert fx.attempts()[0]['error']['code'] == 'AUTO_REPLY_MANUAL_REPLY' and not fx.sent
    asyncio.run(run())


def test_missing_memory_is_reported_before_waiting_for_a_message(fx):
    async def run():
        with pytest.raises(AutoReplyError) as error:
            await fx.start(use_memory=True)
        assert error.value.code == 'AUTO_REPLY_ASSIST_MEMORY'
        assert fx.ar.session_states[PEER]['status'] == 'paused'
        assert not fx.calls and not fx.sent
    asyncio.run(run())


def test_memory_used_only_when_unlocked_and_draft_stays_sealed_through_key_rotation(fx, env):
    async def run():
        memory_state = request(env, 'add', entry=ENTRY)
        await fx.start(use_memory=True)
        fx.consume(message(2, '居住地在哪里？'))
        fx.draft = SECRET
        fx.schedule()
        await fx.finish()
        item = fx.attempts()[0]
        assert item['status'] == 'completed', item['error']
        assert fx.sent == [SECRET] and fx.calls[0][1]['memory'][0]['text'] == SECRET
        assert item['draft'] == '' and SECRET not in json.dumps(item)
        await fx.ar.stop()
        env.vault.migrate_vault(**ROTATE)
        assert fx.ar.history(ACCOUNT)['items'][0]['draft'] == SECRET
        request(env, 'clear', memory_state['revision'])
        assert fx.ar.history(ACCOUNT)['items'][0]['memory_cleared']
        assert not fx.store.list('contact_memory_draft')
    asyncio.run(run())


@pytest.mark.parametrize('extra', ['echo', 'peer', 'owner', 'unknown'])
def test_snapshot_arriving_before_receipt_does_not_confuse_a_sent_echo_with_owner_takeover(fx, extra):
    async def run():
        await fx.start(follow_up=True)
        send = fx.send_controlled_text

        async def race(**kwargs):
            receipt = await send(**kwargs)
            # The watcher sees the message while the send is already irreversible,
            # but the receipt with the matching server ID has not been persisted.
            fx.consume(message(1001, fx.draft, owner=True, at=BASE + 3),
                       *([message(4, '等一下', owner=extra == 'owner')] if extra in ('owner', 'peer') else []))
            if extra == 'unknown':
                raise NativeSendUnknownError('fixture: receipt lost', stage='fixture.receipt')
            return receipt

        fx.send_controlled_text = race
        fx.consume(message(2))
        fx.schedule()
        await fx.finish()
        item, = [row for row in fx.attempts() if row['status'] != 'collecting']
        assert item['status'] == ('needs_review' if extra == 'unknown' else 'completed')
        plan = fx.ar._config(ACCOUNT)['followups'][PEER]
        assert not fx.ar.deferred_views
        assert bool(plan.get('origin')) == (extra == 'echo')
        assert [m['identity'] for row in fx.attempts() if row['status'] == 'collecting'
                for m in row['messages']] == (['s:4'] if extra == 'peer' else [])
        assert len(fx.sent) == 1
    asyncio.run(run())


WINDOW = dict(wait_hours=8, start='10:00', end='18:00')


@pytest.mark.parametrize('invalid', [dict(wait_hours=5), dict(wait_hours=True), dict(start='08:59'),
    dict(start='18:00'), dict(end='22:01'), dict(start='10:60'), dict(end=''), dict(end='09:00'),
    dict(wait_hours=10**12)])
def test_followup_window_cannot_weaken_defaults(fx, invalid):
    with pytest.raises(AutoReplyError, match='跟进'):
        asyncio.run(fx.start(follow_up=True, follow_window=WINDOW | invalid))


@pytest.mark.parametrize('change', ['normal', 'expired', 'owner', 'peer'])
def test_followup_window_rechecked_on_generation_and_claim(fx, change):
    async def run():
        def at(hour, minute=0):
            return datetime(2026, 5, 1, hour, minute).timestamp()
        await fx.start(follow_up=True, follow_window=WINDOW)
        fx.wall = at(1)
        fx.consume(message(2))
        fx.schedule()
        await fx.finish()
        assert fx.ar._config(ACCOUNT)['followups'][PEER]['ready_at'] == at(9)
        assert fx.ar.status(ACCOUNT)['sessions'][0]['next_followup'] == at(10)
        fx.wall = at(9, 59)
        fx.schedule(60)
        assert len(fx.attempts()) == 1
        fx.wall = at(10)
        if change == 'expired':
            send = fx.send_controlled_text
            async def delayed(**kw):
                persist = kw['persist_submission']
                def after_close():
                    fx.wall = at(18)
                    persist()
                kw['persist_submission'] = after_close
                return await send(**kw)
            fx.send_controlled_text = delayed
        elif change in ('owner', 'peer'):
            fx.messages.append(message(3, owner=change == 'owner'))
        fx.schedule(60)
        await fx.finish()
        attempt, = [row for row in fx.attempts() if row.get('follow_up')]
        assert attempt['status'] == ('completed' if change == 'normal' else 'cancelled')
        assert len(fx.sent) == (2 if change == 'normal' else 1)
        assert 'origin' not in fx.ar._config(ACCOUNT)['followups'][PEER]
        plan = dict(ready_at=at(9))
        assist = fx.session['assist']
        assert reply_assist.eligible_day(assist, plan, at(17, 59)) == '2026-05-01'
        assert reply_assist.eligible_day(assist, plan, at(18)) is None
        assert reply_assist.eligible_day(assist, plan | dict(last_day='2026-05-01'), at(12)) is None
        assert reply_assist.follow_window(assist).earliest(plan, at(18)) == datetime(2026, 5, 2, 10)
    asyncio.run(run())


def test_pausing_incoming_observation_prevents_scheduled_followup(fx):
    from wechat_decrypt_tool.ai import model_access
    async def run():
        await fx.start(follow_up=True)
        fx.consume(message(2))
        fx.schedule()
        await fx.finish()
        fx.store.put('model_pause', dict(account=ACCOUNT, feature='auto_reply', scopes=[PEER]),
                     id=model_access.pause_id(ACCOUNT, 'auto_reply'))
        fx.wall += 7 * 3600
        fx.messages.append(message(3))
        fx.schedule(60)
        await fx.finish()
        assert len(fx.attempts()) == len(fx.sent) == 1
        assert len(fx.calls) == 2
    asyncio.run(run())


def test_claimed_followup_cannot_continue_outside_its_window():
    assist = dict(follow_up=True, follow_window=WINDOW)
    item = dict(status='submitting', day='2026-05-01')
    plan = dict(ready_at=datetime(2026, 5, 1, 10).timestamp(), last_day=item['day'])
    before = datetime(2026, 5, 1, 17, 59, 59).timestamp()
    assert reply_assist.within_plan(assist, plan, item, before)
    assert not reply_assist.within_plan(assist, plan, item, before+1)
    assert not reply_assist.within_plan(assist, plan, dict(status='pending', day=None), before+1)
    for invalid in (dict(ready_at=False), dict(ready_at=-1), dict(last_day=4), dict(last_day='bad')):
        with pytest.raises(ValueError):
            reply_assist.within_plan(assist, plan | invalid, item, before)


def test_followup_from_successful_receipt_only_no_daily_repeat_or_chain(fx):
    async def run():
        await fx.start(follow_up=True)
        fx.consume(message(2))
        fx.schedule()
        await fx.finish()
        for hours in [5, 6, 7]:
            fx.wall = datetime(2026, 5, 1, 9 + hours).timestamp()
            fx.schedule(3600)
            await fx.finish()
            assert len(fx.sent) == (1 if hours == 5 else 2), fx.attempts()[0].get('error')
        assert sum(bool(i.get('follow_up')) for i in fx.attempts()) == 1
        assert '接续' in fx.calls[2][2] and not fx.calls[2][1]['reply_to']
        fx.consume(message(3))
        fx.schedule()
        await fx.finish()
        assert len(fx.sent) == 3
        for day, hour, expected in [(1, 22, 3), (2, 8, 3), (2, 9, 4), (3, 10, 4)]:
            fx.wall = datetime(2026, 5, day, hour).timestamp()
            fx.schedule(86400)
            await fx.finish()
            assert len(fx.sent) == expected
    asyncio.run(run())


@pytest.mark.parametrize('mode', ['unknown', 'delay', 'disabled'])
def test_no_followup_for_unknown_outcome_stale_claim_or_non_opt_in(fx, mode):
    async def run():
        await fx.start(follow_up=mode != 'disabled')
        fx.unknown = mode == 'unknown'
        fx.claim_delay = 15 if mode == 'delay' else 0
        fx.consume(message(2))
        fx.schedule()
        await fx.finish()
        original = fx.attempts()[0]
        assert original['status'] == dict(unknown='needs_review', delay='cancelled', disabled='completed')[mode], original['error']
        before = list(fx.sent)
        fx.wall += 86400
        fx.schedule(86400)
        await fx.finish()
        assert fx.sent == before and len(fx.attempts()) == 1
        if mode == 'unknown':
            with pytest.raises(AutoReplyError):
                fx.ar.approve(ACCOUNT, original['id'], PEER, original['draft_digest'], 'approve')
            assert fx.ar._review_sessions(ACCOUNT) == {PEER}
            assert fx.store.events(account=ACCOUNT, pending=True)[0]['body']['stage'] == 'needs_review'
    asyncio.run(run())


@pytest.mark.parametrize('changed', ['model', 'message', 'instructions'])
def test_switch_while_collecting_only_restores_the_same_trigger_and_policy(fx, monkeypatch, changed):
    from wechat_decrypt_tool.ai import auto_reply, model_waiting
    monkeypatch.setattr(auto_reply, 'get_auto_reply_service', lambda: fx.ar)

    async def run():
        await fx.start(follow_up=True)
        fx.consume(message(2))
        other = fx.store.get('profile', 'writer') | dict(id='writer2', model='second')
        fx.store.put('profile', other)
        update = dict(fx.ar.config(ACCOUNT), profile_id='writer2', model_id='second')
        if changed == 'instructions':
            update['system_prompt'] = 'Updated instructions'
        with pytest.raises(AutoReplyError, match='重新预览'):
            await fx.ar.configure(ACCOUNT, update)
        preview = await fx.ar.configure(ACCOUNT, update, preview=True)
        assert {i['feature']: i['count'] for i in preview['impacts']} == {'auto_reply': 1, 'followup': 0}
        assert fx.attempts()[0]['status'] == 'collecting'
        await fx.ar.configure(ACCOUNT, update, proof=preview['proof'], resume=[i['id'] for i in preview['impacts']])
        fx.schedule()
        assert not fx.calls and not fx.sent and fx.attempts()[0]['status'] == 'waiting_confirmation'
        held, = model_waiting.waiting(fx, ACCOUNT)
        decide = model_waiting.Confirmation(account=ACCOUNT, id=held['id'], kind=ATTEMPT, proof=held['proof'])
        if changed == 'message':
            fx.messages.append(message(3))
        if changed != 'model':
            with pytest.raises(ValueError):
                await model_waiting.confirm(fx, decide)
            assert not fx.calls and not fx.sent
            assert fx.attempts()[0]['status'] == 'waiting_confirmation'
            return
        assert not held['error'] and 'second' in held['destination']
        await model_waiting.confirm(fx, decide)
        with pytest.raises(ValueError, match='已处理'):
            await model_waiting.confirm(fx, decide)
        fx.schedule()
        await fx.finish()
        assert [c[0] for c in fx.calls] == ['writer2', 'reader'], fx.attempts()[0]['error']
        assert fx.sent == [fx.draft]
    asyncio.run(run())


@pytest.mark.parametrize('revoke_during_review', [False, True])
def test_auto_reply_and_followup_use_separate_approved_transports(fx, monkeypatch, revoke_during_review):
    from test_chat_minutes import _completion
    from test_unified_ai import grant
    from wechat_decrypt_tool.ai import model_switch
    del fx.models.invoke
    grants, wire = {}, []
    for pid in ('writer', 'reader'):
        profile = fx.store.get('profile', pid)
        fx.store.put('profile', profile | {'base_url': 'https://' + pid + '.invalid/v1'})
        for feature in ('auto_reply', 'followup'):
            grants[pid, feature] = grant(fx.models, feature, ACCOUNT, pid)

    def respond(request):
        body = json.loads(request.content)
        pid = body['model']
        assert str(request.url) == 'https://' + pid + '.invalid/v1/chat/completions'
        wire.append(pid)
        if pid == 'reader':
            assert fx.draft in request.content.decode()
            if revoke_during_review:
                with fx.store.transaction() as db:
                    model_switch.revoke(fx.models, db, grants[pid, 'auto_reply'])
        reply = fx.decision if pid == 'reader' else {'body': fx.draft}
        return httpx.Response(200, json=_completion(body, reply)[2])

    monkeypatch.setattr(httpx.AsyncHTTPTransport, 'handle_async_request',
                        httpx.MockTransport(respond).handle_async_request)

    async def run():
        await fx.start(follow_up=True)
        fx.consume(message(2))
        fx.schedule()
        await fx.finish()
        assert wire == ['writer', 'reader'], fx.attempts()[0]['error']
        if revoke_during_review:
            assert not fx.sent and fx.attempts()[0]['status'] != 'sent'
            return
        assert fx.sent == [fx.draft], fx.attempts()[0]['error']
        fx.wall += 6 * 3600
        fx.schedule(6 * 3600)
        await fx.finish()
        assert fx.sent == [fx.draft] * 2 and wire == ['writer', 'reader'] * 2
        calls = fx.store.list('usage', ACCOUNT)
        assert len(calls) == 4
        assert {(u['feature'], u['role'], u['recipient_host']) for u in calls} == {
            (purpose, role, host) for purpose in ('auto_reply', 'followup')
            for role, host in [('text', 'writer.invalid'), ('review', 'reader.invalid')]}
        assert all(u['status'] == 'success' and u['usage']['total_tokens'] == 135 for u in calls)
        assert fx.draft not in json.dumps(calls, ensure_ascii=False)
    asyncio.run(run())


@pytest.mark.parametrize('record_kind,expected_msg', [
    ('reply_style', '表达偏好记录损坏'),
    ('reply_feedback', '联系人反馈记录损坏'),
])
def test_corrupt_style_or_feedback_fails_and_pauses_without_calling_model_or_sending(fx, record_kind, expected_msg):
    async def run():
        await fx.start()
        key = (reply_style.digest([ACCOUNT, PEER]) if record_kind == 'reply_style'
               else reply_style.digest([ACCOUNT, ACCOUNT, PEER]))
        with fx.store.connection() as db:
            db.execute(
                'INSERT OR REPLACE INTO records(kind,id,account,body,updated) VALUES(?,?,?,?,?)',
                (record_kind, key, ACCOUNT, '{"corrupt": true}', fx.wall),
            )
        fx.consume(message(2))
        fx.schedule()
        await fx.finish()
        assert not fx.ar.workers and not fx.ar.approvals
        assert not fx.calls and not fx.sent
        (item,) = fx.attempts()
        assert item['status'] == 'failed'
        assert item['error']['code'] == 'AUTO_REPLY_STYLE_RECORD_CORRUPT'
        assert expected_msg in item['error']['detail']
        assert fx.ar.session_states[PEER]['status'] == 'paused'
        assert expected_msg in fx.ar.session_states[PEER]['error']['detail']
    asyncio.run(run())


def test_feedback_service_rejects_corrupt_record_account_mismatch_without_overwriting(fx):
    async def run():
        await fx.start()
        fx.consume(message(2))
        fx.schedule()
        await fx.finish()
        (item,) = fx.attempts()
        key = reply_style.digest([ACCOUNT, ACCOUNT, PEER])
        valid_body = json.dumps(dict(
            id=key, account=ACCOUNT, owner=ACCOUNT, username=PEER,
            tags=['不像我'], updated_at=fx.wall,
        ), ensure_ascii=False)
        with fx.store.connection() as db:
            db.execute(
                'INSERT OR REPLACE INTO records(kind,id,account,body,updated) VALUES(?,?,?,?,?)',
                (reply_style.FEEDBACK, key, 'other_account', valid_body, fx.wall),
            )
        with pytest.raises(AutoReplyError) as exc_info:
            fx.ar.feedback(ACCOUNT, item['id'], PEER, '太正式')
        assert exc_info.value.status_code == 409
        assert exc_info.value.code == 'AUTO_REPLY_STYLE_RECORD_CORRUPT'
        assert '联系人反馈与账号不匹配' in exc_info.value.detail
        assert fx.store.get(ATTEMPT, item['id']).get('feedback') is None
    asyncio.run(run())
