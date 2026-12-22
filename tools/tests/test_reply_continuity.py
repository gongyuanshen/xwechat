"""Roadmap 02 and 04. Exercise the snapshot reader and the real task/ledger boundaries."""
import asyncio
from contextlib import closing
from hashlib import md5
import json
import sqlite3
import threading
from unittest.mock import AsyncMock, Mock

import pytest

from test_chat_export_formats import ROOM, SID, SECOND
from test_reply_assist import ACCOUNT, ATTEMPT, BASE, PEER, AutoReplyError, env, environment, fx, message, rig
from test_reply_style import shared
from wechat_decrypt_tool.ai import auto_reply as auto_reply_module
from wechat_decrypt_tool.ai import auto_reply_source as source
from wechat_decrypt_tool.ai.auto_reply import CONFIG, _LAST_FAILURES_SQL
from wechat_decrypt_tool.ai.storage import AIStore
from wechat_decrypt_tool.native_send import ledger


def test_reverse_pages_are_gap_checked_and_same_second_uses_message_order(rig, monkeypatch):
    root, _ = rig
    table = 'Msg_' + md5(PEER.encode()).hexdigest()
    with closing(sqlite3.connect(root / 'message_0.db')) as db, db:
        db.executemany(f'INSERT INTO {table} VALUES (?,?,1,?,2,?,?,NULL)', [
            (n, SID + 1000 - n, n, BASE + 8, str(n)) for n in range(7, 224)])
    marker = dict(time=BASE + 8, ids=[f's:{SID + 4}'], owner=ACCOUNT)

    def read():
        return source._window(ACCOUNT, PEER, ACCOUNT, BASE + 8, marker, 0, lambda: None)

    rows, latest = read()
    assert len(latest['ids']) == 218
    assert [m['text'] for m in rows[1:]] == list(map(str, range(7, 224)))
    pages = list(source.iter_message_pages(ACCOUNT, PEER, BASE + 8, None, descending=True))
    assert [page['offset'] for page in pages] == [0, 100, 200]
    for broken in ([pages[0], pages[2]], pages[:-1], pages[1:], [pages[0], pages[0], *pages[1:]],
                   [*pages[:-1], pages[-1] | dict(has_more=None)], [pages[0] | dict(source='unknown'), *pages[1:]]):
        monkeypatch.setattr(source, 'iter_message_pages', lambda *a, **kw: (p for p in broken))
        with pytest.raises(source.AutoReplySourceError) as exc:
            read()
        assert exc.value.stage == 'gap' and exc.value.interval == dict(start=BASE + 8, end=BASE + 8)
    monkeypatch.setattr(source, 'iter_message_pages', lambda *a, **kw: (p for p in pages))
    marker['ids'].append('s:missing')
    with pytest.raises(source.AutoReplySourceError, match='上次确认'):
        read()
    marker['owner'] = SECOND
    with pytest.raises(source.AutoReplySourceError, match='身份'):
        read()


@pytest.mark.parametrize('owner', [True, False])
def test_reconnect_invalidates_old_approval_and_consumes_correction_only_once(fx, owner):
    async def run():
        await fx.start()
        assert not fx.attempts()
        fx.draft = '我会签约'
        fx.consume(message(2, '20 件'))
        fx.schedule()
        old = await fx.awaiting()
        ar = fx.ar
        gap = source.AutoReplySourceError('gap', '缺页')
        gap.interval = dict(start=BASE + 2, end=BASE + 5)
        fx.validate_window_binding = Mock()
        fx.verify = AsyncMock()
        original = fx.read
        fx.read = AsyncMock(side_effect=gap)
        await ar._tick()
        cancelled, = await asyncio.gather(*ar.workers.values(), return_exceptions=True)
        assert isinstance(cancelled, asyncio.CancelledError) and not ar.approvals
        assert ar.state == 'running'
        state = ar.status(ACCOUNT)['sessions'][0]
        assert state['status'] == 'paused' and state['catchup']['confirmed'] == ['s:2']
        assert state['catchup']['end'] == BASE + 5
        assert fx.store.get(ATTEMPT, old['id'])['status'] == 'cancelled'
        with pytest.raises(source.AutoReplySourceError):
            await ar.resume(ACCOUNT, PEER, True)
        assert ar._config(ACCOUNT)['cursors'][PEER]['ids'] == ['s:2']
        fx.read = original
        fx.messages.extend([message(3, '改数量'), message(4, '12 件', at=BASE + 3)])
        if owner:
            fx.messages.append(message(5, '我已处理', owner=True))
        await ar.resume(ACCOUNT, PEER, True)
        assert fx.reads[-1]['cursor']['ids'] == ['s:2']
        assert ar.status(ACCOUNT)['sessions'][0]['catchup']['count'] == 2 + int(owner)
        with pytest.raises(AutoReplyError):
            await ar.resume(ACCOUNT, PEER, True)
        await ar._baseline_session(ACCOUNT, 'run', fx.session, fx.version)
        assert len(fx.attempts()) == (1 if owner else 2)
        if not owner:
            fx.schedule()
            new = await fx.awaiting()
            assert [m['text'] for m in fx.calls[-2][1]['reply_to']] == ['12 件']
            ar.approve(ACCOUNT, new['id'], PEER, new['draft_digest'], 'reject')
            await fx.finish()
        assert not fx.sent
    asyncio.run(run())


def test_gap_does_not_block_another_session(fx):
    async def run():
        await fx.start()
        ar = fx.ar
        config = ar._config(ACCOUNT)
        config['sessions'].append(dict(session_id=SECOND, target_name='Two', enabled=True))
        config['session_versions'][SECOND] = 1
        config['cursors'][SECOND] = dict(time=BASE, ids=[], owner=ACCOUNT)
        ar.session_runs[SECOND] = 'two'
        ar.session_states[SECOND] = dict(status='running', error=None)
        fx.store.put(CONFIG, config)
        fx.validate_window_binding = Mock()
        fx.verify = AsyncMock()
        fx.read = AsyncMock(side_effect=[source.AutoReplySourceError('gap', '缺页'),
            fx.view() | dict(messages=[message(8) | dict(sender_id=SECOND)])])
        await ar._tick()
        assert [s['status'] for s in ar.status(ACCOUNT)['sessions']] == ['paused', 'running']
        only, = fx.attempts()
        assert only['session_id'] == SECOND and only['status'] == 'collecting'
        assert not fx.sent
    asyncio.run(run())


@pytest.fixture
def interrupted(fx, monkeypatch):
    monkeypatch.setattr(ledger, '_DEFAULT_LEDGER', ledger.NativeIntentLedger())

    async def setup():
        await fx.start()
        fx.consume(message(2))
        item, = fx.attempts()
        fx.store.put(ATTEMPT, item | dict(status='generating'))
        fx.ar.recover()
        fx.ar.state, fx.ar.run_id = 'running', 'new-run'
        await fx.ar._baseline_session(ACCOUNT, 'new-run', fx.session, fx.version)
        assert fx.ar.history(ACCOUNT)['items'][0]['can_reevaluate']
        return item['id']

    return asyncio.run(setup())


def test_double_click_creates_one_linked_draft_requiring_new_approval(fx, interrupted):
    async def run():
        ids = await asyncio.gather(*(fx.ar.reevaluate(ACCOUNT, interrupted, PEER) for _ in range(2)))
        assert ids[0] == ids[1] and len(fx.attempts()) == 2
        fx.ar._schedule(ACCOUNT, fx.ar.run_id)
        item = await fx.awaiting()
        assert item['reevaluation_of'] == interrupted and item['id'] == ids[0]
        assert item['draft_review']['issues'] == ['reevaluation'] and not item.get('approved_at')
        assert not fx.sent and len(fx.calls) == 2
        old = fx.store.get(ATTEMPT, interrupted)
        assert old['status'] == 'interrupted' and old['reevaluation_id'] == item['id']
        fx.ar.approve(ACCOUNT, item['id'], PEER, item['draft_digest'], 'reject')
        await fx.finish()
        assert not fx.sent
    asyncio.run(run())


@pytest.mark.parametrize('stage', ['collecting', 'pending'])
def test_recovery_respects_native_submission_even_if_task_write_was_interrupted(fx, interrupted, stage):
    native = ledger.get_native_ledger()
    row = native.reserve_message_intent(account=ACCOUNT, recipient=PEER, content_sha256='a' * 64,
                                        intent_id='auto-reply-' + interrupted + ':0')
    native.persist_submission(row.entry.operation_id)
    fx.store.put(ATTEMPT, fx.store.get(ATTEMPT, interrupted) | dict(status=stage))
    fx.ar.recover()
    assert fx.ar.inbox(ACCOUNT)['counts']['needs_review'] == 1
    assert fx.ar._review_sessions(ACCOUNT) == {PEER}
    asyncio.run(fx.ar.review(ACCOUNT, interrupted, 'not_sent'))
    config = fx.ar._config(ACCOUNT)
    assert PEER in config['pauses'] and PEER not in config['observing']
    assert not fx.calls and not fx.sent


@pytest.mark.parametrize('case', ['timeout', 'missing_count', 'phase', 'ledger', 'segment', 'peer', 'owner', 'account'])
def test_reevaluation_never_replays_a_submitted_or_changed_attempt(fx, interrupted, case):
    original = fx.store.get(ATTEMPT, interrupted)
    if case == 'timeout':
        original.update(status='failed', submission_count=1, error={'code': 'timeout'})
    elif case == 'missing_count':
        del original['submission_count']
    elif case == 'phase':
        original['submission_phase'] = 'intent_persisted'
    elif case in ('ledger', 'segment'):
        native = ledger.get_native_ledger()
        intent = 'auto-reply-' + interrupted + (':1' if case == 'segment' else '')
        row = native.reserve_message_intent(account=ACCOUNT, recipient=PEER, content_sha256='a' * 64, intent_id=intent)
        native.persist_submission(row.entry.operation_id)
    elif case != 'account':
        fx.messages.append(message(3, owner=case == 'owner', at=BASE + 2))
    fx.store.put(ATTEMPT, original)
    if case not in ('peer', 'owner', 'account'):
        assert not fx.ar.history(ACCOUNT)['items'][0].get('can_reevaluate')
    with pytest.raises(AutoReplyError):
        asyncio.run(fx.ar.reevaluate('other' if case == 'account' else ACCOUNT, interrupted, PEER))
    assert len(fx.attempts()) == 1 and not fx.calls and not fx.sent


def test_last_failures_uses_session_index_and_handles_visibility_and_isolation(fx, tmp_path):
    # Verify lossless index backfill when opening a legacy ai.sqlite3 lacking new expression indexes.
    legacy_root = tmp_path / 'legacy_ai'
    legacy_root.mkdir()
    legacy_db = legacy_root / 'ai.sqlite3'
    with closing(sqlite3.connect(legacy_db)) as db, db:
        db.executescript("""
            CREATE TABLE records (
                kind TEXT NOT NULL, id TEXT NOT NULL, account TEXT NOT NULL DEFAULT '',
                body TEXT NOT NULL, updated REAL NOT NULL, PRIMARY KEY(kind,id));
            CREATE INDEX records_account ON records(kind,account,updated);
            CREATE INDEX records_status ON records(kind,json_extract(body,'$.status'),updated);
            CREATE INDEX records_task_usage ON records(kind,account,json_extract(body,'$.task_id'));
            CREATE TABLE events (
                id INTEGER PRIMARY KEY AUTOINCREMENT, account TEXT NOT NULL,
                kind TEXT NOT NULL, body TEXT NOT NULL, unique_key TEXT UNIQUE,
                delivered INTEGER NOT NULL DEFAULT 0, created REAL NOT NULL);
        """)
        db.execute(
            'INSERT INTO records VALUES(?,?,?,?,?)',
            (ATTEMPT, 'legacy-1', ACCOUNT, json.dumps({'id': 'legacy-1', 'session_id': PEER, 'status': 'completed'}), 1.0),
        )
    migrated = AIStore(legacy_root)
    with migrated.connection() as db:
        idx_names = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='index' AND tbl_name='records'")}
        assert {'records_session_updated', 'records_started_at'} <= idx_names
        assert db.execute('SELECT count(*) FROM records WHERE id=?', ('legacy-1',)).fetchone()[0] == 1

    # EXPLAIN QUERY PLAN for _last_failures must use records_session_updated with no table scan or temp B-tree.
    sessions = [f'wxid_s_{i:02d}' for i in range(6)]
    with fx.store.connection() as db:
        plan = [
            row[3]
            for row in db.execute(
                'EXPLAIN QUERY PLAN ' + _LAST_FAILURES_SQL,
                (ATTEMPT, ACCOUNT, json.dumps(sessions)),
            )
        ]
    assert any('SEARCH r USING INDEX records_session_updated' in step for step in plan), plan
    assert not any('SCAN r' in step or 'SCAN records' in step for step in plan), plan
    assert not any('TEMP B-TREE' in step for step in plan), plan

    def put_attempt(aid, sid, status, updated, *, account=ACCOUNT, hidden=False, code='ERR'):
        body = dict(
            id=aid, account=account, session_id=sid, status=status,
            history_hidden=hidden, error=dict(code=code, detail=aid) if status == 'failed' else None,
            finished_at=updated,
        )
        with fx.store.connection() as db:
            db.execute(
                'INSERT INTO records(kind,id,account,body,updated) VALUES(?,?,?,?,?)',
                (ATTEMPT, aid, account, json.dumps(body), updated),
            )

    # s0: failed then completed -> cleared
    put_attempt('a1', sessions[0], 'failed', 10.0)
    put_attempt('a2', sessions[0], 'completed', 20.0)
    # s1: completed then failed then cancelled -> reports failed
    put_attempt('b1', sessions[1], 'completed', 10.0)
    put_attempt('b2', sessions[1], 'failed', 20.0, code='B_FAIL')
    put_attempt('b3', sessions[1], 'cancelled', 30.0)
    # s2: completed then hidden failed -> cleared
    put_attempt('c1', sessions[2], 'completed', 10.0)
    put_attempt('c2', sessions[2], 'failed', 20.0, hidden=True)
    # s3: visible failed then newer hidden failed -> reports visible failed
    put_attempt('d1', sessions[3], 'failed', 15.0, code='D_VISIBLE')
    put_attempt('d2', sessions[3], 'failed', 25.0, hidden=True, code='D_HIDDEN')
    # s4: another account failed on same session_id -> isolated
    put_attempt('e1', sessions[4], 'failed', 40.0, account=SECOND, code='OTHER_ACC')
    # s5: no attempts

    assert fx.ar._last_failures(ACCOUNT, []) == {}
    got = fx.ar._last_failures(ACCOUNT, [*sessions, sessions[1]])
    assert got == {
        sessions[1]: {'code': 'B_FAIL', 'detail': 'b2', 'finished_at': 20.0},
        sessions[3]: {'code': 'D_VISIBLE', 'detail': 'd1', 'finished_at': 15.0},
    }


def test_baseline_session_and_verify_held_offload_verify_members_to_account_thread(fx, rig, shared, monkeypatch):
    group_session = dict(session_id=ROOM, target_name='Room', enabled=True, group_trigger='members', group_members=[PEER])
    main_thread = threading.current_thread()
    thread_calls = []
    worker_threads = []
    real_to_thread = auto_reply_module.account_to_thread
    real_verify = auto_reply_module.verify_members

    async def spy_to_thread(account_dir, fn, /, *args, **kwargs):
        thread_calls.append((account_dir, fn, args))
        return await real_to_thread(account_dir, fn, *args, **kwargs)

    def spy_verify(root, session):
        worker_threads.append(threading.current_thread())
        return real_verify(root, session)

    monkeypatch.setattr(auto_reply_module, 'account_to_thread', spy_to_thread)
    monkeypatch.setattr(auto_reply_module, 'verify_members', spy_verify)

    async def run():
        service = fx.ar
        await service.configure(ACCOUNT, dict(profile_id='writer', model_id='writer', sessions=[group_session]))
        service.account, service.run_id, service.state = ACCOUNT, 'run', 'running'
        service.session_runs[ROOM] = 'room-run'
        service.source_binding = 'fixture'
        fx.read = AsyncMock(side_effect=lambda *a, **kw: fx.view())

        # 1. _baseline_session must invoke verify_members via account_to_thread on a worker thread.
        thread_calls.clear()
        worker_threads.clear()
        config = service._config(ACCOUNT)
        saved_session = config['sessions'][0]
        await service._baseline_session(ACCOUNT, 'run', saved_session, config['session_versions'][ROOM])
        assert len(thread_calls) == 1
        assert thread_calls[0][1] is spy_verify
        assert thread_calls[0][2] == (rig[0], saved_session)
        assert worker_threads and worker_threads[0] is not main_thread

        # 2. verify_held must also invoke verify_members via account_to_thread on a worker thread.
        thread_calls.clear()
        worker_threads.clear()
        item = dict(
            account=ACCOUNT,
            session_id=ROOM,
            messages=[message(2, '群消息')],
            trigger_cursor=dict(time=BASE + 1, ids=['s:1'], owner=ACCOUNT),
        )
        fx.messages.append(item['messages'][0])
        await service.verify_held(item, saved_session)
        assert len(thread_calls) == 1
        assert thread_calls[0][1] is spy_verify
        assert thread_calls[0][2] == (rig[0], saved_session)
        assert worker_threads and worker_threads[0] is not main_thread

        # 3. Departed member error still propagates through account_to_thread in verify_held.
        with closing(sqlite3.connect(rig[0] / 'contact.db')) as db, db:
            db.execute('DELETE FROM chatroom_member WHERE member_id=2')
        with pytest.raises(source.AutoReplySourceError) as exc_info:
            await service.verify_held(item, saved_session)
        assert exc_info.value.code == 'AUTO_REPLY_SOURCE_MEMBERS'

    asyncio.run(run())


def test_reset_baseline_recovers_permanent_continuity_gap_without_replaying_history_or_bypassing_needs_review(fx, monkeypatch):
    from pydantic import ValidationError
    from wechat_decrypt_tool.routers import auto_reply as auto_reply_router
    from wechat_decrypt_tool.wechat_ui_bridge import WeChatWindowBinding

    # Router schema strictly validates reset_baseline as bool and defaults to False.
    assert auto_reply_router.ResumeInput(account=ACCOUNT, session_id=PEER, confirmed=True).reset_baseline is False
    assert auto_reply_router.ResumeInput(account=ACCOUNT, session_id=PEER, confirmed=True, reset_baseline=True).reset_baseline is True
    with pytest.raises(ValidationError):
        auto_reply_router.ResumeInput(account=ACCOUNT, session_id=PEER, confirmed=True, reset_baseline='yes')

    async def run():
        await fx.start()
        ar = fx.ar
        # Simulate changed source binding while service is offline (produces end=None / permanent gap deadlock).
        changed_binding = 'fixture-redecrypted'
        original_view = fx.view
        fx.view = lambda: original_view() | dict(binding=changed_binding)
        ar._pause(ACCOUNT, dict(code='AUTO_REPLY_SOURCE_GAP', detail='会话来源已变化，无法沿用旧消息起点'), PEER)
        ar.state, ar.account, ar.run_id = 'off', '', ''
        fx.messages.append(message(2, '断点期间的旧消息', at=BASE + 2))

        st = ar.status(ACCOUNT)['sessions'][0]
        assert st['status'] == 'paused' and st['catchup']['pending'] is True and st['catchup']['end'] is None

        # 1. Starting while the only enabled session is paused fails cleanly with AUTO_REPLY_NO_SESSIONS.
        binding = WeChatWindowBinding(pid=101, process_created_at=100.0, hwnd=202, tid=303)
        fx.validate_window_binding = Mock()
        with pytest.raises(AutoReplyError) as exc_start:
            await ar.start(ACCOUNT, binding, True)
        assert exc_start.value.code == 'AUTO_REPLY_NO_SESSIONS'

        # 2. Normal resume (reset_baseline=False) still enforces continuity and fails on changed binding.
        with pytest.raises(AutoReplyError) as exc_normal:
            await ar.resume(ACCOUNT, PEER, True)
        assert exc_normal.value.code == 'AUTO_REPLY_SOURCE_GAP'
        assert PEER in ar._config(ACCOUNT)['pauses'] and PEER in ar._config(ACCOUNT)['observing']

        # 3. Hard gate: if a needs_review attempt exists, reset_baseline=True MUST STILL BE BLOCKED.
        review_attempt = dict(id='rev-1', account=ACCOUNT, session_id=PEER, target_name='Peer',
                              status='needs_review', draft='旧草稿', messages=[], submission_count=1,
                              evidence=None, error=None, review=None, created_at=100)
        fx.store.put(ATTEMPT, review_attempt)
        with pytest.raises(AutoReplyError) as exc_review:
            await ar.resume(ACCOUNT, PEER, True, reset_baseline=True)
        assert exc_review.value.code == 'AUTO_REPLY_REVIEW_REQUIRED'
        assert PEER in ar._config(ACCOUNT)['pauses'] and PEER in ar._config(ACCOUNT)['observing']
        assert fx.store.get(ATTEMPT, 'rev-1')['status'] == 'needs_review'

        # Remove synthetic review attempt to test genuine continuity-only recovery.
        with fx.store.connection() as db:
            db.execute('DELETE FROM records WHERE kind=? AND id=?', (ATTEMPT, 'rev-1'))

        # 4. Non-continuity pause MUST reject reset_baseline=True.
        cfg = ar._config(ACCOUNT)
        cfg['pauses'][PEER] = dict(code='AUTO_REPLY_REVIEW_RESUME_REQUIRED', detail='旧批次已核对')
        fx.store.put(CONFIG, cfg)
        with pytest.raises(AutoReplyError) as exc_non_cont:
            await ar.resume(ACCOUNT, PEER, True, reset_baseline=True)
        assert exc_non_cont.value.code == 'AUTO_REPLY_RESET_NOT_APPLICABLE'
        assert PEER in ar._config(ACCOUNT)['pauses']

        # Restore continuity pause and record a pending follow-up origin to confirm reset clears it too.
        cfg = ar._config(ACCOUNT)
        cfg['pauses'][PEER] = dict(code='AUTO_REPLY_SOURCE_GAP', detail='会话来源已变化，无法沿用旧消息起点')
        cfg.setdefault('followups', {}).setdefault(PEER, {})['origin'] = 'stale-origin'
        fx.store.put(CONFIG, cfg)

        # 5. Router delegates reset_baseline=True; offline reset clears pause/observing/cursor without auto-starting.
        monkeypatch.setattr(auto_reply_router, 'get_auto_reply_service', lambda: ar)
        resumed = await auto_reply_router.resume(
            auto_reply_router.ResumeInput(account=ACCOUNT, session_id=PEER, confirmed=True, reset_baseline=True)
        )
        assert resumed['state'] == 'off'
        assert resumed['sessions'][0]['status'] == 'off' and resumed['sessions'][0]['catchup'] is None
        after_reset = ar._config(ACCOUNT)
        assert PEER not in after_reset['pauses']
        assert PEER not in after_reset.get('observing', {})
        assert PEER not in after_reset.get('cursors', {})
        assert 'origin' not in after_reset.get('followups', {}).get(PEER, {})

        # 6. Subsequent start establishes a fresh baseline at latest message without replying to historical messages.
        fx.start = AsyncMock()
        started = await ar.start(ACCOUNT, binding, True)
        try:
            assert started['state'] == 'running'
            assert started['sessions'][0]['status'] == 'running'
            assert fx.reads[-1]['baseline'] is True
            assert not fx.attempts() and not fx.sent

            # 7. While running, reset_baseline=True also recovers a permanent gap cleanly without replaying old messages.
            ar._pause(ACCOUNT, dict(code='AUTO_REPLY_SOURCE_GAP', detail='无法找到上次确认的消息'), PEER)
            fx.messages.append(message(3, '暂停期间的另一条旧消息', at=BASE + 3))
            resumed_live = await ar.resume(ACCOUNT, PEER, True, reset_baseline=True)
            assert resumed_live['sessions'][0]['status'] == 'running'
            assert fx.reads[-1]['baseline'] is True
            assert not fx.attempts() and not fx.sent
        finally:
            await ar.stop(ACCOUNT)

    asyncio.run(run())


def test_resume_blocks_in_flight_submitting_and_concurrent_model_pause_and_revoked_account(fx):
    from wechat_decrypt_tool.ai import model_access

    async def run():
        await fx.start()
        ar = fx.ar
        ar._pause(ACCOUNT, dict(code='AUTO_REPLY_SOURCE_GAP', detail='会话来源已变化'), PEER)
        ar.state, ar.account, ar.run_id = 'off', '', ''

        # 1. In-flight submitting attempt MUST block both normal resume and reset_baseline=True.
        submitting = dict(
            id='sub-1', account=ACCOUNT, session_id=PEER, target_name='Peer',
            status='submitting', draft='提交中草稿', messages=[], submission_count=1,
            evidence=None, error=None, review=None, created_at=100,
        )
        fx.store.put(ATTEMPT, submitting)
        for reset in (False, True):
            with pytest.raises(AutoReplyError) as exc_sub:
                await ar.resume(ACCOUNT, PEER, True, reset_baseline=reset)
            assert exc_sub.value.code == 'AUTO_REPLY_SUBMITTING'
            assert PEER in ar._config(ACCOUNT)['pauses'] and PEER in ar._config(ACCOUNT)['observing']
        with fx.store.connection() as db:
            db.execute('DELETE FROM records WHERE kind=? AND id=?', (ATTEMPT, 'sub-1'))

        # 2. model_pause takes priority over config['pauses'] in status() so UI does not show doomed catchup buttons.
        pause_id = model_access.pause_id(ACCOUNT, 'auto_reply')
        fx.store.put('model_pause', dict(account=ACCOUNT, feature='auto_reply', scopes=[PEER]), id=pause_id)
        row = ar.status(ACCOUNT)['sessions'][0]
        assert row['status'] == 'paused'
        assert row['error']['code'] == 'paused'
        assert not (row['catchup'] and row['catchup'].get('pending'))
        with fx.store.connection() as db:
            db.execute("DELETE FROM records WHERE kind=? AND id=?", ('model_pause', pause_id))

        # 3. Concurrent model_pause arriving while source.read() awaits MUST be caught inside atomic transaction.
        original_read = fx.read

        async def read_then_model_pause(*args, **kwargs):
            view = await original_read(*args, **kwargs)
            fx.store.put('model_pause', dict(account=ACCOUNT, feature='auto_reply', scopes=[PEER]), id=pause_id)
            return view

        fx.read = read_then_model_pause
        with pytest.raises(AutoReplyError) as exc_mp:
            await ar.resume(ACCOUNT, PEER, True, reset_baseline=False)
        assert exc_mp.value.code == 'AUTO_REPLY_MODEL_PAUSED'
        assert PEER in ar._config(ACCOUNT)['pauses']
        with fx.store.connection() as db:
            db.execute("DELETE FROM records WHERE kind=? AND id=?", ('model_pause', pause_id))

        # 4. Revoked account fails fast before invoking source.read().
        read_spy = AsyncMock()
        fx.read = read_spy
        fx.store.revoked_accounts.add(ACCOUNT)
        try:
            with pytest.raises(AutoReplyError) as exc_revoked:
                await ar.resume(ACCOUNT, PEER, True, reset_baseline=False)
            assert exc_revoked.value.code == 'AUTO_REPLY_ACCOUNT_REVOKED'
            assert read_spy.call_count == 0
        finally:
            fx.store.revoked_accounts.discard(ACCOUNT)

    asyncio.run(run())


def test_running_resume_reset_baseline_concurrent_with_tick_avoids_keyerror_and_stale_cursor(fx):
    async def run():
        await fx.start()
        ar = fx.ar
        config = ar._config(ACCOUNT)
        config['sessions'].append(dict(session_id=SECOND, target_name='Two', enabled=True, group_trigger='mentions'))
        config['session_versions'][SECOND] = 1
        old_cursor = dict(time=BASE, ids=['s:old'], owner=ACCOUNT)
        config['cursors'][SECOND] = old_cursor
        config.setdefault('observing', {})[SECOND] = auto_reply_module.digest('fixture')
        config['pauses'][SECOND] = dict(code='AUTO_REPLY_SOURCE_GAP', detail='旧断点缺失')
        ar.session_runs[SECOND] = 'two-old'
        ar.session_states[SECOND] = dict(status='paused', error=config['pauses'][SECOND])
        fx.store.put(CONFIG, config)
        fx.validate_window_binding = Mock()
        fx.verify = AsyncMock()

        # Case A ([4-1] exact race): resume(reset_baseline=True) clears cursors[SECOND] and yields in source.read;
        # _tick() reads config snapshot without cursors[SECOND] and yields in source.read(PEER);
        # SECOND finishes baselining and sets session_states[SECOND]='running'; _tick() resumes to SECOND.
        second_in_read = asyncio.Event()
        release_second = asyncio.Event()
        peer_in_read = asyncio.Event()
        release_peer = asyncio.Event()
        second_cursors_seen = []

        async def racing_read(account, session_id, **kwargs):
            if session_id == SECOND:
                second_cursors_seen.append(kwargs.get('cursor'))
                if kwargs.get('baseline'):
                    second_in_read.set()
                    await release_second.wait()
                return fx.view() | dict(messages=[message(10, '新消息') | dict(sender_id=SECOND)])
            if session_id == PEER:
                peer_in_read.set()
                await release_peer.wait()
                return fx.view()
            raise AssertionError(f'unexpected session {session_id}')

        fx.read = racing_read
        resume_task = asyncio.create_task(ar.resume(ACCOUNT, SECOND, True, reset_baseline=True))
        await asyncio.wait_for(second_in_read.wait(), timeout=5)
        assert SECOND not in ar._config(ACCOUNT)['cursors']

        tick_task = asyncio.create_task(ar._tick())
        await asyncio.wait_for(peer_in_read.wait(), timeout=5)

        release_second.set()
        resumed = await asyncio.wait_for(resume_task, timeout=5)
        assert ar.session_states[SECOND]['status'] == 'running'
        assert SECOND in ar._config(ACCOUNT)['cursors']
        assert any(s['session_id'] == SECOND and s['status'] == 'running' for s in resumed['sessions'])

        release_peer.set()
        await asyncio.wait_for(tick_task, timeout=5)
        assert ar.state == 'running' and ar.error is None
        assert ar.session_states[PEER]['status'] == 'running'
        assert ar.session_states[SECOND]['status'] == 'running'

        # Case B (true stale-cursor race): _tick() snapshots config while SECOND is still RUNNING with old_cursor,
        # yields on PEER; while yielded, SECOND pauses and resume(reset_baseline=True) installs fresh_cursor;
        # when _tick() resumes to SECOND, it MUST reload current_config and poll SECOND with fresh_cursor, NEVER old_cursor.
        cfg = ar._config(ACCOUNT)
        cfg['cursors'][SECOND] = old_cursor
        fx.store.put(CONFIG, cfg)
        ar.session_states[SECOND] = dict(status='running', error=None)

        peer_in_read_b = asyncio.Event()
        release_peer_b = asyncio.Event()
        polled_second_cursors = []
        fresh_msg = message(11, '最新') | dict(sender_id=SECOND)

        async def stale_cursor_read(account, session_id, **kwargs):
            if session_id == PEER:
                peer_in_read_b.set()
                await release_peer_b.wait()
                return fx.view()
            if session_id == SECOND:
                if not kwargs.get('baseline'):
                    polled_second_cursors.append(kwargs.get('cursor'))
                    if kwargs.get('cursor') == old_cursor:
                        raise source.AutoReplySourceError('gap', '使用了过期旧游标')
                return fx.view() | dict(
                    messages=[fresh_msg],
                    cursor=dict(time=fresh_msg['time'], ids=[fresh_msg['identity']]),
                    latest_cursor=dict(time=fresh_msg['time'], ids=[fresh_msg['identity']]),
                )
            raise AssertionError(f'unexpected session {session_id}')

        fx.read = stale_cursor_read
        tick_task_b = asyncio.create_task(ar._tick())
        await asyncio.wait_for(peer_in_read_b.wait(), timeout=5)

        ar._pause(ACCOUNT, dict(code='AUTO_REPLY_SOURCE_GAP', detail='旧断点再次断档'), SECOND)
        await ar.resume(ACCOUNT, SECOND, True, reset_baseline=True)
        expected_fresh_cursor = ar._config(ACCOUNT)['cursors'][SECOND]
        assert expected_fresh_cursor != old_cursor
        assert ar.session_states[SECOND]['status'] == 'running'

        release_peer_b.set()
        await asyncio.wait_for(tick_task_b, timeout=5)
        assert polled_second_cursors == [expected_fresh_cursor]
        assert old_cursor not in polled_second_cursors
        assert ar.state == 'running' and ar.error is None
        assert ar.session_states[SECOND]['status'] == 'running'

    asyncio.run(run())


def test_normal_resume_rejects_missing_observing_or_cursor_for_continuity_pause(fx):
    async def run():
        await fx.start()
        ar = fx.ar
        ar._pause(ACCOUNT, dict(code='AUTO_REPLY_SOURCE_GAP', detail='缺页断档'), PEER)
        ar.state, ar.account, ar.run_id = 'off', '', ''

        # 0. Before editing, both observing and valid cursor exist -> reset_only is False.
        assert ar.status(ACCOUNT)['sessions'][0]['catchup']['reset_only'] is False

        # 1. [4-5] Offline disable + re-enable removes observing[PEER] while keeping pauses[PEER] & cursors[PEER].
        cfg = ar.config(ACCOUNT)
        cfg['sessions'][0]['enabled'] = False
        await ar.configure(ACCOUNT, cfg)
        cfg = ar.config(ACCOUNT)
        cfg['sessions'][0]['enabled'] = True
        await ar.configure(ACCOUNT, cfg)

        raw = ar._config(ACCOUNT)
        assert PEER in raw['pauses'] and PEER in raw['cursors'] and PEER not in raw.get('observing', {})
        catchup = ar.status(ACCOUNT)['sessions'][0]['catchup']
        assert catchup['pending'] is True and catchup['reset_only'] is True

        read_spy = AsyncMock(side_effect=fx.read)
        fx.read = read_spy
        with pytest.raises(AutoReplyError) as exc_offline:
            await ar.resume(ACCOUNT, PEER, True, reset_baseline=False)
        assert exc_offline.value.code == 'AUTO_REPLY_SOURCE_GAP'
        assert read_spy.call_count == 0
        assert PEER in ar._config(ACCOUNT)['pauses']

        # 2. [4-5] Running state edit of continuity-paused session also removes observing[PEER];
        # normal resume MUST reject with AUTO_REPLY_SOURCE_GAP instead of silently resetting baseline.
        raw = ar._config(ACCOUNT)
        raw['sessions'].append(dict(session_id=SECOND, target_name='Two', enabled=True, group_trigger='mentions'))
        raw['session_versions'][SECOND] = raw['version']
        raw['cursors'][SECOND] = dict(time=BASE, ids=[], owner=ACCOUNT)
        fx.store.put(CONFIG, raw)
        ar.account, ar.run_id, ar.state = ACCOUNT, 'run-live', 'running'
        ar.session_runs = {PEER: 'r-peer', SECOND: 'r-second'}
        ar.session_states = {
            PEER: dict(status='paused', error=raw['pauses'][PEER]),
            SECOND: dict(status='running', error=None),
        }
        with pytest.raises(AutoReplyError) as exc_running:
            await ar.resume(ACCOUNT, PEER, True, reset_baseline=False)
        assert exc_running.value.code == 'AUTO_REPLY_SOURCE_GAP'
        assert read_spy.call_count == 0
        assert PEER in ar._config(ACCOUNT)['pauses']
        assert ar.session_states[PEER]['status'] == 'paused'

        # 3. [4-2] Offline observing present but cursor missing, empty, or malformed MUST fail fast with AUTO_REPLY_SOURCE_GAP,
        # AND status() MUST emit confirmed=None / start=None / reset_only=True without KeyError or {} type leak;
        # _baseline_session() MUST also raise AUTO_REPLY_SOURCE_GAP instead of KeyError.
        ar.state, ar.account, ar.run_id = 'off', '', ''
        for broken_cursor in ('missing', {}, {'time': BASE}, {'ids': ['s:1']}, {'owner': ACCOUNT}, {'time': True, 'ids': []}):
            raw = ar._config(ACCOUNT)
            raw.setdefault('observing', {})[PEER] = auto_reply_module.digest('fixture')
            if broken_cursor == 'missing':
                raw['cursors'].pop(PEER, None)
            else:
                raw['cursors'][PEER] = broken_cursor
            fx.store.put(CONFIG, raw)
            st = ar.status(ACCOUNT)['sessions'][0]
            assert st['catchup']['pending'] is True
            assert st['catchup']['reset_only'] is True
            assert st['catchup']['confirmed'] is None and st['catchup']['start'] is None
            with pytest.raises(AutoReplyError) as exc_missing_cursor:
                await ar.resume(ACCOUNT, PEER, True, reset_baseline=False)
            assert exc_missing_cursor.value.code == 'AUTO_REPLY_SOURCE_GAP'
            assert read_spy.call_count == 0
            assert PEER in ar._config(ACCOUNT)['pauses']

        # Verify _baseline_session() also rejects empty/malformed cursor with AUTO_REPLY_SOURCE_GAP (session-only, not global KeyError).
        ar.account, ar.run_id, ar.state = ACCOUNT, 'run-broken', 'running'
        ar.session_runs = {PEER: 'r-broken', SECOND: 'r-second'}
        ar.session_states = {PEER: dict(status='off', error=None), SECOND: dict(status='running', error=None)}
        raw = ar._config(ACCOUNT)
        raw['pauses'].pop(PEER, None)
        raw['observing'][PEER] = auto_reply_module.digest('fixture')
        raw['cursors'][PEER] = {}
        fx.store.put(CONFIG, raw)
        with pytest.raises(AutoReplyError) as exc_baseline:
            await ar._baseline_session(ACCOUNT, 'run-broken', raw['sessions'][0], raw['session_versions'][PEER])
        assert exc_baseline.value.code == 'AUTO_REPLY_SOURCE_GAP'
        assert read_spy.call_count == 0
        assert ar.state == 'running' and ar.session_states[PEER]['status'] == 'paused'
        ar.state, ar.account, ar.run_id = 'off', '', ''

        # 4. [4-2] Even on a non-continuity pause, a stray observing entry with missing cursor MUST NOT pass silently.
        raw = ar._config(ACCOUNT)
        raw['pauses'][PEER] = dict(code='AUTO_REPLY_SOURCE_MEMBERS', detail='成员变化')
        raw.setdefault('observing', {})[PEER] = auto_reply_module.digest('fixture')
        raw['cursors'].pop(PEER, None)
        fx.store.put(CONFIG, raw)
        with pytest.raises(AutoReplyError) as exc_stray:
            await ar.resume(ACCOUNT, PEER, True, reset_baseline=False)
        assert exc_stray.value.code == 'AUTO_REPLY_SOURCE_GAP'
        assert read_spy.call_count == 0
        assert PEER in ar._config(ACCOUNT)['pauses']

        # 5. Explicit reset_baseline=True still recovers the continuity pause cleanly.
        raw = ar._config(ACCOUNT)
        raw['pauses'][PEER] = dict(code='AUTO_REPLY_SOURCE_GAP', detail='缺页断档')
        raw.get('observing', {}).pop(PEER, None)
        fx.store.put(CONFIG, raw)
        resumed = await ar.resume(ACCOUNT, PEER, True, reset_baseline=True)
        assert resumed['sessions'][0]['status'] == 'off'
        assert PEER not in ar._config(ACCOUNT)['pauses']

    asyncio.run(run())


def test_resume_rejects_starting_state_before_and_during_source_read(fx):
    async def run():
        await fx.start()
        ar = fx.ar
        ar._pause(ACCOUNT, dict(code='AUTO_REPLY_SOURCE_GAP', detail='缺页断档'), PEER)

        # 1. Fast-fail when same account is already in 'starting' state (for both normal and reset_baseline).
        ar.account, ar.run_id, ar.state = ACCOUNT, 'starting-run', 'starting'
        ar.session_states[PEER] = dict(status='paused', error=ar._config(ACCOUNT)['pauses'][PEER])
        read_spy = AsyncMock(side_effect=fx.read)
        fx.read = read_spy
        for reset in (False, True):
            with pytest.raises(AutoReplyError) as exc_starting:
                await ar.resume(ACCOUNT, PEER, True, reset_baseline=reset)
            assert exc_starting.value.code == 'AUTO_REPLY_STARTING'
            assert read_spy.call_count == 0
            assert PEER in ar._config(ACCOUNT)['pauses']
            assert ar.session_states[PEER]['status'] == 'paused'

        # 2. Concurrent transition to 'starting' while offline source.read() awaits MUST be blocked inside transaction.
        ar.account, ar.run_id, ar.state = '', '', 'off'

        async def read_then_starting(*args, **kwargs):
            view = fx.view()
            ar.account, ar.run_id, ar.state = ACCOUNT, 'race-start', 'starting'
            ar.session_states[PEER] = dict(status='starting', error=None)
            return view

        fx.read = read_then_starting
        with pytest.raises(AutoReplyError) as exc_race:
            await ar.resume(ACCOUNT, PEER, True, reset_baseline=False)
        assert exc_race.value.code == 'AUTO_REPLY_STARTING'
        assert PEER in ar._config(ACCOUNT)['pauses']
        assert ar.session_states[PEER]['status'] == 'starting'

        # 3. Another account in 'starting' state MUST NOT block resuming ACCOUNT.
        ar.account, ar.run_id, ar.state = 'other-account', 'other-run', 'starting'
        fx.read = AsyncMock(return_value=fx.view())
        resumed = await ar.resume(ACCOUNT, PEER, True, reset_baseline=False)
        assert resumed['state'] == 'off'
        assert PEER not in ar._config(ACCOUNT)['pauses']
        assert ar.account == 'other-account' and ar.state == 'starting'

    asyncio.run(run())


def test_resume_clears_account_level_session_source_pause_only_when_all_blockers_resolved(fx):
    from wechat_decrypt_tool.native_send.errors import ERR_NATIVE_ACCOUNT_CHANGED
    from wechat_decrypt_tool.wechat_ui_bridge import WeChatWindowBinding

    async def run():
        await fx.start()
        ar = fx.ar
        binding = WeChatWindowBinding(pid=101, process_created_at=100.0, hwnd=202, tid=303)
        fx.validate_window_binding = Mock()
        fx.start = AsyncMock()
        ar.state, ar.account, ar.run_id = 'off', '', ''

        # 1. Single enabled session fails start() with AUTO_REPLY_SOURCE_GAP -> account enters paused with session error.
        # Normal resume (reset_baseline=False) after source recovers clears self.error, converges state -> 'off',
        # AND preserves observing/cursors so next start() catches up.
        original_read = fx.read
        fx.read = AsyncMock(side_effect=source.AutoReplySourceError('gap', '缺页断档'))
        paused_status = await ar.start(ACCOUNT, binding, True)
        assert paused_status['state'] == 'paused'
        assert paused_status['error']['code'] == 'AUTO_REPLY_SOURCE_GAP'

        fx.read = original_read
        resumed = await ar.resume(ACCOUNT, PEER, True, reset_baseline=False)
        assert resumed['state'] == 'off'
        assert resumed['error'] is None
        assert resumed['active_account'] is None
        assert PEER in ar._config(ACCOUNT).get('observing', {})
        assert PEER in ar._config(ACCOUNT)['cursors']

        started = await ar.start(ACCOUNT, binding, True)
        try:
            assert started['state'] == 'running' and started['error'] is None
        finally:
            await ar.stop()

        # 2. Multi-session all-paused during start(): resuming first updates residual error to second;
        # resuming last converges state -> 'off' and error -> None.
        cfg = ar._config(ACCOUNT)
        cfg['sessions'].append(dict(session_id=SECOND, target_name='Two', enabled=True, group_trigger='mentions'))
        cfg['session_versions'][SECOND] = cfg['version']
        cfg['cursors'][SECOND] = dict(time=BASE, ids=['s:1'], owner=ACCOUNT)
        cfg.setdefault('observing', {})[SECOND] = auto_reply_module.digest('fixture')
        fx.store.put(CONFIG, cfg)

        async def fail_both(account, session_id, **kwargs):
            if session_id == PEER:
                raise source.AutoReplySourceError('gap', '一会话断档')
            raise source.AutoReplySourceError('members', '二会话成员失效')

        fx.read = fail_both
        both_paused = await ar.start(ACCOUNT, binding, True)
        assert both_paused['state'] == 'paused'
        assert both_paused['error']['code'] == 'AUTO_REPLY_SOURCE_GAP'

        after_first = await ar.resume(ACCOUNT, PEER, True, reset_baseline=True)
        assert after_first['state'] == 'paused'
        assert after_first['error']['code'] == 'AUTO_REPLY_SOURCE_MEMBERS'

        after_second = await ar.resume(ACCOUNT, SECOND, True, reset_baseline=False)
        assert after_second['state'] == 'off'
        assert after_second['error'] is None

        # 3. Account-level error (e.g. ERR_NATIVE_ACCOUNT_CHANGED) MUST NOT be cleared by resuming a session.
        ar.account, ar.run_id, ar.state = ACCOUNT, 'acct-err', 'paused'
        ar.error = dict(code=ERR_NATIVE_ACCOUNT_CHANGED, detail='微信账号已切换')
        cfg = ar._config(ACCOUNT)
        cfg['pauses'][PEER] = dict(code='AUTO_REPLY_SOURCE_GAP', detail='断档')
        fx.store.put(CONFIG, cfg)
        kept = await ar.resume(ACCOUNT, PEER, True, reset_baseline=True)
        assert kept['state'] == 'paused'
        assert kept['error']['code'] == ERR_NATIVE_ACCOUNT_CHANGED

        # 4. Residual needs_review on another session MUST keep paused state even if session-source error was present.
        ar.error = dict(code='AUTO_REPLY_SOURCE_GAP', detail='断档')
        cfg = ar._config(ACCOUNT)
        cfg['pauses'][PEER] = dict(code='AUTO_REPLY_SOURCE_GAP', detail='断档')
        fx.store.put(CONFIG, cfg)
        fx.store.put(ATTEMPT, dict(
            id='rev-other', account=ACCOUNT, session_id=SECOND, target_name='Two',
            status='needs_review', draft='旧草稿', messages=[], submission_count=1,
            evidence=None, error=None, review=None, created_at=100,
        ))
        try:
            with_review = await ar.resume(ACCOUNT, PEER, True, reset_baseline=True)
            assert with_review['state'] == 'paused'
            assert with_review['error']['code'] == 'AUTO_REPLY_REVIEW_REQUIRED'
            assert fx.store.get(ATTEMPT, 'rev-other')['status'] == 'needs_review'
        finally:
            with fx.store.connection() as db:
                db.execute('DELETE FROM records WHERE kind=? AND id=?', (ATTEMPT, 'rev-other'))

    asyncio.run(run())


def test_resume_rotates_residual_error_for_non_source_blockers_and_disabled_reviews(fx):
    from wechat_decrypt_tool.ai import model_access
    from wechat_decrypt_tool.native_send.errors import ERR_NATIVE_ACCOUNT_CHANGED
    from wechat_decrypt_tool.wechat_ui_bridge import WeChatWindowBinding

    THIRD = 'wxid_disabled_peer'

    async def run():
        await fx.start()
        ar = fx.ar
        binding = WeChatWindowBinding(pid=101, process_created_at=100.0, hwnd=202, tid=303)
        fx.validate_window_binding = Mock()
        fx.start = AsyncMock()
        original_read = fx.read
        ar.state, ar.account, ar.run_id = 'off', '', ''

        # Ensure PEER (enabled), SECOND (enabled), and THIRD (disabled) exist in config.
        cfg = ar._config(ACCOUNT)
        cfg['sessions'].extend([
            dict(session_id=SECOND, target_name='Two', enabled=True, group_trigger='mentions'),
            dict(session_id=THIRD, target_name='Three', enabled=False, group_trigger='mentions'),
        ])
        cfg['session_versions'][SECOND] = cfg['version']
        cfg['session_versions'][THIRD] = cfg['version']
        fx.store.put(CONFIG, cfg)

        async def fail_peer_gap(account, session_id, **kwargs):
            if session_id == PEER:
                raise source.AutoReplySourceError('gap', '一会话断档')
            return await original_read(account, session_id, **kwargs)

        # 1. Enabled A (AUTO_REPLY_SOURCE_GAP) + enabled B (needs_review, including stale gap pause on B):
        #    resuming A MUST switch error to AUTO_REPLY_REVIEW_REQUIRED (never stale AUTO_REPLY_SOURCE_GAP),
        #    reviewing B switches to B's residual pause, and resuming B converges to 'off'.
        cfg = ar._config(ACCOUNT)
        cfg['pauses'][SECOND] = dict(code='AUTO_REPLY_SOURCE_GAP', detail='旧断档不应掩盖待核实')
        fx.store.put(CONFIG, cfg)
        fx.store.put(ATTEMPT, dict(
            id='rev-enabled-b', account=ACCOUNT, session_id=SECOND, target_name='Two',
            status='needs_review', draft='待核实草稿', messages=[], submission_count=1,
            evidence=None, error=None, review=None, created_at=100,
        ))
        try:
            fx.read = fail_peer_gap
            paused = await ar.start(ACCOUNT, binding, True)
            assert paused['state'] == 'paused'
            assert paused['error']['code'] == 'AUTO_REPLY_SOURCE_GAP'

            after_a = await ar.resume(ACCOUNT, PEER, True, reset_baseline=True)
            assert after_a['state'] == 'paused'
            assert after_a['error']['code'] == 'AUTO_REPLY_REVIEW_REQUIRED'
            assert fx.store.get(ATTEMPT, 'rev-enabled-b')['status'] == 'needs_review'
            assert not fx.sent

            # Clearing needs_review while B still has its pause transitions account error to B's pause (not 'off').
            await ar.review(ACCOUNT, 'rev-enabled-b', 'not_sent')
            after_review = ar.status(ACCOUNT)
            assert after_review['state'] == 'paused'
            assert after_review['error']['code'] == 'AUTO_REPLY_SOURCE_GAP'

            # Resuming B now clears the last blocker and converges state -> 'off'.
            after_b = await ar.resume(ACCOUNT, SECOND, True, reset_baseline=True)
            assert after_b['state'] == 'off'
            assert after_b['error'] is None
        finally:
            with fx.store.connection() as db:
                db.execute('DELETE FROM records WHERE kind=? AND id=?', (ATTEMPT, 'rev-enabled-b'))

        # 1b. Enabled A (AUTO_REPLY_SOURCE_GAP) + enabled B (needs_review + non-SESSION_PAUSE_ERRORS pause NATIVE_SEND_UNKNOWN):
        #     resuming A -> AUTO_REPLY_REVIEW_REQUIRED (while sessions[B] preserves NATIVE_SEND_UNKNOWN);
        #     mutating returned status['error'] MUST NOT break internal pause tracking;
        #     review(B, 'sent') -> rotates to NATIVE_SEND_UNKNOWN; resume(B) -> converges to 'off'.
        cfg = ar._config(ACCOUNT)
        cfg['pauses'][SECOND] = dict(code='NATIVE_SEND_UNKNOWN', detail='发送结果未知，请核对')
        fx.store.put(CONFIG, cfg)
        fx.store.put(ATTEMPT, dict(
            id='rev-enabled-b-unk', account=ACCOUNT, session_id=SECOND, target_name='Two',
            status='needs_review', draft='待核实未知发送', messages=[], submission_count=1,
            evidence=None, error=None, review=None, created_at=100,
        ))
        try:
            fx.read = fail_peer_gap
            paused = await ar.start(ACCOUNT, binding, True)
            assert paused['state'] == 'paused'
            assert paused['error']['code'] == 'AUTO_REPLY_SOURCE_GAP'

            after_a = await ar.resume(ACCOUNT, PEER, True, reset_baseline=True)
            assert after_a['state'] == 'paused'
            assert after_a['error']['code'] == 'AUTO_REPLY_REVIEW_REQUIRED'
            b_row = next(s for s in after_a['sessions'] if s['session_id'] == SECOND)
            assert b_row['status'] == 'needs_review'
            assert b_row['error']['code'] == 'NATIVE_SEND_UNKNOWN'

            # Defensive copy: mutating caller's status['error'] must not corrupt service state.
            after_a['error']['code'] = 'TAMPERED'
            assert ar.status(ACCOUNT)['error']['code'] == 'AUTO_REPLY_REVIEW_REQUIRED'

            await ar.review(ACCOUNT, 'rev-enabled-b-unk', 'sent')
            after_review = ar.status(ACCOUNT)
            assert after_review['state'] == 'paused'
            assert after_review['error']['code'] == 'NATIVE_SEND_UNKNOWN'
            after_review['error']['code'] = 'TAMPERED_AGAIN'

            after_b = await ar.resume(ACCOUNT, SECOND, True, reset_baseline=False)
            assert after_b['state'] == 'off'
            assert after_b['error'] is None
        finally:
            with fx.store.connection() as db:
                db.execute('DELETE FROM records WHERE kind=? AND id=?', (ATTEMPT, 'rev-enabled-b-unk'))

        # 2. Enabled A (AUTO_REPLY_SOURCE_GAP) + enabled B (AUTO_REPLY_REVIEW_RESUME_REQUIRED):
        #    resuming A switches error to AUTO_REPLY_REVIEW_RESUME_REQUIRED; resuming B converges to 'off'.
        cfg = ar._config(ACCOUNT)
        cfg['pauses'][SECOND] = dict(code='AUTO_REPLY_REVIEW_RESUME_REQUIRED', detail='旧批次已核对，检查会话后请单独恢复')
        fx.store.put(CONFIG, cfg)
        fx.read = fail_peer_gap
        paused = await ar.start(ACCOUNT, binding, True)
        assert paused['state'] == 'paused'
        assert paused['error']['code'] == 'AUTO_REPLY_SOURCE_GAP'

        after_a = await ar.resume(ACCOUNT, PEER, True, reset_baseline=True)
        assert after_a['state'] == 'paused'
        assert after_a['error']['code'] == 'AUTO_REPLY_REVIEW_RESUME_REQUIRED'

        after_b = await ar.resume(ACCOUNT, SECOND, True, reset_baseline=False)
        assert after_b['state'] == 'off'
        assert after_b['error'] is None

        # 3. Enabled A (AUTO_REPLY_SOURCE_GAP) + enabled B (model_pause, code='paused'):
        #    resuming A switches error to 'paused'; once model_pause is lifted externally:
        #    - if no blockers remain, status() converges directly to 'off' and unblocks other accounts;
        #    - if B still has an underlying pause, status() rotates from stale 'paused' to B's underlying pause.
        OTHER_ACCOUNT = 'wxid_other_account'
        pause_id = model_access.pause_id(ACCOUNT, 'auto_reply')
        fx.store.put('model_pause', dict(account=ACCOUNT, feature='auto_reply', scopes=[SECOND]), id=pause_id)
        try:
            fx.read = fail_peer_gap
            paused = await ar.start(ACCOUNT, binding, True)
            assert paused['state'] == 'paused'
            assert paused['error']['code'] == 'AUTO_REPLY_SOURCE_GAP'

            after_a = await ar.resume(ACCOUNT, PEER, True, reset_baseline=True)
            assert after_a['state'] == 'paused'
            assert after_a['error']['code'] == 'paused'

            with pytest.raises(AutoReplyError) as exc_mp:
                await ar.resume(ACCOUNT, SECOND, True, reset_baseline=False)
            assert exc_mp.value.code == 'AUTO_REPLY_MODEL_PAUSED'

            # While model_pause is still active, another account cannot start.
            with pytest.raises(AutoReplyError) as exc_busy:
                await ar.start(OTHER_ACCOUNT, binding, True)
            assert exc_busy.value.code == 'AUTO_REPLY_ALREADY_RUNNING'
        finally:
            with fx.store.connection() as db:
                db.execute('DELETE FROM records WHERE kind=? AND id=?', ('model_pause', pause_id))

        # Immediately after model_pause is lifted (without any fake resume), status() and start(other) converge to 'off'.
        assert ar.status(OTHER_ACCOUNT)['active_account'] is None
        lifted = ar.status(ACCOUNT)
        assert lifted['state'] == 'off'
        assert lifted['error'] is None
        assert lifted['active_account'] is None

        # Verify start(other) itself also reconciles stale model_pause even before status() is polled.
        fx.store.put('model_pause', dict(account=ACCOUNT, feature='auto_reply', scopes=[SECOND]), id=pause_id)
        try:
            fx.read = fail_peer_gap
            await ar.start(ACCOUNT, binding, True)
            after_a = await ar.resume(ACCOUNT, PEER, True, reset_baseline=True)
            assert after_a['state'] == 'paused' and after_a['error']['code'] == 'paused'
        finally:
            with fx.store.connection() as db:
                db.execute('DELETE FROM records WHERE kind=? AND id=?', ('model_pause', pause_id))
        from test_unified_ai import grant
        grant(fx.models, 'auto_reply', OTHER_ACCOUNT, 'writer')
        with pytest.raises(AutoReplyError) as exc_other:
            await ar.start(OTHER_ACCOUNT, binding, True)
        # Reached OTHER_ACCOUNT's own session check instead of failing with AUTO_REPLY_ALREADY_RUNNING.
        assert exc_other.value.code in {'AUTO_REPLY_NO_SESSIONS', 'AUTO_REPLY_MODEL_NOT_CONFIGURED'}
        assert ar.state == 'off' and ar.error is None

        # When B ALSO has an underlying config pause beneath model_pause, lifting model_pause rotates to B's underlying pause.
        cfg = ar._config(ACCOUNT)
        cfg['pauses'][SECOND] = dict(code='AUTO_REPLY_SOURCE_MEMBERS', detail='群成员变化')
        fx.store.put(CONFIG, cfg)
        fx.store.put('model_pause', dict(account=ACCOUNT, feature='auto_reply', scopes=[SECOND]), id=pause_id)
        try:
            fx.read = fail_peer_gap
            await ar.start(ACCOUNT, binding, True)
            after_a = await ar.resume(ACCOUNT, PEER, True, reset_baseline=True)
            assert after_a['state'] == 'paused' and after_a['error']['code'] == 'paused'
        finally:
            with fx.store.connection() as db:
                db.execute('DELETE FROM records WHERE kind=? AND id=?', ('model_pause', pause_id))
        rotated = ar.status(ACCOUNT)
        assert rotated['state'] == 'paused'
        assert rotated['error']['code'] == 'AUTO_REPLY_SOURCE_MEMBERS'
        converged = await ar.resume(ACCOUNT, SECOND, True, reset_baseline=False)
        assert converged['state'] == 'off'
        assert converged['error'] is None

        # 4. Enabled A (AUTO_REPLY_SOURCE_GAP) + DISABLED session C (needs_review), with SECOND disabled so remaining == []:
        #    resuming A MUST keep state='paused' and switch error to AUTO_REPLY_REVIEW_REQUIRED (never stale gap);
        #    'uncertain' keeps paused, 'not_sent' resolves the last blocker and converges to 'off'.
        cfg = ar._config(ACCOUNT)
        for s in cfg['sessions']:
            if s['session_id'] == SECOND:
                s['enabled'] = False
        fx.store.put(CONFIG, cfg)
        fx.store.put(ATTEMPT, dict(
            id='rev-disabled-c', account=ACCOUNT, session_id=THIRD, target_name='Three',
            status='needs_review', draft='未启用会话待核实', messages=[], submission_count=1,
            evidence=None, error=None, review=None, created_at=100,
        ))
        try:
            fx.read = fail_peer_gap
            paused = await ar.start(ACCOUNT, binding, True)
            assert paused['state'] == 'paused'
            assert paused['error']['code'] == 'AUTO_REPLY_SOURCE_GAP'

            after_a = await ar.resume(ACCOUNT, PEER, True, reset_baseline=True)
            assert after_a['state'] == 'paused'
            assert after_a['error']['code'] == 'AUTO_REPLY_REVIEW_REQUIRED'
            assert fx.store.get(ATTEMPT, 'rev-disabled-c')['status'] == 'needs_review'
            assert not fx.sent

            await ar.review(ACCOUNT, 'rev-disabled-c', 'uncertain')
            still_blocked = ar.status(ACCOUNT)
            assert still_blocked['state'] == 'paused'
            assert still_blocked['error']['code'] == 'AUTO_REPLY_REVIEW_REQUIRED'

            await ar.review(ACCOUNT, 'rev-disabled-c', 'not_sent')
            resolved = ar.status(ACCOUNT)
            assert resolved['state'] == 'off'
            assert resolved['error'] is None
            assert not fx.sent
        finally:
            with fx.store.connection() as db:
                db.execute('DELETE FROM records WHERE kind=? AND id=?', (ATTEMPT, 'rev-disabled-c'))

        # 5. Enabled A (AUTO_REPLY_SOURCE_GAP) + in-flight submitting on another session (remaining == []):
        #    resuming A MUST keep state='paused' and switch error to AUTO_REPLY_SUBMITTING (never stale gap);
        #    if submitting transitions to needs_review, status() rotates to AUTO_REPLY_REVIEW_REQUIRED;
        #    once submitting finishes (completed) with no other blockers, status() converges to 'off'.
        fx.store.put(ATTEMPT, dict(
            id='sub-disabled-c', account=ACCOUNT, session_id=THIRD, target_name='Three',
            status='submitting', draft='在途提交', messages=[], submission_count=1,
            evidence=None, error=None, review=None, created_at=100,
        ))
        try:
            fx.read = fail_peer_gap
            paused = await ar.start(ACCOUNT, binding, True)
            assert paused['state'] == 'paused'
            assert paused['error']['code'] == 'AUTO_REPLY_SOURCE_GAP'

            after_a = await ar.resume(ACCOUNT, PEER, True, reset_baseline=True)
            assert after_a['state'] == 'paused'
            assert after_a['error']['code'] == 'AUTO_REPLY_SUBMITTING'
            assert fx.store.get(ATTEMPT, 'sub-disabled-c')['status'] == 'submitting'
            assert not fx.sent

            # Submitting turns into needs_review -> status() rotates stale AUTO_REPLY_SUBMITTING -> AUTO_REPLY_REVIEW_REQUIRED.
            sub_rec = fx.store.get(ATTEMPT, 'sub-disabled-c')
            sub_rec['status'] = 'needs_review'
            fx.store.put(ATTEMPT, sub_rec)
            escalated = ar.status(ACCOUNT)
            assert escalated['state'] == 'paused'
            assert escalated['error']['code'] == 'AUTO_REPLY_REVIEW_REQUIRED'

            await ar.review(ACCOUNT, 'sub-disabled-c', 'not_sent')
            cleared = ar.status(ACCOUNT)
            assert cleared['state'] == 'off'
            assert cleared['error'] is None

            # Submitting completes cleanly -> status() converges directly to 'off'.
            sub_rec = fx.store.get(ATTEMPT, 'sub-disabled-c')
            sub_rec['status'] = 'submitting'
            fx.store.put(ATTEMPT, sub_rec)
            await ar.start(ACCOUNT, binding, True)
            after_a2 = await ar.resume(ACCOUNT, PEER, True, reset_baseline=True)
            assert after_a2['state'] == 'paused' and after_a2['error']['code'] == 'AUTO_REPLY_SUBMITTING'
            sub_rec['status'] = 'completed'
            fx.store.put(ATTEMPT, sub_rec)
            finished = ar.status(ACCOUNT)
            assert finished['state'] == 'off'
            assert finished['error'] is None
        finally:
            with fx.store.connection() as db:
                db.execute('DELETE FROM records WHERE kind=? AND id=?', (ATTEMPT, 'sub-disabled-c'))

        # 6. Priority check: needs_review beats paused enabled session, AND account-level error is still never overwritten.
        cfg = ar._config(ACCOUNT)
        for s in cfg['sessions']:
            if s['session_id'] == SECOND:
                s['enabled'] = True
        cfg['pauses'][SECOND] = dict(code='AUTO_REPLY_REVIEW_RESUME_REQUIRED', detail='待单独恢复')
        fx.store.put(CONFIG, cfg)
        fx.store.put(ATTEMPT, dict(
            id='rev-priority', account=ACCOUNT, session_id=THIRD, target_name='Three',
            status='needs_review', draft='待核实优先', messages=[], submission_count=1,
            evidence=None, error=None, review=None, created_at=100,
        ))
        try:
            fx.read = fail_peer_gap
            paused = await ar.start(ACCOUNT, binding, True)
            assert paused['state'] == 'paused'
            assert paused['error']['code'] == 'AUTO_REPLY_SOURCE_GAP'

            after_a = await ar.resume(ACCOUNT, PEER, True, reset_baseline=True)
            assert after_a['state'] == 'paused'
            assert after_a['error']['code'] == 'AUTO_REPLY_REVIEW_REQUIRED'

            # Account-level pause replacing rotated session-pause error MUST NOT be cleared by resume(), status(), or start(other).
            ar._pause(ACCOUNT, dict(code=ERR_NATIVE_ACCOUNT_CHANGED, detail='微信账号已切换'))
            kept = await ar.resume(ACCOUNT, SECOND, True, reset_baseline=False)
            assert kept['state'] == 'paused'
            assert kept['error']['code'] == ERR_NATIVE_ACCOUNT_CHANGED
            assert ar.status(ACCOUNT)['state'] == 'paused'
            assert ar.status(ACCOUNT)['error']['code'] == ERR_NATIVE_ACCOUNT_CHANGED
            with pytest.raises(AutoReplyError) as exc_acct_locked:
                await ar.start(OTHER_ACCOUNT, binding, True)
            assert exc_acct_locked.value.code == 'AUTO_REPLY_ALREADY_RUNNING'
        finally:
            with fx.store.connection() as db:
                db.execute('DELETE FROM records WHERE kind=? AND id=?', (ATTEMPT, 'rev-priority'))

    asyncio.run(run())


def test_configure_reconciles_offline_pause_without_clearing_account_level_errors(fx):
    from wechat_decrypt_tool.native_send.errors import ERR_NATIVE_ACCOUNT_CHANGED
    from wechat_decrypt_tool.wechat_ui_bridge import WeChatWindowBinding

    THIRD = 'wxid_disabled_peer'
    OTHER_ACCOUNT = 'wxid_other_account'

    async def run():
        await fx.start()
        ar = fx.ar
        binding = WeChatWindowBinding(pid=101, process_created_at=100.0, hwnd=202, tid=303)
        fx.validate_window_binding = Mock()
        fx.start = AsyncMock()
        original_read = fx.read
        ar.state, ar.account, ar.run_id = 'off', '', ''

        async def fail_peer_gap(account, session_id, **kwargs):
            if session_id == PEER:
                raise source.AutoReplySourceError('gap', '一会话断档')
            return await original_read(account, session_id, **kwargs)

        async def save_enabled(enabled_map):
            current = ar.config(ACCOUNT)
            body = dict(
                version=current['version'],
                profile_id=current['profile_id'],
                model_id=current['model_id'],
                profile_revision=current['profile_revision'],
                system_prompt=current['system_prompt'],
                sessions=[
                    dict(session_id=PEER, target_name='Peer', enabled=enabled_map[PEER], group_trigger='mentions'),
                    dict(session_id=SECOND, target_name='Two', enabled=enabled_map[SECOND], group_trigger='mentions'),
                    dict(session_id=THIRD, target_name='Three', enabled=enabled_map[THIRD], group_trigger='mentions'),
                ],
            )
            preview = await ar.configure(ACCOUNT, body, preview=True)
            resume_ids = [row['id'] for row in preview.get('impacts', []) if row.get('can_resume')]
            return await ar.configure(ACCOUNT, body, proof=preview.get('proof', ''), resume=resume_ids)

        await save_enabled({PEER: True, SECOND: True, THIRD: False})

        # 1. Disable paused A while paused B (AUTO_REPLY_REVIEW_RESUME_REQUIRED) remains enabled ->
        #    configure() itself rotates error to B instead of keeping disabled A's stale AUTO_REPLY_SOURCE_GAP.
        cfg = ar._config(ACCOUNT)
        cfg['pauses'][SECOND] = dict(code='AUTO_REPLY_REVIEW_RESUME_REQUIRED', detail='旧批次已核对，请单独恢复')
        fx.store.put(CONFIG, cfg)
        fx.read = fail_peer_gap
        paused = await ar.start(ACCOUNT, binding, True)
        assert paused['state'] == 'paused'
        assert paused['error']['code'] == 'AUTO_REPLY_SOURCE_GAP'

        await save_enabled({PEER: False, SECOND: True, THIRD: False})
        assert ar.state == 'paused' and ar.error['code'] == 'AUTO_REPLY_REVIEW_RESUME_REQUIRED'
        after_disable_a = ar.status(ACCOUNT)
        assert after_disable_a['state'] == 'paused'
        assert after_disable_a['error']['code'] == 'AUTO_REPLY_REVIEW_RESUME_REQUIRED'

        # 2. Disable B while disabled C has needs_review -> rotates error to AUTO_REPLY_REVIEW_REQUIRED (never clears review).
        fx.store.put(ATTEMPT, dict(
            id='rev-cfg-c', account=ACCOUNT, session_id=THIRD, target_name='Three',
            status='needs_review', draft='未启用待核实', messages=[], submission_count=1,
            evidence=None, error=None, review=None, created_at=100,
        ))
        try:
            await save_enabled({PEER: False, SECOND: False, THIRD: False})
            assert ar.state == 'paused' and ar.error['code'] == 'AUTO_REPLY_REVIEW_REQUIRED'
            with_review = ar.status(ACCOUNT)
            assert with_review['state'] == 'paused'
            assert with_review['error']['code'] == 'AUTO_REPLY_REVIEW_REQUIRED'
            assert fx.store.get(ATTEMPT, 'rev-cfg-c')['status'] == 'needs_review'

            await ar.review(ACCOUNT, 'rev-cfg-c', 'not_sent')
            assert ar.state == 'off' and ar.error is None
            resolved = ar.status(ACCOUNT)
            assert resolved['state'] == 'off'
            assert resolved['error'] is None
            assert resolved['active_account'] is None
        finally:
            with fx.store.connection() as db:
                db.execute('DELETE FROM records WHERE kind=? AND id=?', (ATTEMPT, 'rev-cfg-c'))

        # 3. Disable last paused session while an unblocked session is enabled -> converges cleanly to 'off'.
        cfg = ar._config(ACCOUNT)
        cfg['pauses'].pop(PEER, None)
        cfg['pauses'].pop(SECOND, None)
        fx.store.put(CONFIG, cfg)
        await save_enabled({PEER: True, SECOND: False, THIRD: False})
        fx.read = fail_peer_gap
        paused2 = await ar.start(ACCOUNT, binding, True)
        assert paused2['state'] == 'paused'
        assert paused2['error']['code'] == 'AUTO_REPLY_SOURCE_GAP'

        await save_enabled({PEER: False, SECOND: True, THIRD: False})
        assert ar.state == 'off' and ar.error is None
        converged = ar.status(ACCOUNT)
        assert converged['state'] == 'off'
        assert converged['error'] is None
        assert converged['active_account'] is None

        # 4. Account-level pause error MUST NOT be cleared when configure() disables sessions.
        ar.account, ar.run_id, ar.state = ACCOUNT, 'acct-err-cfg', 'paused'
        ar._pause(ACCOUNT, dict(code=ERR_NATIVE_ACCOUNT_CHANGED, detail='微信账号已切换'))
        await save_enabled({PEER: False, SECOND: False, THIRD: False})
        assert ar.state == 'paused' and ar.error['code'] == ERR_NATIVE_ACCOUNT_CHANGED
        kept = ar.status(ACCOUNT)
        assert kept['state'] == 'paused'
        assert kept['error']['code'] == ERR_NATIVE_ACCOUNT_CHANGED
        assert kept['active_account'] == ACCOUNT
        with pytest.raises(AutoReplyError) as exc_other:
            await ar.start(OTHER_ACCOUNT, binding, True)
        assert exc_other.value.code == 'AUTO_REPLY_ALREADY_RUNNING'

    asyncio.run(run())


def test_cross_account_stop_preserves_reconciled_observing_and_reconciles_stale_model_pause(fx):
    from wechat_decrypt_tool.ai import model_access
    from wechat_decrypt_tool.native_send.errors import ERR_NATIVE_ACCOUNT_CHANGED
    from wechat_decrypt_tool.wechat_ui_bridge import WeChatWindowBinding

    OTHER_ACCOUNT = 'wxid_other_account'

    async def run():
        await fx.start()
        ar = fx.ar
        binding = WeChatWindowBinding(pid=101, process_created_at=100.0, hwnd=202, tid=303)
        fx.validate_window_binding = Mock()
        fx.start = AsyncMock()
        original_read = fx.read
        ar.state, ar.account, ar.run_id = 'off', '', ''

        # 1. ACCOUNT converges to 'off' via _reconcile_offline_pause (preserving observing/cursors);
        #    self.account must be cleared, and stop(expected_account=OTHER_ACCOUNT) must NOT wipe ACCOUNT's observing.
        fx.read = AsyncMock(side_effect=source.AutoReplySourceError('gap', '缺页断档'))
        paused = await ar.start(ACCOUNT, binding, True)
        assert paused['state'] == 'paused' and paused['error']['code'] == 'AUTO_REPLY_SOURCE_GAP'

        fx.read = original_read
        resumed = await ar.resume(ACCOUNT, PEER, True, reset_baseline=False)
        assert resumed['state'] == 'off' and resumed['error'] is None
        assert ar.state == 'off' and ar.account == '' and ar.run_id == ''
        assert PEER in ar._config(ACCOUNT).get('observing', {})

        stopped_other = await ar.stop(expected_account=OTHER_ACCOUNT)
        assert stopped_other['state'] == 'off'
        assert stopped_other['account'] == OTHER_ACCOUNT
        assert stopped_other['active_account'] is None
        assert PEER in ar._config(ACCOUNT).get('observing', {})
        assert PEER in ar._config(ACCOUNT)['cursors']

        # Subsequent start(ACCOUNT) still uses preserved observing/cursor for reconnect catch-up.
        fx.reads.clear()
        started = await ar.start(ACCOUNT, binding, True)
        try:
            assert started['state'] == 'running'
            assert fx.reads[-1]['baseline'] is False
        finally:
            stopped_self = await ar.stop(expected_account=ACCOUNT)
            assert stopped_self['state'] == 'off' and stopped_self['account'] == ACCOUNT
            assert ar.state == 'off' and ar.account == ''
            assert not ar._config(ACCOUNT).get('observing')

        # 2. Defensive isolation: even if ar.state == 'off' with stale ar.account == ACCOUNT (e.g. post-recover),
        #    stop(expected_account=OTHER_ACCOUNT) MUST NOT cancel ACCOUNT's attempts or pop ACCOUNT's observing.
        cfg = ar._config(ACCOUNT)
        cfg.setdefault('observing', {})[PEER] = auto_reply_module.digest('fixture')
        fx.store.put(CONFIG, cfg)
        fx.store.put(ATTEMPT, dict(
            id='acc-a-collecting', account=ACCOUNT, session_id=PEER, target_name='Peer',
            status='collecting', draft='', messages=[], submission_count=0,
            evidence=None, error=None, review=None, created_at=100,
        ))
        try:
            ar.state, ar.run_id, ar.account = 'off', '', ACCOUNT
            res = await ar.stop(expected_account=OTHER_ACCOUNT)
            assert res['state'] == 'off' and res['account'] == OTHER_ACCOUNT
            assert PEER in ar._config(ACCOUNT).get('observing', {})
            assert fx.store.get(ATTEMPT, 'acc-a-collecting')['status'] == 'collecting'
        finally:
            with fx.store.connection() as db:
                db.execute('DELETE FROM records WHERE kind=? AND id=?', (ATTEMPT, 'acc-a-collecting'))
            ar.state, ar.run_id, ar.account = 'off', '', ''

        # 3. External model_pause on ACCOUNT:
        #    - while active, stop(expected_account=OTHER_ACCOUNT) raises AUTO_REPLY_ACCOUNT_MISMATCH;
        #    - once lifted externally (without polling status/start), stop(expected_account=OTHER_ACCOUNT) reconciles
        #      stale pause cleanly without AUTO_REPLY_ACCOUNT_MISMATCH and preserves ACCOUNT's observing.
        cfg = ar._config(ACCOUNT)
        cfg['sessions'].append(dict(session_id=SECOND, target_name='Two', enabled=True, group_trigger='mentions'))
        cfg['session_versions'][SECOND] = cfg['version']
        cfg.setdefault('observing', {})[PEER] = auto_reply_module.digest('fixture')
        cfg['cursors'][PEER] = dict(time=BASE + 1, ids=['s:1'], owner=ACCOUNT)
        fx.store.put(CONFIG, cfg)

        async def fail_peer_gap(account, session_id, **kwargs):
            if session_id == PEER:
                raise source.AutoReplySourceError('gap', '一会话断档')
            return await original_read(account, session_id, **kwargs)

        pause_id = model_access.pause_id(ACCOUNT, 'auto_reply')
        fx.store.put('model_pause', dict(account=ACCOUNT, feature='auto_reply', scopes=[SECOND]), id=pause_id)
        try:
            fx.read = fail_peer_gap
            await ar.start(ACCOUNT, binding, True)
            fx.read = original_read
            after_a = await ar.resume(ACCOUNT, PEER, True, reset_baseline=False)
            assert after_a['state'] == 'paused' and after_a['error']['code'] == 'paused'
            assert ar.account == ACCOUNT
            assert PEER in ar._config(ACCOUNT).get('observing', {})

            # Active model_pause still blocks OTHER_ACCOUNT from stopping.
            with pytest.raises(AutoReplyError) as exc_active:
                await ar.stop(expected_account=OTHER_ACCOUNT)
            assert exc_active.value.code == 'AUTO_REPLY_ACCOUNT_MISMATCH'
            assert ar.state == 'paused' and ar.account == ACCOUNT
            assert PEER in ar._config(ACCOUNT).get('observing', {})
        finally:
            with fx.store.connection() as db:
                db.execute('DELETE FROM records WHERE kind=? AND id=?', ('model_pause', pause_id))

        # Lift model_pause externally and call stop(OTHER_ACCOUNT) directly (no prior status()/start()).
        stopped_after_lift = await ar.stop(expected_account=OTHER_ACCOUNT)
        assert stopped_after_lift['state'] == 'off'
        assert stopped_after_lift['account'] == OTHER_ACCOUNT
        assert stopped_after_lift['active_account'] is None
        assert ar.state == 'off' and ar.account == '' and ar.error is None
        assert PEER in ar._config(ACCOUNT).get('observing', {})

        # 4. Same-account explicit stop(ACCOUNT) right after external model_pause lift still clears ACCOUNT's observing.
        fx.store.put('model_pause', dict(account=ACCOUNT, feature='auto_reply', scopes=[SECOND]), id=pause_id)
        try:
            fx.read = fail_peer_gap
            await ar.start(ACCOUNT, binding, True)
            fx.read = original_read
            after_a2 = await ar.resume(ACCOUNT, PEER, True, reset_baseline=False)
            assert after_a2['state'] == 'paused' and after_a2['error']['code'] == 'paused'
            assert PEER in ar._config(ACCOUNT).get('observing', {})
        finally:
            with fx.store.connection() as db:
                db.execute('DELETE FROM records WHERE kind=? AND id=?', ('model_pause', pause_id))

        stopped_own = await ar.stop(expected_account=ACCOUNT)
        assert stopped_own['state'] == 'off' and stopped_own['account'] == ACCOUNT
        assert ar.state == 'off' and ar.account == ''
        assert not ar._config(ACCOUNT).get('observing')

        # 5. Underlying config pause beneath lifted model_pause MUST rotate error and still block OTHER_ACCOUNT.
        cfg = ar._config(ACCOUNT)
        cfg['pauses'][SECOND] = dict(code='AUTO_REPLY_SOURCE_MEMBERS', detail='群成员变化')
        cfg.setdefault('observing', {})[PEER] = auto_reply_module.digest('fixture')
        fx.store.put(CONFIG, cfg)
        fx.store.put('model_pause', dict(account=ACCOUNT, feature='auto_reply', scopes=[SECOND]), id=pause_id)
        try:
            fx.read = fail_peer_gap
            await ar.start(ACCOUNT, binding, True)
            fx.read = original_read
            after_a3 = await ar.resume(ACCOUNT, PEER, True, reset_baseline=False)
            assert after_a3['state'] == 'paused' and after_a3['error']['code'] == 'paused'
        finally:
            with fx.store.connection() as db:
                db.execute('DELETE FROM records WHERE kind=? AND id=?', ('model_pause', pause_id))

        with pytest.raises(AutoReplyError) as exc_underlying:
            await ar.stop(expected_account=OTHER_ACCOUNT)
        assert exc_underlying.value.code == 'AUTO_REPLY_ACCOUNT_MISMATCH'
        assert ar.state == 'paused' and ar.account == ACCOUNT
        assert ar.error['code'] == 'AUTO_REPLY_SOURCE_MEMBERS'
        assert PEER in ar._config(ACCOUNT).get('observing', {})

        # 6. Account-level pause error MUST also keep blocking OTHER_ACCOUNT until ACCOUNT itself stops.
        ar._pause(ACCOUNT, dict(code=ERR_NATIVE_ACCOUNT_CHANGED, detail='微信账号已切换'))
        with pytest.raises(AutoReplyError) as exc_acct:
            await ar.stop(expected_account=OTHER_ACCOUNT)
        assert exc_acct.value.code == 'AUTO_REPLY_ACCOUNT_MISMATCH'
        assert ar.state == 'paused' and ar.account == ACCOUNT

        await ar.stop(expected_account=ACCOUNT)
        assert ar.state == 'off' and ar.account == '' and ar.error is None
        assert not ar._config(ACCOUNT).get('observing')

        # 7. Disconnect stop() (expected_account=None) clears ar.account while preserving ACCOUNT's observing,
        #    and a worker failure during stop() keeps ar.account == ACCOUNT so OTHER_ACCOUNT stays blocked.
        cfg = ar._config(ACCOUNT)
        cfg['pauses'].pop(SECOND, None)
        cfg.setdefault('observing', {})[PEER] = auto_reply_module.digest('fixture')
        fx.store.put(CONFIG, cfg)
        ar.state, ar.run_id, ar.account = 'paused', 'disc-run', ACCOUNT
        disconnected = await ar.stop()
        assert disconnected['state'] == 'off' and disconnected['account'] == ACCOUNT
        assert disconnected['active_account'] is None
        assert ar.state == 'off' and ar.account == ''
        assert PEER in ar._config(ACCOUNT).get('observing', {})

        async def fail_worker():
            raise RuntimeError('worker-boom')

        ar.state, ar.run_id, ar.account = 'running', 'fail-run', ACCOUNT
        ar.workers['bad-worker'] = asyncio.create_task(fail_worker())
        try:
            with pytest.raises(AutoReplyError) as exc_stop_fail:
                await ar.stop(expected_account=ACCOUNT)
            assert exc_stop_fail.value.code == 'AUTO_REPLY_STOP_FAILED'
            assert ar.state == 'paused' and ar.account == ACCOUNT
            with pytest.raises(AutoReplyError) as exc_still_owned:
                await ar.stop(expected_account=OTHER_ACCOUNT)
            assert exc_still_owned.value.code == 'AUTO_REPLY_ACCOUNT_MISMATCH'
        finally:
            ar.workers.clear()
            await ar.stop(expected_account=ACCOUNT)
            assert ar.state == 'off' and ar.account == ''

    asyncio.run(run())


def test_stop_with_inflight_submitting_pause_concurrent_stop_purge_and_http_route(fx, monkeypatch):
    import httpx

    from wechat_decrypt_tool.ai import model_access
    from wechat_decrypt_tool.api import app
    from wechat_decrypt_tool.native_send.errors import ERR_NATIVE_ACCOUNT_CHANGED, NativeAccountChangedError
    from wechat_decrypt_tool.routers import auto_reply as auto_reply_router
    from wechat_decrypt_tool.wechat_ui_bridge import WeChatWindowBinding

    OTHER_ACCOUNT = 'wxid_other_account'

    async def run():
        await fx.start()
        ar = fx.ar
        binding = WeChatWindowBinding(pid=101, process_created_at=100.0, hwnd=202, tid=303)
        fx.validate_window_binding = Mock()
        fx.start = AsyncMock()
        original_read = fx.read
        original_send = fx.send_controlled_text

        # Seed OTHER_ACCOUNT config with observing so we can assert cross-account isolation.
        other_cfg = ar._config(OTHER_ACCOUNT)
        other_cfg['sessions'] = [dict(session_id=SECOND, target_name='OtherPeer', enabled=True, group_trigger='mentions')]
        other_cfg['session_versions'] = {SECOND: 1}
        other_cfg['version'] = 1
        other_cfg['observing'] = {SECOND: auto_reply_module.digest('other-fixture')}
        other_cfg['cursors'] = {SECOND: dict(time=BASE, ids=['s:1'], owner=OTHER_ACCOUNT)}
        fx.store.put(CONFIG, other_cfg)

        # 1. Real _execute() path: in-flight submitting worker hits NativeAccountChangedError during stop(ACCOUNT).
        #    - While stop(ACCOUNT) awaits the worker, concurrent stop(OTHER_ACCOUNT) raises AUTO_REPLY_STOPPING
        #      without touching OTHER_ACCOUNT's observing.
        #    - When the worker calls _pause(ACCOUNT, reason) during stop(), ar MUST NOT end up in the poisoned
        #      (state='paused', account='') deadlock; needs_review + config['pauses'][PEER] stay persisted and
        #      both ACCOUNT and OTHER_ACCOUNT remain usable afterwards.
        entered_submitting = asyncio.Event()
        release_send = asyncio.Event()

        async def fail_account_changed_mid_submit(*, check_before_send, persist_submission, verify_before_submit, **kwargs):
            await check_before_send()
            verify_before_submit()
            persist_submission()
            entered_submitting.set()
            await release_send.wait()
            raise NativeAccountChangedError('微信已切换至其他账号')

        fx.send_controlled_text = fail_account_changed_mid_submit
        try:
            fx.consume(message(2, '你好'))
            fx.schedule()
            await asyncio.wait_for(entered_submitting.wait(), timeout=5)
            assert len(ar.workers) == 1

            stop_a_task = asyncio.create_task(ar.stop(expected_account=ACCOUNT))
            await asyncio.sleep(0)
            assert ar.stopping is True and ar.state == 'off'

            with pytest.raises(AutoReplyError) as exc_stopping:
                await ar.stop(expected_account=OTHER_ACCOUNT)
            assert exc_stopping.value.code == 'AUTO_REPLY_STOPPING'
            assert SECOND in ar._config(OTHER_ACCOUNT).get('observing', {})

            release_send.set()
            stopped_a = await stop_a_task
            assert stopped_a['state'] == 'off'
            assert stopped_a['account'] == ACCOUNT
            assert stopped_a['active_account'] is None
            assert stopped_a['error'] is None
            peer_row = next(s for s in stopped_a['sessions'] if s['session_id'] == PEER)
            assert peer_row['status'] == 'needs_review'
            assert peer_row['error']['code'] == ERR_NATIVE_ACCOUNT_CHANGED
            assert ar.state == 'off' and ar.account == '' and ar.error is None
            assert PEER in ar._config(ACCOUNT)['pauses']
            assert ar._review_sessions(ACCOUNT) == {PEER}
            assert SECOND in ar._config(OTHER_ACCOUNT).get('observing', {})

            # Neither ACCOUNT nor OTHER_ACCOUNT is deadlocked after stop() completes.
            follow_a = await ar.stop(expected_account=ACCOUNT)
            assert follow_a['state'] == 'off' and follow_a['active_account'] is None
            follow_b = await ar.stop(expected_account=OTHER_ACCOUNT)
            assert follow_b['state'] == 'off' and follow_b['account'] == OTHER_ACCOUNT and follow_b['active_account'] is None
            assert not ar._config(OTHER_ACCOUNT).get('observing')
        finally:
            fx.send_controlled_text = original_send
            with fx.store.connection() as db:
                db.execute('DELETE FROM records WHERE kind=? AND account=?', (ATTEMPT, ACCOUNT))
            cfg = ar._config(ACCOUNT)
            cfg['pauses'].clear()
            fx.store.put(CONFIG, cfg)

        # 2. Corrupt cross-account config row must raise AUTO_REPLY_ACCOUNT_MISMATCH without mutating observing.
        corrupt_id = 'wxid_corrupt_cfg'
        with fx.store.connection() as db:
            db.execute(
                'INSERT INTO records(kind,id,account,body,updated) VALUES(?,?,?,?,?)',
                (
                    CONFIG,
                    corrupt_id,
                    ACCOUNT,
                    json.dumps(dict(
                        id=corrupt_id, account=ACCOUNT, version=1, sessions=[], cursors={}, pauses={},
                        session_versions={}, observing={PEER: auto_reply_module.digest('fixture')},
                    )),
                    1.0,
                ),
            )
        try:
            with pytest.raises(AutoReplyError) as exc_corrupt:
                await ar.stop(expected_account=corrupt_id)
            assert exc_corrupt.value.code == 'AUTO_REPLY_ACCOUNT_MISMATCH'
            with fx.store.connection() as db:
                raw = json.loads(db.execute('SELECT body FROM records WHERE kind=? AND id=?', (CONFIG, corrupt_id)).fetchone()[0])
            assert PEER in raw.get('observing', {})
        finally:
            with fx.store.connection() as db:
                db.execute('DELETE FROM records WHERE kind=? AND id=?', (CONFIG, corrupt_id))

        # 3. purge_account(ACCOUNT) with an in-flight worker keeps full isolation when OTHER_ACCOUNT calls stop():
        #    stop(OTHER_ACCOUNT) clears only OTHER_ACCOUNT's observing, does NOT cancel/clear ACCOUNT's worker,
        #    ar.account, or AUTO_REPLY_ACCOUNT_REVOKED, while start(OTHER_ACCOUNT) still blocks with AUTO_REPLY_STOPPING.
        other_cfg = ar._config(OTHER_ACCOUNT)
        other_cfg['observing'] = {SECOND: auto_reply_module.digest('other-fixture-2')}
        fx.store.put(CONFIG, other_cfg)

        worker_release = asyncio.Event()

        async def purged_inflight_worker():
            await worker_release.wait()

        ar.account, ar.run_id, ar.state = ACCOUNT, 'purge-run', 'running'
        purged_task = asyncio.create_task(purged_inflight_worker())
        ar.workers['purged-submitting'] = purged_task
        try:
            ar.purge_account(ACCOUNT)
            assert ar.state == 'off' and ar.account == ACCOUNT
            assert ar.error['code'] == 'AUTO_REPLY_ACCOUNT_REVOKED'
            assert not purged_task.done()

            stopped_b = await ar.stop(expected_account=OTHER_ACCOUNT)
            assert stopped_b['state'] == 'off'
            assert stopped_b['account'] == OTHER_ACCOUNT
            assert stopped_b['active_account'] is None
            assert not ar._config(OTHER_ACCOUNT).get('observing')
            assert not purged_task.done()
            assert ar.account == ACCOUNT and ar.error['code'] == 'AUTO_REPLY_ACCOUNT_REVOKED'

            with pytest.raises(AutoReplyError) as exc_start_busy:
                await ar.start(OTHER_ACCOUNT, binding, True)
            assert exc_start_busy.value.code == 'AUTO_REPLY_STOPPING'
        finally:
            worker_release.set()
            await purged_task
            ar.workers.pop('purged-submitting', None)
            ar.account, ar.run_id, ar.state, ar.error = '', '', 'off', None

        # 4. End-to-end FastAPI POST /api/ai/auto-reply/stop route contract matching frontend checkedStatus().
        monkeypatch.setattr(auto_reply_router, 'get_auto_reply_service', lambda: ar)
        monkeypatch.setattr(auto_reply_router, 'account_name', lambda value: value)

        cfg = ar._config(ACCOUNT)
        cfg['sessions'].append(dict(session_id=SECOND, target_name='Two', enabled=True, group_trigger='mentions'))
        cfg['session_versions'][SECOND] = cfg['version']
        cfg.setdefault('observing', {})[PEER] = auto_reply_module.digest('fixture')
        cfg['cursors'][PEER] = dict(time=BASE + 1, ids=['s:1'], owner=ACCOUNT)
        fx.store.put(CONFIG, cfg)

        async def fail_peer_gap(account, session_id, **kwargs):
            if session_id == PEER:
                raise source.AutoReplySourceError('gap', '一会话断档')
            return await original_read(account, session_id, **kwargs)

        pause_id = model_access.pause_id(ACCOUNT, 'auto_reply')
        fx.store.put('model_pause', dict(account=ACCOUNT, feature='auto_reply', scopes=[SECOND]), id=pause_id)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://127.0.0.1/api/ai/auto-reply/') as client:
            try:
                fx.read = fail_peer_gap
                await ar.start(ACCOUNT, binding, True)
                fx.read = original_read
                await ar.resume(ACCOUNT, PEER, True, reset_baseline=False)
                assert ar.state == 'paused' and ar.error['code'] == 'paused'

                # Active model_pause blocks OTHER_ACCOUNT via HTTP 409 AUTO_REPLY_ACCOUNT_MISMATCH.
                blocked_resp = await client.post('stop', json=dict(account=OTHER_ACCOUNT))
                assert blocked_resp.status_code == 409
                assert blocked_resp.json()['code'] == 'AUTO_REPLY_ACCOUNT_MISMATCH'
                assert PEER in ar._config(ACCOUNT).get('observing', {})
            finally:
                with fx.store.connection() as db:
                    db.execute('DELETE FROM records WHERE kind=? AND id=?', ('model_pause', pause_id))

            # After model_pause is lifted externally, direct HTTP POST /stop for OTHER_ACCOUNT reconciles cleanly
            # and returns the exact checkedStatus() shape while preserving ACCOUNT's observing.
            ok_resp = await client.post('stop', json=dict(account=OTHER_ACCOUNT))
            assert ok_resp.status_code == 200
            payload = ok_resp.json()
            assert payload['state'] == 'off'
            assert payload['account'] == OTHER_ACCOUNT
            assert payload['active_account'] is None
            assert payload['run_id'] == ''
            assert payload['error'] is None
            assert isinstance(payload['sessions'], list)
            assert ar.state == 'off' and ar.account == ''
            assert PEER in ar._config(ACCOUNT).get('observing', {})

            # Reconciled off ACCOUNT + HTTP POST /stop for OTHER_ACCOUNT still preserves ACCOUNT's observing.
            ok_resp2 = await client.post('stop', json=dict(account=OTHER_ACCOUNT))
            assert ok_resp2.status_code == 200
            assert ok_resp2.json()['account'] == OTHER_ACCOUNT
            assert ok_resp2.json()['active_account'] is None
            assert PEER in ar._config(ACCOUNT).get('observing', {})

    asyncio.run(run())
