"""Preview and atomically commit a model change alongside affected background work."""
from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import time
from collections import defaultdict

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .model_access import digest, disclosure, pause_id, plan_scope, recipient
from .model_selection import BINDINGS, FEATURES, SCHEDULED, SelectedModel, binding, reference, resolve_reference, routing
from .providers import ProviderFailure, validate_url
from .schemas import ProviderInput

WAITING = 'waiting_confirmation'
_PROOF_KEY = secrets.token_bytes(32)


class Change(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    version: int = Field(ge=0)
    bindings: dict[str, SelectedModel | None] = Field(default_factory=dict)
    profile_id: str = ''
    revision: int | None = None
    profile: ProviderInput | None = None
    delete: bool = False
    proof: str = ''
    resume: list[str] = Field(default_factory=list)

    @model_validator(mode='after')
    def validate_operation(self):
        if self.profile_id:
            if self.revision is None or self.bindings or self.delete == (self.profile is not None):
                raise ValueError('修改服务时必须指定版本及唯一操作。')
        elif not self.bindings or self.bindings.keys() - BINDINGS or self.delete or self.profile:
            raise ValueError('请选择有效的模型绑定。')
        return self


def write_profile(models, body, old=None):
    profile = body.model_dump(exclude={'catalog_id', 'manual_model'})
    validate_url(profile['base_url'])
    if 'model_overrides' not in body.model_fields_set:
        profile['model_overrides'] = {k: profile[k] for k in ('vision', 'context_window')
                                      if k in body.model_fields_set and profile[k] is not None}
    old = old or {}
    if old.get('provider') == 'chatgpt':
        raise ValueError('ChatGPT 连接不可改为普通 API 服务。')
    if 'compaction_policy' not in body.model_fields_set and old.get('compaction_policy'):
        profile['compaction_policy'] = old['compaction_policy']
    if profile['api_key'] is None:
        if old.get('api_key') and (profile['base_url'].rstrip('/') != old['base_url'].rstrip('/')
                                   or profile['protocol'] != old['protocol']):
            raise ValueError('修改服务地址或协议后，请重新输入密钥再保存')
        profile['api_key'] = old.get('api_key', '')
    profile['revision'] = old.get('revision', 0) + 1
    saved = models.store.put('profile', profile, id=old.get('id'))
    models.metadata.save_capabilities(saved, old, body.catalog_id, manual=body.manual_model)
    return saved


def rule_feature(rule):
    return 'alert' if rule['kind'] == 'alert' else 'schedule'


def rule_choice(store, data, role):
    prefix = 'vision_' if role == 'vision' else ''
    pid = data.get(prefix + 'profile_id')
    if not pid:
        return None
    saved = store.get('profile', pid)
    if not saved:
        raise ProviderFailure('规则引用的模型服务已删除，请重新选择。', reason='unknown_model')
    return SelectedModel(profile_id=pid, model_id=data.get(prefix + 'model_id') or saved['model'],
                         revision=data.get(prefix + 'profile_revision'))


def _background(store, db):
    """Group by actual source so a pinned rule is unaffected by its neighbour's change."""
    from . import referrals
    groups = defaultdict(lambda: dict(data={}, assist=None, jobs=[], waiting=[], versions=[]))
    for rule in store.list('rule'):
        if rule['enabled']:
            group = groups[rule['account'], rule_feature(rule), rule['id']]
            group['data'] = rule
            group['versions'].append((rule['revision'], rule['next_due']))
    for scope in store.list('insight_live_scope'):
        if scope.get('enabled') and scope.get('routing_version') == 1:
            group = groups[scope['account'], 'recognition', '']
            group['versions'].append((scope['id'], scope.get('last_batch_id')))
    for config in store.list('auto_reply_config'):
        for session in config['sessions']:
            if not session['enabled']:
                continue
            assist = session.get('assist')
            for feature in (('auto_reply', 'followup') if assist and assist['follow_up'] else ('auto_reply',)):
                group = groups[config['account'], feature, session['session_id']]
                group.update(data=config, assist=assist)
                group['versions'].append(config['version'])
    service = referrals._service
    run = service.run if service and service.store is store else None
    if run and run.policy.mode == 'agent' and not run.stopped.is_set():
        group = groups[run.account, 'referral', '']
        group['versions'].append(run.id)
        group['data'] = _ref(run.policy.profile.model_dump() if run.policy.profile else None)
    for kind, states in (('task', ('queued', 'failed', 'partial')), ('auto_reply_attempt', ('collecting',)),
                         ('insight_live_batch', ('queued',))):
        rows = db.execute(f"""SELECT body,updated FROM records WHERE kind=? AND
            json_extract(body,'$.status') IN ({','.join('?' for _ in states)}) ORDER BY id""", (kind, *states))
        for row in rows:
            job = json.loads(row[0])
            if kind == 'task':
                if not job.get('rule_id') or (job['status'] != 'queued' and not job.get('retry_at')):
                    continue
                group = groups[job['account'], rule_feature(job), job['rule_id']]
                if not group['data']:
                    group['data'] = job
            elif kind == 'auto_reply_attempt':
                group = groups[job['account'], 'followup' if job.get('follow_up') else 'auto_reply', job['session_id']]
            else:
                group = groups[job['account'], 'recognition', '']
            group['jobs'].append((kind, job['id'], row['updated']))
    # Existing holds also change their proposed destination but must not be held twice.
    for row in db.execute("""SELECT kind, body, updated FROM records
            WHERE kind IN ('task','auto_reply_attempt','insight_live_batch')
            AND json_extract(body,'$.status')=? ORDER BY id""", (WAITING,)):
        job = json.loads(row['body'])
        scope = job.get('rule_id') or job.get('session_id') or ''
        group = groups.get((job['account'], job['held_feature'], scope))
        if group:
            group['waiting'].append((row['kind'], job['id'], row['updated']))
    return groups


def _ref(ref):
    return dict(profile_id=ref['id'], profile_revision=ref['revision'], model_id=ref.get('model_id')) if ref else {}


def _roles(models, config, account, feature, group):
    from .chatgpt import session_for
    data, assist = group['data'], group['assist']
    uses = {'text': (data, 'text')}
    if data.get('media'):
        uses['vision'] = (data, 'vision')
    if assist:
        uses['review'] = (_ref(assist.get('reviewer')), 'text')
        if assist['sources']['images'] == 'vision':
            uses['vision'] = (_ref(assist['sources'].get('vision')), 'text')
    roles = {}
    for role, (record, prefix) in uses.items():
        choice = None
        try:
            choice = rule_choice(models.store, record, prefix)
            if role == 'vision' and not choice and not {'vision', feature + '.vision'} & config.bindings.keys():
                choice = rule_choice(models.store, data, 'text')
            choice = choice or binding(config, feature, role)
            if not choice:
                raise ProviderFailure('未配置')
            if feature in {'auto_reply', 'followup'} and role == 'text' and data.get('profile_id'):
                choice = choice.model_copy(update={k: data.get(k) for k in
                                                    ('reasoning_effort', 'thinking_mode', 'thinking_budget')})
            profile = resolve_reference(models, choice, role)
            detail = disclosure(models.store, account, feature, profile)
            grant = models.store.get('model_consent', detail['id'])
            item = dict(role=role, model=profile['model'], name=profile['name'], profile_id=profile['id'],
                        revision=profile.get('revision'), recipient=detail['recipient'], plan=detail['plan'],
                        permission=detail['granted'], error=detail['restriction'],
                        selection=reference(profile).model_dump(exclude_none=True))
            if role == 'review' and (item['model'], item['recipient']) == (roles['text'].get('model'), roles['text'].get('recipient')):
                item['error'] = '草稿和独立审查不能使用同一模型。'
            if detail['plan'] and feature in SCHEDULED:
                generation = session_for(models.store, profile)['generation']
                if (not grant or data.get('trigger') not in {'daily', 'interval'} or
                        plan_scope(profile, role, generation, grant['stamp']) not in data.get('plan_connections', [])):
                    item['error'] = '需在规则中单独授权此时间表使用套餐'
            item['grant_version'] = digest(grant['stamp']) if grant else None
        except ProviderFailure as exc:
            item = dict(role=role, error=str(exc), permission=False)
            # Sign-out invalidates use, not the destination of queued work or its revocation.
            if isinstance(choice, SelectedModel) and (saved := models.store.get('profile', choice.profile_id)):
                item.update(profile_id=choice.profile_id, name=saved['name'], model=choice.model_id,
                            revision=saved.get('revision'), recipient=recipient(saved))
        roles[role] = item
    return list(roles.values())


def _advance_references(store, saved, old):
    def bump(record, role):
        if not record:
            return False
        prefix = 'vision_' if role == 'vision' else ''
        id_key, version_key = ('id', 'revision') if role == 'ref' else (prefix + 'profile_id', prefix + 'profile_revision')
        if record.get(id_key) != saved['id'] or record.get(version_key) not in {old['revision'], None}:
            return False
        key = prefix + 'model_id'
        model = record.get(key) or old['model']
        if model not in [saved['model'], *saved['saved_models']]:
            return False
        record[version_key], record[key] = saved['revision'], model
        return True

    for rule in store.list('rule'):
        if bump(rule, 'text') | bump(rule, 'vision'):
            rule['revision'] += 1
            store.put('rule', rule)
    for config in store.list('auto_reply_config'):
        updated = bump(config, 'text')
        for session in config['sessions']:
            assist = session.get('assist')
            if assist:
                updated |= bump(assist['reviewer'], 'ref') | bump(assist['sources']['vision'], 'ref')
        if updated:
            config['version'] += 1
            store.put('auto_reply_config', config)


def _apply(models, config, change):
    if config.version != change.version:
        raise ProviderFailure('设置已由其他窗口更新，请刷新。', reason='stale_configuration')
    store = models.store
    if change.profile_id:
        old = store.get('profile', change.profile_id)
        if not old or old.get('revision') != change.revision:
            raise ProviderFailure('模型服务版本已变化，请刷新。', reason='stale_configuration')
        if change.delete:
            models.metadata.save_capabilities(None, old, None)
            store.delete('profile', change.profile_id)
        else:
            saved = write_profile(models, change.profile, old)
            _advance_references(store, saved, old)
            for key, choice in config.bindings.items():
                if (isinstance(choice, SelectedModel) and choice.profile_id == saved['id']
                        and choice.revision == old['revision'] and choice.model_id in [saved['model'], *saved['saved_models']]):
                    config.bindings[key] = choice.model_copy(update={'revision': saved['revision']})
    for key, choice in change.bindings.items():
        if choice is None:
            config.bindings.pop(key, None)
        else:
            role = key.split('.')[-1]
            current = resolve_reference(models, choice, role)
            if current.get('revision') != choice.revision:
                raise ProviderFailure('请使用已保存的模型版本。', reason='stale_configuration')
            config.bindings[key] = reference(current)
    config.version += 1


def proof_for(data):
    return hmac.new(_PROOF_KEY, digest(data).encode(), hashlib.sha256).hexdigest()


def check_proof(token, expected):
    if not token.isascii() or not hmac.compare_digest(token, expected):
        raise ProviderFailure('设置、授权或待处理任务已变化，请重新预览。', reason='stale_configuration')


def _pause(store, key, group, original, *, resume):
    account, feature, scope = key
    token = pause_id(account, feature)
    state = store.get('model_pause', token)
    scopes = set(state['scopes']) if state else set()
    if resume:
        scopes.discard(scope)
    else:
        scopes.add(scope)
    if scopes:
        store.put('model_pause', dict(account=account, feature=feature, scopes=sorted(scopes), created=time.time()), id=token)
    else:
        store.delete('model_pause', token)
    for kind, job_id, updated in group['jobs']:
        job = store.get(kind, job_id)
        if kind == 'auto_reply_attempt':
            job['held_original'] = '；'.join(' · '.join(str(item[k]) for k in ('name', 'model', 'recipient') if k in item)
                                              for item in original)
        job.update(status=WAITING, stage='等待确认', retry_at=0, held_at=time.time(), held_feature=feature)
        store.put(kind, job, account=account)


def revoke(models, db, item):
    store = models.store
    config = routing(store)
    for key, group in _background(store, db).items():
        if key[:2] != (item['account'], item['feature']):
            continue
        roles = _roles(models, config, *key[:2], group)
        if any(role.get('recipient') == item['recipient'] for role in roles):
            _pause(store, key, group, roles, resume=False)
    store.delete('model_consent', item['id'])


def resume(models, account, feature, version):
    store = models.store
    with store.transaction() as db:
        config = routing(store)
        token = pause_id(account, feature)
        saved = store.get('model_pause', token)
        if not saved or config.version != version:
            raise ValueError('暂停状态或模型版本已变化，请刷新。')
        for key, group in _background(store, db).items():
            if key[:2] != (account, feature) or key[2] not in saved['scopes']:
                continue
            for role in _roles(models, config, account, feature, group):
                if role['error'] or not role['permission']:
                    raise ValueError(role['error'] or '该接收方尚未获准，请先授权。')
            if feature in SCHEDULED:
                from .service import next_due
                rule = group['data']
                store.put('rule', rule | {'next_due': next_due(rule)})
        store.delete('model_pause', token)
        return {'paused': False}


def _transition(models, config, groups, current, before, proposal, confirmation, resume, preview, *, required=False):
    store = models.store
    impacts, checks, affected = {}, [], []
    for key, group in groups.items():
        account, feature, scope = key
        after = _roles(models, config, account, feature, current[key])
        if before[key] == after:
            continue
        token = pause_id(account, feature)
        row = impacts.setdefault(token, dict(id=token, account=account, feature=feature, label=FEATURES[feature][0],
                                             previous=[], proposed=[], count=0, waiting=0, can_resume=True))
        for field, items in (('previous', before[key]), ('proposed', after)):
            for item in items:
                if item not in row[field]:
                    row[field].append(item)
        row['count'] += len(group['jobs'])
        row['waiting'] += len(group['waiting'])
        row['can_resume'] &= all(item['permission'] and not item['error'] for item in after)
        checks.append((key, group['versions'], group['jobs'], group['waiting'], store.get('model_pause', token)))
        affected.append((key, token))
    impacts = list(impacts.values())
    proof = proof_for([proposal, impacts, checks])
    if preview:
        return dict(proof=proof, impacts=impacts)
    if impacts or confirmation or required:
        check_proof(confirmation, proof)
    if set(resume) - {row['id'] for row in impacts if row['can_resume']}:
        raise ValueError('无法继续未获授权或未列入预览的功能。')
    for key, token in affected:
        _pause(store, key, groups[key], before[key], resume=token in resume)
    return dict(impacts=impacts)


def scoped(models, db, account, changes, proof, resume, preview):
    """Rule and account editors must honor the same preview and waiting queue as global settings."""
    config = routing(models.store)
    groups, current, before = {}, {}, {}
    for key, group in _background(models.store, db).items():
        if key[0] != account or key[1:] not in changes:
            continue
        data, assist = changes[key[1:]]
        groups[key] = group
        current[key] = group | dict(data=data, assist=assist)
        before[key] = _roles(models, config, account, key[1], group)
    # One account editor submits a single configuration for every affected session.
    data = next(iter(changes.values()))[0] if changes else {}
    proposal = {k: v for k, v in data.items() if k not in {'cursors', 'next_due', 'followups', 'pauses', 'session_versions'}}
    return _transition(models, config, groups, current, before, [account, config.version, proposal], proof, resume, preview)


def switch(models, change, *, preview):
    store = models.store
    with store.transaction() as db:
        config = routing(store)
        groups = _background(store, db)
        before = {k: _roles(models, config, *k[:2], g) for k, g in groups.items()}
        _apply(models, config, change)
        current = _background(store, db) if change.profile_id else groups
        result = _transition(models, config, groups, current, before, change.model_dump(exclude={'proof', 'resume'}),
                             change.proof, change.resume, preview, required=True)
        if preview:
            db.rollback()
            return result
        store.put('model_routing', config.model_dump(exclude_none=True), id='global')
        store.delete('defaults', 'global')
        store.delete('selected_model', 'global')
        return dict(version=config.version, impacts=result['impacts'])
