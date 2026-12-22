"""Follow the private reply flow across real C1 publications, with no native sender."""
import asyncio
from contextlib import closing
import json
import sqlite3
import time
from dataclasses import replace
from types import SimpleNamespace

import test_incremental_snapshot as fixtures
from test_referral_policy import DIRECT, ITEM
from test_reply_assist import ASSIST, CONFIGURE, SESSION, Fixture, env, environment, rig
from tools.serve_snapshot_chat_acceptance import ACCOUNT, PEER, TABLE, encrypted_fixture
from wechat_decrypt_tool import snapshot_refresh
from wechat_decrypt_tool.ai import auto_reply_source, referral_policy, referrals
from wechat_decrypt_tool.ai.auto_reply import ATTEMPT, AutoReplyService
from wechat_decrypt_tool.independent_snapshot import build_verified_snapshot
from wechat_decrypt_tool.key_store import upsert_account_keys_in_store
from wechat_decrypt_tool.snapshot_registry import publish_snapshot
from wechat_decrypt_tool.wechat_ui_bridge import WeChatWindowBinding


def test_verified_snapshots_merge_a_late_peer_message_and_cancel_on_owner_before_submission(env, tmp_path, monkeypatch):
    source, hot, salt = encrypted_fixture(tmp_path, 0, fixtures, False)
    folder = env.root.parent / ACCOUNT
    folder.mkdir()
    (folder / 'account.json').write_text(json.dumps({'username': ACCOUNT}), encoding='utf-8')
    upsert_account_keys_in_store(ACCOUNT, db_key=fixtures.KEY.hex(), db_key_source_wxid_dir=str(source.parent),
                                 db_key_source_db_storage_path=str(source), raise_on_write_error=True)
    result = build_verified_snapshot(source, fixtures.KEY.hex(), folder.parents[1] / 'verified_snapshots')
    assert publish_snapshot(folder, result)['revision'] == 1
    watcher = snapshot_refresh.SnapshotRefreshService()
    monkeypatch.setattr(auto_reply_source, 'SNAPSHOT_REFRESH', watcher)
    from test_unified_ai import grant
    fx = Fixture(env)
    for feature in ('auto_reply', 'referral'):
        grant(fx.models, feature, ACCOUNT, 'writer')
    reader = auto_reply_source.AutoReplySource(timeout_s=25)
    baseline = []
    checked = []

    def publish(*rows):
        with closing(sqlite3.connect(hot)) as db, db:
            db.executemany(f'INSERT INTO {TABLE} VALUES (?,?,1,?,?,?,?,?,NULL)', [
                (i, i + 100000, baseline[0] + offset, i, int(owner), 1 if owner else 2, text)
                for i, offset, owner, text in rows])
        (source / 'message' / 'message_0.db-wal').write_bytes(
            fixtures._committed_wal(fixtures._pages(hot.read_bytes(), salt)))

    async def interrupt(*, check_before_send, **kwargs):
        checked.append(True)
        publish((604, 1, True, '我来回'))
        await check_before_send()
        raise AssertionError('Owner intervention did not stop submission')

    async def run():
        ar = AutoReplyService(fx, source=reader, sender=SimpleNamespace(send_controlled_text=interrupt),
                              clock=lambda: fx.monotonic)
        cfg = await ar.configure(ACCOUNT, CONFIGURE | dict(sessions=[SESSION | dict(session_id=PEER, assist=ASSIST)]))
        ar.account, ar.run_id, ar.state = ACCOUNT, 'isolated', 'running'
        ar.session_runs[PEER] = 'session'
        ar.source_binding = reader._binding(ACCOUNT)[2]
        version = ar._config(ACCOUNT)['session_versions'][PEER]
        await ar._baseline_session(ACCOUNT, ar.run_id, cfg['sessions'][0], version)
        cursor = ar._config(ACCOUNT)['cursors'][PEER]
        baseline.append(cursor['time'])
        publish((602, 1, False, '周六见吗'), (603, -10, False, '下午呢'))
        fresh = await reader.read(ACCOUNT, PEER, cursor=cursor, fresh=True, lookback=15, binding=ar.source_binding)
        ar._consume(ACCOUNT, ar.run_id, version, 'session', cfg['sessions'][0], fresh)
        fx.monotonic += 5
        ar._schedule(ACCOUNT, ar.run_id)
        assert len(ar.workers) == 1
        await asyncio.wait_for(asyncio.gather(*ar.workers.values()), timeout=60)
        item, = env.ai.list(ATTEMPT, account=ACCOUNT)
        assert item['status'] == 'cancelled' and item['error']['code'] == 'AUTO_REPLY_MANUAL_REPLY', item.get('error')
        assert item['generation'] == fresh['snapshotGeneration'] != 'legacy'
        assert item['background_truncated'] and 0 < item['background_count'] < 30
        assert fx.calls[0][1]['context'][-1]['text'] == 'synthetic baseline row'
        assert {m['identity'] for m in item['messages']} == {'s:100602', 's:100603'}
        assert [call[0] for call in fx.calls] == ['writer', 'reader']
        assert checked == [True] and item['submission_count'] == 0
        assert watcher.status(ACCOUNT)['revision'] == 3

        # A recommendation outside the newest page still matters. Owner statements and
        # future-dated replies in the same private chat are not an introducer's evidence.
        publish((605, -180, False, DIRECT), (606, -120, True, '不是 wxid_b'),
                (607, 86400, False, '不要通过'),
                *((n, -90, False, '其他合成对话') for n in range(608, 730)))
        now = int(time.time())
        binding, chats = await reader.introductions(ACCOUNT, ACCOUNT, [PEER], now - referral_policy.WINDOW,
                                                   ar.source_binding)
        assert binding == ar.source_binding and len(chats[PEER]) > 100
        assert all(msg['text'] != '不要通过' for msg in chats[PEER])
        candidate = replace(ITEM, account=ACCOUNT, received_at=now)
        identity = referral_policy.match(candidate, chats, now)
        assert identity['state'] == 'matched' and identity['introducer'] == PEER
        # Use the same C1 source for D6. A positive model answer cannot overrule a
        # correction that arrived while the model was processing the earlier generation.
        window = WeChatWindowBinding(88, 100.0, 101, native_account_id=ACCOUNT)
        judged = []

        async def judge(profile, prompt, **kwargs):
            judged.append((profile['id'], json.loads(prompt)['recommendation']))
            publish((730, 0, False, '不要通过'))
            return {'approve': True}

        def verify_window(selected, *, account):
            assert selected == window and account == ACCOUNT

        fx.models.invoke = judge
        sender = SimpleNamespace(list_send_windows=lambda account: [window], validate_window_binding=verify_window)
        coordinator = referrals.ReferralService(fx, SimpleNamespace(list_pending=lambda account: [candidate]),
                                                sender, reader, lambda account, name: (account, name) == (ACCOUNT, PEER))
        policy = referrals.Policy(mode='agent', introducers=[PEER], profile=ASSIST['reviewer'])
        epoch, blocked = env.vault.authorize_request()
        assert not blocked
        try:
            await coordinator.start(ACCOUNT, policy, window, epoch)
            await asyncio.sleep(0)
            async with coordinator.lock:
                status = coordinator.status(ACCOUNT)
            assert judged == [('reader', DIRECT)]
            assert not status['running'] and not status['items'] and '介绍依据已变化' in status['error'], status
        finally:
            await coordinator.stop()
        _, corrected = await reader.introductions(ACCOUNT, ACCOUNT, [PEER], now - referral_policy.WINDOW, binding)
        assert referral_policy.match(candidate, corrected, int(time.time())) is None

    try:
        asyncio.run(run())
    finally:
        watcher.stop_and_join(ACCOUNT)
