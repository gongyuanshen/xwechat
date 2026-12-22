"""Targeted backend tests for #21: /api/matters username filter and inbox source_anchor."""
import asyncio
import json
from threading import RLock
from types import SimpleNamespace

from fastapi import FastAPI
import httpx
import pytest

from wechat_decrypt_tool import application_accounts
from wechat_decrypt_tool.ai.auto_reply import ATTEMPT, AutoReplyError, AutoReplyService, CONFIG
from wechat_decrypt_tool.ai.storage import AIStore
from wechat_decrypt_tool.matter_service import MatterService
from wechat_decrypt_tool.routers import matters as matter_routes

ACCOUNT = 'fixture-owner'
SOURCE = dict(
    username='fixture',
    anchor='message_0:Msg_fixture:1',
    text='private message',
    sender='fixture-person',
    create_time=1,
    render_type='text',
)


def test_list_matters_filters_by_source_username_with_account_isolation_and_rejects_blank(tmp_path, monkeypatch):
    ai = SimpleNamespace(store=AIStore(tmp_path / 'ai'), account_lifecycle_lock=RLock(), deleted_accounts=set())
    matters = MatterService(ai, lambda owner: owner)
    item = matters.create(ACCOUNT, dict(title='private title', source=SOURCE, due_at=2_000_000_000, reminder_enabled=True))
    peer2_source = {**SOURCE, 'username': 'peer-2', 'anchor': 'message_0:Msg_peer2:9'}
    peer2_item = matters.create(ACCOUNT, dict(title='peer 2 follow-up', source=peer2_source, due_at=None, reminder_enabled=False))
    matters.create('another-owner', dict(title='other account same peer', source=SOURCE, due_at=None, reminder_enabled=False))

    monkeypatch.setattr(matter_routes, 'get_ai_service', lambda: ai)
    monkeypatch.setattr(application_accounts, 'get_ai_service', lambda: ai)
    app = FastAPI()
    app.include_router(matter_routes.router)

    async def check():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=('127.0.0.1', 45000)),
            base_url='http://127.0.0.1:10392',
        ) as client:
            all_items = await client.get('/api/matters', params={'account': ACCOUNT})
            assert all_items.status_code == 200
            assert {row['id'] for row in all_items.json()} == {item['id'], peer2_item['id']}

            filtered_fixture = await client.get('/api/matters', params={'account': ACCOUNT, 'username': 'fixture'})
            assert filtered_fixture.status_code == 200
            assert [row['id'] for row in filtered_fixture.json()] == [item['id']]

            filtered_peer2 = await client.get('/api/matters', params={'account': ACCOUNT, 'username': 'peer-2'})
            assert filtered_peer2.status_code == 200
            assert [row['id'] for row in filtered_peer2.json()] == [peer2_item['id']]

            empty_peer = await client.get('/api/matters', params={'account': ACCOUNT, 'username': 'no-such-peer'})
            assert empty_peer.status_code == 200 and empty_peer.json() == []

            blank_username = await client.get('/api/matters', params={'account': ACCOUNT, 'username': '   '})
            assert blank_username.status_code == 422

    asyncio.run(check())


def test_auto_reply_inbox_exposes_trigger_source_anchor_without_leaking_message_text(tmp_path):
    ai = SimpleNamespace(store=AIStore(tmp_path / 'ai'), models=None, account_lifecycle_lock=RLock(), deleted_accounts=set())
    svc = AutoReplyService(ai)
    config = svc._config(ACCOUNT)
    config['sessions'].append(dict(session_id='peer-1', enabled=True, target_name='Peer 1'))
    ai.store.put(CONFIG, config)
    ai.store.put(ATTEMPT, dict(
        id='att-1',
        session_id='peer-1',
        account=ACCOUNT,
        status='awaiting_approval',
        created_at=100,
        draft_digest='a' * 64,
        target_name='Peer 1',
        draft='SECRET DRAFT',
        messages=[
            dict(anchor='message_0:Msg_peer1:10', text='SECRET TRIGGER 1'),
            dict(anchor='message_0:Msg_peer1:12', text='SECRET TRIGGER 2'),
        ],
    ))
    ai.store.put(ATTEMPT, dict(
        id='att-2',
        session_id='peer-1',
        account=ACCOUNT,
        status='needs_review',
        created_at=101,
        draft_digest='b' * 64,
        target_name='Peer 1',
        draft='SECRET REVIEW DRAFT',
        messages=[],
    ))

    counts_only = svc.inbox(ACCOUNT)
    assert counts_only == dict(account=ACCOUNT, counts=dict(awaiting_approval=1, needs_review=1, paused=0))

    approval_page = svc.inbox(ACCOUNT, 'awaiting_approval', 1)
    assert approval_page['items'][0]['source_anchor'] == 'message_0:Msg_peer1:12'
    assert 'SECRET' not in json.dumps(approval_page, ensure_ascii=False)

    review_page = svc.inbox(ACCOUNT, 'needs_review', 1)
    assert review_page['items'][0]['source_anchor'] is None
    assert 'SECRET' not in json.dumps(review_page, ensure_ascii=False)


@pytest.mark.parametrize('corrupt_messages', [
    '[]',
    {'anchor': 'message_0:Msg_peer1:1'},
    123,
    ['not-a-dict'],
    [{'anchor': 123}],
])
def test_auto_reply_inbox_rejects_corrupt_messages_instead_of_returning_none(tmp_path, corrupt_messages):
    ai = SimpleNamespace(store=AIStore(tmp_path / 'ai'), models=None, account_lifecycle_lock=RLock(), deleted_accounts=set())
    svc = AutoReplyService(ai)
    config = svc._config(ACCOUNT)
    config['sessions'].append(dict(session_id='peer-1', enabled=True, target_name='Peer 1'))
    ai.store.put(CONFIG, config)
    ai.store.put(ATTEMPT, dict(
        id='att-corrupt',
        session_id='peer-1',
        account=ACCOUNT,
        status='awaiting_approval',
        created_at=100,
        draft_digest='a' * 64,
        target_name='Peer 1',
        draft='SECRET DRAFT',
        messages=corrupt_messages,
    ))

    with pytest.raises(AutoReplyError) as exc_info:
        svc.inbox(ACCOUNT, 'awaiting_approval', 1)
    assert exc_info.value.code == 'AUTO_REPLY_RECORD_CORRUPT'
    assert exc_info.value.status_code == 409
