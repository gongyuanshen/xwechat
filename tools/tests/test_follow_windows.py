"""Tests for deterministic zero-model read-only follow-up windows view (#24)."""
import asyncio
from datetime import datetime
import json

import httpx
import pytest

from test_chat_export_formats import ACCOUNT, PEER, ROOM, SECOND, rig  # noqa: F401
from test_contact_memory import environment, env  # noqa: F401
from test_reply_assist import ASSIST, CONFIGURE, SESSION, Fixture, message
from wechat_decrypt_tool.ai import model_access, reply_assist
from wechat_decrypt_tool.ai.auto_reply import CONFIG


WINDOW = dict(wait_hours=8, start='10:00', end='18:00')


@pytest.fixture
def fx(env):  # noqa: F811
    return Fixture(env)


def _at(year, month, day, hour, minute=0):
    return datetime(year, month, day, hour, minute).timestamp()


def test_followup_windows_deterministic_local_dates_zero_model_calls_and_month_filter(fx):
    async def run():
        await fx.start(follow_up=True, follow_window=WINDOW)
        fx.wall = _at(2026, 5, 1, 1, 0)
        fx.consume(message(2))
        fx.schedule()
        await fx.finish()
        calls_before = len(fx.calls)

        # Forbid any model invocation while computing read-only follow-up windows.
        async def forbid_invoke(*args, **kwargs):
            raise AssertionError('followup_windows must never invoke any LLM model')

        fx.models.invoke = forbid_invoke
        config_before = json.dumps(fx.ar._config(ACCOUNT), sort_keys=True, ensure_ascii=False)

        # At 09:00 ready_at, snapped to window.start 10:00 -> not eligible_now yet.
        fx.wall = _at(2026, 5, 1, 9, 30)
        view = reply_assist.followup_windows(fx.ar, ACCOUNT, year=2026, month=5)
        assert view['account'] == ACCOUNT and view['year'] == 2026 and view['month'] == 5
        assert len(view['items']) == 1
        item = view['items'][0]
        assert item == dict(
            account=ACCOUNT,
            session_id=PEER,
            target_name='Peer',
            earliest_at=_at(2026, 5, 1, 10, 0),
            local_date='2026-05-01',
            local_time='10:00',
            wait_hours=8,
            window_start='10:00',
            window_end='18:00',
            eligible_now=False,
            last_day=None,
        )
        assert item['earliest_at'] == fx.ar.status(ACCOUNT)['sessions'][0]['next_followup']

        # At 10:00 inside window -> eligible_now is True.
        fx.wall = _at(2026, 5, 1, 10, 0)
        inside = reply_assist.followup_windows(fx.ar, ACCOUNT, year=2026, month=5)
        assert inside['items'][0]['eligible_now'] is True
        assert inside['items'][0]['local_date'] == '2026-05-01'
        assert inside['items'][0]['local_time'] == '10:00'

        # At 18:00 (window end) -> rolls to next local day 10:00.
        fx.wall = _at(2026, 5, 1, 18, 0)
        rolled = reply_assist.followup_windows(fx.ar, ACCOUNT, year=2026, month=5)
        assert rolled['items'][0]['eligible_now'] is False
        assert rolled['items'][0]['local_date'] == '2026-05-02'
        assert rolled['items'][0]['local_time'] == '10:00'

        # Cross-month boundary: May 31 at 18:00 rolls to June 1, excluded from May and included in June.
        fx.wall = _at(2026, 5, 31, 18, 0)
        assert reply_assist.followup_windows(fx.ar, ACCOUNT, year=2026, month=5)['items'] == []
        june = reply_assist.followup_windows(fx.ar, ACCOUNT, year=2026, month=6)
        assert len(june['items']) == 1
        assert june['items'][0]['local_date'] == '2026-06-01'
        assert june['items'][0]['local_time'] == '10:00'

        # Zero model calls and strictly read-only (no config mutations, no new workers/watchers).
        assert len(fx.calls) == calls_before
        assert json.dumps(fx.ar._config(ACCOUNT), sort_keys=True, ensure_ascii=False) == config_before
        assert not fx.ar.workers and fx.ar.watcher is None

    asyncio.run(run())


def test_followup_windows_excludes_paused_stopped_and_other_accounts(fx):
    async def run():
        await fx.start(follow_up=True, follow_window=WINDOW)
        fx.wall = _at(2026, 5, 1, 1, 0)
        fx.consume(message(2))
        fx.schedule()
        await fx.finish()
        fx.wall = _at(2026, 5, 1, 10, 0)
        assert len(reply_assist.followup_windows(fx.ar, ACCOUNT)['items']) == 1

        # Cross-account isolation: another account sees nothing from ACCOUNT.
        assert reply_assist.followup_windows(fx.ar, 'other_account')['items'] == []

        # Pausing followup model access hides the window.
        pause_id = model_access.pause_id(ACCOUNT, 'followup')
        fx.store.put('model_pause', dict(account=ACCOUNT, feature='followup', scopes=[PEER]), id=pause_id)
        assert reply_assist.followup_windows(fx.ar, ACCOUNT)['items'] == []
        with fx.store.connection() as db:
            db.execute("DELETE FROM records WHERE kind='model_pause' AND id=?", (pause_id,))
        assert len(reply_assist.followup_windows(fx.ar, ACCOUNT)['items']) == 1

        # Stopping auto-reply hides historical windows because restart resets origin.
        await fx.ar.stop(ACCOUNT)
        assert reply_assist.followup_windows(fx.ar, ACCOUNT)['items'] == []

    asyncio.run(run())


def test_followup_windows_http_endpoint_enforces_local_lock_validation_and_corrupt_error(fx, env, monkeypatch):  # noqa: F811
    from wechat_decrypt_tool.api import app
    from wechat_decrypt_tool.routers import auto_reply

    monkeypatch.setattr(auto_reply, 'get_auto_reply_service', lambda: fx.ar)
    base = 'http://127.0.0.1/api/ai/auto-reply/'

    async def run():
        await fx.start(follow_up=True, follow_window=WINDOW)
        fx.wall = _at(2026, 5, 1, 1, 0)
        fx.consume(message(2))
        fx.schedule()
        await fx.finish()
        fx.wall = _at(2026, 5, 1, 10, 0)

        # Remote caller is rejected with 403.
        remote = httpx.ASGITransport(app=app, client=('192.0.2.1', 5800))
        async with httpx.AsyncClient(transport=remote, base_url=base) as client:
            resp = await client.get('follow-windows', params={'account': ACCOUNT, 'year': 2026, 'month': 5})
            assert resp.status_code == 403

        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=base) as client:
            # Valid local read returns deterministic item with Cache-Control: no-store.
            resp = await client.get('follow-windows', params={'account': ACCOUNT, 'year': 2026, 'month': 5})
            assert resp.status_code == 200
            assert resp.headers['cache-control'] == 'no-store'
            data = resp.json()
            assert data['account'] == ACCOUNT and data['year'] == 2026 and data['month'] == 5
            assert len(data['items']) == 1 and data['items'][0]['session_id'] == PEER

            # Partial year without month returns 422.
            bad = await client.get('follow-windows', params={'account': ACCOUNT, 'year': 2026})
            assert bad.status_code == 422

            # Corrupt plan record surfaces explicit 409 instead of returning empty list.
            cfg = fx.ar._config(ACCOUNT)
            cfg['followups'][PEER]['ready_at'] = -1
            fx.store.put(CONFIG, cfg)
            corrupt = await client.get('follow-windows', params={'account': ACCOUNT, 'year': 2026, 'month': 5})
            assert corrupt.status_code == 409
            assert corrupt.json()['code'] == 'AUTO_REPLY_FOLLOW_WINDOW_CORRUPT'

            # Locking vault returns HTTP 423 with no-store and leaks no contact names.
            env.vault.lock_session()
            locked = await client.get('follow-windows', params={'account': ACCOUNT, 'year': 2026, 'month': 5})
            assert locked.status_code == 423
            assert locked.headers['cache-control'] == 'no-store'
            assert 'Peer' not in locked.text

    asyncio.run(run())


def test_followup_windows_rejects_corrupt_follow_window_config_explicitly(fx):
    async def run():
        await fx.start(follow_up=True, follow_window=WINDOW)
        cfg = fx.ar._config(ACCOUNT)
        cfg['sessions'][0]['assist']['follow_window'] = {'wait_hours': 2, 'start': '08:00', 'end': '23:00'}
        fx.store.put(CONFIG, cfg)
        with pytest.raises(ValueError, match='跟进时段配置损坏'):
            reply_assist.followup_windows(fx.ar, ACCOUNT)

    asyncio.run(run())


def test_followup_windows_respects_daily_cap_default_window_and_deterministic_sort(fx):
    async def run():
        await fx.start(follow_up=True)  # uses DEFAULT_WINDOW (6h, 09:00-22:00)
        cfg = fx.ar._config(ACCOUNT)
        cfg['sessions'].append(dict(
            session_id=SECOND,
            target_name='SecondPeer',
            enabled=True,
            group_trigger='mentions',
            assist=ASSIST | dict(follow_up=True, follow_window=WINDOW),
        ))
        cfg['followups'] = {
            PEER: dict(origin='a1', ready_at=_at(2026, 5, 1, 12, 0), last_day='2026-05-01'),
            SECOND: dict(origin='a2', ready_at=_at(2026, 5, 1, 11, 30)),
        }
        fx.store.put(CONFIG, cfg)
        fx.ar.session_states[SECOND] = {'status': 'running', 'error': None}
        fx.wall = _at(2026, 5, 1, 11, 0)

        view = reply_assist.followup_windows(fx.ar, ACCOUNT, year=2026, month=5)
        assert [item['session_id'] for item in view['items']] == [SECOND, PEER]
        # SECOND: 11:30 today inside 10:00-18:00
        assert view['items'][0]['local_date'] == '2026-05-01'
        assert view['items'][0]['local_time'] == '11:30'
        assert view['items'][0]['wait_hours'] == 8
        # PEER: already followed up on 2026-05-01, so default window rolls to 2026-05-02 09:00
        assert view['items'][1]['local_date'] == '2026-05-02'
        assert view['items'][1]['local_time'] == '09:00'
        assert view['items'][1]['wait_hours'] == 6
        assert view['items'][1]['window_start'] == '09:00'
        assert view['items'][1]['window_end'] == '22:00'
        assert view['items'][1]['last_day'] == '2026-05-01'

    asyncio.run(run())
