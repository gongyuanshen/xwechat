"""Approval inbox, final material selection and revocation. All I/O uses temporary accounts."""
import asyncio
from contextlib import closing
from hashlib import md5
import json
import sqlite3

import httpx
import pytest

from test_chat_export_formats import SECOND
from test_contact_memory import request
from test_reply_assist import ACCOUNT, ATTEMPT, PEER, SOURCES, env, environment, fx, message, rig
from test_reply_guidance import QUESTION, guidance, withdraw
from wechat_decrypt_tool.ai.auto_reply import CONFIG
from wechat_decrypt_tool.api import app
from wechat_decrypt_tool.routers import auto_reply


@pytest.fixture
def client(fx, monkeypatch):
    monkeypatch.setattr(auto_reply, 'get_auto_reply_service', lambda: fx.ar)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://127.0.0.1/api/ai/auto-reply/')


def scope(item):
    return dict(account=ACCOUNT, session_id=PEER, attempt_id=item['id'], draft_digest=item['draft_digest'])


def test_inbox_counts_do_not_reveal_drafts_and_review_uses_the_original_attempt(fx, client):
    config = fx.ar._config(ACCOUNT)
    for index in range(9):
        peer = f'contact-{index}'
        config['sessions'].append(dict(session_id=peer, enabled=True, target_name=peer))
        if index >= 6:
            config['pauses'][peer] = dict(code='paused', detail='请核对当前会话')
        if index < 7:
            state = 'awaiting_approval' if index < 6 else 'needs_review'
            fx.store.put(ATTEMPT, dict(id=str(index), session_id=peer, account=ACCOUNT, status=state,
                created_at=index, draft_digest='f' * 64, target_name=peer, draft='PRIVATE TEXT',
                submission_count=int(index == 6), protected_draft=index < 6))
    fx.store.put(CONFIG, config)
    fx.store.put(ATTEMPT, dict(id='alien', account='other', status='awaiting_approval'))

    async def run():
        async with client:
            async def inbox(**filters):
                response = await client.get('inbox', params=dict(account=ACCOUNT, **filters))
                assert response.status_code == 200 and 'PRIVATE TEXT' not in response.text
                assert response.headers['cache-control'] == 'no-store'
                return response.json()
            summary = await inbox()
            assert summary == dict(account=ACCOUNT, counts=dict(awaiting_approval=6, needs_review=1, paused=2))
            first = (await inbox(status='awaiting_approval'))['items']
            second = (await inbox(status='awaiting_approval', page=2))['items']
            assert len(first) == 5 and len(second) == 1 and len({r['id'] for r in first + second}) == 6
            assert [s['session_id'] for s in (await inbox(status='paused'))['items']] == ['contact-7', 'contact-8']
            assert (await inbox(status='needs_review'))['items'][0]['id'] == '6'
            assert (await client.get('inbox', params=dict(account=ACCOUNT, status='completed'))).status_code == 422
            checked = await client.post('review', json=dict(account=ACCOUNT, attempt_id='6', conclusion='uncertain'))
            assert checked.status_code == 200 and await inbox() == summary
            assert not fx.calls and not fx.sent
    asyncio.run(run())


@pytest.mark.parametrize('gate', ['open', 'approve'])
def test_inbox_rechecks_same_second_arrival_before_open_or_decision(fx, client, gate):
    async def run():
        await fx.start()
        fx.draft = '我会签约'
        fx.consume(message(2))
        fx.schedule()
        item = await fx.awaiting()
        async with client:
            params = dict(account=ACCOUNT, approval_id=item['id'], session_id=PEER, draft_digest=item['draft_digest'])
            wrong = await client.get('history', params=params | dict(draft_digest='0' * 64))
            assert wrong.status_code == 409 and fx.draft not in wrong.text
            fx.messages.append(message(3, at=item['messages'][0]['time']))
            if gate == 'open':
                response = await client.get('history', params=params)
            else:
                response = await client.post('approval', json=scope(item) | dict(decision='approve'))
            assert response.status_code == 409 and fx.draft not in response.text
            await fx.finish()
            assert not fx.sent and fx.attempts()[0]['status'] == 'cancelled'
    asyncio.run(run())


@pytest.mark.parametrize('action', ['open', 'approve'])
def test_changed_unsealed_draft_cannot_be_displayed_or_approved_with_the_old_digest(fx, client, action):
    async def run():
        await fx.start()
        fx.draft = '我会签约'
        fx.consume(message(2))
        fx.schedule()
        item = await fx.awaiting()
        fx.store.put(ATTEMPT, item | dict(draft='PRIVATE REPLACEMENT'))
        async with client:
            if action == 'open':
                response = await client.get('history', params=dict(account=ACCOUNT, approval_id=item['id']))
            else:
                response = await client.post('approval', json=scope(item) | dict(decision='approve'))
            assert response.status_code == 409 and 'PRIVATE REPLACEMENT' not in response.text
        await fx.finish()
        assert not fx.sent and fx.attempts()[0]['status'] == 'cancelled'
    asyncio.run(run())


def test_sources_are_final_ids_only_and_disable_prevents_read_or_approval(fx, env, client, monkeypatch):
    revision = ''
    secrets = ['我喜欢无糖乌龙茶', '我喜欢无糖绿茶', '通常骑单车上班']
    for text in secrets:
        data = request(env, 'add', revision, entry=dict(category='preference', label=text[-2:], text=text))
        revision = data['revision']

    async def run():
        await fx.start(use_memory=True)
        fx.draft = '我会签约'
        fx.consume(message(2, '我喜欢无糖茶吗？'))
        fx.schedule()
        item = await fx.awaiting()
        assert {r['id'] for r in fx.calls[0][1]['memory']} == {1, 2}
        assert {r['id'] for r in item['references']} == {'1', '2'}
        assert all(r['version'] == revision for r in item['references'])
        raw = json.dumps(fx.store.get(ATTEMPT, item['id']), ensure_ascii=False)
        assert all(text not in raw for text in secrets)
        async with client:
            body = scope(item)
            result = await client.post('draft-sources', json=body)
            assert result.status_code == 200, result.text
            assert fx.reads[-1]['fresh'] is True
            assert [row['state'] for row in result.json()['rows']] == ['used', 'used', 'unused']
            assert all(text not in result.text for text in secrets)
            selected = body | dict(kind='memory', source_id='1')
            for invalid in (dict(session_id=SECOND), dict(account='other'), dict(draft_digest='0' * 64), dict(source_id='77')):
                denied = await client.post('draft-sources', json=selected | invalid)
                assert denied.status_code in (404, 409) and secrets[0] not in denied.text
            reads_before_detail = len(fx.reads)
            detail = await client.post('draft-sources', json=selected)
            assert detail.status_code == 200, detail.text
            assert detail.json()['detail']['text'] == secrets[0] and secrets[1] not in detail.text
            assert len(fx.reads) == reads_before_detail + 1 and fx.reads[-1]['fresh'] is False
            with monkeypatch.context() as refreshed:
                from wechat_decrypt_tool.routers import chat_contacts
                view = fx.view
                refreshed.setattr(fx, 'view', lambda: view() | dict(snapshotGeneration='refreshed'))
                refreshed.setattr(chat_contacts, '_session_detail_snapshot_generation', lambda *_: 'refreshed')
                reads_before_mismatch = len(fx.reads)
                rechecked = await client.post('draft-sources', json=selected)
                assert rechecked.status_code == 200, rechecked.text
                assert [r['fresh'] for r in fx.reads[reads_before_mismatch:]] == [False, True]
                reads_before_disable = len(fx.reads)
                disabled = await client.post('draft-sources', json=selected | dict(disable=True))
                assert [r['fresh'] for r in fx.reads[reads_before_disable:]] == [True]
            assert disabled.status_code == 200 and disabled.json()['disabled'] == '1', disabled.text
            await fx.finish()
            assert fx.attempts()[0]['status'] == 'cancelled'
            assert (await client.post('approval', json=body | dict(decision='approve'))).status_code == 409
            assert (await client.post('draft-sources', json=selected)).status_code == 409
            fx.consume(message(3, '我喜欢无糖茶吗？'))
            fx.schedule()
            next_item = await fx.awaiting()
            assert [m['id'] for m in fx.calls[-2][1]['memory']] == [2]
            assert [r['id'] for r in next_item['references']] == ['2']
            fx.ar.approve(ACCOUNT, next_item['id'], PEER, next_item['draft_digest'], 'reject')
            await fx.finish()
            assert not fx.sent
    asyncio.run(run())


@pytest.mark.parametrize('change', ['hidden', 'edit', 'card'])
def test_related_message_and_card_are_rechecked_before_disclosure_and_approval(fx, env, client, change):
    async def run():
        await fx.start(sources=SOURCES | dict(sessions=[SECOND]), guidance=guidance(fx.store, 'manual'))
        fx.consume(message(2, QUESTION))
        fx.schedule()
        item = await fx.awaiting()
        refs = {r['kind']: r for r in item['references']}
        assert refs['knowledge']['id'] == 'pricing:1'
        assert refs['session']['id'] == fx.calls[0][1]['related'][0]['source']
        body = scope(item)
        selected = body | dict(kind='session', source_id=refs['session']['id'])
        async with client:
            response = await client.post('draft-sources', json=selected)
            assert response.status_code == 200, response.text
            data = response.json()
            assert data['detail']['text'] == 'independent conversation'
            assert data['detail']['chat'] == SECOND
            assert isinstance(data['detail'].get('anchor'), str) and data['detail']['anchor']
            assert isinstance(data['detail'].get('time'), int)
            session_row = next(r for r in data['rows'] if r['kind'] == 'session' and r['id'] == refs['session']['id'])
            assert session_row['chat'] == SECOND and session_row['anchor'] == data['detail']['anchor']
            assert 'text' not in session_row
            if change == 'hidden':
                with closing(sqlite3.connect(env.root / 'session.db')) as db, db:
                    db.execute('UPDATE SessionTable SET is_hidden=1 WHERE username=?', (SECOND,))
            elif change == 'edit':
                table = 'Msg_' + md5(SECOND.encode()).hexdigest()
                with closing(sqlite3.connect(env.root / 'message_0.db')) as db, db:
                    db.execute(f"UPDATE {table} SET message_content='PRIVATE EDIT'")
            else:
                withdraw(fx.store)
            failed = await client.post('draft-sources', json=selected)
            assert failed.status_code == 409 and 'PRIVATE EDIT' not in failed.text
            assert (await client.post('approval', json=body | dict(decision='approve'))).status_code == 409
            await fx.finish()
            assert not fx.sent
    asyncio.run(run())


@pytest.mark.parametrize('record_kind', ['reply_style', 'reply_feedback'])
@pytest.mark.parametrize('payload', ['null', '[]', '{"corrupt": true}'])
@pytest.mark.parametrize('endpoint', ['draft-sources', 'approval', 'history'])
def test_corrupt_style_or_feedback_invalidates_draft_and_releases_waiting_worker(
    fx, env, client, record_kind, payload, endpoint
):
    from wechat_decrypt_tool.ai import reply_style

    secret_address = 'SECRET_STYLE_ADDRESS_DO_NOT_LEAK'

    async def run():
        await fx.start()
        fx.draft = '我会签约'
        fx.consume(message(2))
        fx.schedule()
        item = await fx.awaiting()
        attempt_id = item['id']
        worker = fx.ar.workers[attempt_id]
        assert not worker.done() and attempt_id in fx.ar.approvals

        if record_kind == 'reply_style':
            key = reply_style.digest([ACCOUNT, PEER])
            raw_body = (
                json.dumps(dict(account=ACCOUNT, owner=ACCOUNT, username=PEER, version=1,
                                preferences=dict(address=secret_address)), ensure_ascii=False)
                if payload == '{"corrupt": true}' else payload
            )
            expected_msg = '表达偏好记录损坏'
        else:
            key = reply_style.digest([ACCOUNT, ACCOUNT, PEER])
            raw_body = payload
            expected_msg = '联系人反馈记录损坏'

        with fx.store.connection() as db:
            db.execute(
                'INSERT OR REPLACE INTO records(kind,id,account,body,updated) VALUES(?,?,?,?,?)',
                (record_kind, key, ACCOUNT, raw_body, fx.wall),
            )

        async with client:
            if endpoint == 'draft-sources':
                response = await client.post('draft-sources', json=scope(item))
            elif endpoint == 'approval':
                response = await client.post('approval', json=scope(item) | dict(decision='approve'))
            else:
                response = await client.get('history', params=dict(account=ACCOUNT, approval_id=attempt_id))

            assert response.status_code == 409, response.text
            body = response.json()
            assert body['code'] == 'AUTO_REPLY_APPROVAL_STALE'
            assert expected_msg in body['detail']
            assert fx.draft not in response.text and secret_address not in response.text

        await asyncio.wait_for(worker, timeout=5)
        assert worker.done() and not worker.cancelled() and worker.exception() is None
        assert attempt_id not in fx.ar.workers and not fx.ar.workers
        assert attempt_id not in fx.ar.approvals and not fx.ar.approvals
        assert not fx.sent
        saved_attempt = fx.store.get(ATTEMPT, attempt_id)
        assert saved_attempt['status'] == 'cancelled'
        assert saved_attempt['error']['code'] == 'AUTO_REPLY_STYLE_RECORD_CORRUPT'
        assert expected_msg in saved_attempt['error']['detail']
        assert not fx.store.events(account=ACCOUNT, pending=True)
        # Corrupt record must stay untouched in storage (never masked or overwritten).
        with fx.store.connection() as db:
            row = db.execute('SELECT body FROM records WHERE kind=? AND id=?', (record_kind, key)).fetchone()
        assert row is not None and row[0] == raw_body

    asyncio.run(run())


@pytest.mark.parametrize('corrupt_body,expected_msg', [
    ('null', '联系人反馈记录损坏'),
    ('[]', '联系人反馈记录损坏'),
    ('{"corrupt": true}', '联系人反馈记录损坏'),
    (json.dumps(dict(id='wrong', account=ACCOUNT, owner=ACCOUNT, username=PEER,
                     tags=['太正式'], updated_at=100.0), ensure_ascii=False), '联系人反馈与账号不匹配'),
    (json.dumps(dict(id='__KEY__', account=ACCOUNT, owner=ACCOUNT, username=PEER,
                     tags=['太正式', '太正式'], updated_at=100.0), ensure_ascii=False), '联系人反馈来源记录损坏'),
])
@pytest.mark.parametrize('undo', [False, True])
def test_feedback_endpoint_rejects_corrupt_feedback_record_with_structured_4xx(
    fx, client, corrupt_body, expected_msg, undo
):
    from wechat_decrypt_tool.ai import reply_style

    async def run():
        await fx.start()
        fx.consume(message(2))
        fx.schedule()
        await fx.finish()
        (item,) = fx.attempts()
        assert item['status'] == 'completed'

        key = reply_style.digest([ACCOUNT, ACCOUNT, PEER])
        raw_body = corrupt_body.replace('__KEY__', key)
        with fx.store.connection() as db:
            db.execute(
                'INSERT OR REPLACE INTO records(kind,id,account,body,updated) VALUES(?,?,?,?,?)',
                (reply_style.FEEDBACK, key, ACCOUNT, raw_body, fx.wall),
            )

        async with client:
            response = await client.post(
                'feedback',
                json=dict(account=ACCOUNT, attempt_id=item['id'], session_id=PEER, tag='太正式', undo=undo),
            )
            assert response.status_code == 409, response.text
            data = response.json()
            assert data['code'] == 'AUTO_REPLY_STYLE_RECORD_CORRUPT'
            assert expected_msg in data['detail']

        # Corrupt record and completed attempt must not be overwritten or masked.
        assert fx.store.get(ATTEMPT, item['id']).get('feedback') is None
        with fx.store.connection() as db:
            row = db.execute('SELECT body FROM records WHERE kind=? AND id=?', (reply_style.FEEDBACK, key)).fetchone()
        assert row is not None and row[0] == raw_body

    asyncio.run(run())


def test_router_boundary_translates_escaped_invalid_style_record(fx, client, monkeypatch):
    from wechat_decrypt_tool.ai import reply_style

    def boom(*args, **kwargs):
        raise reply_style.InvalidStyleRecord('表达偏好记录损坏，未覆盖原记录')

    monkeypatch.setattr(fx.ar, 'feedback', boom)

    async def run():
        async with client:
            response = await client.post(
                'feedback',
                json=dict(account=ACCOUNT, attempt_id='any-id', session_id=PEER, tag='太正式', undo=False),
            )
            assert response.status_code == 409, response.text
            assert response.json() == dict(
                code='AUTO_REPLY_STYLE_RECORD_CORRUPT',
                detail='表达偏好记录损坏，未覆盖原记录',
            )

    asyncio.run(run())
