"""Isolated receipt failures. No WeChat process, network provider or native driver."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from wechat_decrypt_tool.ai.auto_reply import ATTEMPT, CONFIG, AutoReplyService
from wechat_decrypt_tool.ai.providers import ModelService
from wechat_decrypt_tool.ai.storage import AIStore
from wechat_decrypt_tool.native_send.errors import NativeSendUnknownError
from wechat_decrypt_tool.native_send.models import NativeSendReceipt
from wechat_decrypt_tool.native_send.service import NativeSequenceReceipt
from wechat_decrypt_tool.wechat_ui_bridge import ControlledTextReceipt, WeChatBridge, WeChatWindowBinding


@pytest.mark.parametrize('conflict', [
    {'status': 'unknown'}, {'status': 'local_queued'}, {'status': 'client_displayed'},
    {'status': 'rejected'}, {'account': 'other'}, {'session_id': 'other'}, {'run_id': 'other'},
    {'evidence': {}}, {'evidence': {'status': 'outcome_unknown'}}, {'operation_id': ''},
    {'segments': []}, {'segments': [{'operation_id': 'other', 'confirmation': 'server_accepted'}]},
    {'interrupted': True},
    {'evidence': {'status': 'server_accepted', 'needs_review': True}},
])
def test_unverified_reply_survives_restart_without_resubmission(tmp_path, conflict):
    store = AIStore(tmp_path)
    store.put('profile', {'name': 'Fixture', 'provider': 'custom', 'protocol': 'openai',
        'base_url': 'https://example.invalid/v1', 'model': 'fixture', 'api_key': '', 'revision': 1}, id='p')
    models = ModelService(store)
    from test_unified_ai import grant
    grant(models, 'auto_reply', 'owner', 'p')
    models.invoke = AsyncMock(return_value={'body': 'Synthetic draft'})
    io = SimpleNamespace(store=store, models=models)
    message = dict(identity='s:1', time=100, sender_id='peer', sender='Peer', text='Question', media={'type': 1})
    view = dict(self_id='owner', messages=[message], latest_cursor={'time': 100, 'ids': ['s:1']}, context=[])
    source = SimpleNamespace(verify_binding=Mock(), read=AsyncMock(return_value=view))

    async def invalid_result(*, check_before_send, persist_submission, **kwargs):
        await check_before_send()
        persist_submission()
        fields = dict(account='owner', session_id='peer', target_name='Peer', run_id='run',
                      status='server_accepted', operation_id='op', evidence={'status': 'server_accepted'},
                      segments=[{'operation_id': 'op', 'confirmation': 'server_accepted'}],
                      duration_ms=1, timestamp=100)
        return ControlledTextReceipt(**(fields | conflict))

    sender = SimpleNamespace(send_controlled_text=AsyncMock(side_effect=invalid_result))
    session = {'session_id': 'peer', 'enabled': True, 'target_name': 'Peer'}

    async def run():
        ar = AutoReplyService(io, source=source, sender=sender, clock=lambda: 0)
        await ar.configure('owner', {'profile_id': 'p', 'model_id': 'fixture', 'sessions': [session]})
        ar.account, ar.run_id, ar.state = 'owner', 'run', 'running'
        ar.session_states['peer'] = {'status': 'running', 'error': None}
        ar.session_runs['peer'] = 'batch'
        cfg = ar._config('owner')
        cfg['cursors']['peer'] = {'time': 99, 'ids': []}
        store.put(CONFIG, cfg, id='owner', account='owner')
        ar._consume('owner', 'run', cfg['session_versions']['peer'], 'batch', session, view)
        ar.clock = lambda: 3
        ar._schedule('owner', 'run')
        await asyncio.gather(*ar.workers.values())
        ar._schedule('owner', 'run')
        assert not ar.workers

    asyncio.run(run())
    sender.send_controlled_text.assert_awaited_once()
    models.invoke.assert_awaited_once()
    (item,) = store.list(ATTEMPT, account='owner')
    assert item['status'] == 'needs_review' and item['submission_count'] == 1
    assert item['draft'] == 'Synthetic draft' and item['evidence'] is None
    assert item['error']['code'] == 'WECHAT_NATIVE_SEND_UNKNOWN'
    restarted = AutoReplyService(io, source=source, sender=sender)
    restarted.recover()
    assert restarted._review_sessions('owner') == {'peer'}
    assert 'peer' in restarted._config('owner')['pauses']
    sender.send_controlled_text.assert_awaited_once()


@pytest.mark.parametrize('case', [
    'empty', 'missing_tail', 'different_session', 'different_intent', 'duplicate_operation',
    'missing_confirmation', 'wrong_account', 'single_wrong_account', 'single_evidence_conflict', 'no_result',
])
def test_invalid_segment_cannot_confirm_a_whole_batch(case):
    def segment(index, **override):
        fields = dict(success=True, account='owner', session='peer', intent_id=f'i:{index}',
                      operation_id=f'op{index}', content_length=1, duration_ms=1, timestamp=100,
                      status='server_accepted', confirmation='server_accepted')
        return NativeSendReceipt(**(fields | override))

    single = case.startswith('single')
    first = segment(0, intent_id='i' if single else 'i:0',
                    account='other' if case.endswith('wrong_account') else 'owner',
                    evidence={'status': 'rejected'} if case == 'single_evidence_conflict' else {})
    last = segment(1, intent_id='i:0' if case == 'different_intent' else 'i:1',
                   operation_id='op0' if case == 'duplicate_operation' else 'op1',
                   confirmation=None if case == 'missing_confirmation' else 'server_accepted')
    result = NativeSequenceReceipt(
        account='owner', session='other' if case == 'different_session' else 'peer', completed=True,
        interrupted=False, total_segments=2,
        sent_segments={'empty': (), 'missing_tail': (first,)}.get(case, (first, last)),
    )
    service = SimpleNamespace(send_sequence=AsyncMock(return_value=None if case == 'no_result' else result),
                              send_text=AsyncMock(return_value=first))
    binding = WeChatWindowBinding(pid=1, process_created_at=1, hwnd=1, tid=1, native_account_id='owner')
    with pytest.raises(NativeSendUnknownError) as error:
        asyncio.run(WeChatBridge(service).send_controlled_text(
            account='owner', session_id='peer', target_name='Peer', run_id='run', content='a' if single else 'a\nb',
            segments=['a'] if single else ['a', 'b'], intent_id='i', binding=binding,
            verify_before_submit=Mock(), persist_submission=Mock(),
        ))
    assert service.send_sequence.await_count + service.send_text.await_count == 1
    if case in ('missing_confirmation', 'different_intent', 'duplicate_operation'):
        assert error.value.sent_segments == (first,)
