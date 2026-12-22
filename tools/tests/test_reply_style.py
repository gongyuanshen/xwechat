"""Local D1 API against synthetic message shards and a disposable AI store."""
from contextlib import closing
from hashlib import md5
import json
import sqlite3
from types import SimpleNamespace

from fastapi.testclient import TestClient
import pytest

from test_chat_export_formats import ACCOUNT, BASE, PEER, ROOM, SECOND, SID, rig
from wechat_decrypt_tool.anti_revoke import get_anti_revoke_db_path, init_anti_revoke_db
from wechat_decrypt_tool.ai import reply_style
from wechat_decrypt_tool.ai.insights import InsightService
from wechat_decrypt_tool.ai.storage import AIStore
from wechat_decrypt_tool.api import app
from wechat_decrypt_tool.routers.ai_insights import get_insight_service


URL = '/api/ai/insights/reply-style'
SCOPE = dict(account=ACCOUNT, owner=ACCOUNT, username=PEER, snapshotGeneration='legacy')
PREFS = dict(relationship='同事', tone='自然，尽量简短', phrasing='少用感叹号', address='小林', avoid='不提全名')
TABLE = 'Msg_' + md5(PEER.encode()).hexdigest()
ROOM_TABLE = 'Msg_' + md5(ROOM.encode()).hexdigest()


@pytest.fixture
def api(rig, tmp_path):
    store = AIStore(tmp_path / 'ai')
    service = InsightService(SimpleNamespace(store=store, models=None))
    app.dependency_overrides[get_insight_service] = lambda: service
    try:
        yield TestClient(app, base_url='http://127.0.0.1', client=('127.0.0.1', 8123)), store
    finally:
        del app.dependency_overrides[get_insight_service]


def test_personal_style_counts_only_outgoing_text_without_persisting_samples(api, rig):
    client, store = api
    with closing(sqlite3.connect(rig[0] / 'message_0.db')) as db, db:
        db.executemany(f'INSERT INTO {TABLE} VALUES (?,?,?,?,?,?,?,NULL)', [
            (11, SID+11, 1, 11, 1, BASE+11, '好的！'),
            (12, SID+12, 1, 12, 1, BASE+12, '好的！'),
            (13, SID+13, 1, 13, 1, BASE+13, '收到\n[微笑]'),
            (14, SID+14, 1, 14, 1, BASE+14, '🙂'),
            (15, SID+15, 1, 15, 2, BASE+15, '别人的原话'),
            (16, SID+16, 1, 16, 2, BASE+16, '别人的原话'),
            (17, SID+17, 10000, 17, 1, BASE+17, '系统提示'),
        ])
    response = client.post(URL, json=SCOPE)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data['version'] == 0 and not any(data['preferences'].values())
    stats = data['stats']
    assert stats['samples'] == 6 and stats['multiline'] == 1 and stats['with_emoji'] == 2
    assert stats['phrases'] == [['好的！', 2]] and ['！', 2] in stats['punctuation']
    assert '别人的原话' not in response.text and '收到' not in response.text
    with store.connection() as db:
        assert db.execute('SELECT count(*) FROM records').fetchone()[0] == 0


def test_sample_window_is_bounded_and_no_owner_text_is_distinct_from_read_failure(api, rig):
    client, _ = api
    stats = client.post(URL, json=SCOPE | dict(username=SECOND)).json()['stats']
    assert stats['samples'] == 0 and stats['average_length'] is None
    with closing(sqlite3.connect(rig[0] / 'message_0.db')) as db, db:
        db.executemany(f'INSERT INTO {TABLE} VALUES (?,?,1,?,1,?,?,NULL)', [
            (i, SID+i, i, BASE+i, '新消息') for i in range(100, 301)
        ])
    stats = client.post(URL, json=SCOPE).json()['stats']
    assert stats['samples'] == 200 and stats['average_length'] == 3 and stats['has_more']
    with closing(sqlite3.connect(rig[0] / 'message_0.db')) as db, db:
        db.execute('DELETE FROM Name2Id WHERE user_name=?', (ACCOUNT,))
    assert client.post(URL, json=SCOPE).status_code == 409


def test_preferences_require_exact_owner_and_version_and_survive_reopen(api, rig):
    client, store = api
    body = SCOPE | dict(version=0, preferences=PREFS)
    result = client.put(URL, json=body)
    assert result.status_code == 200, result.text
    assert result.json()['version'] == 1
    assert client.put(URL, json=body).status_code == 409
    assert not any(client.post(URL, json=SCOPE | dict(username=SECOND)).json()['preferences'].values())
    assert client.post(URL, json=SCOPE).json()['preferences'] == PREFS
    reopened = AIStore(store.root)
    records = reopened.list('reply_style', account=ACCOUNT)
    assert len(records) == 1 and records[0]['preferences'] == PREFS and 'stats' not in records[0]
    assert not reopened.list('auto_reply_config')
    store.purge_account(ACCOUNT)
    assert client.put(URL, json=body).status_code == 409
    assert not reopened.list('reply_style')


def test_corrupt_preferences_are_neither_empty_nor_overwritten(api):
    client, store = api
    body = SCOPE | dict(version=0, preferences=PREFS)
    assert client.put(URL, json=body).status_code == 200
    with store.connection() as db:
        db.execute("UPDATE records SET body=json_remove(body, '$.preferences.tone') WHERE kind='reply_style'")
    response = client.post(URL, json=SCOPE)
    assert response.status_code == 500 and PREFS['address'] not in response.text
    assert client.put(URL, json=body | dict(version=1)).status_code == 500


def test_replaced_account_identity_cannot_reuse_the_same_directory_preferences(api, rig):
    client, _ = api
    body = SCOPE | dict(version=0, preferences=PREFS)
    assert client.put(URL, json=body).status_code == 200
    (rig[0] / 'account.json').write_text(json.dumps({'username': SECOND}), encoding='utf-8')
    assert client.post(URL, json=SCOPE).status_code == 409
    assert client.post(URL, json=SCOPE | dict(owner=SECOND)).status_code == 409
    assert client.put(URL, json=body | dict(version=1)).status_code == 409
    assert client.put(URL, json=body | dict(owner=SECOND, version=1)).status_code == 409


def test_cancelled_edit_rolls_back_even_after_opening_the_write_transaction(api):
    _, store = api
    def cancelled():
        raise InterruptedError('cancelled')
    with pytest.raises(InterruptedError):
        reply_style.preferences(store, reply_style.StyleEdit(**SCOPE, version=0, preferences=PREFS), cancelled)
    assert not store.list('reply_style')


def test_withdrawn_owner_text_and_archive_only_rows_are_not_samples(api, rig):
    client, _ = api
    archive = get_anti_revoke_db_path(rig[0])
    init_anti_revoke_db(archive)
    with closing(sqlite3.connect(archive)) as db, db:
        for local_id, server_id in [(4, SID + 2), (18, SID + 18)]:
            db.execute('INSERT INTO revoked_messages(account,username,server_id,local_id,create_time,revoke_time,'
                       'is_revoked,sort_seq,sender_username,is_sent,local_type,content) VALUES (?,?,?,?,?,?,1,4,?,1,1,?)',
                       (ACCOUNT, PEER, str(server_id), local_id, BASE + 3, BASE + 5, ACCOUNT, '撤回原文'))
    stats = client.post(URL, json=SCOPE).json()['stats']
    assert stats['samples'] == 1 and stats['phrases'] == []


@pytest.fixture
def shared(rig):
    with closing(sqlite3.connect(rig[0] / 'contact.db')) as db, db:
        db.execute('CREATE TABLE chat_room (id INTEGER PRIMARY KEY, username TEXT UNIQUE)')
        db.execute('CREATE TABLE name2id (username TEXT)')
        db.execute('CREATE TABLE chatroom_member (room_id INTEGER, member_id INTEGER)')
        db.execute('INSERT INTO chat_room VALUES (1, ?)', (ROOM,))
        db.executemany('INSERT INTO name2id VALUES (?)', [(ACCOUNT,), (PEER,), (SECOND,)])
        db.execute('INSERT INTO chatroom_member VALUES (1, 1), (1, 2)')
    with closing(sqlite3.connect(rig[0] / 'message_0.db')) as db, db:
        db.execute(f'INSERT INTO {ROOM_TABLE} VALUES (4, ?, 1, 4, 2, ?, ?, NULL)',
                   (SID + 14, BASE + 4, '长' * 200))
        db.execute(f'INSERT INTO {ROOM_TABLE} VALUES (5, ?, 1, 5, 3, ?, ?, NULL)',
                   (SID + 15, BASE + 5, f'<msg><fromusername>{PEER}</fromusername>Not the peer</msg>'))


def test_explicit_common_group_only_returns_peer_text_not_other_members_or_my_words(api, rig, shared):
    client, store = api
    url = URL + '/context'
    response = client.post(url, json=SCOPE | dict(group=ROOM))
    assert response.status_code == 200, response.text
    items = response.json()['messages']
    assert len(items) == 2 and items[0]['truncated'] and len(items[0]['text']) == 120
    assert items[1]['text'] == 'group peer' and not items[1]['truncated']
    assert 'group self' not in response.text and 'group other' not in response.text
    assert client.post(url, json=SCOPE | dict(group='other@chatroom')).status_code == 403
    assert client.post(url, json=SCOPE | dict(group=ROOM, username=SECOND)).status_code == 403
    assert not store.list('reply_style')
    # The directory name still belongs to the shared group, but the actual owner does not.
    (rig[0] / 'account.json').write_text(json.dumps({'username': SECOND}), encoding='utf-8')
    assert client.post(url, json=SCOPE | dict(group=ROOM, owner=SECOND)).status_code == 403
    (rig[0] / 'account.json').write_text(json.dumps({'username': ACCOUNT}), encoding='utf-8')
    store.purge_account(ACCOUNT)
    assert client.post(url, json=SCOPE | dict(group=ROOM)).status_code == 409


def test_local_only_strict_inputs_and_snapshot_binding(api, rig):
    client, _ = api
    remote = TestClient(app, base_url='http://127.0.0.1', client=('192.0.2.7', 8212))
    write = SCOPE | dict(version=0, preferences=PREFS)
    for path, method, body in [(URL, 'POST', SCOPE), (URL, 'PUT', write),
                               (URL + '/context', 'POST', SCOPE | dict(group=ROOM))]:
        assert remote.request(method, path, json=body).status_code == 403
        assert client.request(method, path, json=body | dict(snapshotGeneration='generation-'+'a'*32)).status_code == 409
        assert client.request(method, path, json=body | dict(account=' ')).status_code == 422
    assert client.post(URL, json=SCOPE | dict(username=ROOM)).status_code == 422
    with closing(sqlite3.connect(rig[0] / 'message_0.db')) as db, db:
        own_table = 'Msg_' + md5(ACCOUNT.encode()).hexdigest()
        db.execute(f'CREATE TABLE {own_table} AS SELECT * FROM {TABLE} WHERE real_sender_id = 1')
    assert client.post(URL, json=SCOPE | dict(username=ACCOUNT)).status_code == 422
    assert client.post(URL, json=SCOPE | dict(group=ROOM)).status_code == 422
    assert client.put(URL, json=write | dict(preferences=PREFS | dict(tone='a' * 121))).status_code == 422
    assert client.put(URL, json=write | dict(version=True)).status_code == 422


# ---------------------------------------------------------------------------
# Item 34 (从指定会话提炼并试用个人表达风格) & Item 35 (盲测本人历史回复与模型试写)
# ---------------------------------------------------------------------------

THIRD = 'wxid_export_private_third'
THIRD_TABLE = 'Msg_' + md5(THIRD.encode()).hexdigest()
SECOND_TABLE = 'Msg_' + md5(SECOND.encode()).hexdigest()
PROFILE_REF = dict(id='style-writer', revision=2)


class _StyleModels:
    """Minimal ModelService-compatible double enforcing model_access consent and recording calls/usage."""

    def __init__(self, store, *, grant_consent=True):
        from wechat_decrypt_tool.ai.model_access import consent, recipient
        from wechat_decrypt_tool.ai.providers import ModelService

        self._inner = ModelService(store)
        self.store = store
        self.calls = []
        self.handler = None
        profile = store.put(
            'profile',
            dict(
                name='StyleWriter', model='style-model', provider='custom', protocol='openai',
                revision=2, base_url='http://127.0.0.1:8000/v1', api_key='',
                vision=False, context_window=16384,
            ),
            id=PROFILE_REF['id'],
        )
        if grant_consent:
            consent(store, ACCOUNT, 'preview', profile, recipient(profile))

    def resolve(self, name, vision=False):
        return self._inner.resolve(name, vision=vision) | dict(
            input_budget=16_384, model_metadata={'limit': {'output': 512}}
        )

    def resolve_turn(self, *args, **kwargs):
        return self._inner.resolve_turn(*args, **kwargs) | dict(
            input_budget=16_384, model_metadata={'limit': {'output': 512}}
        )

    async def invoke(self, profile, prompt, schema=None, images=None, account='', *, system_prompt=None, checkpoint=None):
        from wechat_decrypt_tool.ai.model_access import check

        check(self.store, profile, account)
        if checkpoint:
            checkpoint()
        call_index = len(self.calls)
        self.calls.append(dict(
            index=call_index, profile_id=profile['id'], prompt=prompt,
            system_prompt=system_prompt, schema=schema.__name__ if schema else None,
            account=account, images=images,
        ))
        self.store.put('usage', dict(
            account=account, profile_id=profile['id'], model=profile['model'],
            feature=profile.get('route', {}).get('feature', 'preview'), status='success',
        ), account=account)
        if self.handler is not None:
            return await self.handler(call_index, profile, prompt, schema, system_prompt)
        if schema and schema.__name__ == 'StyleCandidateOutput':
            return dict(
                address='哥们', tone='口语简短，直接回复',
                phrasing='常说“收到”“好的没问题”', avoid='避免官腔敬语', relationship='同事',
            )
        return dict(body='好呀，我这边没问题！')


@pytest.fixture
def style_env(rig, tmp_path, monkeypatch):
    import base64
    import os
    from wechat_decrypt_tool import credential_vault as cv

    vault = cv.CredentialVaultRuntime()
    monkeypatch.setattr(cv, '_VAULT_RUNTIME', vault)
    key_b64 = base64.b64encode(os.urandom(32)).decode()
    vault.migrate_vault(mode='seal', new_key_b64=key_b64, new_key_id='style-vault-key')

    store = AIStore()
    models = _StyleModels(store, grant_consent=True)
    service = InsightService(SimpleNamespace(store=store, models=models))
    app.dependency_overrides[get_insight_service] = lambda: service
    try:
        client = TestClient(app, base_url='http://127.0.0.1', client=('127.0.0.1', 8124))
        yield SimpleNamespace(client=client, store=store, models=models, root=rig[0], vault=vault, service=service)
    finally:
        vault.lock_session()
        del app.dependency_overrides[get_insight_service]


def _seed_third_session(root, texts):
    with closing(sqlite3.connect(root / 'session.db')) as db, db:
        db.execute('INSERT OR REPLACE INTO SessionTable VALUES (?, 0, ?, ?)', (THIRD, BASE + 50, BASE + 50))
    with closing(sqlite3.connect(root / 'contact.db')) as db, db:
        db.execute('INSERT OR REPLACE INTO contact VALUES (?, "", "Fixture Third", "", "", "")', (THIRD,))
    with closing(sqlite3.connect(root / 'message_0.db')) as db, db:
        db.execute('INSERT INTO Name2Id VALUES (?)', (THIRD,))
        third_rowid = db.execute('SELECT rowid FROM Name2Id WHERE user_name=?', (THIRD,)).fetchone()[0]
        db.execute(
            f'CREATE TABLE IF NOT EXISTS {THIRD_TABLE}(local_id INTEGER, server_id INTEGER, local_type INTEGER, '
            'sort_seq INTEGER, real_sender_id INTEGER, create_time INTEGER, message_content TEXT, compress_content BLOB)'
        )
        rows = [
            (i, SID + 500 + i, 1, i, 1 if is_owner else third_rowid, BASE + 10 + i, text, None)
            for i, (is_owner, text) in enumerate(texts, 1)
        ]
        db.executemany(f'INSERT INTO {THIRD_TABLE} VALUES (?,?,?,?,?,?,?,?)', rows)


def test_item34_selected_sessions_exclude_third_session_and_non_owner_plain_texts(style_env):
    env = style_env
    # Add eligible owner texts + excluded messages (quote, forwarded chatHistory, blank, peer, revoked) in PEER and SECOND.
    with closing(sqlite3.connect(env.root / 'message_0.db')) as db, db:
        db.executemany(f'INSERT INTO {TABLE} VALUES (?,?,?,?,?,?,?,NULL)', [
            (21, SID + 21, 1, 21, 1, BASE + 21, '收到啦，马上处理'),
            (22, SID + 22, 1, 22, 1, BASE + 22, '   '),  # blank text -> excluded
            (23, SID + 23, 244813135921, 23, 1, BASE + 23, '<msg><appmsg><type>57</type><title>引用回复不应进入样本</title></appmsg></msg>'),
            (24, SID + 24, 49, 24, 1, BASE + 24, '<msg><appmsg><type>19</type><title>转发聊天记录不应进入样本</title></appmsg></msg>'),
            (25, SID + 25, 1, 25, 2, BASE + 25, '对方独有短语PEER_ONLY_DO_NOT_SAMPLE'),
        ])
        db.executemany(f'INSERT INTO {SECOND_TABLE} VALUES (?,?,?,?,?,?,?,NULL)', [
            (11, SID + 211, 1, 11, 1, BASE + 25, '好的没问题，待会发你'),
            (12, SID + 212, 1, 12, 3, BASE + 26, '第二联系人对方发言'),
        ])
    _seed_third_session(env.root, [
        (True, 'THIRD_SESSION_EXCLUSIVE_MARKER 绝对不能进入样本'),
        (True, 'THIRD_SESSION_SECOND_UNIQUE_PHRASE'),
    ])

    # 1. Preview eligible owner count for [PEER, SECOND] only (0 model calls).
    prev_resp = env.client.post(
        URL + '/extract/preview',
        json=SCOPE | dict(sessions=[PEER, SECOND], start_time=BASE, end_time=BASE + 100, relationship='同事'),
    )
    assert prev_resp.status_code == 200, prev_resp.text
    prev = prev_resp.json()
    assert len(env.models.calls) == 0
    # PEER has 2 original owner texts (local_id 3, 4) + 1 new owner text (local_id 21) = 3; SECOND has 1 owner text = 1 => total 4.
    assert prev['total_samples'] == 4
    per_session = {row['session']: row for row in prev['per_session']}
    assert per_session[PEER]['eligible_count'] == 3
    assert per_session[SECOND]['eligible_count'] == 1
    assert 'THIRD_SESSION_EXCLUSIVE_MARKER' not in prev_resp.text
    assert 'PEER_ONLY_DO_NOT_SAMPLE' not in prev_resp.text

    # 2. Extract style from [PEER, SECOND]; verify 3rd session unique phrase is completely absent from prompts & store.
    ext_resp = env.client.post(
        URL + '/extract',
        json=SCOPE | dict(
            sessions=[PEER, SECOND], start_time=BASE, end_time=BASE + 100,
            relationship='同事', mode='start', profile=PROFILE_REF,
        ),
    )
    assert ext_resp.status_code == 200, ext_resp.text
    ext = ext_resp.json()
    assert ext['status'] == 'completed' and ext['processed_samples'] == 4
    assert ext['candidate']['relationship'] == '同事'
    assert ext['candidate']['address'] == '哥们'
    assert env.store.list('usage', account=ACCOUNT)
    all_prompts = '\n'.join(call['prompt'] for call in env.models.calls)
    for forbidden in (
        'THIRD_SESSION_EXCLUSIVE_MARKER',
        'THIRD_SESSION_SECOND_UNIQUE_PHRASE',
        'PEER_ONLY_DO_NOT_SAMPLE',
        '引用回复不应进入样本',
        '转发聊天记录不应进入样本',
    ):
        assert forbidden not in all_prompts
        assert forbidden not in ext_resp.text
    assert '收到啦，马上处理' in all_prompts and '好的没问题，待会发你' in all_prompts

    # 3. Model permission check: without consent, extraction refuses before invoking model.
    env.store.delete('model_consent', env.store.list('model_consent', account=ACCOUNT)[0]['id'])
    before_calls = len(env.models.calls)
    denied = env.client.post(
        URL + '/extract',
        json=SCOPE | dict(sessions=[PEER], relationship='同事', mode='start', profile=PROFILE_REF),
    )
    assert denied.status_code == 422
    assert len(env.models.calls) == before_calls


def test_item34_interruption_resume_zero_duplicate_and_revoked_eviction_on_update(style_env):
    from wechat_decrypt_tool.ai.providers import ProviderFailure

    env = style_env
    with closing(sqlite3.connect(env.root / 'message_0.db')) as db, db:
        db.execute(f'INSERT INTO {TABLE} VALUES (31, ?, 1, 31, 1, ?, ?, NULL)',
                   (SID + 31, BASE + 31, 'UNIQUE_REVOKED_PHRASE_X'))
        db.execute(f'INSERT INTO {SECOND_TABLE} VALUES (21, ?, 1, 21, 1, ?, ?, NULL)',
                   (SID + 221, BASE + 32, 'SECOND_SESSION_OWNER_TEXT_Y'))

    # Fail on the 2nd model call (session SECOND) after session PEER completes and persists progress.
    fail_once = {'triggered': False}

    async def flaky(call_index, profile, prompt, schema, system_prompt):
        if call_index == 1 and not fail_once['triggered']:
            fail_once['triggered'] = True
            raise ProviderFailure('simulated interruption mid-extraction')
        return dict(
            address='小伙伴', tone='简短明快',
            phrasing='常用“收到”', avoid='少用书面长句', relationship='同事',
        )

    env.models.handler = flaky

    first = env.client.post(
        URL + '/extract',
        json=SCOPE | dict(sessions=[PEER, SECOND], relationship='同事', mode='start', profile=PROFILE_REF),
    )
    assert first.status_code == 422 and 'simulated interruption' in first.text

    # Inspect saved progress in AIStore via state endpoint.
    state = env.client.post(URL + '/extract/state', json=SCOPE).json()['extraction']
    assert state is not None
    assert state['status'] == 'interrupted' and state['can_resume'] is True
    assert state['processed_samples'] == 3  # PEER's 3 owner texts already persisted
    extraction_id = state['extraction_id']

    # Resume: PEER must NOT be re-sampled! Only SECOND batch + final merge run.
    calls_before_resume = len(env.models.calls)
    resumed = env.client.post(
        URL + '/extract',
        json=SCOPE | dict(
            sessions=[PEER, SECOND], relationship='同事', mode='resume',
            extraction_id=extraction_id, profile=PROFILE_REF,
        ),
    )
    assert resumed.status_code == 200, resumed.text
    resumed_data = resumed.json()
    assert resumed_data['status'] == 'completed' and resumed_data['processed_samples'] == 4
    resume_calls = env.models.calls[calls_before_resume:]
    # First resume call is SECOND's batch; PEER's unique text must NOT appear in any resume call!
    assert any('SECOND_SESSION_OWNER_TEXT_Y' in c['prompt'] for c in resume_calls)
    assert all('UNIQUE_REVOKED_PHRASE_X' not in c['prompt'] for c in resume_calls)

    # Now revoke local_id=31 (SID+31, 'UNIQUE_REVOKED_PHRASE_X') and add one new owner message to PEER.
    archive = get_anti_revoke_db_path(env.root)
    init_anti_revoke_db(archive)
    with closing(sqlite3.connect(archive)) as db, db:
        db.execute(
            'INSERT INTO revoked_messages(account,username,server_id,local_id,create_time,revoke_time,'
            'is_revoked,sort_seq,sender_username,is_sent,local_type,content) VALUES (?,?,?,?,?,?,1,31,?,1,1,?)',
            (ACCOUNT, PEER, str(SID + 31), 31, BASE + 31, BASE + 40, ACCOUNT, 'UNIQUE_REVOKED_PHRASE_X'),
        )
    with closing(sqlite3.connect(env.root / 'message_0.db')) as db, db:
        db.execute(f'INSERT INTO {TABLE} VALUES (32, ?, 1, 32, 1, ?, ?, NULL)',
                   (SID + 32, BASE + 45, 'NEW_INCREMENTAL_OWNER_PHRASE_Z'))

    calls_before_update = len(env.models.calls)
    updated = env.client.post(
        URL + '/extract',
        json=SCOPE | dict(
            sessions=[PEER, SECOND], relationship='同事', mode='update',
            extraction_id=extraction_id, profile=PROFILE_REF,
        ),
    )
    assert updated.status_code == 200, updated.text
    upd = updated.json()
    assert upd['newly_evicted'] == 1 and upd['evicted_samples'] == 1
    assert upd['processed_samples'] == 4  # 3 original PEER - 1 revoked + 1 new + 1 SECOND = 4
    update_calls = env.models.calls[calls_before_update:]
    update_prompts = '\n'.join(c['prompt'] for c in update_calls)
    assert 'UNIQUE_REVOKED_PHRASE_X' not in update_prompts
    assert 'NEW_INCREMENTAL_OWNER_PHRASE_Z' in update_prompts
    # Untouched session SECOND was NOT re-sampled!
    assert 'SECOND_SESSION_OWNER_TEXT_Y' not in update_prompts
    saved_record = env.store.get('reply_style_extract', extraction_id)
    assert f's:{SID + 31}' not in saved_record['progress'][PEER]['samples']
    assert f's:{SID + 32}' in saved_record['progress'][PEER]['samples']


def test_item34_side_by_side_preview_adopt_and_rollback_restore_exact_prior_preferences(style_env):
    env = style_env
    # Save initial preferences (v1).
    save_v1 = env.client.put(URL, json=SCOPE | dict(version=0, preferences=PREFS))
    assert save_v1.status_code == 200 and save_v1.json()['version'] == 1

    candidate = dict(
        relationship='同事', tone='轻松口语，简短直接',
        phrasing='常用“收到”“没问题”', address='老林', avoid='不用敬称',
    )

    async def distinct_drafts(call_index, profile, prompt, schema, system_prompt):
        sent = json.loads(prompt)
        addr = sent['writing']['preferences']['address']
        return dict(body=f'{addr}，明天下午两点可以。')

    env.models.handler = distinct_drafts

    # 1. Side-by-side compare preview: 0 WeChat sends, no auto_reply, saved preferences unchanged!
    cmp_resp = env.client.post(
        URL + '/compare-preview',
        json=SCOPE | dict(
            version=1, profile=PROFILE_REF,
            sources=dict(sessions=[], moments=False, images='off'),
            question='明天下午方便对一下进度吗？',
            candidate=candidate,
        ),
    )
    assert cmp_resp.status_code == 200, cmp_resp.text
    cmp_data = cmp_resp.json()
    assert cmp_data['current']['draft'] == '小林，明天下午两点可以。'
    assert cmp_data['candidate']['draft'] == '老林，明天下午两点可以。'
    assert cmp_data['current']['preferences'] == PREFS
    assert cmp_data['candidate']['preferences'] == candidate
    assert not env.store.list('auto_reply_config')
    assert not env.store.list('auto_reply_attempt')
    # Saved preferences remain v1 PREFS until user explicitly adopts.
    read_before = env.client.post(URL, json=SCOPE).json()
    assert read_before['version'] == 1 and read_before['preferences'] == PREFS and not read_before['can_rollback']

    # 2. Explicit adopt requires confirmed=True; updates preferences & stores prior snapshot.
    assert env.client.post(
        URL + '/adopt',
        json=SCOPE | dict(version=1, preferences=candidate, confirmed=False),
    ).status_code == 422

    adopted = env.client.post(
        URL + '/adopt',
        json=SCOPE | dict(version=1, preferences=candidate, confirmed=True),
    )
    assert adopted.status_code == 200, adopted.text
    adopted_data = adopted.json()
    assert adopted_data['version'] == 2 and adopted_data['preferences'] == candidate and adopted_data['can_rollback'] is True
    assert not env.store.list('auto_reply_config')

    # 3. Rollback restores exact prior preferences cleanly and increments version monotonically.
    rolled = env.client.post(
        URL + '/rollback',
        json=SCOPE | dict(version=2, confirmed=True),
    )
    assert rolled.status_code == 200, rolled.text
    rolled_data = rolled.json()
    assert rolled_data['version'] == 3
    assert rolled_data['preferences'] == PREFS
    assert rolled_data['restored_from_version'] == 1
    assert rolled_data['can_rollback'] is False
    # Subsequent read matches restored PREFS, and double-rollback is rejected.
    read_after = env.client.post(URL, json=SCOPE).json()
    assert read_after['version'] == 3 and read_after['preferences'] == PREFS and read_after['can_rollback'] is False
    assert env.client.post(URL + '/rollback', json=SCOPE | dict(version=3, confirmed=True)).status_code == 422


def test_item35_temporal_isolation_canaries_blind_ab_reveal_and_no_side_effects(style_env, monkeypatch):
    from test_sns_timeline_filters import _xml
    from wechat_decrypt_tool.ai import contact_memory, reply_blind_test

    env = style_env
    # Seed rich timeline in PEER, SECOND, Moments, portrait, and encrypted contact_memory.
    with closing(sqlite3.connect(env.root / 'message_0.db')) as db, db:
        db.execute(f'DELETE FROM {TABLE}')
        db.executemany(f'INSERT INTO {TABLE} VALUES (?,?,?,?,?,?,?,NULL)', [
            (1, SID + 101, 1, 1, 2, BASE + 10, 'PRE_PROMPT_OK_DIRECT 周五有空吗？'),
            (2, SID + 102, 1, 2, 1, BASE + 15, '我周五下午有空'),
            (3, SID + 103, 1, 3, 2, BASE + 20, '那我们约咖啡吧，你喝什么？'),
            (4, SID + 104, 1, 4, 1, BASE + 25, 'CANARY_REAL_REPLY 我喝美式少冰'),
            (5, SID + 105, 1, 5, 2, BASE + 30, 'CANARY_LATER_DIRECT 顺便带上合同'),
            (6, SID + 106, 1, 6, 1, BASE + 35, 'CANARY_LATER_DIRECT_OWNER 好的我带上'),
        ])
        db.execute(f'DELETE FROM {SECOND_TABLE}')
        db.executemany(f'INSERT INTO {SECOND_TABLE} VALUES (?,?,?,?,?,?,?,NULL)', [
            (1, SID + 301, 1, 1, 3, BASE + 12, 'PRE_PROMPT_OK_RELATED 咖啡店在二楼'),
            (2, SID + 302, 1, 2, 3, BASE + 28, 'CANARY_LATER_RELATED 后来改去三楼了'),
        ])

    with closing(sqlite3.connect(env.root / 'sns.db')) as db, db:
        db.execute('CREATE TABLE IF NOT EXISTS SnsTimeLine(tid INTEGER PRIMARY KEY, user_name TEXT, content)')
        db.executemany('INSERT OR REPLACE INTO SnsTimeLine VALUES (?,?,?)', [
            (1, PEER, _xml(BASE + 5, 'PRE_PROMPT_OK_MOMENT 喜欢喝拿铁')),
            (2, PEER, _xml(BASE + 22, 'CANARY_LATER_MOMENT 刚买了新电脑')),
        ])

    # Add a portrait record in AIStore that MUST NOT leak.
    env.store.put('insight_task', dict(
        account=ACCOUNT, username=PEER, member_username='', status='completed',
        portrait=dict(summary=dict(text='CANARY_PORTRAIT_SUMMARY', sources=[])),
    ), account=ACCOUNT)

    # Seed encrypted contact_memory with ONE pre-prompt memory (<= BASE+20) AND ONE post-prompt memory (> BASE+20).
    scope_obj = reply_style.StyleScope(**SCOPE)
    image, epoch, previous = contact_memory.store.load(env.store, scope_obj)
    with contact_memory.store.database(image.database) as mdb:
        contact_memory.records.add(
            mdb,
            contact_memory.records.Statement(category='preference', label='咖啡喜好', text='PRE_PROMPT_OK_MEMORY 对方偏好喝咖啡拿铁'),
            now=BASE + 5,
        )
        contact_memory.records.add(
            mdb,
            contact_memory.records.Statement(category='fact', label='咖啡新变化', text='CANARY_POST_MEMORY 咖啡改喝果汁了'),
            now=BASE + 60,
        )
        image.database = contact_memory.store.serialize(mdb)
        contact_memory.store.save(env.store, image, epoch, previous, lambda: None)

    # Save style preferences (updated now > BASE+20) so we can verify both exclusion & refusal when use_style=True.
    assert env.client.put(URL, json=SCOPE | dict(version=0, preferences=PREFS)).status_code == 200

    # 1. Pair listing hides real reply text before blind test.
    pairs_resp = env.client.post(URL + '/blind-test/pairs', json=SCOPE)
    assert pairs_resp.status_code == 200, pairs_resp.text
    pairs = pairs_resp.json()['pairs']
    assert len(pairs) >= 1
    target_pair = next(p for p in pairs if '你喝什么' in p['prompt']['text'])
    assert 'text' not in target_pair['reply'] and 'CANARY_REAL_REPLY' not in pairs_resp.text
    prompt_anchor = target_pair['prompt']['anchor']
    reply_anchor = target_pair['reply']['anchor']

    # 2. Temporal isolation refusal when use_style=True with post-prompt style update (0 model calls).
    refused_style = env.client.post(
        URL + '/blind-test',
        json=SCOPE | dict(
            prompt_anchor=prompt_anchor, reply_anchor=reply_anchor, confirmed=True,
            profile=PROFILE_REF, use_style=True,
        ),
    )
    assert refused_style.status_code == 422 and '时间隔离' in refused_style.text
    assert len(env.models.calls) == 0

    # 3. Run blind test with direct + related + moments + memory; verify ZERO canaries enter serialized prompt!
    monkeypatch.setattr(reply_blind_test.secrets, 'randbelow', lambda n: 1)  # real_slot='B', generated_slot='A'
    env.models.handler = None
    pre_style_records = env.store.list('reply_style', account=ACCOUNT)
    pre_memory_records = env.store.list('contact_memory', account=ACCOUNT)
    pre_auto_reply = env.store.list('auto_reply_config', account=ACCOUNT)

    run_resp = env.client.post(
        URL + '/blind-test',
        json=SCOPE | dict(
            prompt_anchor=prompt_anchor, reply_anchor=reply_anchor, confirmed=True,
            profile=PROFILE_REF,
            sources=dict(sessions=[SECOND], moments=True, images='off'),
            use_memory=True, use_style=False,
        ),
    )
    assert run_resp.status_code == 200, run_resp.text
    assert len(env.models.calls) == 1
    serialized_request = env.models.calls[0]['prompt'] + '\n' + (env.models.calls[0]['system_prompt'] or '')
    for canary in (
        'CANARY_REAL_REPLY',
        'CANARY_LATER_DIRECT',
        'CANARY_LATER_DIRECT_OWNER',
        'CANARY_LATER_RELATED',
        'CANARY_POST_MEMORY',
        'CANARY_LATER_MOMENT',
        'CANARY_PORTRAIT_SUMMARY',
    ):
        assert canary not in serialized_request, f'Canary leaked into model request: {canary}'
    assert 'PRE_PROMPT_OK_DIRECT' in serialized_request
    assert 'PRE_PROMPT_OK_RELATED' in serialized_request
    assert 'PRE_PROMPT_OK_MOMENT' in serialized_request
    assert 'PRE_PROMPT_OK_MEMORY' in serialized_request

    # 4. Pre-reveal payload MUST NOT contain any answer key.
    blind = run_resp.json()
    assert {'test_id', 'option_a', 'option_b', 'context_summary'} <= blind.keys()
    for secret_key in ('real_slot', 'generated_slot', 'answer', 'real_reply', 'generated_draft', 'draft', 'is_real'):
        assert secret_key not in blind
    assert blind['option_a'] == '好呀，我这边没问题！'
    assert blind['option_b'] == 'CANARY_REAL_REPLY 我喝美式少冰'

    # 5. Reveal maps A/B accurately and NEVER mutates style, memory, feedback, or auto-reply!
    rev_resp = env.client.post(
        URL + '/blind-test/reveal',
        json=SCOPE | dict(test_id=blind['test_id'], picked='B', note='B 更像我平时说话'),
    )
    assert rev_resp.status_code == 200, rev_resp.text
    rev = rev_resp.json()
    assert rev['real_slot'] == 'B' and rev['generated_slot'] == 'A'
    assert rev['picked'] == 'B' and rev['picked_kind'] == 'real'
    assert rev['note'] == 'B 更像我平时说话'
    # Verify zero mutations to reply_style, reply_feedback, contact_memory, auto_reply_config!
    assert env.store.list('reply_style', account=ACCOUNT) == pre_style_records
    assert env.store.list('reply_feedback', account=ACCOUNT) == []
    assert env.store.list('contact_memory', account=ACCOUNT) == pre_memory_records
    assert env.store.list('auto_reply_config', account=ACCOUNT) == pre_auto_reply
    # Changing picked after reveal is rejected.
    assert env.client.post(
        URL + '/blind-test/reveal',
        json=SCOPE | dict(test_id=blind['test_id'], picked='A'),
    ).status_code == 409

    # 6. Verify flipped slot ordering (randbelow -> 0 => real_slot='A', generated_slot='B').
    monkeypatch.setattr(reply_blind_test.secrets, 'randbelow', lambda n: 0)
    run2 = env.client.post(
        URL + '/blind-test',
        json=SCOPE | dict(prompt_anchor=prompt_anchor, reply_anchor=reply_anchor, confirmed=True, profile=PROFILE_REF),
    ).json()
    assert run2['option_a'] == 'CANARY_REAL_REPLY 我喝美式少冰' and run2['option_b'] == '好呀，我这边没问题！'
    rev2 = env.client.post(
        URL + '/blind-test/reveal',
        json=SCOPE | dict(test_id=run2['test_id'], picked='B'),
    ).json()
    assert rev2['real_slot'] == 'A' and rev2['generated_slot'] == 'B' and rev2['picked_kind'] == 'generated'

    # 7. Mutated pre-prompt memory after cutoff -> REFUSE to call model!
    image2, epoch2, previous2 = contact_memory.store.load(env.store, scope_obj)
    with contact_memory.store.database(image2.database) as mdb:
        contact_memory.records.change(
            mdb,
            contact_memory.Edit(action='edit', id=1, entry=contact_memory.records.Statement(
                category='preference', label='咖啡喜好', text='被后期修改的记忆'
            )),
            now=BASE + 90,
        )
        image2.database = contact_memory.store.serialize(mdb)
        contact_memory.store.save(env.store, image2, epoch2, previous2, lambda: None)
    calls_before_refusal = len(env.models.calls)
    refused_mem = env.client.post(
        URL + '/blind-test',
        json=SCOPE | dict(
            prompt_anchor=prompt_anchor, reply_anchor=reply_anchor, confirmed=True,
            profile=PROFILE_REF, use_memory=True,
        ),
    )
    assert refused_mem.status_code == 422 and '时间隔离' in refused_mem.text
    assert len(env.models.calls) == calls_before_refusal


def test_item35_validation_aborts_on_missing_revoked_unprovable_order_and_account_purge(style_env):
    env = style_env
    with closing(sqlite3.connect(env.root / 'message_0.db')) as db, db:
        db.execute(f'DELETE FROM {TABLE}')
        db.executemany(f'INSERT INTO {TABLE} VALUES (?,?,?,?,?,?,?,NULL)', [
            (1, SID + 401, 1, 10, 2, BASE + 10, '正常对方消息'),
            (2, SID + 402, 1, 11, 1, BASE + 12, '正常本人回复'),
            # Same-second messages with identical sort_seq -> order cannot be proved!
            (3, SID + 403, 1, 20, 2, BASE + 20, '同秒无序来信'),
            (4, SID + 404, 1, 20, 1, BASE + 20, '同秒无序回复'),
            # Same-second messages with strictly increasing sort_seq -> order IS proved!
            (5, SID + 405, 1, 30, 2, BASE + 30, '同秒有序来信'),
            (6, SID + 406, 1, 31, 1, BASE + 30, '同秒有序回复'),
        ])

    a1 = f'message_0:{TABLE}:1'
    a2 = f'message_0:{TABLE}:2'
    a3 = f'message_0:{TABLE}:3'
    a4 = f'message_0:{TABLE}:4'
    a5 = f'message_0:{TABLE}:5'
    a6 = f'message_0:{TABLE}:6'

    # Missing anchor -> 409
    assert env.client.post(
        URL + '/blind-test',
        json=SCOPE | dict(prompt_anchor=f'message_0:{TABLE}:999', reply_anchor=a2, confirmed=True, profile=PROFILE_REF),
    ).status_code == 409
    # Reversed order (reply before prompt / swapped roles) -> 422
    assert env.client.post(
        URL + '/blind-test',
        json=SCOPE | dict(prompt_anchor=a2, reply_anchor=a1, confirmed=True, profile=PROFILE_REF),
    ).status_code == 422
    # Same-second equal sort_seq -> order cannot be proved -> 422
    assert env.client.post(
        URL + '/blind-test',
        json=SCOPE | dict(prompt_anchor=a3, reply_anchor=a4, confirmed=True, profile=PROFILE_REF),
    ).status_code == 422
    assert len(env.models.calls) == 0

    # Same-second strictly increasing sort_seq -> succeeds!
    ok = env.client.post(
        URL + '/blind-test',
        json=SCOPE | dict(prompt_anchor=a5, reply_anchor=a6, confirmed=True, profile=PROFILE_REF),
    )
    assert ok.status_code == 200, ok.text
    assert len(env.models.calls) == 1

    # Revoke message 2 -> blind test aborts with 409 and makes 0 model calls.
    archive = get_anti_revoke_db_path(env.root)
    init_anti_revoke_db(archive)
    with closing(sqlite3.connect(archive)) as db, db:
        db.execute(
            'INSERT INTO revoked_messages(account,username,server_id,local_id,create_time,revoke_time,'
            'is_revoked,sort_seq,sender_username,is_sent,local_type,content) VALUES (?,?,?,?,?,?,1,11,?,1,1,?)',
            (ACCOUNT, PEER, str(SID + 402), 2, BASE + 12, BASE + 15, ACCOUNT, '正常本人回复'),
        )
    revoked_resp = env.client.post(
        URL + '/blind-test',
        json=SCOPE | dict(prompt_anchor=a1, reply_anchor=a2, confirmed=True, profile=PROFILE_REF),
    )
    assert revoked_resp.status_code == 409
    assert len(env.models.calls) == 1

    # Account purge mid-flight discards / rejects late result.
    async def purge_mid_call(call_index, profile, prompt, schema, system_prompt):
        env.store.purge_account(ACCOUNT)
        return dict(body='迟到结果')

    env.models.handler = purge_mid_call
    purged = env.client.post(
        URL + '/blind-test',
        json=SCOPE | dict(prompt_anchor=a5, reply_anchor=a6, confirmed=True, profile=PROFILE_REF),
    )
    assert purged.status_code == 409 and '迟到结果' not in purged.text


def test_item34_and_item35_additional_guards_corrupt_records_local_only_and_pre_cutoff_style(style_env):
    env = style_env
    # 1. Local-only enforcement across all new endpoints.
    remote = TestClient(app, base_url='http://127.0.0.1', client=('192.0.2.99', 8213))
    for path, body in [
        (URL + '/extract/preview', SCOPE | dict(sessions=[PEER])),
        (URL + '/extract/state', SCOPE),
        (URL + '/extract', SCOPE | dict(sessions=[PEER], mode='start', profile=PROFILE_REF)),
        (URL + '/compare-preview', SCOPE | dict(version=0, profile=PROFILE_REF, sources=dict(sessions=[], moments=False, images='off'), question='hi', candidate=PREFS)),
        (URL + '/adopt', SCOPE | dict(version=0, preferences=PREFS, confirmed=True)),
        (URL + '/rollback', SCOPE | dict(version=1, confirmed=True)),
        (URL + '/blind-test/pairs', SCOPE),
        (URL + '/blind-test', SCOPE | dict(prompt_anchor=f'message_0:{TABLE}:2', reply_anchor=f'message_0:{TABLE}:3', confirmed=True, profile=PROFILE_REF)),
        (URL + '/blind-test/reveal', SCOPE | dict(test_id='missing', picked='A')),
    ]:
        assert remote.post(path, json=body).status_code == 403, path

    # 2. Multi-target adopt from v0 + rollback restores empty preferences cleanly.
    adopted_multi = env.client.post(
        URL + '/adopt',
        json=SCOPE | dict(version=0, preferences=PREFS, target_usernames=[PEER, SECOND], confirmed=True),
    )
    assert adopted_multi.status_code == 200, adopted_multi.text
    assert len(adopted_multi.json()['applied_targets']) == 2
    assert env.client.post(URL, json=SCOPE | dict(username=SECOND)).json()['preferences'] == PREFS
    rb_peer = env.client.post(URL + '/rollback', json=SCOPE | dict(version=1, confirmed=True))
    assert rb_peer.status_code == 200 and not any(rb_peer.json()['preferences'].values())

    # 3. Pre-cutoff saved reply_style (updated <= prompt_time) IS allowed when use_style=True.
    save_second = env.client.put(URL, json=SCOPE | dict(version=2, preferences=PREFS))
    assert save_second.status_code == 200
    with env.store.connection() as db:
        db.execute("UPDATE records SET updated=? WHERE kind='reply_style' AND account=?", (float(BASE - 10), ACCOUNT))
    ok_style = env.client.post(
        URL + '/blind-test',
        json=SCOPE | dict(
            prompt_anchor=f'message_0:{TABLE}:2', reply_anchor=f'message_0:{TABLE}:3',
            confirmed=True, profile=PROFILE_REF, use_style=True,
        ),
    )
    assert ok_style.status_code == 200, ok_style.text
    assert ok_style.json()['context_summary']['style_included'] is True

    # 4. Post-cutoff guidance specialist -> REFUSE with HTTP 422 before model call.
    from wechat_decrypt_tool.ai import agent_studio
    with env.store.connection() as db:
        spec = agent_studio.save(db, ACCOUNT, agent_studio.Specialist(
            title='协商', relationship='同事', goal='明确进展', boundaries='不承诺日期', approval='preview',
        ))
    before_calls = len(env.models.calls)
    refused_guidance = env.client.post(
        URL + '/blind-test',
        json=SCOPE | dict(
            prompt_anchor=f'message_0:{TABLE}:2', reply_anchor=f'message_0:{TABLE}:3',
            confirmed=True, profile=PROFILE_REF,
            guidance=dict(pack_ids=[], specialist_id=spec['id']),
        ),
    )
    assert refused_guidance.status_code == 422 and '时间隔离' in refused_guidance.text
    assert len(env.models.calls) == before_calls

    # 5. Corrupt rollback record returns 500 without leaking stored preferences.
    env.store.put(reply_style.ROLLBACK, dict(corrupt=True), id=reply_style.digest([ACCOUNT, PEER]), account=ACCOUNT)
    bad = env.client.post(URL, json=SCOPE)
    assert bad.status_code == 500 and PREFS['address'] not in bad.text


def test_item35_same_second_related_and_direct_image_boundaries(style_env, monkeypatch):
    from wechat_decrypt_tool.local_search import service as local

    env = style_env
    cutoff = BASE + 50
    pre_md5 = 'a' * 32
    post_md5 = 'b' * 32
    with closing(sqlite3.connect(env.root / 'message_0.db')) as db, db:
        db.execute(f'DELETE FROM {TABLE}')
        db.executemany(f'INSERT INTO {TABLE} VALUES (?,?,?,?,?,?,?,NULL)', [
            # Same-second direct image strictly BEFORE prompt (sort_seq 10 < 20) -> MUST be included without crashing!
            (1, SID + 701, 3, 10, 2, cutoff, f'<msg><img md5="{pre_md5}"/></msg>'),
            # Peer prompt at cutoff with sort_seq 20
            (2, SID + 702, 1, 20, 2, cutoff, '看我刚发的图了吗？'),
            # Same-second direct image AFTER prompt (sort_seq 25 > 20) -> MUST be excluded!
            (3, SID + 703, 3, 25, 2, cutoff, f'<msg><img md5="{post_md5}"/></msg>'),
            # Subsequent owner reply at cutoff with sort_seq 30
            (4, SID + 704, 1, 30, 1, cutoff, '看到了，挺清楚的'),
        ])
        db.execute(f'DELETE FROM {SECOND_TABLE}')
        # Seed 35 messages (> RELATED=28) at exact cutoff in SECOND plus 1 valid message at cutoff - 1.
        rows = [(1, SID + 800, 1, 1, 3, cutoff - 1, 'EXACT_MINUS_ONE_RELATED_OK')]
        for i in range(2, 37):
            rows.append((i, SID + 800 + i, 1, i, 3, cutoff, f'SAME_SEC_RELATED_LEAK_{i}'))
        db.executemany(f'INSERT INTO {SECOND_TABLE} VALUES (?,?,?,?,?,?,?,NULL)', rows)

    def fake_ocr(account, images):
        for img in images:
            local_id = img['media'].get('localId')
            img.update(
                local_attachment_text='SAME_SEC_PRE_IMG_OK' if local_id == 1 else 'SAME_SEC_POST_IMG_LEAK',
                local_attachment_provenance={
                    'account': account, 'extraction_method': 'local_ocr', 'complete': True,
                },
            )

    monkeypatch.setattr(local, 'get_local_search', lambda: SimpleNamespace(local_text=fake_ocr))

    resp = env.client.post(
        URL + '/blind-test',
        json=SCOPE | dict(
            prompt_anchor=f'message_0:{TABLE}:2',
            reply_anchor=f'message_0:{TABLE}:4',
            confirmed=True,
            profile=PROFILE_REF,
            sources=dict(sessions=[SECOND], moments=False, images='ocr'),
        ),
    )
    assert resp.status_code == 200, resp.text
    assert len(env.models.calls) == 1
    sent = env.models.calls[0]['prompt']
    assert 'SAME_SEC_PRE_IMG_OK' in sent
    assert 'EXACT_MINUS_ONE_RELATED_OK' in sent
    assert 'SAME_SEC_POST_IMG_LEAK' not in sent
    assert 'SAME_SEC_RELATED_LEAK_' not in sent


@pytest.mark.parametrize('corrupt_body', ['null', '[]', '{"corrupt": true}'])
def test_corrupt_feedback_and_extraction_json_never_mask_as_empty_or_crash(style_env, corrupt_body):
    env = style_env
    scope_obj = reply_style.StyleScope(**SCOPE)
    fb_key = reply_style.digest([ACCOUNT, ACCOUNT, PEER])
    ext_id = 'corrupt-extract-1'
    with env.store.connection() as db:
        db.execute(
            'INSERT OR REPLACE INTO records(kind,id,account,body,updated) VALUES(?,?,?,?,?)',
            (reply_style.FEEDBACK, fb_key, ACCOUNT, corrupt_body, float(BASE)),
        )
        db.execute(
            "INSERT OR REPLACE INTO records(kind,id,account,body,updated) VALUES('reply_style_extract',?,?,?,?)",
            (ext_id, ACCOUNT, corrupt_body, float(BASE)),
        )

    with pytest.raises(reply_style.InvalidStyleRecord, match='联系人反馈记录损坏'):
        reply_style.feedback_record(env.store, scope_obj)

    for path, body in [
        ('/extract/state', SCOPE | dict(extraction_id=ext_id)),
        ('/extract/state', SCOPE),
        ('/adopt', SCOPE | dict(version=0, preferences=PREFS, extraction_id=ext_id, confirmed=True)),
        ('/compare-preview', SCOPE | dict(
            version=0, profile=PROFILE_REF, extraction_id=ext_id,
            sources=dict(sessions=[], moments=False, images='off'),
            question='周末有空吗？', candidate=PREFS,
        )),
    ]:
        resp = env.client.post(URL + path, json=body)
        assert resp.status_code == 500, (path, resp.status_code, resp.text)
        assert '风格提炼' in resp.text and '损坏' in resp.text
        assert PREFS['address'] not in resp.text



