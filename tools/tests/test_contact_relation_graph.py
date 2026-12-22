"""Item 36 relation graph tests: strict authorization, Item 05 reference parity, and live revocation."""
import asyncio
from contextlib import closing
from hashlib import md5
import json
import sqlite3

import httpx
import pytest

from test_chat_export_formats import ACCOUNT, BASE, PEER, ROOM, SECOND, SID, rig
from test_contact_memory import ENTRY, FIRST, FIRST_ID, SECRET, env, environment, incoming, request
from test_reply_assist import ASSIST, CONFIGURE, SESSION, SOURCES, fx, message
from test_reply_guidance import QUESTION, guidance, withdraw
from test_reply_style import ROOM_TABLE, SCOPE
from wechat_decrypt_tool.ai.auto_reply import CONFIG
from wechat_decrypt_tool.api import app
from wechat_decrypt_tool.routers import auto_reply

ROOM_TWO = 'unapproved_fixture@chatroom'
ROOM_TWO_TABLE = 'Msg_' + md5(ROOM_TWO.encode()).hexdigest()
URL = 'http://127.0.0.1/api/ai/auto-reply/relation-graph'


@pytest.fixture
def client(fx, monkeypatch):
    monkeypatch.setattr(auto_reply, 'get_auto_reply_service', lambda: fx.ar)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://127.0.0.1/api/ai/auto-reply/')


@pytest.fixture
def two_groups(rig):
    account_dir = rig[0]
    with closing(sqlite3.connect(account_dir / 'session.db')) as db, db:
        db.executemany(
            'INSERT OR REPLACE INTO SessionTable VALUES (?, 0, ?, ?)',
            [(ROOM, BASE + 20, BASE + 20), (ROOM_TWO, BASE + 21, BASE + 21)],
        )
    with closing(sqlite3.connect(account_dir / 'contact.db')) as db, db:
        db.executemany(
            'INSERT OR REPLACE INTO contact VALUES (?, ?, ?, "", "", "")',
            [
                (ROOM, '', '获准项目群'),
                (ROOM_TWO, '', '未授权秘密群'),
                ('wxid_stranger_addressbook', 'STRANGER_ADDRESSBOOK_SENTINEL', 'Stranger'),
            ],
        )
        db.execute('CREATE TABLE chat_room (id INTEGER PRIMARY KEY, username TEXT UNIQUE)')
        db.execute('CREATE TABLE name2id (username TEXT)')
        db.execute('CREATE TABLE chatroom_member (room_id INTEGER, member_id INTEGER)')
        db.executemany('INSERT INTO chat_room VALUES (?, ?)', [(1, ROOM), (2, ROOM_TWO)])
        db.executemany('INSERT INTO name2id VALUES (?)', [(ACCOUNT,), (PEER,), (SECOND,)])
        # Both ACCOUNT, PEER and SECOND belong to BOTH groups.
        db.execute('INSERT INTO chatroom_member VALUES (1, 1), (1, 2), (1, 3), (2, 1), (2, 2), (2, 3)')
    with closing(sqlite3.connect(account_dir / 'message_0.db')) as db, db:
        db.execute(
            f'INSERT INTO {ROOM_TABLE} VALUES (4, ?, 1, 4, 3, ?, ?, NULL)',
            (SID + 40, BASE + 4, 'OTHER_MEMBER_SECRET_LINE'),
        )
        db.execute(
            f'INSERT INTO {ROOM_TABLE} VALUES (5, ?, 1, 5, 1, ?, ?, NULL)',
            (SID + 41, BASE + 5, 'SELF_GROUP_SECRET_LINE'),
        )
        db.execute(
            f'CREATE TABLE {ROOM_TWO_TABLE}(local_id INTEGER, server_id INTEGER, local_type INTEGER, '
            'sort_seq INTEGER, real_sender_id INTEGER, create_time INTEGER, message_content TEXT, compress_content BLOB)'
        )
        db.executemany(
            f'INSERT INTO {ROOM_TWO_TABLE} VALUES (?, ?, 1, ?, ?, ?, ?, NULL)',
            [
                (1, SID + 51, 1, 2, BASE + 10, 'UNAPPROVED_GROUP_PEER_SECRET'),
                (2, SID + 52, 2, 3, BASE + 11, 'UNAPPROVED_GROUP_OTHER_SECRET'),
                (3, SID + 53, 3, 1, BASE + 12, 'UNAPPROVED_GROUP_SELF_SECRET'),
            ],
        )
    return account_dir


def _configure_contact(fx, *, sessions=(), use_memory=True, guide=None, enabled=True):
    assist = ASSIST | dict(sources=SOURCES | dict(sessions=list(sessions)), use_memory=use_memory)
    if guide is not None:
        assist = assist | dict(guidance=guide)
    session = SESSION | dict(enabled=enabled, assist=assist)
    current = fx.ar.config(ACCOUNT)
    payload = CONFIGURE | dict(version=current['version'], sessions=[session])
    return fx.ar.configure(ACCOUNT, payload)


def test_two_common_groups_only_authorized_visible_and_no_other_member_leaks(fx, env, two_groups, client):
    # Extract a real peer message into memory and approve it, add a manual memory, and leave one pending.
    incoming(env, '我喜欢无糖乌龙茶。', '我的工作是架构师。')
    extracted = request(env, 'extract')
    rev = extracted['revision']
    by_label = {item['label']: item for item in extracted['items']}
    approved = request(env, 'approve', rev, id=by_label['喜好']['id'])
    rev = approved['revision']
    manual = request(env, 'add', rev, entry=ENTRY)
    rev = manual['revision']
    guide = guidance(fx.store, 'manual')

    async def run():
        await _configure_contact(fx, sessions=[ROOM], use_memory=True, guide=guide)
        async with client:
            resp = await client.post('relation-graph', json=SCOPE)
            assert resp.status_code == 200, resp.text
            assert resp.headers['cache-control'] == 'no-store'
            data = resp.json()

            assert data['account'] == ACCOUNT and data['owner'] == ACCOUNT and data['username'] == PEER
            assert data['memory_revision'] == rev and data['memory_status'] == 'ready'
            assert data['detail'] is None
            assert data['center']['kind'] == 'contact' and data['center']['username'] == PEER

            # Only the 1 authorized group appears; the 2nd common group is completely absent.
            group_nodes = [n for n in data['nodes'] if n['kind'] == 'session']
            assert [n['id'] for n in group_nodes] == [ROOM]
            assert group_nodes[0]['label'] == '获准项目群'
            assert group_nodes[0]['state'] == 'unused' and group_nodes[0]['version']

            # Only the 2 confirmed active memories appear; pending '职业' memory is absent.
            mem_nodes = [n for n in data['nodes'] if n['kind'] == 'memory']
            assert len(mem_nodes) == 2
            assert all(n['version'] == rev and n['state'] in ('used', 'unused') for n in mem_nodes)
            assert {n['label'] for n in mem_nodes} == {'喜好', '居住地'}

            # Knowledge cards and specialist from authorized guidance appear with Item 05 identity fields.
            kb_nodes = [n for n in data['nodes'] if n['kind'] == 'knowledge']
            spec_nodes = [n for n in data['nodes'] if n['kind'] == 'specialist']
            assert any(n['id'] == 'pricing:1' and n['version'] == 1 for n in kb_nodes)
            assert [n['id'] for n in spec_nodes] == [guide['specialist_id']]
            assert len(data['edges']) == len(data['nodes'])

            # Summary payload must NEVER leak unauthorized group, address book, other member text, or memory secrets.
            for forbidden in (
                ROOM_TWO,
                '未授权秘密群',
                'UNAPPROVED_GROUP_PEER_SECRET',
                'OTHER_MEMBER_SECRET_LINE',
                'SELF_GROUP_SECRET_LINE',
                'STRANGER_ADDRESSBOOK_SENTINEL',
                '架构师',
                SECRET,
                '我喜欢无糖乌龙茶',
            ):
                assert forbidden not in resp.text

            # Inspecting the authorized common group returns ONLY the peer's own messages.
            room_node = group_nodes[0]
            room_detail = await client.post(
                'relation-graph',
                json=SCOPE | dict(
                    lock_epoch=data['lock_epoch'],
                    memory_revision=rev,
                    selected=dict(kind='session', id=ROOM, version=room_node['version']),
                ),
            )
            assert room_detail.status_code == 200, room_detail.text
            detail = room_detail.json()['detail']
            assert detail['kind'] == 'session' and detail['id'] == ROOM and detail['validity'] == 'valid'
            assert [m['text'] for m in detail['messages']] == ['group peer']
            assert detail['messages'][0]['anchor']
            assert 'OTHER_MEMBER_SECRET_LINE' not in room_detail.text
            assert 'SELF_GROUP_SECRET_LINE' not in room_detail.text
            assert 'group other' not in room_detail.text and 'group self' not in room_detail.text

            # Inspecting a specific verified message reference inside the authorized group also works.
            msg_ref = room_node['source_refs'][0]
            msg_detail = await client.post(
                'relation-graph',
                json=SCOPE | dict(
                    lock_epoch=data['lock_epoch'],
                    memory_revision=rev,
                    selected=dict(kind='session', id=msg_ref['id'], version=msg_ref['version']),
                ),
            )
            assert msg_detail.status_code == 200 and msg_detail.json()['detail']['messages'][0]['text'] == 'group peer'

            # Direct detail access to unauthorized 2nd group or another private chat is strictly forbidden.
            for denied_id in (ROOM_TWO, SECOND):
                denied = await client.post(
                    'relation-graph',
                    json=SCOPE | dict(lock_epoch=data['lock_epoch'], selected=dict(kind='session', id=denied_id)),
                )
                assert denied.status_code == 403
                assert 'UNAPPROVED_GROUP_PEER_SECRET' not in denied.text
                assert 'independent conversation' not in denied.text

            # Inspecting the extracted memory verifies its original direct message anchor.
            extracted_node = next(n for n in mem_nodes if n['label'] == '喜好')
            mem_detail = await client.post(
                'relation-graph',
                json=SCOPE | dict(
                    lock_epoch=data['lock_epoch'],
                    memory_revision=rev,
                    selected=dict(kind='memory', id=extracted_node['id'], version=rev),
                ),
            )
            assert mem_detail.status_code == 200, mem_detail.text
            orig = mem_detail.json()['detail']['original_message']
            assert orig['available'] is True and orig['can_jump'] is True
            assert orig['chat'] == PEER and orig['anchor'] and '无糖乌龙茶' in orig['excerpt']
    asyncio.run(run())


def test_revoking_unlinking_hiding_or_disabling_purges_node_and_rejects_old_detail_link(fx, env, two_groups, client):
    saved = request(env, 'add', entry=ENTRY)
    rev1 = saved['revision']
    second = request(env, 'add', rev1, entry=dict(category='preference', label='喜好', text='喜欢美式咖啡'))
    rev2 = second['revision']
    guide = guidance(fx.store, 'manual')

    async def run():
        await _configure_contact(fx, sessions=[ROOM], use_memory=True, guide=guide)
        async with client:
            initial = (await client.post('relation-graph', json=SCOPE)).json()
            epoch = initial['lock_epoch']
            room_node = next(n for n in initial['nodes'] if n['kind'] == 'session' and n['id'] == ROOM)
            mem1 = next(n for n in initial['nodes'] if n['kind'] == 'memory' and n['label'] == '居住地')
            kb1 = next(n for n in initial['nodes'] if n['kind'] == 'knowledge' and n['id'] == 'pricing:1')
            spec1 = next(n for n in initial['nodes'] if n['kind'] == 'specialist')

            # 1. Disabling memory #1 removes it from the graph and rejects old & unversioned detail links.
            disabled = request(env, 'reject', rev2, id=int(mem1['id']))
            rev3 = disabled['revision']
            after_disable = (await client.post('relation-graph', json=SCOPE)).json()
            assert all(not (n['kind'] == 'memory' and n['id'] == mem1['id']) for n in after_disable['nodes'])
            assert SECRET not in json.dumps(after_disable, ensure_ascii=False)
            for payload in (
                SCOPE | dict(lock_epoch=epoch, memory_revision=rev2, selected=dict(kind='memory', id=mem1['id'], version=rev2)),
                SCOPE | dict(lock_epoch=epoch, memory_revision=rev3, selected=dict(kind='memory', id=mem1['id'])),
            ):
                rejected = await client.post('relation-graph', json=payload)
                assert rejected.status_code == 409 and SECRET not in rejected.text

            # 2. Unlinking the authorized group removes it and rejects old detail links (403).
            await _configure_contact(fx, sessions=[], use_memory=True, guide=guide)
            after_unlink = (await client.post('relation-graph', json=SCOPE)).json()
            assert [n for n in after_unlink['nodes'] if n['kind'] == 'session'] == []
            for payload in (
                SCOPE | dict(lock_epoch=epoch, selected=dict(kind='session', id=ROOM, version=room_node['version'])),
                SCOPE | dict(lock_epoch=epoch, selected=dict(kind='session', id=ROOM)),
            ):
                rejected = await client.post('relation-graph', json=payload)
                assert rejected.status_code == 403 and 'group peer' not in rejected.text

            # 3. Re-link group, then hide it in session.db -> removed from graph and rejected with 409.
            await _configure_contact(fx, sessions=[ROOM], use_memory=True, guide=guide)
            with closing(sqlite3.connect(env.root / 'session.db')) as db, db:
                db.execute('UPDATE SessionTable SET is_hidden=1 WHERE username=?', (ROOM,))
            after_hide = (await client.post('relation-graph', json=SCOPE)).json()
            assert [n for n in after_hide['nodes'] if n['kind'] == 'session'] == []
            hidden_detail = await client.post(
                'relation-graph',
                json=SCOPE | dict(lock_epoch=epoch, selected=dict(kind='session', id=ROOM)),
            )
            assert hidden_detail.status_code == 409 and 'group peer' not in hidden_detail.text
            with closing(sqlite3.connect(env.root / 'session.db')) as db, db:
                db.execute('UPDATE SessionTable SET is_hidden=0 WHERE username=?', (ROOM,))

            # 4. Removing peer from chatroom_member makes the group unshared -> removed & 403 on detail.
            with closing(sqlite3.connect(env.root / 'contact.db')) as db, db:
                db.execute('DELETE FROM chatroom_member WHERE room_id=1 AND member_id=2')
            after_leave = (await client.post('relation-graph', json=SCOPE)).json()
            assert [n for n in after_leave['nodes'] if n['kind'] == 'session'] == []
            unshared_detail = await client.post(
                'relation-graph',
                json=SCOPE | dict(lock_epoch=epoch, selected=dict(kind='session', id=ROOM)),
            )
            assert unshared_detail.status_code == 403 and 'group peer' not in unshared_detail.text
            with closing(sqlite3.connect(env.root / 'contact.db')) as db, db:
                db.execute('INSERT INTO chatroom_member VALUES (1, 2)')

            # 5. Withdrawing a knowledge card removes it and rejects old detail links (409).
            withdraw(fx.store)
            after_withdraw = (await client.post('relation-graph', json=SCOPE)).json()
            assert all(not (n['kind'] == 'knowledge' and n['id'] == 'pricing:1') for n in after_withdraw['nodes'])
            stale_kb = await client.post(
                'relation-graph',
                json=SCOPE | dict(lock_epoch=epoch, selected=dict(kind='knowledge', id='pricing:1', version=kb1['version'])),
            )
            assert stale_kb.status_code == 409

            # 6. Disabling the contact's auto-reply session revokes group, knowledge & specialist access (403).
            await _configure_contact(fx, sessions=[ROOM], use_memory=True, guide=guide, enabled=False)
            after_revoke = (await client.post('relation-graph', json=SCOPE)).json()
            assert [n for n in after_revoke['nodes'] if n['kind'] in ('session', 'knowledge', 'specialist')] == []
            for old_ref in (
                dict(kind='session', id=ROOM, version=room_node['version']),
                dict(kind='specialist', id=spec1['id'], version=spec1['version']),
            ):
                denied = await client.post('relation-graph', json=SCOPE | dict(lock_epoch=epoch, selected=old_ref))
                assert denied.status_code == 403

            # 7. Clearing contact memory removes remaining memory nodes and rejects old memory links (409).
            request(env, 'clear', rev3)
            after_clear = (await client.post('relation-graph', json=SCOPE)).json()
            assert [n for n in after_clear['nodes'] if n['kind'] == 'memory'] == []
            assert after_clear['memory_revision'] == '' and after_clear['memory_status'] == 'empty'
            cleared_detail = await client.post(
                'relation-graph',
                json=SCOPE | dict(lock_epoch=epoch, selected=dict(kind='memory', id='2')),
            )
            assert cleared_detail.status_code == 409 and '美式咖啡' not in cleared_detail.text
    asyncio.run(run())


def test_item05_used_state_and_stale_message_version_reverification(fx, env, two_groups, client):
    m1 = request(env, 'add', entry=dict(category='preference', label='乌龙茶', text='我喜欢无糖乌龙茶'))
    m2 = request(env, 'add', m1['revision'], entry=dict(category='fact', label='通勤', text='通常骑单车上班'))
    rev = m2['revision']

    async def run():
        await fx.start(use_memory=True, sources=SOURCES | dict(sessions=[ROOM]))
        fx.draft = '我会签约'
        fx.consume(message(2, '我喜欢无糖茶吗？'))
        fx.schedule()
        item = await fx.awaiting()
        assert any(r['kind'] == 'memory' and r['id'] == '1' for r in item['references'])
        assert any(r['kind'] == 'session' and r['chat'] == ROOM for r in item['references'])

        async with client:
            graph = (await client.post('relation-graph', json=SCOPE)).json()
            by_key = {(n['kind'], n['id']): n for n in graph['nodes']}
            assert by_key[('memory', '1')]['state'] == 'used'
            assert by_key[('memory', '2')]['state'] == 'unused'
            assert by_key[('session', ROOM)]['state'] == 'used'
            old_room_version = by_key[('session', ROOM)]['version']

            # Editing the underlying group message invalidates the old group version.
            with closing(sqlite3.connect(env.root / 'message_0.db')) as db, db:
                db.execute(f"UPDATE {ROOM_TABLE} SET message_content='PRIVATE EDIT' WHERE local_id=1")
            stale = await client.post(
                'relation-graph',
                json=SCOPE | dict(
                    lock_epoch=graph['lock_epoch'],
                    selected=dict(kind='session', id=ROOM, version=old_room_version),
                ),
            )
            assert stale.status_code == 409 and 'PRIVATE EDIT' not in stale.text

        fx.ar.approve(ACCOUNT, item['id'], PEER, item['draft_digest'], 'reject')
        await fx.finish()
    asyncio.run(run())


def test_lock_epoch_account_snapshot_local_only_and_corrupt_config_rejection(fx, env, two_groups, client):
    saved = request(env, 'add', entry=ENTRY)
    rev = saved['revision']

    async def run():
        await _configure_contact(fx, sessions=[ROOM], use_memory=True)

        # Remote (non-loopback) client is rejected with 403.
        remote = httpx.ASGITransport(app=app, client=('192.0.2.9', 5890))
        async with httpx.AsyncClient(transport=remote, base_url='http://127.0.0.1/api/ai/auto-reply/') as remote_client:
            denied = await remote_client.post('relation-graph', json=SCOPE)
            assert denied.status_code == 403 and SECRET not in denied.text

        async with client:
            initial = (await client.post('relation-graph', json=SCOPE)).json()
            old_epoch = initial['lock_epoch']

            # Invalid scope / identity / snapshot checks.
            assert (await client.post('relation-graph', json=SCOPE | dict(snapshotGeneration='other-gen'))).status_code == 409
            assert (await client.post('relation-graph', json=SCOPE | dict(owner=SECOND))).status_code == 409
            assert (await client.post('relation-graph', json=SCOPE | dict(username=ROOM))).status_code == 422
            assert (await client.post('relation-graph', json=SCOPE | dict(username=ACCOUNT))).status_code == 422
            assert (await client.post('relation-graph', json=SCOPE | dict(lock_epoch=old_epoch + 99))).status_code == 409

            # Locking vault immediately rejects graph & detail requests with 423 without leaking secrets.
            env.vault.lock_session()
            locked = await client.post(
                'relation-graph',
                json=SCOPE | dict(lock_epoch=old_epoch, selected=dict(kind='memory', id='1', version=rev)),
            )
            assert locked.status_code == 423 and SECRET not in locked.text
            assert locked.headers['cache-control'] == 'no-store'

            # Unlocking advances lock_epoch: stale lock_epoch is rejected (409), fresh request succeeds.
            env.vault.unlock_session(FIRST, FIRST_ID)
            stale_epoch = await client.post('relation-graph', json=SCOPE | dict(lock_epoch=old_epoch))
            assert stale_epoch.status_code == 409
            fresh = await client.post('relation-graph', json=SCOPE)
            assert fresh.status_code == 200 and fresh.json()['lock_epoch'] != old_epoch

            # Stopping service triggers cooperative cancellation (499).
            fx.ar.stopping = True
            try:
                cancelled = await client.post('relation-graph', json=SCOPE)
                assert cancelled.status_code == 499 and SECRET not in cancelled.text
            finally:
                fx.ar.stopping = False

            # Corrupt non-dict entry inside sessions list must fail explicitly (500), never silently skip.
            corrupt_list = fx.store.get(CONFIG, ACCOUNT)
            corrupt_list['sessions'] = ['not-a-dict', *corrupt_list['sessions']]
            fx.store.put(CONFIG, corrupt_list, id=ACCOUNT, account=ACCOUNT)
            broken_list = await client.post('relation-graph', json=SCOPE)
            assert broken_list.status_code == 500 and SECRET not in broken_list.text

            # Corrupt auto_reply_config must fail explicitly (500), never silently degrade to empty.
            corrupt = fx.store.get(CONFIG, ACCOUNT)
            corrupt['sessions'] = [s for s in corrupt['sessions'] if isinstance(s, dict)]
            corrupt['sessions'][0]['assist'] = {'broken': True}
            fx.store.put(CONFIG, corrupt, id=ACCOUNT, account=ACCOUNT)
            broken = await client.post('relation-graph', json=SCOPE)
            assert broken.status_code == 500 and SECRET not in broken.text

            # Revoked/purged account is rejected with 409.
            fx.store.purge_account(ACCOUNT)
            revoked = await client.post('relation-graph', json=SCOPE)
            assert revoked.status_code == 409
    asyncio.run(run())


def test_app_lock_disabled_reports_status_without_exposing_memory(environment, two_groups, monkeypatch):
    from test_reply_assist import Fixture
    fixture = Fixture(environment)
    monkeypatch.setattr(auto_reply, 'get_auto_reply_service', lambda: fixture.ar)

    async def run():
        await _configure_contact(fixture, sessions=[ROOM], use_memory=False)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url='http://127.0.0.1/api/ai/auto-reply/',
        ) as local_client:
            resp = await local_client.post('relation-graph', json=SCOPE)
            assert resp.status_code == 200, resp.text
            data = resp.json()
            assert data['memory_status'] == 'app_lock_required'
            assert [n['id'] for n in data['nodes']] == [ROOM]
            denied = await local_client.post(
                'relation-graph',
                json=SCOPE | dict(selected=dict(kind='memory', id='1')),
            )
            assert denied.status_code == 409
    asyncio.run(run())
