"""Only selected senders can trigger a group reply, even with identical nicknames."""
import asyncio
from contextlib import closing
import sqlite3
from unittest.mock import AsyncMock, Mock

import pytest

from test_chat_export_formats import ACCOUNT, PEER, ROOM, SECOND, rig
from test_contact_memory import environment, env
from test_reply_assist import fx, message, CONFIGURE
from test_reply_style import shared
from wechat_decrypt_tool.ai.auto_reply import AutoReplyError
from wechat_decrypt_tool.ai.auto_reply_source import AutoReplySourceError


GROUP = dict(session_id=ROOM, target_name='Room', enabled=True, group_trigger='members', group_members=[PEER])
OTHER = dict(session_id='other@chatroom', target_name='Another room', enabled=True, group_trigger='all')


def test_member_selection_is_checked_against_the_current_group(fx, shared):
    async def run():
        for members in [[], [PEER, PEER], ['notify@all'], [ROOM]]:
            with pytest.raises(AutoReplyError, match='成员'):
                await fx.ar.configure(ACCOUNT, CONFIGURE | dict(sessions=[GROUP | dict(group_members=members)]))
        for fields in [dict(group_members=[SECOND]), dict(group_members=[ACCOUNT]), dict(session_id=OTHER['session_id'])]:
            with pytest.raises(AutoReplySourceError, match='名单'):
                await fx.ar.configure(ACCOUNT, CONFIGURE | dict(sessions=[GROUP | fields]))
        assert not fx.ar.config(ACCOUNT)['sessions']
    asyncio.run(run())


@pytest.mark.parametrize('leave', ['poll', 'draft', 'submit'])
def test_group_uses_actual_sender_and_checks_departure_before_draft_and_submission(fx, rig, shared, leave):
    def remove_member():
        with closing(sqlite3.connect(rig[0] / 'contact.db')) as db, db:
            db.execute('DELETE FROM chatroom_member WHERE member_id=2')

    async def run():
        with closing(sqlite3.connect(rig[0] / 'contact.db')) as db, db:
            db.execute('INSERT INTO chatroom_member VALUES (1,3)')
        service = fx.ar
        await service.configure(ACCOUNT, CONFIGURE | dict(sessions=[GROUP, OTHER]))
        service.account, service.run_id, service.state = ACCOUNT, 'run', 'running'
        fx.read = AsyncMock(side_effect=lambda *a, **kw: fx.view())
        for session in [GROUP, OTHER]:
            peer = session['session_id']
            service.session_runs[peer] = peer
            await service._baseline_session(ACCOUNT, 'run', session, 1)
        fx.messages.append(message(2, '引用甲') | dict(sender='同名', sender_id=SECOND,
            media=dict(type=1, atUsernames=[PEER, ACCOUNT], quotedSender=PEER)))
        service._consume(ACCOUNT, 'run', 1, ROOM, GROUP, fx.view())
        assert not fx.attempts()
        if leave == 'poll':
            remove_member()
            fx.validate_window_binding = Mock()
            fx.verify = AsyncMock()
            await service._tick()
            assert service.session_states[ROOM]['status'] == 'paused'
            assert service.session_states[OTHER['session_id']]['status'] == 'running'
            settings = service.config(ACCOUNT)
            with pytest.raises(AutoReplySourceError, match='名单'):
                await service.configure(ACCOUNT, settings, preview=True)
            settings['sessions'][1]['enabled'] = False
            preview = await service.configure(ACCOUNT, settings, preview=True)
            result = await service.configure(ACCOUNT, settings, proof=preview['proof'])
            assert not result['sessions'][1]['enabled']
            await service._baseline_session(ACCOUNT, 'run', OTHER, 1)
            assert service.session_states[OTHER['session_id']]['status'] == 'off'
            return
        fx.messages.append(message(3) | dict(sender='改名后'))
        service._consume(ACCOUNT, 'run', 1, ROOM, GROUP, fx.view())
        assert [m['identity'] for m in fx.attempts()[0]['messages']] == ['s:3']
        if leave == 'draft':
            remove_member()
        else:
            async def before_submit(**kwargs):
                await kwargs['check_before_send']()
                remove_member()
                kwargs['persist_submission']()
                pytest.fail('A departed member must not trigger submission')
            fx.send_controlled_text = before_submit
        fx.schedule()
        await fx.finish()
        attempt, = fx.attempts()
        assert attempt['error']['code'] == 'AUTO_REPLY_SOURCE_MEMBERS', attempt
        assert not attempt['submission_count'] and not fx.sent
        assert len(fx.calls) == int(leave == 'submit')
        assert service.session_states[ROOM]['status'] == 'paused'
        assert service.session_states[OTHER['session_id']]['status'] == 'running'
        service._consume(ACCOUNT, 'run', 1, OTHER['session_id'], OTHER, fx.view())
        other, = [row for row in fx.attempts() if row['session_id'] == OTHER['session_id']]
        assert len(other['messages']) == 2
    asyncio.run(run())


def test_departed_member_blocks_save_until_removed_keeping_remaining_members(fx, rig, shared):
    third = 'wxid_export_private_third'

    async def run():
        with closing(sqlite3.connect(rig[0] / 'contact.db')) as db, db:
            db.execute('INSERT INTO name2id VALUES (?)', (third,))
            db.execute('INSERT INTO chatroom_member VALUES (1, 3), (1, 4)')
        service = fx.ar
        initial = GROUP | dict(group_members=[PEER, SECOND, third])
        saved = await service.configure(ACCOUNT, CONFIGURE | dict(sessions=[initial]))
        assert saved['sessions'][0]['group_members'] == sorted([PEER, SECOND, third])

        # Member A (PEER) departs while B (SECOND) and C (third) remain in the group.
        with closing(sqlite3.connect(rig[0] / 'contact.db')) as db, db:
            db.execute('DELETE FROM chatroom_member WHERE room_id=1 AND member_id=2')

        with pytest.raises(AutoReplySourceError, match='名单') as exc_info:
            await service.configure(ACCOUNT, service.config(ACCOUNT))
        assert exc_info.value.status_code == 409
        assert exc_info.value.code == 'AUTO_REPLY_SOURCE_MEMBERS'

        updated = service.config(ACCOUNT)
        updated['sessions'][0]['group_members'] = [SECOND, third]
        result = await service.configure(ACCOUNT, updated)
        assert result['sessions'][0]['group_members'] == sorted([SECOND, third])

    asyncio.run(run())
