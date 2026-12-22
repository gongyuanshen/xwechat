"""End-to-end synthetic summary scheduler, transport and restart checks (no live services)."""
import asyncio
import json
import time

import pytest

from test_chat_minutes import _completion, _loopback, _profile
from test_unified_ai import choice, grant, models, save
from wechat_decrypt_tool.ai import model_access, model_switch, service
from wechat_decrypt_tool.ai.providers import ProviderFailure


def message(peer, i=1, text='fixture question'):
    return dict(identity=f's:{i}', source=f'{peer}-{i}', time=100+i, username=peer,
                sender='A', kind='text', sender_id=peer, anchor=f'db:table:{i}', media={}, text=text)


def setup(models, monkeypatch):
    root = models.store.root.parent / 'data'
    for account in ['a', 'b']:
        (root / 'databases' / account).mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(service, 'get_output_dir', lambda: root)
    rows = {}

    def read(account, username, start, end, count, checkpoint=None):
        messages = [m for m in rows.setdefault(username, []) if (not start or m['time'] >= start) and m['time'] <= end]
        return dict(username=username, name='QA ' + username, messages=messages[-count:] if count else messages,
                    source='decrypted', warning='')

    return service.AIService(models.store, models, read), rows


def rule(peer='peer', **kwargs):
    return dict(account='a', conversations=[peer], name='Synthetic schedule', media=False, enabled=True,
                range=dict(mode='since'), trigger='interval', routing_version=1) | kwargs


def due(service, rule):
    return service.store.put('rule', rule | {'cursors': {peer: {'time': 100, 'ids': []} for peer in rule['conversations']},
                                            'next_due': time.time() - 1})


def endpoint(models, pid, url):
    profile = _profile(url, model='first', id=pid, saved_models=['second'], context_window=8192)
    models.store.put('profile', profile)


def test_manual_and_scheduled_traffic_have_separate_grants_and_records(models, monkeypatch):
    async def run():
        ai, rows = setup(models, monkeypatch)
        rows['peer'] = [message('peer')]
        with _loopback(lambda req: _completion(req, {'overview': 'manual'})) as m, \
             _loopback(lambda req: _completion(req, {'overview': 'scheduled'})) as s:
            endpoint(models, 'p1', m[0])
            models.store.put('profile', models.store.get('profile', 'p1') | {'model_overrides': {'max_output_tokens': 512}})
            endpoint(models, 'p2', s[0])
            save(models, default=choice(), schedule=choice('p2', 'second'))
            grant(models, 'summary')
            with pytest.raises(ProviderFailure):
                await ai.save_rule(rule())
            grant(models, 'schedule', pid='p2')
            manual = ai.create_task(dict(account='a', conversations=['peer'], media=False, routing_version=1))
            timer = await ai.save_rule(rule())
            assert not await ai.run_rule(timer)
            scheduled = await ai.run_rule(due(ai, timer))
            assert not m[1] and not s[1]
            for task, word in [(scheduled, 'scheduled'), (manual, 'manual')]:
                await asyncio.gather(ai.execute(task['id']), ai.execute(task['id']))
                done = ai.store.get('task', task['id'])
                assert done['status'] == 'completed', done['error']
                assert done['overview']['overview'] == word
                assert 'api_key' not in json.dumps(done)
            assert [req['model'] for _, _, req in m[1] + s[1]] == ['first', 'second']
            assert m[1][0][2]['max_completion_tokens'] == 512
            assert s[1][0][2]['max_completion_tokens'] > 512
            assert {(u['feature'], u['source'], u['usage']['total_tokens']) for u in ai.store.list('usage')} == {
                ('summary', 'user', 135), ('schedule', 'timer', 135)}
    asyncio.run(run())


@pytest.mark.parametrize('mode', ['no-match', 'match', 'refusal', 'invalid'])
def test_alert_does_not_conflate_unavailable_and_no_match(models, monkeypatch, mode):
    async def run():
        ai, rows = setup(models, monkeypatch)
        rows['peer'] = [message('peer')]
        def respond(req):
            if mode == 'refusal':
                return _completion(req, {}, finish='content_filter')
            hits = [] if mode == 'no-match' else [{'reason': 'test', 'sources': ['alien' if mode == 'invalid' else 'peer-1']}]
            return _completion(req, dict(matches=hits))
        with _loopback(respond) as (url, calls):
            endpoint(models, 'p1', url)
            save(models, alert=choice())
            grant(models, 'alert')
            saved = await ai.save_rule(rule(kind='alert', condition='fixture', enabled=True))
            job = await ai.run_rule(due(ai, saved), force=True, version=1)
            await ai.execute(job['id'])
            task = models.store.get('task', job['id'])
            assert len(calls) == 1 and not task['retry_at']
            assert bool(models.store.list('alert')) == (mode == 'match')
            assert task['status'] == ('failed' if mode in ('refusal', 'invalid') else 'completed')
            if mode == 'refusal':
                assert task['reason'] == 'output_refused'
                assert models.store.list('usage')[0]['refusal_signal'] == 'filter'
            assert models.store.list('usage')[0]['source'] == 'manual_rule'
    asyncio.run(run())


def test_segmented_manual_recheck_revocation_and_retry(models, monkeypatch):
    async def run():
        ai, rows = setup(models, monkeypatch)
        rows['peer'] = [message('peer', text='x' * 27000)]
        def respond(req):
            if len(calls) == 2:
                ai.store.delete('model_consent', ticket['id'])
            return _completion(req, {'overview': 'synthetic'})
        with _loopback(respond) as (url, calls):
            endpoint(models, 'p1', url)
            save(models, default=choice())
            ticket = grant(models, 'summary')
            task = ai.create_task(dict(account='a', conversations=['peer'], media=False))
            await ai.execute(task['id'])
            stopped = ai.store.get('task', task['id'])
            assert stopped['status'] == 'failed' and stopped['reason'] == 'consent_required', stopped['error']
            assert len(calls) == 2 and len(ai.store.list('partial')) == 1 and not stopped['overview']
            with pytest.raises(ProviderFailure):
                ai.retry(task['id'], 'a', 1)
            grant(models, 'summary')
            ai.retry(task['id'], 'a', 1)
            await ai.execute(task['id'])
            assert ai.store.get('task', task['id'])['status'] == 'completed'
            assert len(calls) == 6
    asyncio.run(run())


def apply_change(ai, new='p2', *, resume=True):
    proposal = model_switch.Change(version=1, bindings={'default': choice(new)})
    review = model_switch.switch(ai.models, proposal, preview=True)
    commit = proposal.model_copy(update={'proof': review['proof'],
        'resume': [impact['id'] for impact in review['impacts']] if resume else []})
    return model_switch.switch(ai.models, commit, preview=False)


def decision(row, **changes):
    from wechat_decrypt_tool.ai.model_waiting import Confirmation
    return Confirmation(**({k: row[k] for k in ('account', 'kind', 'id', 'proof')} | changes))


def test_ten_held_one_control_one_confirmed_on_wire_after_restart(models, monkeypatch):
    from wechat_decrypt_tool.ai import model_waiting
    from wechat_decrypt_tool.ai.storage import AIStore
    async def run():
        ai, rows = setup(models, monkeypatch)
        with _loopback(lambda req: _completion(req, {'overview': 'old'})) as old, \
             _loopback(lambda req: _completion(req, {'overview': 'new'})) as new:
            endpoint(models, 'p1', old[0])
            endpoint(models, 'p2', new[0])
            save(models, default=choice())
            grant(models, 'schedule')
            grant(models, 'schedule', pid='p2')
            control = ai.store.put('reminder', dict(account='b', status='queued', due=999))
            rows['pinned'] = [message('pinned', text='message-pinned')]
            fixed = await ai.save_rule(rule('pinned', profile_id='p1', model_id='first', profile_revision=1))
            queued = await ai.run_rule(due(ai, fixed))
            for i in range(10):
                peer = 'fixture' + str(i)
                rows[peer] = [message(peer, text='message-' + peer)]
                saved = await ai.save_rule(rule(peer))
                assert await ai.run_rule(due(ai, saved))
            assert len(ai.store.tasks_in_status(['queued'])) == 11
            report = apply_change(ai)
            assert len(report['impacts']) == 1 and report['impacts'][0]['count'] == 10
            restarted = service.AIService(AIStore(ai.store.root), reader=ai.reader)
            restarted.recover_tasks()
            assert restarted.store.tasks_in_status(['queued']) == [queued]
            held = model_waiting.waiting(restarted, 'a')
            assert len(held) == 10 and not old[1] and not new[1]
            assert model_waiting.waiting(restarted, 'b') == []
            assert ai.store.list('reminder') == [control]
            first = held[0]
            assert not first['error'] and new[0] in first['destination'] and old[0] in first['original']
            peer = ai.store.get('task', first['id'])['conversations'][0]
            with pytest.raises(ValueError):
                await model_waiting.confirm(restarted, decision(first, account='b'))
            rows[peer][0]['text'] = 'edited'
            with pytest.raises(ValueError, match='变化'):
                await model_waiting.confirm(restarted, decision(first))
            rows[peer][0]['text'] = 'message-' + peer
            result = await asyncio.gather(*(model_waiting.confirm(restarted, decision(first)) for _ in range(2)),
                                          return_exceptions=True)
            assert sum(isinstance(r, ValueError) for r in result) == 1
            assert len(restarted.store.tasks_in_status(['queued'])) == 2
            await restarted.execute(first['id'])
            assert restarted.store.get('task', first['id'])['status'] == 'completed'
            assert len(model_waiting.waiting(restarted, 'a')) == 9 and len(new[1]) == 1 and not old[1]
            assert 'message-' + peer in json.dumps(new[1][0][2])
            assert all(('message-' + name in json.dumps(new[1])) == (name == peer) for name in rows)
            assert restarted.store.tasks_in_status(['queued']) == [queued]
            await restarted.dispatch()
            await restarted.worker
            assert len(new[1]) == 1 and len(old[1]) == 1
            assert 'message-pinned' in json.dumps(old[1][0][2])
            assert len(model_waiting.waiting(restarted, 'a')) == 9
            assert ai.store.list('reminder') == [control]
    asyncio.run(run())


def test_fixed_rule_same_account_survives_pause_and_incremental_scan_excludes_held(models, monkeypatch):
    from wechat_decrypt_tool.ai import model_waiting
    async def run():
        ai, rows = setup(models, monkeypatch)
        save(models, default=choice())
        grant(models, 'schedule')
        grant(models, 'schedule', pid='p2')
        jobs = []
        for peer in ('fixed', 'follow'):
            rows[peer] = [message(peer)]
            explicit = dict(profile_id='p1', model_id='first', profile_revision=1) if peer == 'fixed' else {}
            saved = await ai.save_rule(rule(peer, **explicit))
            jobs.append(await ai.run_rule(due(ai, saved)))
        result = apply_change(ai, resume=False)
        assert result['impacts'][0]['count'] == 1
        assert ai.store.get('task', jobs[0]['id']) == jobs[0]
        ai.verify_task(jobs[0])
        assert ai.store.get('task', jobs[1]['id'])['status'] == model_switch.WAITING
        assert '暂停' in model_waiting.waiting(ai, 'a')[0]['error']
        model_switch.resume(models, 'a', 'schedule', 2)
        rows['follow'].append(message('follow', 2))
        saved = ai.store.get('rule', jobs[1]['rule_id'])
        job = await ai.run_rule(due(ai, saved))
        messages = ai.store.get('prepared', job['id'])['conversations'][0]['messages']
        assert [m['identity'] for m in messages] == ['s:2']
        assert len(model_waiting.waiting(ai, 'a')) == 1
    asyncio.run(run())


def test_revoke_before_claim_and_rollback_interrupted_switch(models, monkeypatch):
    from wechat_decrypt_tool.ai import model_waiting
    async def run():
        ai, rows = setup(models, monkeypatch)
        rows['peer'] = [message('peer')]
        save(models, default=choice())
        ticket = grant(models, 'schedule')
        grant(models, 'schedule', pid='p2')
        saved = await ai.save_rule(rule())
        job = await ai.run_rule(due(ai, saved))
        original = ai.store.put

        def interrupted(kind, *args, **kwargs):
            if kind == 'model_routing':
                raise OSError('disk interrupted')
            return original(kind, *args, **kwargs)

        with monkeypatch.context() as m:
            m.setattr(ai.store, 'put', interrupted)
            with pytest.raises(OSError):
                apply_change(ai, resume=False)
        assert ai.store.get('task', job['id']) == job and ai.store.list('model_pause') == []
        assert model_switch.routing(ai.store).version == 1
        with ai.store.transaction() as db:
            model_switch.revoke(models, db, ai.store.get('model_consent', ticket['id']))
        await ai.execute(job['id'])
        assert len(model_waiting.waiting(ai, 'a')) == 1 and not ai.store.list('usage')
        with pytest.raises(ValueError):
            model_switch.resume(models, 'a', 'schedule', 1)
        grant(models, 'schedule')
        model_switch.resume(models, 'a', 'schedule', 1)
        stale, = model_waiting.waiting(ai, 'a')
        save(models, summary=choice('p2'))
        with pytest.raises(ProviderFailure):
            await model_waiting.confirm(ai, decision(stale))
        assert len(model_waiting.waiting(ai, 'a')) == 1 and not ai.store.list('usage')
    asyncio.run(run())


def test_rule_editor_uses_same_confirmation_and_cannot_reuse_a_stale_proof(models, monkeypatch):
    async def run():
        ai, rows = setup(models, monkeypatch)
        rows['peer'] = [message('peer')]
        save(models, default=choice())
        for pid in ('p1', 'p2'):
            grant(models, 'schedule', pid=pid)
        r = await ai.save_rule(rule())
        job = await ai.run_rule(due(ai, r))
        update = rule(profile_id='p2', model_id='second', profile_revision=1, revision=r['revision'])
        with pytest.raises(ProviderFailure, match='重新预览'):
            await ai.save_rule(update, r['id'])
        preview = await ai.save_rule(update, r['id'], preview=True)
        impact, = preview['impacts']
        assert impact['count'] == 1 and impact['can_resume'] and impact['proposed'][0]['model'] == 'second'
        with pytest.raises(ProviderFailure, match='重新预览'):
            await ai.save_rule(dict(update, proof=preview['proof'], conversations=['other']), r['id'])
        assert ai.store.get('task', job['id'])['status'] == 'queued'
        await ai.save_rule(dict(update, proof=preview['proof']), r['id'])
        assert ai.store.get('task', job['id'])['status'] == model_switch.WAITING
        assert model_access.paused(ai.store, 'a', 'schedule', r['id'])
        model_switch.resume(models, 'a', 'schedule', 1)
        assert not model_access.paused(ai.store, 'a', 'schedule', r['id'])
        assert ai.store.get('task', job['id'])['status'] == model_switch.WAITING
    asyncio.run(run())


def test_restart_must_verify_identity_and_never_rebuild_a_missing_range(models, monkeypatch):
    from wechat_decrypt_tool.ai import model_waiting

    async def run():
        ai, rows = setup(models, monkeypatch)
        save(models, default=choice())
        grant(models, 'summary')
        grant(models, 'schedule')
        rows['peer'] = [message('peer')]
        manual = ai.create_task(dict(account='a', conversations=['peer'], media=False))
        schedule = await ai.run_rule(due(ai, await ai.save_rule(rule())))
        ai.recover_tasks()
        missing, = model_waiting.waiting(ai, 'a')
        assert missing['id'] == manual['id'] and '快照' in missing['error']
        with pytest.raises(ValueError, match='快照'):
            await model_waiting.confirm(ai, decision(missing))
        assert (await model_waiting.confirm(ai, decision(missing, discard=True)))['status'] == 'discarded'
        rows['peer'][0]['text'] = 'edited'
        await ai.execute(schedule['id'])
        failed = ai.store.get('task', schedule['id'])
        assert failed['status'] == 'failed' and '原文' in failed['error'] and not failed['retry_at']
        assert not ai.store.list('usage')
    asyncio.run(run())
