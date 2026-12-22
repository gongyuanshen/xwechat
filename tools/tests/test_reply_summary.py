"""Use the real model routing and audit store with an isolated transport."""
import asyncio
from contextlib import closing
import json
import sqlite3
from time import perf_counter
from unittest.mock import AsyncMock
import uuid

import httpx
import pytest

from test_chat_export_formats import ACCOUNT, PEER, SECOND, rig
from test_chat_minutes import _completion
from test_contact_memory import environment, env, FIRST, FIRST_ID
from test_reply_assist import fx, message, ATTEMPT, CONFIGURE, SOURCES
from wechat_decrypt_tool.ai import reply_summary, usage_trends
from wechat_decrypt_tool.ai.auto_reply import AutoReplyError
from wechat_decrypt_tool.ai.providers import ProviderFailure
from wechat_decrypt_tool.ai.schemas import Point


def history():
    return [message(i, '旧报价 126 元' if i == 2 else f'记录 {i}，' + '上次讨论的是周末去哪里碰面。' * 6)
            for i in range(1, 25)]


def test_equal_history_serialized_inputs_and_extra_usage(fx, monkeypatch):
    del fx.models.invoke
    wire = []

    def respond(request):
        assert request.url.host == '127.0.0.1'
        payload = json.loads(request.content)
        messages = payload['messages']
        summary = reply_summary.SYSTEM in messages[0]['content']
        wire.append((len(request.content), 'summary' if summary else payload['model']))
        if summary:
            content = messages[-1]['content']
            rows = json.loads(content if isinstance(content, str) else content[0]['text'])
            result = dict(text='讨论了周末见面的安排。', sources=[rows[0]['identity']])
        elif payload['model'] == 'reader':
            result = dict(safe=False, issues=['intent'])
        else:
            result = dict(body='周六见。')
        response = _completion(payload, result)[2]
        del response['usage']
        return httpx.Response(200, json=response)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, 'handle_async_request',
                        httpx.MockTransport(respond).handle_async_request)

    async def run():
        measurements = {}
        for mode in ('off', 'cold', 'reuse'):
            if mode != 'reuse':
                fx.messages = history()
                await fx.start(reuse_summary=mode == 'cold')
                fx.consume(message(25, '几点到？'))
                seed, = [r for r in fx.attempts() if r['status'] == 'collecting']
            else:
                # A fresh synthetic attempt over exactly the same input. Reject all three approvals.
                fx.store.put(ATTEMPT, seed | dict(id=uuid.uuid4().hex), account=ACCOUNT)
            wire.clear()
            start = perf_counter()
            fx.schedule()
            item = await fx.awaiting()
            elapsed = perf_counter() - start
            fx.ar.approve(ACCOUNT, item['id'], PEER, item['draft_digest'], 'reject')
            await fx.finish()
            calls = [u for u in fx.store.list('usage', ACCOUNT) if u['task_id'] == item['id']]
            assert len(calls) == len(wire)
            assert all(u['status'] == 'success' and u['feature'] == 'auto_reply' for u in calls)
            assert [kind for _, kind in wire] == ['summary'] * (3 if mode == 'cold' else 0) + ['writer', 'reader']
            if mode == 'off':
                assert 'summary_segments' not in item
                await fx.ar.stop(ACCOUNT)
            else:
                assert len(item['summary_segments']) == 3
                assert all(s['reused'] == (mode == 'reuse') and s['used'] for s in item['summary_segments'])
                assert '讨论了周末见面的安排' not in json.dumps(item, ensure_ascii=False)
            measurements[mode] = dict(request_bytes=sum(n for n, _ in wire), calls=len(wire),
                                      elapsed_ms=round(elapsed * 1000, 2))
        assert measurements['reuse']['request_bytes'] < measurements['off']['request_bytes']
        assert not fx.sent
        totals = usage_trends.trends(fx.store, ACCOUNT, 7)['totals']
        assert totals['calls'] == totals['unknown_usage_calls'] == 9
        print('SUMMARY_BENCH', json.dumps(measurements))
    asyncio.run(run())


@pytest.mark.parametrize('failure', ['source', 'blank', 'unavailable', 'withdrawn', 'during_review', 'hidden'])
def test_bad_summary_or_removed_quote_never_reaches_submission(fx, env, failure):
    async def run():
        fx.messages = history()
        await fx.start(reuse_summary=True, sources=SOURCES | dict(sessions=[SECOND] if failure == 'hidden' else []))
        fx.consume(message(25))
        original = fx.models.invoke
        requests = []
        async def invoke(profile, prompt, **kwargs):
            if kwargs['schema'] is Point:
                requests.append(prompt)
                if failure == 'hidden':
                    with closing(sqlite3.connect(env.root / 'session.db')) as db, db:
                        db.execute('UPDATE SessionTable SET is_hidden=1 WHERE username=?', (SECOND,))
                if failure == 'unavailable':
                    raise ProviderFailure('测试服务拒绝访问', reason='forbidden')
                if failure == 'withdrawn':
                    fx.messages[7]['media']['isRevoked'] = True
                return dict(text=' ' if failure == 'blank' else '旧报价 126 元',
                            sources=['unknown' if failure == 'source' else json.loads(prompt)[0]['identity']])
            if failure == 'during_review' and profile['id'] == 'reader':
                fx.messages[1]['media']['isRevoked'] = True
            return await original(profile, prompt, **kwargs)
        fx.models.invoke = invoke
        fx.schedule()
        await fx.finish()
        item, = fx.attempts()
        assert not fx.sent and not item['submission_count'] and not fx.ar.summaries
        if failure == 'withdrawn':
            assert len(requests) == 1
        if failure != 'hidden':
            assert '摘要' in item['error']['detail']
        assert item['status'] == ('cancelled' if failure in ('withdrawn', 'during_review', 'hidden') else 'failed')
        if failure != 'during_review':
            assert not fx.calls
    asyncio.run(run())


def test_plain_reply_lock_epoch_changed_during_summary(fx, env):
    async def run():
        session = dict(session_id=PEER, target_name='Peer', enabled=True, reuse_summary=True)
        await fx.ar.configure(ACCOUNT, CONFIGURE | dict(sessions=[session]))
        fx.ar.account, fx.ar.run_id, fx.ar.state = ACCOUNT, 'run', 'running'
        fx.ar.session_runs[PEER] = 'session'
        fx.session, fx.version = fx.ar.config(ACCOUNT)['sessions'][0], 1
        fx.messages = history()
        fx.read = AsyncMock(side_effect=lambda *a, **kw: fx.view())
        await fx.ar._baseline_session(ACCOUNT, 'run', fx.session, fx.version)
        fx.consume(message(25))
        async def invoke(profile, prompt, **kwargs):
            assert kwargs['schema'] is Point
            env.vault.lock_session()
            env.vault.unlock_session(FIRST, FIRST_ID)
            return dict(text='周六见。', sources=[json.loads(prompt)[0]['identity']])
        fx.models.invoke = invoke
        fx.schedule()
        await fx.finish()
        item, = fx.attempts()
        assert item['error']['code'] == 'AUTO_REPLY_LOCKED', item['error']
        assert not fx.ar.summaries and not fx.sent
    asyncio.run(run())


def test_summary_is_invalidated_during_approval_and_rebuilt_without_the_quote(fx):
    async def run():
        fx.messages = history()
        await fx.start(reuse_summary=True)
        original = fx.models.invoke
        async def invoke(profile, prompt, **kwargs):
            if kwargs['schema'] is Point:
                return dict(text='旧报价 126 元' if '旧报价' in prompt else '周末见面', sources=[json.loads(prompt)[0]['identity']])
            return await original(profile, prompt, **kwargs)
        fx.models.invoke = invoke
        fx.decision = dict(safe=False, issues=['intent'])
        fx.consume(message(25))
        fx.schedule()
        item = await fx.awaiting()
        assert '旧报价' in str(fx.calls[0])
        fx.messages[1]['media']['isRevoked'] = True
        with pytest.raises(AutoReplyError, match='摘要覆盖的消息'):
            await fx.ar.check_draft(ACCOUNT, item['id'], PEER, item['draft_digest'])
        await fx.finish()
        assert not fx.sent and not fx.ar.summaries
        fx.decision = dict(safe=True, issues=[])
        fx.consume(message(26))
        fx.schedule()
        await fx.finish()
        assert len(fx.calls) == 4 and '旧报价' not in str(fx.calls[2:]) and fx.sent == [fx.draft]
    asyncio.run(run())


def test_sliding_window_reuses_intact_blocks_and_drops_revoked_text(fx):
    async def run():
        fx.messages = history()
        await fx.start(reuse_summary=True)
        requests = []
        original = fx.models.invoke
        async def invoke(profile, prompt, **kwargs):
            if kwargs['schema'] is Point:
                batch = json.loads(prompt)
                requests.append([m['identity'] for m in batch])
                return dict(text='旧报价 126 元' if '旧报价' in prompt else '周末见面', sources=[batch[0]['identity']])
            return await original(profile, prompt, **kwargs)
        fx.models.invoke = invoke
        async def process(n):
            fx.consume(message(n))
            fx.schedule()
            await fx.finish()
            return fx.calls[-2][1]
        first = await process(25)
        assert len(requests) == 3 and first['context'][0]['summary'] == '旧报价 126 元'
        assert [m['identity'] for m in first['context'][-6:]] == [f's:{i}' for i in range(19, 25)]
        for n in range(26, 31):
            await process(n)
        assert len(requests) == 3
        fx.messages[1]['media']['isRevoked'] = True
        corrected = await process(31)
        assert '旧报价' not in json.dumps(corrected, ensure_ascii=False)
        assert '旧报价' not in str(fx.ar.summaries)
        assert requests[3:] == [[f's:{n}' for n in range(19, 25)]]
        fx.ar._pause(ACCOUNT, dict(code='AUTO_REPLY_SOURCE_GAP', detail='测试缺页'), PEER)
        assert not fx.ar.summaries
    asyncio.run(run())
