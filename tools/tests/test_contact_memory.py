"""D2 integration tests use a real in-memory vec0 database, synthetic shards and a disposable B6 vault."""
import base64
from contextlib import closing
import json
import os
import sqlite3
from types import SimpleNamespace

from fastapi.testclient import TestClient
import pytest

from test_chat_export_formats import ACCOUNT, BASE, PEER, ROOM, SECOND, SID, rig
from test_reply_style import TABLE, SCOPE
from wechat_decrypt_tool import credential_vault as cv
from wechat_decrypt_tool.ai import contact_memory as memory, reply_style
from wechat_decrypt_tool.ai.contact_memory import records, store
from wechat_decrypt_tool.ai.insights import InsightService
from wechat_decrypt_tool.ai.storage import AIStore
from wechat_decrypt_tool.api import app
from wechat_decrypt_tool.routers.ai_insights import get_insight_service


URL = '/api/ai/insights/contact-memory'
PASSWORD = 'fixture-snapshot-967'
SECRET = 'MEMORY-FIXTURE-LIME-939291'
ENTRY = dict(category='fact', label='居住地', text=SECRET)
FIRST = base64.b64encode(os.urandom(32)).decode()
SECOND_KEY = base64.b64encode(os.urandom(32)).decode()
FIRST_ID, NEXT_ID = 'memory-first-id', 'memory-next-id'
SEAL = dict(mode='seal', new_key_b64=FIRST, new_key_id=FIRST_ID)
UNSEAL = dict(mode='unseal', current_key_b64=FIRST, current_key_id=FIRST_ID)
ROTATE = UNSEAL | dict(mode='rekey', new_key_b64=SECOND_KEY, new_key_id=NEXT_ID)


@pytest.fixture
def environment(rig, monkeypatch):
    vault = cv.CredentialVaultRuntime()
    monkeypatch.setattr(cv, '_VAULT_RUNTIME', vault)
    ai = AIStore()
    service = InsightService(SimpleNamespace(store=ai, models=None))
    app.dependency_overrides[get_insight_service] = lambda: service
    try:
        client = TestClient(app, base_url='http://127.0.0.1', client=('127.0.0.1', 8033))
        yield SimpleNamespace(vault=vault, ai=ai, client=client, root=rig[0], service=service)
    finally:
        vault.lock_session()
        del app.dependency_overrides[get_insight_service]


def request(env, action='state', revision='', *, scope=SCOPE, expected=200, **fields):
    result = env.client.post(URL, json=scope | dict(revision=revision, command=dict(action=action, **fields)))
    assert result.status_code == expected, result.text[:280]
    if expected == 200:
        assert result.headers['Cache-Control'] == 'no-store'
        assert all(result.json()[k] == v for k, v in scope.items())
    return result.json()


@pytest.fixture
def env(environment):
    environment.vault.migrate_vault(**SEAL)
    return environment


def incoming(env, *texts):
    with closing(sqlite3.connect(env.root / 'message_0.db')) as db, db:
        start = db.execute(f'SELECT MAX(local_id) FROM {TABLE}').fetchone()[0] + 1
        for i, text in enumerate(texts, start):
            db.execute(f'INSERT INTO {TABLE} VALUES (?,?,1,?,2,?,?,NULL)', (i, SID + i + 1500, i, BASE + i, text))


def test_disabled_locked_stale_and_invalid_never_mutate_or_echo_data(environment):
    env = environment
    assert '开启' in request(env, expected=409)['detail']
    request(env, 'add', entry=ENTRY, expected=409)
    assert not env.ai.list(cv.CONTACT_MEMORY)
    env.vault.migrate_vault(**SEAL)
    env.vault.lock_session()
    request(env, expected=423)
    env.vault.unlock_session(FIRST, FIRST_ID)
    for scope, status in [(dict(owner=SECOND), 409), (dict(username=ROOM), 422), (dict(snapshotGeneration='gone'), 409)]:
        request(env, 'add', scope=SCOPE | scope, entry=ENTRY, expected=status)
    for overrides in [dict(due_at=1), dict(category='custom'), dict(label=' '), dict(due_at=True)]:
        assert SECRET not in str(request(env, 'add', entry=ENTRY | overrides, expected=422))
    assert PASSWORD not in str(request(env, 'restore', password=PASSWORD, snapshot='', expected=422))
    check = request(env, 'health')
    assert check['checked'] and not check['history'] and not check['revision']
    assert request(env)['revision'] == ''
    assert not env.ai.list(cv.CONTACT_MEMORY)


def test_store_is_sealed_owner_bound_and_key_rotation_is_atomic(env):
    from wechat_decrypt_tool.routers.app_lock import get_app_lock_status
    assert get_app_lock_status()['memory_retained'] is False
    saved = request(env, 'add', entry=ENTRY)
    assert get_app_lock_status()['memory_retained'] is True
    assert saved['items'][0]['text'] == SECRET
    assert request(env, scope=SCOPE | dict(username=SECOND))['items'] == []
    request(env, 'clear', expected=409)
    before = env.ai.list(cv.CONTACT_MEMORY)[0]
    assert before['payload']['kid'] == FIRST_ID and SECRET not in str(before)
    assert PEER not in str(before)
    with pytest.raises(cv.CredentialVaultMigrationError) as error:
        env.vault.migrate_vault(**UNSEAL)
    assert error.value.code == 'APP_LOCK_MEMORY_RETAINED'
    assert env.vault.get_status()['enabled'] and request(env)['revision'] == saved['revision']

    def fail(point):
        if point == 'ai_profiles':
            raise RuntimeError('stop before committing the new key')

    with pytest.raises(cv.CredentialVaultMigrationError):
        env.vault.migrate_vault(**ROTATE, _fault_hook=fail)
    env.vault.unlock_session(FIRST, FIRST_ID)
    assert env.ai.list(cv.CONTACT_MEMORY)[0] == before
    env.vault.migrate_vault(**ROTATE)
    after = env.ai.list(cv.CONTACT_MEMORY)[0]
    assert after['payload']['kid'] == NEXT_ID and after != before
    env.vault.lock_session()
    assert 'memory_retained' not in get_app_lock_status()
    with pytest.raises(cv.CredentialVaultInvalidKeyError):
        env.vault.unlock_session(FIRST, FIRST_ID)
    env.vault.unlock_session(SECOND_KEY, NEXT_ID)
    assert request(env)['items'] == saved['items']
    for path in env.ai.root.rglob('*'):
        if path.is_file():
            assert SECRET.encode() not in path.read_bytes()
    request(env, 'clear', saved['revision'])
    assert get_app_lock_status()['memory_retained'] is False
    assert not env.ai.list(cv.CONTACT_MEMORY)
    env.vault.migrate_vault(mode='unseal', current_key_b64=SECOND_KEY, current_key_id=NEXT_ID)
    assert not env.vault.get_status()['enabled']


def test_vector_collisions_and_punctuation_alone_cannot_disclose_facts(env):
    data = request(env)
    for label, text in [('饮茶习惯', '只喝乌龙茶，不加糖。'), ('居住地', '北京'), ('职业', '小学教师'),
                        ('生日', '12月12日'), ('爱好', '摄影、花艺、修理单车。'), ('工作地点', '上海软件园')]:
        data = request(env, 'add', data['revision'], entry=dict(category='fact', label=label, text=text))
    for query, expected in [('喝什么茶？', ['饮茶习惯']), ('乌龙茶', ['饮茶习惯']), ('工作地点在哪里？', ['工作地点']),
                            ('晚上聊吗？', []), ('（ ）！', []), ('程序代码测试', []), ('转账完成了吗？', [])]:
        views = request(env, 'search', data['revision'], query=query)['hits']
        assert [v['label'] for v in views] == expected, query


def test_extraction_skips_questions_ambiguous_verbs_and_quoted_or_multiple_statements():
    for text in ('我住院了', '我叫了外卖', '我叫你回来', '我住在哪里', '我的工作是什么',
                 '我是你的朋友吗  ', '我喜欢"明天去"', '我住在杭州。我叫小林。'):
        assert records.candidate(text) is None, text
    assert records.candidate('我目前住在杭州。').text == '杭州'
    assert records.candidate('我叫小林').text == '小林'


def test_evidence_review_edit_index_and_rejected_sources_do_not_resurface(env):
    incoming(env, '我住在上海', '我喜欢喝乌龙茶', '我是你的同学', '我答应下周还书', '我昨天去了西湖', '我喜欢你吗？')
    data = request(env, 'extract')
    assert data['added'] == 5 and not data['automatic'] and not data['observe']
    assert {i['category'] for i in data['items']} == {'fact', 'preference', 'relationship', 'commitment', 'timeline'}
    assert all(i['status'] == 'pending' and i['source'] and i['quote'] for i in data['items'])
    assert not request(env, 'search', data['revision'], query='乌龙茶')['hits']
    tea = next(i for i in data['items'] if i['category'] == 'preference')
    data = request(env, 'edit', data['revision'], id=tea['id'], entry=dict(category='preference', label='茶', text='乌龙茶，少冰'))
    assert all(i['status'] == 'pending' for i in data['items'])
    data = request(env, 'approve', data['revision'], id=tea['id'])
    hit = request(env, 'search', data['revision'], query='乌龙茶')['hits'][0]
    assert hit['text'] == '乌龙茶，少冰' and hit['id'] == tea['id']
    assert 'quote' not in hit
    data = request(env, 'reject', data['revision'], id=tea['id'])
    assert not request(env, 'search', data['revision'], query='乌龙茶')['hits']
    assert not request(env, 'extract', data['revision'])['added']
    request(env, 'approve', data['revision'], id=tea['id'], expected=422)
    remote = TestClient(app, base_url='http://127.0.0.1', client=('192.0.2.2', 8000))
    assert remote.post(URL, json=SCOPE | dict(revision='', command={'action': 'state'})).status_code == 403


def test_periodic_extraction_is_per_contact_opt_in_and_skips_locked_profile(env):
    data = request(env, 'configure', observe=True, automatic=False)
    incoming(env, '我喜欢喝咖啡')
    env.vault.lock_session()
    memory.maintain(env.ai)
    env.vault.unlock_session(FIRST, FIRST_ID)
    assert request(env)['revision'] == data['revision']
    memory.maintain(env.ai)
    data = request(env)
    assert data['items'][0]['status'] == 'pending' and data['checked']
    request(env, 'configure', data['revision'], observe=True, automatic=True)
    incoming(env, '我住在苏州')
    memory.maintain(env.ai)
    data = request(env)
    assert len(data['items']) == 2
    assert {i['text']: i['status'] for i in data['items']} == {'苏州': 'active', '我喜欢喝咖啡': 'pending'}
    assert not request(env, scope=SCOPE | dict(username=SECOND))['items']
    env.ai.purge_account(ACCOUNT)
    assert not env.ai.list(cv.CONTACT_MEMORY)


def tamper_index(env, alter):
    image, epoch, previous = store.load(env.ai, reply_style.StyleScope(**SCOPE))
    with store.database(image.database) as db:
        alter(db)
        image.database = store.serialize(db)
    store.save(env.ai, image, epoch, previous, lambda: None)
    return image.revision


def test_conflicts_expiry_orphans_corrupt_vectors_repair_and_rollback(env):
    a = request(env, 'add', entry=ENTRY)
    b = request(env, 'add', a['revision'], entry=ENTRY | dict(text='哈尔滨'))
    c = request(env, 'add', b['revision'], entry=dict(category='commitment', label='还书', text='周五', due_at=1200))
    assert c['health']['expired'] == [3] and c['health']['conflicts'] == [1, 2]
    assert not request(env, 'search', c['revision'], query='居住地')['hits']

    def broken(db):
        db.execute('DELETE FROM vectors WHERE rowid IN (1, 2)')
        for index in [2, 999]:
            db.execute('INSERT INTO vectors(rowid,embedding) VALUES(?,?)', (index, records.vector('incorrect')))

    revision = tamper_index(env, broken)
    request(env, 'search', revision, query='居住地', expected=422)
    report = request(env, 'health', revision)
    assert report['health']['invalid'] == [1, 2] and report['health']['orphaned'] == [999]
    fixed = request(env, 'repair', report['revision'])
    assert not any(fixed['health'].values()) and fixed['can_rollback']
    assert [i['status'] for i in fixed['items']] == ['pending', 'pending', 'expired']
    old = request(env, 'rollback', fixed['revision'])
    assert old['health'] == report['health']
    revision = tamper_index(env, lambda db: db.execute('DROP TABLE vectors'))
    assert request(env)['health']['damaged']
    assert not any(request(env, 'repair', revision)['health'].values())


def test_manual_snapshot_export_and_restore_remain_encrypted_and_bound_after_rotation(env):
    first = request(env, 'add', entry=ENTRY)
    snap = request(env, 'snapshot', first['revision'])
    edited = request(env, 'edit', snap['revision'], id=1, entry=ENTRY | dict(text='成都'))
    old = request(env, 'rollback', edited['revision'])
    assert old['items'] == first['items']
    blob = request(env, 'export', old['revision'], password=PASSWORD)['snapshot']
    assert SECRET not in blob and PEER not in blob and PASSWORD not in blob
    request(env, 'clear', old['revision'])
    env.vault.migrate_vault(**ROTATE)
    for password, scope, document in [(PASSWORD + 'wrong', SCOPE, blob), (PASSWORD, SCOPE | dict(username=SECOND), blob),
                                      (PASSWORD, SCOPE, blob[:-8])]:
        request(env, 'restore', scope=scope, password=password, snapshot=document, expected=422)
    assert not env.ai.list(cv.CONTACT_MEMORY)
    restored = request(env, 'restore', password=PASSWORD, snapshot=blob)
    assert restored['items'] == first['items'] and not any(restored['health'].values())
    assert request(env, 'search', restored['revision'], query=SECRET)['hits'][0]['text'] == SECRET


def test_stale_commit_and_lock_epoch_cannot_overwrite_newer_memory(env):
    first = request(env, 'add', entry=ENTRY)
    image, epoch, previous = store.load(env.ai, reply_style.StyleScope(**SCOPE))
    second = request(env, 'add', first['revision'], entry=ENTRY | dict(label='另一条'))
    with pytest.raises(reply_style.StyleConflict):
        store.save(env.ai, image, epoch, previous, lambda: None)
    env.vault.lock_session()
    env.vault.unlock_session(FIRST, FIRST_ID)
    with pytest.raises(cv.CredentialVaultLockedError):
        store.save(env.ai, image, epoch, previous, lambda: None, clear=True)
    assert request(env)['revision'] == second['revision']


def test_plaintext_or_tampered_body_does_not_appear_empty(env):
    saved = request(env, 'add', entry=ENTRY)
    for broken in [dict(payload=SECRET), dict(payload={'sealed': 1})]:
        with env.ai.connection() as db:
            db.execute("UPDATE records SET body=? WHERE kind=?", (json.dumps(broken), cv.CONTACT_MEMORY))
        response = request(env, expected=409)
        assert SECRET not in str(response)
        request(env, 'clear', saved['revision'], expected=409)
        assert env.ai.list(cv.CONTACT_MEMORY) == [broken]


def test_cloud_preview_requires_consent_and_preserves_private_memory(env):
    from test_reply_context import BODY, Models, PREVIEW, consent, recipient
    models = env.service.models = Models(env.ai, base='https://example.invalid/v1')
    request(env, 'add', entry=ENTRY)
    assert env.client.post(PREVIEW, json=BODY).is_success
    assert SECRET not in models.calls[0][1]
    body = BODY | dict(use_memory=True, question='居住地在哪里？')
    env.ai.delete('model_consent', env.ai.list('model_consent')[0]['id'])
    assert env.client.post(PREVIEW, json=body).status_code == 422
    assert len(models.calls) == 1
    writer = models.resolve('writer')
    consent(env.ai, ACCOUNT, 'preview', writer, recipient(writer))
    response = env.client.post(PREVIEW, json=body)
    assert response.is_success and SECRET not in response.text
    assert json.loads(models.calls[-1][1])['memory'][0]['text'] == SECRET
    assert SECRET.encode() not in env.ai.path.read_bytes()


def test_private_model_uses_only_the_selected_socket_without_redirects_or_environment_proxies(env, monkeypatch):
    from test_chat_minutes import _completion, _loopback, _profile
    from test_reply_context import BODY, PREVIEW
    from wechat_decrypt_tool.ai.providers import ModelService
    env.service.models = ModelService(env.ai)
    request(env, 'add', entry=ENTRY)
    body = BODY | dict(use_memory=True, question='居住地在哪里？')
    with _loopback(lambda data: _completion(data, {'body': '不应收到内容'})) as other:
        for name in ('HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY', 'OPENAI_PROXY'):
            monkeypatch.setenv(name, other[0].removesuffix('/v1'))
        monkeypatch.setenv('NO_PROXY', '')
        def redirect(data):
            return 307, {'Location': other[0] + '/chat/completions'}, {}
        with _loopback(redirect) as model:
            env.ai.put('profile', _profile(model[0], revision=2, id='writer',
                       model_overrides={'structured_output': True, 'context_window': 8192, 'max_output_tokens': 512}), id='writer')
            from wechat_decrypt_tool.ai.model_access import consent
            consent(env.ai, ACCOUNT, 'preview', env.ai.get('profile', 'writer'), model[0])
            response = env.client.post(PREVIEW, json=body)
        assert response.status_code == 422 and SECRET not in response.text
        assert len(model[1]) == 1 and SECRET in str(model[1][0][2])
        assert not other[1]
        assert SECRET not in str(env.ai.list('usage'))
