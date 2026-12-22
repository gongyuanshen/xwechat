"""Check the HTTP result boundary without a client, account or native driver."""

import asyncio
from contextlib import closing
import hashlib
import json
import sqlite3
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from wechat_decrypt_tool.native_send.errors import NativeFriendOutcomeUnknownError, NativeSendUnknownError
from wechat_decrypt_tool.native_send.ledger import NativeIntentLedger
from wechat_decrypt_tool.native_send.models import FriendAcceptReceipt, NativeProbeReport, NativeSendReceipt
from wechat_decrypt_tool.native_send.service import _observe_outgoing_message_in_decrypted_db
from wechat_decrypt_tool.routers import general
from wechat_decrypt_tool.routers.chat_send import SendChatRequest, _probe_report_to_response, send_chat_message
from wechat_decrypt_tool.snapshot_registry import publish_snapshot, resolve_account_database_dir, snapshot_read_scope
from tools.tests.test_snapshot_storage_history import _build


@pytest.fixture
def outgoing(tmp_path, monkeypatch):
    monkeypatch.setenv('WECHAT_TOOL_OUTPUT_DIR', str(tmp_path))
    account = tmp_path / 'databases' / 'wxid_self'
    account.mkdir(parents=True)
    table = 'Msg_' + hashlib.md5(b'wxid_peer').hexdigest()
    for name in ('session', 'contact'):
        with closing(sqlite3.connect(account / f'{name}.db')) as db:
            db.execute('CREATE TABLE fixture (id INTEGER)')
    with closing(sqlite3.connect(account / 'message_0.db')) as db:
        db.execute('CREATE TABLE Name2Id (user_name TEXT)')
        db.execute("INSERT INTO Name2Id VALUES ('wxid_self'), ('wxid_peer')")
        db.execute(f'CREATE TABLE {table} (local_id INTEGER, server_id INTEGER, local_type INTEGER, '
                   'create_time INTEGER, real_sender_id INTEGER, message_content TEXT, compress_content BLOB)')
        db.commit()
    return account, table


def test_receipt_observes_new_generation_without_repinning_request(outgoing, tmp_path):
    account, table = outgoing
    generation, manifest = _build(tmp_path, account.name, 'a')
    path = generation / 'databases' / account.name / 'message_0.db'
    path.write_bytes((account / path.name).read_bytes())
    for name in ('session.db', 'contact.db'):
        other = path.with_name(name)
        other.write_bytes((account / name).read_bytes())
        manifest['db_diagnostics'][name] = dict(manifest['db_diagnostics'][path.name], output_path=str(other))
        manifest['manifest'][name] = {'size': other.stat().st_size}
    manifest['total_databases'] = 3
    with closing(sqlite3.connect(path)) as db:
        db.execute(f"INSERT INTO {table} VALUES (2, 123, 1, 101, 1, 'ok', NULL)")
        db.commit()
    manifest['manifest'][path.name]['size'] = path.stat().st_size
    (generation / 'manifest.json').write_text(json.dumps(manifest), encoding='utf-8')
    with snapshot_read_scope():
        assert resolve_account_database_dir(account) == account
        publish_snapshot(account, manifest)
        result = _observe_outgoing_message_in_decrypted_db(
            account.name, 'wxid_peer', text='ok', since_ts=100, server_message_id='123')
        assert result and result['match_by'] == 'server_id'
        assert resolve_account_database_dir(account) == account


@pytest.mark.parametrize('case', [
    'exact', 'incoming', 'old', 'different_reference', 'different_reply', 'plain', 'duplicate',
    'missing_server_id', 'wrong_local_id', 'wrong_server_id', 'wrong_peer',
])
def test_quote_receipt_requires_one_matching_outgoing_record(outgoing, case):
    account, table = outgoing
    reference = '999' if case == 'different_reference' else '888'
    xml = (f'<msg><appmsg><title>yes &amp; no</title><type>57</type><refermsg>'
           f'<type>1</type><svrid>{reference}</svrid><content>question</content></refermsg></appmsg></msg>')
    with closing(sqlite3.connect(account / 'message_0.db')) as db:
        for i in range(2 if case == 'duplicate' else 1):
            db.execute(f'INSERT INTO {table} VALUES (?, ?, ?, ?, ?, ?, NULL)', (
                12+i, 0 if case == 'missing_server_id' else 123+i, 1 if case == 'plain' else 49 + (57 << 32),
                99 if case == 'old' else 101, 2 if case == 'incoming' else 1,
                'yes & no' if case == 'plain' else xml))
        db.commit()
    result = _observe_outgoing_message_in_decrypted_db(
        account.name, 'other' if case == 'wrong_peer' else 'wxid_peer', since_ts=100,
        text='different' if case == 'different_reply' else 'yes & no', quote_server_id='888',
        local_id_raw=99 if case == 'wrong_local_id' else None,
        server_message_id='999' if case == 'wrong_server_id' else None)
    if case == 'exact':
        assert result == dict(source='decrypted_db', db='message_0.db', match_by='outgoing_quote',
                              local_id=12, server_id='123')
    else:
        assert result is None


@pytest.mark.parametrize('field', ['quarantined', 'can_accept_friend', 'can_send_group', 'account_matched'])
def test_missing_channel_evidence_is_not_a_valid_check(field):
    payload = NativeProbeReport(running=False).to_dict()
    del payload['native'][field]
    with pytest.raises(HTTPException) as failure:
        _probe_report_to_response(payload)
    assert failure.value.status_code == 502


@pytest.mark.parametrize('field', ['ready', 'can_quote', 'can_mention_members', 'account_matched'])
def test_non_boolean_evidence_must_not_enable_a_capability(field):
    payload = NativeProbeReport(running=False).to_dict()
    payload['native'][field] = 'true'
    with pytest.raises(HTTPException) as failure:
        _probe_report_to_response(payload)
    assert failure.value.status_code == 502


def test_unknown_account_match_remains_distinct_from_mismatch():
    report = NativeProbeReport(running=False)
    assert _probe_report_to_response(report).model_dump() == report.to_dict()


@pytest.mark.parametrize('field,bad', [
    ('confirmation', None), ('confirmation', 'local_outgoing_observed'),
    ('attempted', 0), ('needs_review', 1),
])
def test_damaged_confirmation_cannot_be_replayed_or_rewritten(tmp_path, field, bad):
    ledger = NativeIntentLedger(tmp_path / 'ledger.db')
    intent = dict(account='fixture', recipient='peer', intent_id='request-a', content_sha256='a'*64)
    op = ledger.reserve_message_intent(**intent).entry.operation_id
    ledger.persist_submission(op)
    ledger.mark_message_server_accepted(op)
    assert ledger.reserve_message_intent(**intent).already_completed
    with closing(sqlite3.connect(ledger.path)) as db:
        db.execute(f'UPDATE message_intents SET {field}=? WHERE operation_id=?', (bad, op))
        db.commit()
        before = db.execute('SELECT * FROM message_intents').fetchall()
        with pytest.raises(NativeSendUnknownError):
            ledger.get_message(op)
        with pytest.raises(NativeSendUnknownError):
            ledger.reserve_message_intent(**intent)
        assert db.execute('SELECT * FROM message_intents').fetchall() == before


@pytest.mark.parametrize('changes', [
    {'account': 'other'}, {'session': 'other'}, {'intent_id': 'other'}, {'operation_id': ''},
    {'status': 'outcome_unknown'}, {'status': 'rejected'}, {'confirmation': 'local_outgoing_observed'},
    {'status': 'submitted', 'confirmation': 'local_queued'},
    {'success': False}, {'content_length': 7}, {'operation_id': None}, {'intent_id': None},
])
def test_mismatched_chat_receipt_cannot_confirm_the_draft(changes):
    request = SendChatRequest(account='fixture', username='peer', content='test', intent_id='i-1')
    fields = dict(success=True, account='fixture', session='peer', intent_id='i-1', operation_id='op',
                  content_length=4, duration_ms=1, timestamp=1000, confirmation='server_accepted',
                  status='server_accepted')
    bridge = SimpleNamespace(send_message=AsyncMock(return_value=NativeSendReceipt(**(fields | changes))))
    with pytest.raises(NativeSendUnknownError) as error:
        asyncio.run(send_chat_message(request, bridge))
    assert error.value.needs_review
    bridge.send_message.assert_awaited_once()


@pytest.mark.parametrize('changes', [
    {'account': 'other'}, {'request_id': 'other'}, {'operation_id': ''},
    {'needs_review': True}, {'error_code': 'WECHAT_FRIEND_OUTCOME_UNKNOWN'},
    {'operation_id': None}, {'username': ' '}, {'state': 'not_attempted', 'needs_review': True},
])
def test_mismatched_friend_receipt_is_unknown_not_accepted(monkeypatch, changes):
    request = general.FriendVerificationAcceptRequest(account='fixture', request_id='friend-1', fingerprint='a'*64)
    fields = dict(operation_id='op', request_id='friend-1', account='fixture', username='peer',
                  state='confirmed_contact')
    service = SimpleNamespace(accept=AsyncMock(return_value=FriendAcceptReceipt(**(fields | changes))))
    monkeypatch.setattr(general, 'get_native_friend_service', lambda: service)
    with pytest.raises(NativeFriendOutcomeUnknownError) as error:
        asyncio.run(general.accept_friend_verification(request))
    assert error.value.needs_review
    service.accept.assert_awaited_once()
