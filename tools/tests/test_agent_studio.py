"""D5: local API, scope/identity checks and real graph with an offline test model."""
import asyncio
import json

from fastapi.testclient import TestClient
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
import pytest

from test_chat_export_formats import ACCOUNT, PEER, SECOND, rig
from wechat_decrypt_tool import application_accounts
from wechat_decrypt_tool.ai import agent_studio
from wechat_decrypt_tool.ai.agent_service import AgentService
from wechat_decrypt_tool.ai.service import AIService
from wechat_decrypt_tool.ai.storage import AIStore
from wechat_decrypt_tool.api import app
from wechat_decrypt_tool.library_service import LibraryService
from wechat_decrypt_tool.routers import ai_agent

URL = '/api/ai/agent/specialists'
THREADS = '/api/ai/agent/threads'
QUERY = {'account': ACCOUNT}
SPEC = dict(title='产品与研发', relationship='并行部门的项目负责人', goal='询问交付节点',
            boundaries='不能替其他部门允诺排期', approval='manual')


class Directory:
    async def conversations(self, account):
        assert account == ACCOUNT
        return [{'username': PEER, 'name': '合成同事'}]


@pytest.fixture
def studio(rig, tmp_path, monkeypatch):
    ai = AIService(AIStore(tmp_path / 'ai'))
    agent = AgentService(ai, tools=Directory())
    monkeypatch.setattr(ai_agent, 'get_agent_service', lambda: agent)
    monkeypatch.setattr(application_accounts, 'get_ai_service', lambda: ai)
    return TestClient(app, base_url='http://127.0.0.1', client=('127.0.0.1', 8123)), agent


def test_specialists_are_local_account_scoped_and_immutable(studio):
    client, agent = studio
    remote = TestClient(app, base_url='http://127.0.0.1', client=('192.0.2.5', 8123))
    assert remote.get(URL, params=QUERY).status_code == 403
    assert remote.post(URL, params=QUERY, json=SPEC).status_code == 403
    assert client.get(URL, params=QUERY).json() == []
    for invalid in (dict(title=' '), dict(goal=''), dict(boundaries='x' * 401), dict(approval='always'),
                    dict(relationship=True), dict(id='1' * 32), dict(system_prompt='不应接受')):
        assert client.post(URL, params=QUERY, json=SPEC | invalid).status_code == 422
    selected = client.post(URL, params=QUERY, json=SPEC).json()
    assert selected == SPEC | dict(id=selected['id'])
    assert client.post(URL, params=QUERY, json=SPEC).json() == selected
    assert client.get(URL, params=QUERY).json() == [selected]
    assert not agent.store.list('agent_thread') and not agent.store.list('agent_run')
    agent.store.put('library_folder', {'account': SECOND, 'name': 'other-account'})
    assert client.get(URL, params={'account': SECOND}).json() == []
    other = client.post(URL, params={'account': SECOND}, json=SPEC).json()
    assert other['id'] != selected['id']
    with pytest.raises(ValueError, match='不存在'):
        agent_studio.resolve(agent.store, SECOND, selected['id'])
    for approval in ('review', 'preview'):
        updated = client.post(URL, params=QUERY, json=SPEC | dict(approval=approval)).json()
        assert updated['id'] != selected['id']
        assert agent_studio.resolve(agent.store, ACCOUNT, selected['id']) == selected
    assert len(client.get(URL, params=QUERY).json()) == 3
    agent.store.purge_account(ACCOUNT)
    with pytest.raises(ValueError, match='不存在'):
        agent_studio.resolve(agent.store, ACCOUNT, selected['id'])
    assert agent_studio.resolve(agent.store, SECOND, other['id']) == other


def test_specialist_write_rolls_back_if_the_lock_changes(studio, monkeypatch):
    client, agent = studio
    monkeypatch.setattr(ai_agent.get_credential_vault(), 'run_if_request_epoch_current', lambda epoch, commit: False)
    result = client.post(URL, params=QUERY, json=SPEC)
    assert result.status_code == 423 and not agent.store.list('agent_specialist')


def test_specialist_cannot_change_existing_scope_or_mask_corruption(studio):
    client, agent = studio
    selected = client.post(URL, params=QUERY, json=SPEC).json()
    body = dict(account=ACCOUNT, origin='agent', chat_scope=[PEER], specialist_id=selected['id'])
    for invalid in (dict(chat_scope=[SECOND]), dict(specialist_id='0' * 32), dict(specialist_id=''),
                    dict(origin='chat', chat_scope=None), dict(specialist=SPEC)):
        assert client.post(THREADS, json=body | invalid).status_code == 422
    item = client.post(THREADS, json=body).json()
    assert item['specialist'] == {'id': selected['id'], 'title': SPEC['title']}
    assert item['chat_scope'] == [PEER]
    target = THREADS + '/' + item['id']
    assert client.patch(target, params=QUERY, json={'specialist_id': None}).status_code == 422
    assert client.patch(target, params=QUERY, json={'scope': [SECOND]}).status_code == 422
    assert client.get(target, params=QUERY).json()['specialist'] == item['specialist']
    assert SPEC['boundaries'] not in client.get(THREADS, params=QUERY).text
    assert 'specialist' not in client.post(THREADS, json={'account': ACCOUNT, 'username': PEER}).json()
    for corrupted in (SPEC | {'goal': 'tampered'}, {'approval': 'fake'}):
        with agent.store.connection() as db:
            db.execute("UPDATE records SET body=? WHERE kind='agent_specialist'", (json.dumps(corrupted),))
        failed = client.get(URL, params=QUERY)
        assert failed.status_code == 422 and 'tampered' not in failed.text
        assert client.post(URL, params=QUERY, json=SPEC).status_code == 422
        assert client.post(target + '/messages', params=QUERY, json={'text': '请试写', 'request_id': 'a'}).status_code == 422
        assert not agent.store.list('agent_run')


def test_specialist_preserves_fixed_library_version_without_chat_access(studio):
    client, agent = studio
    library = LibraryService(agent.ai, application_accounts.application_account_name)
    folder = library.create('library_folder', ACCOUNT, dict(name='项目'))
    version = library.save_version(ACCOUNT, folder['id'], dict(name='已保存', arrangements='', conclusions='',
        expected_token=library.dossier(ACCOUNT, folder['id'])['token']))
    selected = client.post(URL, params=QUERY, json=SPEC).json()
    scope = dict(folder_id=folder['id'], version_id=version['id'])
    body = dict(account=ACCOUNT, origin='agent', library_scope=scope, specialist_id=selected['id'])
    agent.tools = object()  # No chat directory or message readers exist for a saved topic.
    assert client.post(THREADS, json=body | dict(chat_scope=[PEER])).status_code == 422
    result = client.post(THREADS, json=body)
    assert result.status_code == 200, result.text
    thread = result.json()
    assert thread['specialist']['id'] == selected['id']
    assert thread['chat_scope'] is None
    assert thread['library_scope']['version_id'] == version['id']


def test_specialist_reaches_real_graph_as_preferences_not_system_permissions(studio):
    client, agent = studio
    selected = client.post(URL, params=QUERY, json=SPEC).json()
    agent.store.put('profile', {'model': 'synthetic', 'name': '合成模型', 'protocol': 'openai',
        'base_url': 'http://127.0.0.1:1/v1', 'api_key': 'synthetic-unused', 'revision': 1, 'provider': 'custom',
        'model_overrides': {'context_window': 32768}}, id='synthetic')
    from wechat_decrypt_tool.ai.model_access import consent, recipient
    from wechat_decrypt_tool.ai.model_selection import reference
    profile = agent.store.get('profile', 'synthetic')
    agent.store.put('model_routing', {'version': 1, 'bindings': {'agent': reference(profile).model_dump()}}, id='global')
    consent(agent.store, ACCOUNT, 'agent', profile, recipient(profile))
    received = []

    class Capture(GenericFakeChatModel):
        def bind_tools(self, tools, **kwargs):
            return self

        def _generate(self, messages, *args, **kwargs):
            received.append(messages)
            return super()._generate(messages, *args, **kwargs)

    agent.ai.models.client = lambda profile, **_: Capture(messages=iter(['你好，请问什么时候方便同步进展？']))

    async def run():
        try:
            item = await agent.create_thread(ACCOUNT, '', '沟通', origin='agent', chat_scope=[PEER], specialist_id=selected['id'])
            for i in range(2):
                job = await agent.submit(item['id'], ACCOUNT, dict(text='你好，请试写一句话', request_id=str(i)))
                await agent.workers[job['id']]
                result = agent.public_run(job['id'], ACCOUNT)
                assert result['status'] == 'completed', result['error']
                assert result['used']['tools'] == 0
                assert result['chat_scope'] == [PEER]
                assert result['specialist_id'] == selected['id']
                system = next(m.content for m in received[-1] if m.type == 'system')
                assert '不发送、不审批' in str(system) and SPEC['goal'] not in str(system)
                question = [m.content for m in received[-1] if m.type == 'human'][-1]
                context = json.loads(question.split('当前环境（非聊天资料）：')[1])
                assert context['specialist'] == {key: SPEC[key] for key in ('relationship', 'goal', 'boundaries')}
                assert context['chat_scope'] == [PEER]
            altered = agent.thread(item['id'], ACCOUNT)
            altered.pop('specialist')
            agent.store.put('agent_thread', altered)
            with pytest.raises(ValueError, match='历史任务不一致'):
                await agent.submit(item['id'], ACCOUNT, dict(text='再次试写', request_id='3'))
            with pytest.raises(ValueError, match='历史任务不一致'):
                await agent.resume(job['id'], ACCOUNT)
            assert len(received) == 2
        finally:
            await agent.stop()

    asyncio.run(run())


def test_specialist_template_export_and_cross_account_import_without_permissions(studio):
    client, agent = studio
    remote = TestClient(app, base_url='http://127.0.0.1', client=('192.0.2.5', 8123))
    source_spec = client.post(URL, params=QUERY, json=SPEC).json()

    # Give source account model routing, consent, and a bound thread; none may migrate.
    agent.store.put('profile', {'model': 'synthetic', 'name': '合成模型', 'protocol': 'openai',
        'base_url': 'http://127.0.0.1:1/v1', 'api_key': 'sk-source-secret', 'revision': 1, 'provider': 'custom'}, id='synthetic')
    from wechat_decrypt_tool.ai.model_access import consent, recipient
    from wechat_decrypt_tool.ai.model_selection import reference
    profile = agent.store.get('profile', 'synthetic')
    agent.store.put('model_routing', {'version': 1, 'bindings': {'agent': reference(profile).model_dump()}}, id='global')
    consent(agent.store, ACCOUNT, 'agent', profile, recipient(profile))
    client.post(THREADS, json=dict(account=ACCOUNT, origin='agent', chat_scope=[PEER], specialist_id=source_spec['id']))

    export_url = f"{URL}/{source_spec['id']}/export"
    assert remote.get(export_url, params=QUERY).status_code == 403
    assert remote.post(f'{URL}/import-preview', params=QUERY, json={}).status_code == 403
    assert remote.post(f'{URL}/import', params=QUERY, json={}).status_code == 403

    exported = client.get(export_url, params=QUERY)
    assert exported.status_code == 200, exported.text
    template = exported.json()
    assert set(template.keys()) == {'template_version', 'title', 'relationship', 'goal', 'boundaries', 'approval'}
    assert template == {'template_version': 1, **SPEC}
    for forbidden in ('id', 'account', 'api_key', 'token', 'contacts', 'messages', 'auto_send', 'chat_scope', 'selected_model'):
        assert forbidden not in template

    # Target account cannot export source account's specialist.
    agent.store.put('library_folder', {'account': SECOND, 'name': 'second-account'})
    assert client.get(export_url, params={'account': SECOND}).status_code == 404

    # Preview on target account reports no duplicate and writes 0 records.
    preview = client.post(f'{URL}/import-preview', params={'account': SECOND}, json=template)
    assert preview.status_code == 200, preview.text
    assert preview.json() == {**template, 'duplicate_title': False, 'existing_count': 0}
    assert client.get(URL, params={'account': SECOND}).json() == []

    # Commit import into target account: preserves expression preferences, new ID, 0 migrated permissions/threads.
    imported = client.post(f'{URL}/import', params={'account': SECOND}, json=template)
    assert imported.status_code == 200, imported.text
    created = imported.json()
    assert created['id'] != source_spec['id']
    assert created == SPEC | dict(id=created['id'])
    assert agent_studio.resolve(agent.store, SECOND, created['id']) == created
    assert agent.store.list('model_consent', SECOND) == []
    assert agent.store.list('agent_thread', SECOND) == []
    assert agent.store.list('agent_run', SECOND) == []
    assert agent.store.list('rule', SECOND) == []


def test_specialist_template_same_title_and_identical_import_never_overwrites(studio):
    client, agent = studio
    original = client.post(URL, params=QUERY, json=SPEC).json()
    template = client.get(f"{URL}/{original['id']}/export", params=QUERY).json()

    # Same title with updated goal: preview flags duplicate_title=True, commit adds a distinct record.
    variant = template | {'goal': '核对下一阶段风险与责任人'}
    preview_variant = client.post(f'{URL}/import-preview', params=QUERY, json=variant)
    assert preview_variant.status_code == 200
    assert preview_variant.json()['duplicate_title'] is True
    assert preview_variant.json()['existing_count'] == 1
    imported_variant = client.post(f'{URL}/import', params=QUERY, json=variant)
    assert imported_variant.status_code == 200
    variant_item = imported_variant.json()
    assert variant_item['id'] != original['id']
    assert agent_studio.resolve(agent.store, ACCOUNT, original['id']) == original

    # Exact identical template imported again into the SAME account also gets a brand new ID without overwriting.
    preview_same = client.post(f'{URL}/import-preview', params=QUERY, json=template)
    assert preview_same.status_code == 200
    assert preview_same.json()['duplicate_title'] is True
    assert preview_same.json()['existing_count'] == 2
    imported_same = client.post(f'{URL}/import', params=QUERY, json=template)
    assert imported_same.status_code == 200, imported_same.text
    same_item = imported_same.json()
    assert same_item['id'] not in {original['id'], variant_item['id']}
    assert same_item == SPEC | dict(id=same_item['id'])
    assert agent_studio.resolve(agent.store, ACCOUNT, original['id']) == original
    assert agent_studio.resolve(agent.store, ACCOUNT, same_item['id']) == same_item
    listed = client.get(URL, params=QUERY).json()
    assert len(listed) == 3
    assert len({item['id'] for item in listed}) == 3

    # Exporting the imported duplicate still outputs only the 6 clean template fields (never internal nonce).
    re_exported = client.get(f"{URL}/{same_item['id']}/export", params=QUERY).json()
    assert set(re_exported.keys()) == {'template_version', 'title', 'relationship', 'goal', 'boundaries', 'approval'}
    assert re_exported == template


def test_specialist_template_rejects_sensitive_fields_corrupt_json_and_lock_change_with_zero_writes(studio, monkeypatch):
    client, agent = studio
    base = {'template_version': 1, **SPEC}

    invalid_payloads = [
        base | {'api_key': 'sk-leak-secret'},
        base | {'token': 'tok-secret'},
        base | {'account': ACCOUNT},
        base | {'contacts': [PEER]},
        base | {'messages': ['hi']},
        base | {'auto_send': True},
        base | {'id': 'a' * 32},
        base | {'selected_model': {'profile_id': 'x', 'model_id': 'y'}},
        base | {'template_version': 2},
        base | {'template_version': '1'},
        base | {'template_version': True},
        {k: v for k, v in base.items() if k != 'template_version'},
        base | {'approval': 'auto'},
        base | {'title': '   '},
        base | {'boundaries': 'x' * 401},
        base | {'relationship': 123},
    ]
    for payload in invalid_payloads:
        prev = client.post(f'{URL}/import-preview', params=QUERY, json=payload)
        assert prev.status_code == 422, payload
        assert 'sk-leak-secret' not in prev.text and 'tok-secret' not in prev.text
        imp = client.post(f'{URL}/import', params=QUERY, json=payload)
        assert imp.status_code == 422, payload
        assert 'sk-leak-secret' not in imp.text and 'tok-secret' not in imp.text

    # Corrupt JSON, duplicate keys, non-object JSON, and invalid UTF-8 bytes all fail with 422 and 0 writes.
    for raw in (
        b'{corrupt json',
        b'',
        b'["not", "an", "object"]',
        b'\xff\xfeinvalid',
        b'{"template_version": 1, "title": "a", "title": "b", "relationship": "r", "goal": "g", "boundaries": "b", "approval": "manual"}',
    ):
        headers = {'content-type': 'application/json'}
        assert client.post(f'{URL}/import-preview', params=QUERY, content=raw, headers=headers).status_code == 422
        assert client.post(f'{URL}/import', params=QUERY, content=raw, headers=headers).status_code == 422

    assert client.get(URL, params=QUERY).json() == []
    assert agent.store.list('agent_specialist') == []

    # Lock epoch change during import rolls back with 423 and 0 writes.
    monkeypatch.setattr(ai_agent.get_credential_vault(), 'run_if_request_epoch_current', lambda epoch, commit: False)
    locked = client.post(f'{URL}/import', params=QUERY, json=base)
    assert locked.status_code == 423
    assert agent.store.list('agent_specialist') == []
