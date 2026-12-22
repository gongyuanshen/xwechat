"""Exercise the production graph and tool chain on synthetic responses, without a real registration."""
import asyncio
import json
import os

import pytest

from test_agent_studio import Directory
from test_chat_export_formats import ACCOUNT, PEER, rig
from test_chatgpt_plan import context, linked
from test_unified_ai import grant, save
from wechat_decrypt_tool import application_accounts
from wechat_decrypt_tool.ai import model_switch
from wechat_decrypt_tool.ai.agent_references import reference_id
from wechat_decrypt_tool.ai.agent_service import AgentService
from wechat_decrypt_tool.ai.model_selection import reference
from wechat_decrypt_tool.ai.providers import ProviderFailure
from wechat_decrypt_tool.ai.service import AIService
from wechat_decrypt_tool.library_service import LibraryService

pytestmark = pytest.mark.skipif(os.name != 'nt', reason='Windows account-bound credentials')


def submission(plan, key):
    return dict(selected_model=reference(plan).model_dump(exclude_none=True), routing_version=1, request_id=key)


async def complete(agent, run):
    await agent.workers[run['id']]
    result = agent.public_run(run['id'], ACCOUNT)
    assert result['status'] == 'completed', result['error']
    return result


@pytest.mark.parametrize('origin', ['chat', 'agent'])
def test_plan_agent_continue_and_restart_use_the_same_scoped_protocol(rig, context, origin):
    async def run():
        models, state = context
        plan = await linked(context)
        save(models, **{'agent' if origin == 'chat' else 'default': reference(plan)})
        agent = AgentService(AIService(models.store, models), tools=Directory())
        try:
            scope = {} if origin == 'chat' else {'chat_scope': [PEER]}
            item = await agent.create_thread(ACCOUNT, PEER if not scope else '', '测试', origin=origin, **scope)
            first = dict(**submission(plan, '1'), text='请试写一句话。')
            with pytest.raises(ProviderFailure, match='尚未获准'):
                await agent.submit(item['id'], ACCOUNT, first)
            access = grant(models, 'agent', ACCOUNT, plan['id'])
            with pytest.raises(ProviderFailure, match='变化'):
                await agent.submit(item['id'], ACCOUNT, first | dict(routing_version=0))
            assert not state['requests']
            state.update(mode='response.output_text.delta')
            job = await agent.submit(item['id'], ACCOUNT, first)
            await agent.workers[job['id']]
            result = agent.public_run(job['id'], ACCOUNT)
            assert result['status'] != 'completed' and not result['answer']
            assert len(state['requests']) == 1
            state.update(mode='ok', output='合成短句。')
            with pytest.raises(ValueError):
                await agent.resume(job['id'], 'other')
            current = await complete(agent, await agent.resume(job['id'], ACCOUNT))
            assert '合成短句' in current['answer']
            again = await agent.restart(job['id'], ACCOUNT, submission(plan, '2'))
            assert again['id'] != job['id']
            assert (await complete(agent, again))['answer'] == current['answer']
            assert (await agent.restart(job['id'], ACCOUNT, submission(plan, '2')))['id'] == again['id']
            assert len(state['requests']) == 3
            for body in state['requests']:
                assert body['model'] == 'listed' and body['stream'] and not body['store']
                assert body['tools'][0]['name'] == 'xwechat'
                assert all(m.get('role') != 'system' for m in body['input'])
            calls = models.store.list('usage')
            assert len(calls) == 3 and sum(row['status'] == 'success' for row in calls) == 2
            assert all(call['account'] == ACCOUNT and call['feature'] == 'agent' for call in calls)
            with models.store.transaction() as db:
                model_switch.revoke(models, db, models.store.get('model_consent', access['id']))
            with pytest.raises(ProviderFailure, match='尚未获准'):
                await agent.restart(job['id'], ACCOUNT, submission(plan, '3'))
            assert len(state['requests']) == 3
        finally:
            await agent.stop()
    asyncio.run(run())


def test_plan_topic_reads_only_selected_saved_version_without_chat_snapshot(rig, context, monkeypatch, tmp_path):
    async def run():
        models, state = context
        plan = await linked(context)
        save(models, library=reference(plan))
        ai = AIService(models.store, models)
        agent = AgentService(ai, tools=object())
        monkeypatch.setattr(application_accounts, 'get_ai_service', lambda: ai)
        library = LibraryService(ai, application_accounts.application_account_name)
        folder = library.create('library_folder', ACCOUNT, dict(name='项目'))
        versions = [library.save_version(ACCOUNT, folder['id'], dict(name=title, arrangements=content, conclusions='',
            expected_token=library.dossier(ACCOUNT, folder['id'])['token']))
            for title, content in [('一期', '合成一期：周二'), ('二期', '不应发送的版本：周五')]]
        monkeypatch.setenv('WECHAT_TOOL_OUTPUT_DIR', str(tmp_path / 'no-chat'))
        assert not application_accounts.list_application_accounts()['chat_accounts']
        version = versions[0]['id']
        ref = reference_id('library', ACCOUNT, version + '::arrangements')
        state.update(steps=[('list_topic_materials', {}), ('read_topic_material', dict(source=ref))],
                     output='一期安排在周二。[[' + ref + ']]')
        try:
            thread = await agent.create_thread(ACCOUNT, '', '资料', origin='agent',
                library_scope=dict(folder_id=folder['id'], version_id=version))
            payload = submission(plan, 'fixed') | dict(text='按这一版记录，一期安排在何时？')
            grant(models, 'agent', ACCOUNT, plan['id'])
            with pytest.raises(ProviderFailure, match='尚未获准'):
                await agent.submit(thread['id'], ACCOUNT, payload)
            grant(models, 'library', ACCOUNT, plan['id'])
            assert not state['requests']
            result = await complete(agent, await agent.submit(thread['id'], ACCOUNT, payload))
            assert result['library_scope']['version_id'] == version
            assert ref in result['answer'] and ref in json.dumps(result['citations'])
            assert len(state['requests']) == 3 and not state['steps']
            for body in state['requests']:
                tools = {tool['name'] for tool in body['tools'][0]['tools']}
                assert 'read_topic_material' in tools and 'search_messages' not in tools
            raw = json.dumps(state['requests'], ensure_ascii=False)
            assert '合成一期' in raw and '不应发送的版本' not in raw
            assert [m['call_id'] for m in state['requests'][-1]['input'] if m.get('type') == 'function_call_output'] == ['step1', 'step2']
            calls = models.store.list('usage')
            assert len(calls) == 3 and all(c['feature'] == 'library' and c['status'] == 'success' for c in calls)
        finally:
            await agent.stop()
    asyncio.run(run())


def test_resume_does_not_queue_stale_checkpoint_after_consent_changes(rig, context):
    async def run():
        models, state = context
        plan = await linked(context)
        save(models, default=reference(plan))
        access = grant(models, 'agent', ACCOUNT, plan['id'])
        agent = AgentService(AIService(models.store, models), tools=Directory())
        try:
            thread = await agent.create_thread(ACCOUNT, PEER, '测试')
            state['mode'] = 'response.output_text.delta'
            job = await agent.submit(thread['id'], ACCOUNT, dict(**submission(plan, '1'), text='你好。'))
            await agent.workers[job['id']]
            prior = agent.run(job['id'])
            with models.store.transaction() as db:
                model_switch.revoke(models, db, models.store.get('model_consent', access['id']))
            grant(models, 'agent', ACCOUNT, plan['id'])
            with pytest.raises(ProviderFailure):
                await agent.resume(job['id'], ACCOUNT)
            assert agent.run(job['id']) == prior
            assert len(state['requests']) == 1
        finally:
            await agent.stop()
    asyncio.run(run())


async def queued_parent(agent, profile, monkeypatch):
    thread = await agent.create_thread(ACCOUNT, PEER, '合成任务', origin='chat')
    # Drive the actual internal steps separately instead of waiting for a graph to choose them.
    queued = []
    monkeypatch.setattr(agent, 'launch', queued.append)
    parent = await agent.submit(thread['id'], ACCOUNT, dict(**submission(profile, 'work'), text='整理笔记'))
    assert queued == [parent['id']]
    return parent


@pytest.mark.parametrize('pinned', [False, True])
def test_internal_calls_share_parent_grant_but_record_their_own_usage(rig, context, monkeypatch, pinned):
    from types import SimpleNamespace
    from langchain_core.messages import HumanMessage
    from wechat_decrypt_tool.ai.deep_backend import TaskBackend
    from wechat_decrypt_tool.ai.deep_context import context_tokens
    from wechat_decrypt_tool.ai.deep_model import DeepChatModel
    from wechat_decrypt_tool.ai.deep_sawtooth import SawtoothSummarization

    async def run():
        models, state = context
        plan = await linked(context)
        save(models, **{'agent' if pinned else 'default': reference(plan)})
        permission = grant(models, 'agent', ACCOUNT, plan['id'])
        agent = AgentService(AIService(models.store, models), tools=Directory())
        try:
            parent = await queued_parent(agent, plan, monkeypatch)
            rid, ver = parent['id'], parent['version']
            scope = dict(conversations=[PEER], start=1, end=20)
            job = dict(id='partition', child_run_id='qa-child', name='核对', role='fact-checker', objective='核对时间')
            child = agent.create_partition_child(parent, job, scope)
            assert child['profile'] == parent['profile'] and child['bound_scope']['conversations'] == [PEER]
            model = DeepChatModel(service=agent, run_id=child['id'], input_version=child['version'])
            assert (await model.ainvoke('核对时间')).content == '合成输出'

            source = 'a' * 24
            text = '下午三点开会'
            parent['evidence'][source] = dict(username=PEER, time=10, sender='测试', text=text)
            agent.workspace.put(rid, ver, 'scope:approved', 'scope', scope)
            agent.workspace.put(rid, ver, 'finding:1', 'finding', dict(text=text * 800, sources=[source]))
            state['output'] = json.dumps(dict(text=text, sources=[source], unresolved=[]))
            reduced = await agent.reduce_plan(parent, dict(id='qa:1', objective='归并', scope_handle='approved'))
            assert reduced['finding_count'] == 1 and reduced['summary'][0]['text'] == text

            backend = TaskBackend(agent, rid, ver)
            facts = [dict(text=text, sources=[source])]
            note = dict(batch_index=1, messages_count=1, sources=[source], facts=facts)
            assert not backend.write('/notes/batch_00001.json', json.dumps(note)).error
            state['output'] = json.dumps(dict(consolidated_facts=facts, unresolved=[]))
            aggregate = await agent.aggregate_stage_notes(parent, force_relay=True)
            assert aggregate['relay_compressed'] and aggregate['total_facts'] == 1
            assert await agent.aggregate_stage_notes(parent, force_relay=True) == aggregate
            assert len(state['requests']) == 3

            state['output'] = text
            summary = DeepChatModel(service=agent, run_id=rid, input_version=ver, purpose='summary')
            compressor = SawtoothSummarization(backend=backend, model=summary, input_capacity=8192,
                summary_capacity=8192, token_counter=context_tokens, summary_attempts=1,
                trigger=('tokens', 6000), keep=('tokens', 1024))
            request = SimpleNamespace(system_message=None, tools=[])
            assert await compressor.summarize_prefix(request, [HumanMessage(content=text)], '合成原文') == text
            state['output'] = f'会议时间：{text} [[{source}]]'
            report = await agent.synthesize_global_report(parent)
            assert report['report_text'] == state['output'] and source in state['requests'][-1]['input'][-1]['content']

            calls = models.store.list('usage')
            assert len(state['requests']) == len(calls) == 5
            assert all(c['account'] == ACCOUNT and c['task_id'] == rid and c['status'] == 'success'
                       and c['feature'] == 'agent' and c['connection_id'] == plan['connection_id']
                       and c['model'] == 'listed' and c['usage']['total_tokens'] == 50 for c in calls)
            assert [c['subtask_id'] for c in calls if c['subtask_id']] == [child['id']]
            assert sorted(c['purpose'] for c in calls) == ['deepagents_agent', 'deepagents_report_synthesis'] + ['deepagents_summary'] * 3
            with models.store.transaction() as db:
                model_switch.revoke(models, db, models.store.get('model_consent', permission['id']))
            with pytest.raises(ProviderFailure):
                await model.ainvoke('权限已撤销')
            with pytest.raises(ProviderFailure):
                await agent.synthesize_global_report(parent)
            assert len(state['requests']) == 5
        finally:
            await agent.stop()
    asyncio.run(run())


@pytest.mark.parametrize('mode', ['overview', 'full'])
@pytest.mark.parametrize('with_vision', [False, True])
def test_agent_scan_uses_only_selected_vision_and_stops_before_unauthorized_page(
        rig, context, monkeypatch, mode, with_vision):
    from io import BytesIO
    from PIL import Image
    from wechat_decrypt_tool.ai import chatgpt, media
    from wechat_decrypt_tool.ai.deep_tools import ChatGateway

    async def run():
        models, state = context
        eye = await linked(context)
        key = eye['connection_id']
        state['catalog'] = [
            dict(slug='listed', visibility='list', display_name='Test model', input_modalities=['image', 'text']),
            dict(slug='text', visibility='list', display_name='Text model', input_modalities=['text'])]
        await chatgpt.catalog(models.store, dict(connection_id=key))
        text = chatgpt.save_model(models, key, 'text', eye['route']['generation'])
        vision = {'agent.vision': reference(eye)} if with_vision else {}
        save(models, default=reference(text), **vision)
        permission = grant(models, 'agent', ACCOUNT, text['id'])
        agent = AgentService(AIService(models.store, models), tools=Directory())
        try:
            parent = await queued_parent(agent, text, monkeypatch)
            gateway = ChatGateway(agent, parent['id'], parent['version'])
            gateway.put('scope:approved', 'scope', dict(conversations=[PEER], start=1, end=20))
            tool = next(t for t in gateway.tools() if t.name == 'analyze_media')
            source = 'b' * 24
            parent['evidence'][source] = dict(username=PEER, time=10, sender='测试', kind='file', anchor='scan', text='scan.pdf')
            pdf = BytesIO()
            Image.new('RGB', (32, 32), 'blue').save(pdf, 'PDF')
            monkeypatch.setattr(media, 'resolve_media', lambda *_: (pdf.getvalue(), '.pdf'))
            args = dict(scope_handle='approved', source=source, question='主色', analysis_mode=mode)
            with pytest.raises(ValueError, match='不在已选范围'):
                await tool.ainvoke(args | {'source': 'c' * 24})
            assert not state['requests']
            if not with_vision:
                with pytest.raises(ProviderFailure) as error:
                    await tool.ainvoke(args)
                assert error.value.reason == 'vision_required' and not state['requests']
                assert not models.store.list('media_cache')
                return
            state['output'] = '合成蓝色扫描图'
            result = await tool.ainvoke(args)
            assert result['available'] and state['output'] in result['analysis']
            assert '缓存' in (await tool.ainvoke(args))['coverage']
            body, = state['requests']
            assert body['model'] == 'listed' and 'data:image/jpeg;base64,' in json.dumps(body)
            audit, = models.store.list('usage')
            assert (audit['role'], audit['feature'], audit['image_count']) == ('vision', 'agent', 1)
            assert audit['task_id'] == parent['id'] and audit['connection_id'] == key
            with models.store.transaction() as db:
                model_switch.revoke(models, db, models.store.get('model_consent', permission['id']))
            with pytest.raises(ProviderFailure, match='获准'):
                await tool.ainvoke(args | {'question': '另一问题'})
            assert len(state['requests']) == 1
        finally:
            await agent.stop()
    asyncio.run(run())
