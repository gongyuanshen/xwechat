"""Isolated companion to the type-only minutes export; never uses external credentials."""
from contextlib import asynccontextmanager
import json
from time import sleep, time

from test_chat_minutes import _completion, _loopback
from wechat_decrypt_tool.ai import model_access, model_switch
from wechat_decrypt_tool.ai.model_selection import reference
from wechat_decrypt_tool.ai.service import AIService
from wechat_decrypt_tool.ai.storage import AIStore


def stream_reply(body, text):
    packet = dict(id='fixture', object='chat.completion.chunk', created=1, model=body['model'],
                  choices=[dict(index=0, delta=dict(content=text), finish_reason='stop')],
                  usage={'prompt_tokens': 80, 'completion_tokens': 25, 'total_tokens': 105})
    return 200, {}, ('data: ' + json.dumps(packet) + '\n\ndata: [DONE]\n\n').encode()


def respond(body, attempts):
    content = body['messages'][-1]['content']
    prompt = content if isinstance(content, str) else content[0]['text']
    if body.get('stream'):
        for scope in ('chat', 'agent'):
            if 'QA_AGENT_' + scope in json.dumps(body['messages']):
                attempts.append(scope)
                if attempts.count(scope) == 1:
                    sleep(3)
                return stream_reply(body, '合成问答完成：' + scope)
        payload = json.loads(prompt.split('DATA\n', 1)[1])
        item, = payload['messages']
        assert not payload['context'] and not payload['portraits']
        if item['text'].startswith('slow-'):
            sleep(2)
        source = 'unknown' if item['text'] == 'bad-source' else item['source']
        label = dict(source=source, sources=[source], emotion=None, intent='询问', reason='合成理由')
        return stream_reply(body, json.dumps(dict(labels=[label])))
    if prompt.startswith('连接测试'):
        result = _completion(body, {})
        result[2]['choices'][0]['message']['content'] = '连接成功，绿色。'
        return result
    return _completion(body, {'overview': 'Summary of the synthetic snapshot'})


@asynccontextmanager
async def unified_suite(output, manifest, profile_id, second):
    data = json.loads(manifest.read_text(encoding='utf-8'))
    account, peer = data['account'], data['peer']
    store = AIStore()
    assert store.root.resolve().is_relative_to(manifest.parent)
    # Keep the public metadata refresh offline as well as the two model transports.
    (store.root / 'models-dev.json').write_text(json.dumps(dict(updated_at=time(), data={})), encoding='utf-8')
    ai = AIService(store)
    prior = store.get('profile', profile_id)
    change = model_switch.Change(version=0, bindings={'default': reference(prior)})
    proof = model_switch.switch(ai.models, change, preview=True)['proof']
    model_switch.switch(ai.models, change.model_copy(update={'proof': proof}), preview=False)
    permit = model_access.consent(store, account, 'schedule', prior, model_access.recipient(prior))
    rule = await ai.save_rule(dict(account=account, name='Synthetic interval', conversations=[peer],
        enabled=True, range=dict(mode='since'), media=False, notify=False, routing_version=1,
        trigger='interval', interval_seconds=86400))
    latest, = ai.reader(account, peer, 0, int(time()), 1)['messages']
    due = store.put('rule', rule | {'next_due': time() - 1, 'cursors': {peer: {'time': latest['time'], 'ids': []}}})
    task = await ai.run_rule(due)
    assert task and task['status'] == 'queued'
    # A valid queued timer may run on startup. Revoke before claim to exercise a real durable hold.
    with store.transaction() as db:
        model_switch.revoke(ai.models, db, store.get('model_consent', permit['id']))
    assert store.get('task', task['id'])['status'] == model_switch.WAITING
    choices = [dict(id='qa-text', context_window=32768, vision=False),
               dict(id='qa-vision', context_window=65536, vision=True)]
    attempts = []
    with _loopback(lambda body: respond(body, attempts), catalog=choices) as (url, requests):
        data['unified'] = dict(url=url, second=second, task=task['id'])
        manifest.write_text(json.dumps(data), encoding='utf-8')
        try:
            yield
        finally:
            wire = [dict(url=url, endpoint=path, model=body['model'], stream=bool(body.get('stream')),
                         image=any(isinstance(p, dict) and p['type'] == 'image_url' for p in body['messages'][-1]['content']))
                    for path, _, body in requests]
            usage = [{key: item.get(key) for key in ('account', 'feature', 'role', 'model', 'source', 'status', 'usage',
                      'recipient_host', 'profile_revision', 'task_id', 'error_code')}
                     for item in store.list('usage')]
            evidence = dict(scripted=True, requests=wire, agent_attempts=attempts, usage=usage, task=store.get('task', task['id'])['status'])
            (output / 'unified-wire.json').write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding='utf-8')
        assert all(row['endpoint'] == '/v1/chat/completions' for row in wire)
        assert evidence['task'] == 'completed'
        assert [row['model'] for row in wire if row['image']] == ['qa-vision']
        assert attempts == ['chat'] * 3 + ['agent'] * 3
        assert sum(row['stream'] for row in wire) == 10
        assert len(wire) == 12
        assert len(usage) == 14
        assert all(u['recipient_host'] == url.split('/')[2] for u in usage if u['feature'] != 'minutes')
        agent = [u for u in usage if u['feature'] == 'agent']
        assert all(u['account'] == account and u['model'] == 'qa-text' for u in agent)
        assert sorted(u['status'] for u in agent) == ['cancelled'] * 2 + ['success'] * 4
        assert sorted(u['status'] for u in usage if u['feature'] == 'trial') == ['cancelled', 'failed', 'success', 'success']
        assert not store.list('insight_message') and not store.list('insight_task')
        assert len([u for u in usage if u['account'] == second]) == 1
        assert [u['model'] for u in usage if u['feature'] == 'schedule'] == ['qa-text']
