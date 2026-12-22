"""Exercise the saved-key endpoint with disposable encrypted fixtures only."""

import asyncio
from base64 import b64encode
from contextlib import closing
import hashlib
import json
import logging
import os
from pathlib import Path
import sqlite3
from types import SimpleNamespace

from fastapi import FastAPI
import httpx
import pytest

from tools.tests.test_incremental_snapshot import KEY, WRONG_KEY, _pages, _plain
from wechat_decrypt_tool import connection_key_check, credential_vault, key_store
from wechat_decrypt_tool.app_lock_access import AppLockAccessMiddleware
from wechat_decrypt_tool.request_logging import redact_sensitive_log_data, redact_sensitive_query_text
from wechat_decrypt_tool.routers import keys as key_routes
from wechat_decrypt_tool.routers.snapshot_refresh import SNAPSHOT_REFRESH, router


ACCOUNT = 'wxid_keycheck_fixture'
ROUTE = '/api/decrypt/snapshot-refresh/key-check'


@pytest.fixture
def rig(tmp_path, monkeypatch):
    output = tmp_path / 'private-output-marker'
    account = output / 'databases' / ACCOUNT
    account.mkdir(parents=True)
    monkeypatch.setenv('WECHAT_TOOL_OUTPUT_DIR', str(output))
    monkeypatch.setenv('WECHAT_TOOL_DATA_DIR', str(tmp_path / 'private-data-marker'))
    monkeypatch.setenv('WECHAT_TOOL_ALLOW_REMOTE_CALLS', '1')
    keys = output / 'account_keys.json'
    monkeypatch.setattr(key_store, '_KEY_STORE_PATH', keys)
    vault = credential_vault.CredentialVaultRuntime()
    monkeypatch.setattr(credential_vault, '_VAULT_RUNTIME', vault)

    source = tmp_path / 'private-source-marker' / 'db_storage'
    message = source / 'message' / 'message_0.db'
    session = source / 'session' / 'session.db'
    for role, path, salt in [('message', message, b'M' * 16), ('session', session, b'S' * 16)]:
        path.parent.mkdir(parents=True)
        path.write_bytes(b''.join(_pages(_plain('synthetic ' + role), salt)))

    for filename in ('session.db', 'contact.db'):
        with closing(sqlite3.connect(account / filename)) as db:
            db.execute('CREATE TABLE proof (value TEXT)')

    app = FastAPI()
    app.include_router(router)
    app.add_middleware(AppLockAccessMiddleware)
    result = SimpleNamespace(root=tmp_path, app=app, account=account, output=output,
                             keys=keys, vault=vault, source=source, message=message, session=session)
    _save_key(result, KEY)
    return result


def _save_key(rig, key):
    rig.keys.write_text(json.dumps({ACCOUNT: {
        'db_key': key.hex(), 'db_key_source_db_storage_path': str(rig.source),
    }}), encoding='utf-8')


def _get(rig, account=ACCOUNT, *, params=None, host='127.0.0.1', url='http://127.0.0.1', headers=None):
    async def call():
        transport = httpx.ASGITransport(app=rig.app, client=(host, 45000))
        async with httpx.AsyncClient(transport=transport, base_url=url) as http:
            return await http.get(ROUTE, params={'account': account} if params is None else params, headers=headers)

    return asyncio.run(call())


def _files(root):
    return {path.relative_to(root): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in root.rglob('*') if path.is_file()}


def _assert_no_secret(response, rig):
    for secret in (KEY.hex(), WRONG_KEY.hex(), (b'M' * 16).hex(), 'private-source-marker',
                   'private-data-marker', 'private-output-marker', rig.message.name, '.json'):
        assert secret not in response.text


def test_connection_paths_are_redacted_in_access_and_structured_logs():
    fields = ('db_storage_path', 'wxid_dir', 'wechat_install_path', 'data_root_path', 'initial_dir', 'source_path')
    data = {field: 'private-path-marker' for field in fields}
    query = '&'.join(f'{field}=private-path-marker' for field in fields)
    safe = redact_sensitive_query_text(f'/api/keys?{query}&db%5fstorage_path=private-path-marker&limit=10')
    assert 'private-path-marker' not in safe
    assert safe.count('<redacted>') == len(fields) + 1
    assert safe.endswith('&limit=10')
    assert redact_sensitive_log_data(data) == dict.fromkeys(fields, '<redacted>')


def test_prefill_logs_omit_account_candidates_paths_and_keys(rig, caplog):
    with caplog.at_level(logging.INFO, logger=key_routes.logger.name):
        response = key_routes.get_saved_keys(account=ACCOUNT, db_storage_path=str(rig.source))
    assert response['status'] == 'success'
    records = [row.getMessage() for row in caplog.records if row.name == key_routes.logger.name]
    assert any('get_saved_keys done' in row for row in records)
    for marker in (ACCOUNT, 'private-source-marker', 'private-output-marker', KEY.hex()):
        assert marker not in str(records)


@pytest.mark.parametrize('has_marker', [False, True])
def test_verifies_two_bound_encrypted_headers_without_creating_or_persisting_metadata(rig, has_marker):
    marker = rig.account / '_source.json'
    if has_marker:
        marker.write_text('{"fixture_marker":"preserve exactly"}\n', encoding='utf-8')
    before = _files(rig.root)

    response = _get(rig)

    assert response.status_code == 200
    assert response.json() == {'account': ACCOUNT, 'status': 'verified', 'verified_roles': ['message', 'session']}
    assert response.headers['cache-control'] == 'no-store'
    assert _files(rig.root) == before
    assert marker.exists() is has_marker
    _assert_no_secret(response, rig)


def test_wrong_saved_key_is_mismatch_and_never_returns_the_key(rig):
    _save_key(rig, WRONG_KEY)
    before = _files(rig.root)

    response = _get(rig)

    assert response.status_code == 200
    assert response.json() == {'account': ACCOUNT, 'status': 'mismatch', 'verified_roles': []}
    assert _files(rig.root) == before
    _assert_no_secret(response, rig)


@pytest.mark.parametrize(('message_kind', 'status'), [
    ('missing', 'missing_role'), ('plaintext', 'unsupported'), ('truncated', 'unsupported'),
])
def test_reports_unavailable_message_header_without_claiming_both_roles_verified(rig, message_kind, status):
    if message_kind == 'missing':
        rig.message.unlink()
    elif message_kind == 'plaintext':
        rig.message.write_bytes(_plain('not an encrypted header'))
    else:
        rig.message.write_bytes(rig.message.read_bytes()[:96])
    before = _files(rig.root)

    response = _get(rig)

    assert response.status_code == 200
    assert response.json() == {'account': ACCOUNT, 'status': status, 'verified_roles': ['session']}
    assert _files(rig.root) == before


@pytest.mark.parametrize('params', [
    {'account': 'wxid_not_saved'}, {'account': f' {ACCOUNT} '}, {},
    {'account': ACCOUNT, 'key': 'must-not-echo-argument', 'path': 'must-not-echo-path'},
    [('account', ACCOUNT), ('account', 'wxid_not_saved')],
])
def test_rejects_missing_wrong_or_ambiguous_account_and_rejects_supplied_credentials(rig, params):
    before = _files(rig.root)
    response = _get(rig, params=params)
    assert 400 <= response.status_code < 500
    assert 'must-not-echo' not in response.text
    assert _files(rig.root) == before
    _assert_no_secret(response, rig)


@pytest.mark.parametrize('kwargs', [
    {'host': '192.0.2.42'}, {'url': 'http://example.invalid'},
    {'headers': {'Origin': 'http://example.invalid'}},
])
def test_requires_loopback_client_host_and_origin_even_when_lan_is_enabled(rig, kwargs, monkeypatch):
    def reject_inputs(*args, **kwargs):
        pytest.fail('request crossed the loopback boundary')

    monkeypatch.setattr(SNAPSHOT_REFRESH, '_inputs', reject_inputs)
    assert _get(rig, **kwargs).status_code == 403


def test_bound_key_is_not_rechecked_for_an_imported_archive(rig):
    (rig.account / '_source.json').write_text('{"import_mode":"manual_import"}', encoding='utf-8')
    before = _files(rig.root)

    response = _get(rig)

    assert 400 <= response.status_code < 500
    assert _files(rig.root) == before
    _assert_no_secret(response, rig)


def test_alias_does_not_check_another_accounts_db(rig, monkeypatch):
    other = ACCOUNT + '_abcd'
    saved = json.loads(rig.keys.read_text(encoding='utf-8'))
    saved[other] = saved[ACCOUNT]
    rig.keys.write_text(json.dumps(saved), encoding='utf-8')

    def reject_header(path):
        pytest.fail('alias was used as authorization for its canonical account header')

    monkeypatch.setattr(connection_key_check, '_read_header', reject_header)
    response = _get(rig, other)
    assert 400 <= response.status_code < 500
    _assert_no_secret(response, rig)


def test_lock_boundary_denies_the_new_endpoint(rig):
    rig.vault.migrate_vault(mode='seal', new_key_b64=b64encode(b'w' * 32).decode(), new_key_id='test-key-check')
    rig.vault.lock_session()

    response = _get(rig)

    assert response.status_code == 423
    assert response.json()['code'] == 'APP_LOCK_LOCKED'
    assert response.headers['cache-control'] == 'no-store'
    _assert_no_secret(response, rig)


def test_linked_message_path_is_not_followed_or_reported_as_a_mismatch(rig):
    detached = rig.root / 'outside-bound-source.db'
    rig.message.rename(detached)
    try:
        rig.message.symlink_to(detached)
    except OSError as exc:
        if os.name == 'nt' and exc.winerror == 1314:
            pytest.skip('symlink creation requires Windows developer mode or elevation')
        raise

    response = _get(rig)

    assert response.status_code >= 400
    assert 'outside-bound-source' not in response.text
    _assert_no_secret(response, rig)


def test_replaced_saved_source_root_cannot_follow_another_accounts_directory(rig, monkeypatch):
    detached = rig.root / 'private-unbound-source' / 'db_storage'
    detached.parent.mkdir()
    rig.source.rename(detached)
    try:
        rig.source.symlink_to(detached, target_is_directory=True)
    except OSError as exc:
        if os.name == 'nt' and exc.winerror == 1314:
            pytest.skip('symlink creation requires Windows developer mode or elevation')
        raise

    monkeypatch.setattr(connection_key_check, '_read_header', lambda _: pytest.fail('read through linked saved source'))
    response = _get(rig)
    assert response.status_code == 409
    assert response.json()['detail']['code'] == 'saved_key_check_invalid_source'
    assert 'private-unbound-source' not in response.text
    _assert_no_secret(response, rig)


def test_legacy_combined_role_checks_shared_header_once(rig, monkeypatch):
    combined = rig.source / 'MicroMsg.db'
    rig.message.rename(combined)
    rig.session.unlink()
    checked = []
    original = connection_key_check._read_header

    def read(path):
        checked.append(path)
        return original(path)

    monkeypatch.setattr(connection_key_check, '_read_header', read)
    response = _get(rig)

    assert response.status_code == 200
    assert response.json()['verified_roles'] == ['message', 'session']
    assert response.json()['status'] == 'verified'
    assert checked == [combined]


def test_read_denial_is_an_explicit_error_not_reported_as_mismatch(rig, monkeypatch):
    original = Path.open

    def guarded_open(path, *args, **kwargs):
        if path == rig.message:
            raise PermissionError('must-not-echo-raw-io-error')
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, 'open', guarded_open)
    response = _get(rig)
    assert response.status_code == 409
    assert response.json()['detail']['code'] == 'saved_key_check_read_failed'
    assert 'must-not-echo-raw-io-error' not in response.text
    _assert_no_secret(response, rig)


def test_replaced_database_after_successful_hmac_does_not_return_verified(rig, monkeypatch):
    replacement = rig.message.with_name('replacement.db')
    replacement.write_bytes(rig.message.read_bytes())
    original = connection_key_check._resolve_page1_key_material

    def verify(key, header):
        result = original(key, header)
        if replacement.exists():
            replacement.replace(rig.message)
        return result

    monkeypatch.setattr(connection_key_check, '_resolve_page1_key_material', verify)
    response = _get(rig)
    assert response.status_code == 409
    assert response.json()['detail']['code'] == 'saved_key_check_source_changed'
    _assert_no_secret(response, rig)


def test_rejects_binding_change_during_the_check(rig, monkeypatch):
    original = SNAPSHOT_REFRESH._inputs
    calls = 0

    def inputs(account, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 2:
            _save_key(rig, WRONG_KEY)
        return original(account, **kwargs)

    monkeypatch.setattr(SNAPSHOT_REFRESH, '_inputs', inputs)

    response = _get(rig)

    assert calls == 2
    assert response.status_code == 409
    assert 'verified_roles' not in response.json()
    _assert_no_secret(response, rig)
