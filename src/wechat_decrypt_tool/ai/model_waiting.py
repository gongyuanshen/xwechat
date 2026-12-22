"""One-time confirmation of a held operation. A settings change never implies replay."""
from __future__ import annotations

import json
import time
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from . import model_access, model_switch
from .model_selection import FEATURES, routing
from .providers import ProviderFailure, public_profile
from .service import rule_scope, summary_feature
from .auto_reply import ATTEMPT, AutoReplyError
from .model_switch import WAITING
from ..snapshot_registry import account_work
from ..app_paths import get_output_dir

LIVE = 'insight_live_batch'
KINDS = ('task', LIVE, ATTEMPT)


class Resume(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    account: str
    feature: str
    version: int = Field(ge=0)


class Confirmation(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    account: str
    id: str
    kind: str
    proof: str
    discard: bool = False


def _when(stamp):
    return datetime.fromtimestamp(stamp).strftime('%Y-%m-%d %H:%M:%S')


def _names(profiles):
    names = {'text': '文本', 'vision': '视觉', 'review': '审查'}
    return '；'.join(f"{names[role]}：{profile['name']} · {profile['model']} · {model_access.recipient(profile)}"
                    for role, profile in profiles.items() if profile) or '排队时尚未调用模型'


def _task_route(ai, job):
    if not job.get('input_digest'):
        raise ValueError('旧任务没有可校验的消息快照，请放弃此项并重新选择范围。')
    rule = None
    if job['rule_id']:
        rule = ai.store.get('rule', job['rule_id'])
        if (not rule or rule['account'] != job['account'] or not rule['enabled'] or
                (job.get('rule_scope') != rule_scope(rule) if job.get('rule_scope') else
                 job['rule_revision'] != rule['revision'])):
            raise ValueError('原规则已删除、停用或范围发生变化，不可自动重建。')
    # Confirmation of a backlog item is not the firing of an authorized timer.
    return ai.snapshot_models(rule or job, rule, source='confirmed'), rule


def _resolve(ai, kind, job):
    if kind == 'task':
        return _task_route(ai, job)
    if kind == LIVE:
        from .insights import get_insight_service
        live = get_insight_service().live
        if live.store is not ai.store:
            raise ValueError('识别服务已切换。')
        scope, profile = live.scope(job | {'selected_model': None})
        saved = ai.store.get('insight_live_scope', scope['preference_id'])
        if not saved or not saved['enabled'] or live.parent.stopping:
            raise ValueError('原会话已停用识别。')
        if job['id'] in live.jobs or scope['self_username'] != job['self_username']:
            raise ValueError('会话身份已变化或旧任务尚未退出。')
        if any(b['username'] == job['username'] and b['status'] in ('queued', 'running')
               for b in live._batches(job['account'])):
            raise ValueError('原会话已有批次，请等待完成。')
        if any(live._cached(scope, ref) for ref in job['messages']):
            raise ValueError('部分消息已有结果，禁止重复分析。')
        bound = model_access.bind(ai.models, profile, job['account'], 'recognition', source='incoming')
        return {'text': public_profile(bound)}, (live, scope, saved, bound)
    from .auto_reply import get_auto_reply_service
    auto = get_auto_reply_service()
    if auto.store is not ai.store:
        raise ValueError('自动回复服务已切换。')
    config, session = auto.confirmable(job)
    profiles = auto._targets(config, session, job.get('follow_up', False))
    snapshots = {role: public_profile(p) for role, p in zip(('text', 'review', 'vision'), profiles) if p}
    return snapshots, (auto, config, session)


def _row(ai, kind, job):
    account, feature = job['account'], job['held_feature']
    original = {}
    if kind == 'task':
        if feature != summary_feature(job):
            raise ValueError('等待任务来源不一致。')
        scope = '、'.join(job['conversations']) + ' · 截止 ' + _when(job['range']['end'])
        span = job['range']
        if span['mode'] == 'count':
            scope += f" · 最近 {span['count']} 条"
        elif span['start'] is not None:
            scope += ' · 起始 ' + _when(span['start'])
        else:
            scope += ' · 上次进度以来'
        original = job['models']
    else:
        scope = job['username' if kind == LIVE else 'session_id']
        messages = job['messages']
        if messages:
            scope += f" · {len(messages)} 条 · {_when(messages[0]['time'])} 至 {_when(messages[-1]['time'])}"
        if kind == LIVE:
            original = {'text': job['model']}
        else:
            scope += ' · 继续后将按原有自动回复和审查规则处理，可能发送微信消息。'
            if job.get('follow_up'):
                scope += ' · 静默跟进：' + job['day']
    data = dict(account=account, kind=kind, feature=feature, label=FEATURES[feature][0], id=job['id'],
                original=job.get('held_original') or _names(original), scope=scope, destination='', error='')
    profiles, context, identity = {}, None, None
    try:
        profiles, context = _resolve(ai, kind, job)
        data['destination'] = _names(profiles)
        if kind == ATTEMPT:
            auto, config, session = context
            identity = [auto.run_id, auto.session_runs[session['session_id']], config['version']]
        elif kind == LIVE:
            identity = context[2]
    except (ValueError, ProviderFailure, AutoReplyError) as exc:
        data['error'] = str(exc)
    data['proof'] = model_switch.proof_for([job, routing(ai.store).version, profiles, identity, data])
    return data, profiles, context


def waiting(ai, account):
    with ai.store.connection() as db:
        rows = db.execute("""SELECT kind,body FROM records WHERE account=? AND kind IN (?,?,?)
                             AND json_extract(body,'$.status')=? ORDER BY updated""", (account, *KINDS, WAITING)).fetchall()
        return [_row(ai, row['kind'], json.loads(row['body']))[0] for row in rows]


def _current(ai, decision):
    if decision.kind not in KINDS or decision.account in ai.store.revoked_accounts:
        raise ValueError('无效的账号或任务类型。')
    job = ai.store.get(decision.kind, decision.id)
    if not job or job['account'] != decision.account or job['status'] != WAITING:
        raise ValueError('任务不属于当前账号或已处理。')
    row, snapshots, context = _row(ai, decision.kind, job)
    model_switch.check_proof(decision.proof, row['proof'])
    if row['error'] and not decision.discard:
        raise ValueError(row['error'])
    return job, snapshots, context


async def confirm(ai, decision):
    kind = decision.kind
    with ai.store.transaction():
        job, _, context = _current(ai, decision)
        if decision.discard:
            ai.store.put(kind, job | dict(status='discarded', stage='已明确放弃', finished_at=time.time()))
            return {'id': job['id'], 'status': 'discarded'}
    with account_work(get_output_dir() / 'databases' / decision.account):
        if kind == 'task':
            original = ai.store.get('prepared', job['id'])
            await ai.verify_prepared(job, original)
        elif kind == LIVE:
            live = context[0]
            await live._thread(job['account'], live._read, job, held=True)
        else:
            await context[0].verify_held(job, context[2])
        with ai.store.transaction():
            job, snapshots, context = _current(ai, decision)
            if kind == 'task':
                rule = context
                ai.requeue(job, snapshots, 'confirmed', rule_revision=rule['revision'] if rule else None)
            elif kind == LIVE:
                live, scope, saved, bound = context
                batch = live.restore(job, scope, saved, snapshots['text'])
            else:
                context[0].restore_held(job, snapshots)
        if kind == LIVE:
            live.launch(batch, bound)
    return {'id': job['id'], 'status': 'collecting' if kind == ATTEMPT else 'queued'}
