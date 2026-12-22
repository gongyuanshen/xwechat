"""Exercise model QA entry points using synthetic HTTP responses, not model inference."""
import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from test_chat_minutes import _completion
from test_chat_export_formats import ACCOUNT, PEER, rig


@pytest.fixture
def cli(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    import ai_validation
    monkeypatch.setattr(ai_validation, 'ROOT', tmp_path)
    monkeypatch.setenv('WECHAT_TOOL_DATA_DIR', str(tmp_path))
    monkeypatch.setenv('WECHAT_TOOL_OUTPUT_DIR', str(tmp_path / 'output'))
    monkeypatch.setenv('QA_TEST_TOKEN', 'synthetic-never-persist')
    url = 'http://127.0.0.1:8935/v1'
    config = tmp_path / 'tmp' / 'qa.json'
    config.parent.mkdir()
    config.write_text(json.dumps(dict(name='local test', provider='custom', protocol='openai',
                          base_url=url, model='fixture', context_window=65536)), encoding='utf-8')
    calls = []
    def respond(request):
        assert str(request.url) == url + '/chat/completions'
        assert request.headers['Authorization'] == 'Bearer synthetic-never-persist'
        body = json.loads(request.content)
        calls.append(body['model'])
        if body.get('stream'):
            packet = dict(id='fixture', object='chat.completion.chunk', created=1, model=body['model'],
                choices=[dict(index=0, delta={'content': 'QA 周五19:30，预算2400，12人；待确认餐厅，羽毛球未订。'}, finish_reason='stop')])
            return httpx.Response(200, headers={'content-type': 'text/event-stream'},
                                  text='data: ' + json.dumps(packet) + '\n\ndata: [DONE]\n\n')
        answer = dict(day='周五', clock='19:30', budget=2400, people=12, second_topic='羽毛球',
                      pending='待确认餐厅', excluded_group='乙群')
        return httpx.Response(200, json=_completion(body, answer)[2])

    monkeypatch.setattr(httpx.AsyncHTTPTransport, 'handle_async_request',
                        httpx.MockTransport(respond).handle_async_request)
    args = SimpleNamespace(model_config=config, api_key_env='QA_TEST_TOKEN', approve_recipient=url,
                           output=tmp_path / 'qa-output')
    return args, calls


def test_qa_requires_a_named_service_and_does_not_persist_test_credentials(cli):
    from ai_validation import agent_model, AcceptanceSetupError
    from wechat_decrypt_tool.ai.storage import AIStore
    args, calls = cli
    first = AIStore(args.output / 'first')
    url = args.approve_recipient
    args.approve_recipient = 'http://127.0.0.1:8936/v1'
    with pytest.raises(AcceptanceSetupError, match='Approve'):
        agent_model(args, first, 'a')
    assert not first.list('model_consent') and not calls
    args.approve_recipient = url
    store = AIStore(args.output / 'second')
    models, profile, selection = agent_model(args, store, 'a')
    assert selection['selected_model']['profile_id'] == profile['id']
    assert selection['routing_version'] == 1
    assert not store.get('profile', profile['id'])['api_key']
    assert profile['api_key'] == 'synthetic-never-persist'
    assert not calls


def test_qa_drives_durable_compaction_and_restores_without_another_call(cli):
    from verify_ai_compaction import verify
    args, calls = cli
    assert asyncio.run(verify(args))
    assert calls == ['fixture'] * 3
    assert all(b'synthetic-never-persist' not in f.read_bytes() for f in args.output.rglob('*') if f.is_file())


def test_context_tool_only_reads_the_named_isolated_account(rig, cli, tmp_path):
    import shutil
    from ai_validation import AcceptanceSetupError, synthetic_data
    from verify_agent_context import verify

    args, calls = cli
    args.data_dir = tmp_path / 'tmp' / 'synthetic'
    args.state_dir = args.output / 'context'
    args.account, args.username = ACCOUNT, PEER
    args.resume_run, args.refresh_answer = '', False
    args.question, args.followup = '请试写一句话。', []
    original = tmp_path / 'profile'
    with pytest.raises(AcceptanceSetupError, match='synthetic'):
        synthetic_data(original, ACCOUNT)
    shutil.copytree(original, args.data_dir)
    with pytest.raises(AcceptanceSetupError, match='synthetic'):
        synthetic_data(args.data_dir, '../' + ACCOUNT)
    assert not calls
    asyncio.run(verify(args))
    report = args.state_dir / 'verification.json'
    first = json.loads(report.read_text(encoding='utf-8'))['runs'][0]
    assert first['status'] == 'completed'
    args.resume_run, args.refresh_answer = first['id'], True
    asyncio.run(verify(args))
    runs = json.loads(report.read_text(encoding='utf-8'))['runs']
    assert len(runs) == 2 and runs[0]['id'] != runs[1]['id']
    assert runs[1]['status'] == 'completed' and calls == ['fixture'] * 2
