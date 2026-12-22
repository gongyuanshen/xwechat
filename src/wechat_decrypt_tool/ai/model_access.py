"""Account, purpose and actual destination checks, independent of WeChat send permission."""
from __future__ import annotations

import hashlib
import json
import time
import uuid
from urllib.parse import urlsplit

import httpx

from ..credential_vault import get_credential_vault
from .model_selection import BACKGROUND, FEATURES, SCHEDULED, binding, reference, routing, selected_profile
from .providers import ProviderFailure, model_base_url, validate_url


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def recipient(profile):
    base = profile['base_url']
    validate_url(base)
    if profile.get('provider') == 'chatgpt':
        if base != 'https://api.openai.com/v1' or profile['protocol'] != 'responses' or profile.get('api_key'):
            raise ProviderFailure('ChatGPT 仅允许使用官方套餐连接。', reason='invalid_destination')
        return 'ChatGPT · OpenAI / ' + profile['connection_id']
    return str(httpx.URL(model_base_url(base)))


def restriction(profile, feature):
    # The signed-in plan and an API-key profile can share the same host.
    if feature != 'portrait' or profile.get('provider') == 'chatgpt':
        return ''
    if profile.get('provider') == 'openai' or httpx.URL(profile['base_url']).host.rstrip('.') == 'api.openai.com':
        return '当前 OpenAI API 连接不用于人物分类画像。'
    return ''


def access_key(account, feature, destination):
    if not account or feature not in FEATURES:
        raise ValueError('请选择有效的账号及功能。')
    return digest([account, feature, destination])


def disclosure(store, account, feature, profile):
    target = recipient(profile)
    key = access_key(account, feature, target)
    saved = store.get('model_consent', key)
    label, data = FEATURES[feature]
    return dict(id=key, feature=feature, account=account, label=label, disclosure=data,
                recipient=target, granted=saved is not None, restriction=restriction(profile, feature),
                plan=profile.get('provider') == 'chatgpt',
                loopback=urlsplit(profile['base_url']).hostname in {'127.0.0.1', '::1', 'localhost'})


def consent(store, account, feature, profile, expected_recipient):
    detail = disclosure(store, account, feature, profile)
    if detail['recipient'] != expected_recipient or account in store.revoked_accounts:
        raise ProviderFailure('账号或接收方已变化，请重新确认。', reason='stale_configuration')
    if detail['restriction']:
        raise ProviderFailure(detail['restriction'], reason='purpose_restricted')
    if detail['plan']:
        from .chatgpt import session_for
        session_for(store, profile)
    if not detail['granted']:
        store.put('model_consent', dict(account=account, feature=feature, recipient=expected_recipient,
                  stamp=uuid.uuid4().hex, granted_at=time.time()), id=detail['id'])
    return detail | {'granted': True}


def pause_id(account, feature):
    return digest([account, feature])


def paused(store, account, feature, scope_id=None):
    state = store.get('model_pause', pause_id(account, feature))
    return bool(state and ('' in state['scopes'] or scope_id in state['scopes']))


def plan_scope(profile, role, generation, stamp):
    return digest([profile['connection_id'], generation, role, profile['model'], profile['revision'], stamp])


def bind(models, profile, account, feature, *, role='text', explicit=False, source='user', rule=None, scope_id=None):
    """Bind only server-derived scope. Never accept a route or grant from a request body."""
    target = recipient(profile)
    key = access_key(account, feature, target)
    grant = models.store.get('model_consent', key)
    route = dict(account=account, feature=feature, role=role, explicit=explicit, source=source,
                 recipient=target, stamp=grant['stamp'] if grant else None)
    # Provider-side control adjustments (e.g. a smaller thinking budget on a fragment)
    # never change the user's saved selection.
    route['selection'] = reference(profile).model_dump(exclude_none=True)
    if scope_id:
        route['scope_id'] = scope_id
    if profile.get('provider') == 'chatgpt':
        from .chatgpt import session_for
        route['generation'] = session_for(models.store, profile)['generation']
    if rule:
        route.update(rule_id=rule['id'], rule_revision=rule['revision'], scope_id=rule['id'])
        if source in ('timer', 'threshold'):
            route['due'] = rule['next_due']
    result = profile | {'route': route}
    check(models.store, result, account)
    return result


def target(models, account, feature, *, role='text', explicit=None, source='user', rule=None, scope_id=None):
    profile = selected_profile(models, feature, role, explicit)
    return bind(models, profile, account, feature, role=role, explicit=explicit is not None, source=source, rule=rule, scope_id=scope_id)


def vision_profile(models, text, feature, explicit=None, *, config=None):
    bindings = (config or routing(models.store)).bindings
    if explicit is None and feature + '.vision' not in bindings and 'vision' not in bindings:
        return text if text.get('vision') else {}
    return selected_profile(models, feature, 'vision', explicit, config=config)


def vision_target(models, text, *, explicit=None, rule=None):
    route = text['route']
    vision = vision_profile(models, text, route['feature'], explicit)
    if not vision:
        return {}
    result = bind(models, vision, route['account'], route['feature'], role='vision',
                  explicit=route['explicit'] if vision is text else explicit is not None,
                  source=route['source'], rule=rule, scope_id=route.get('scope_id'))
    if vision is text:
        result['route']['inherits_text'] = True
    return result


def check(store, profile, account):
    route = profile.get('route')
    if not route or route['account'] != account or account in store.revoked_accounts:
        raise ProviderFailure('原请求缺少有效的账号和功能授权，请重新发起。', reason='scope_changed')
    if get_credential_vault().get_status(store.root.parent)['locked']:
        raise ProviderFailure('应用已锁定，模型调用已停止。', reason='locked')
    feature = route['feature']
    why = restriction(profile, feature)
    if why:
        raise ProviderFailure(why, reason='purpose_restricted')
    live = store.get('profile', profile['id'])
    if (not live or live.get('revision') != profile.get('revision') or
            recipient(live) != route['recipient'] or recipient(profile) != route['recipient'] or
            profile['model'] not in (live['model'], *live.get('saved_models', []))):
        raise ProviderFailure('服务或模型版本已变化，请重新确认。', reason='stale_configuration')
    selection = route['selection']
    if (selection['profile_id'] != profile['id'] or selection['model_id'] != profile['model'] or
            selection.get('revision') != profile.get('revision') or live['protocol'] != profile['protocol'] or
            live.get('provider') != profile.get('provider') or (route['role'] == 'vision' and not profile.get('vision'))):
        raise ProviderFailure('任务的模型身份、能力或协议不一致。', reason='scope_changed')
    if route.get('inherits_text'):
        keys = routing(store).bindings
        if feature + '.vision' in keys or 'vision' in keys:
            raise ProviderFailure('视觉模型选择已变化。', reason='scope_changed')
    if not route['explicit']:
        choice = binding(routing(store), feature, route['role'])
        if not choice or choice.model_dump(exclude_none=True) != route['selection']:
            raise ProviderFailure('此功能的模型选择已变化，原任务已停止。', reason='scope_changed')
    if feature in BACKGROUND and paused(store, account, feature, route.get('scope_id')):
        raise ProviderFailure('后台功能已暂停，请在设置 → AI 服务中确认恢复。', reason='paused')
    if route.get('rule_id'):
        rule = store.get('rule', route['rule_id'])
        if (not rule or rule['account'] != account or rule['revision'] != route['rule_revision']
                or (route['source'] in {'timer', 'threshold'} and
                    (not rule['enabled'] or route['due'] > time.time() or
                     route['due'] not in {rule['next_due'], rule.get('last_due')}))):
            raise ProviderFailure('规则已修改、停用或删除。', reason='scope_changed')
    grant = store.get('model_consent', access_key(account, feature, route['recipient']))
    if not grant or route['stamp'] != grant['stamp']:
        raise ProviderFailure(f'{FEATURES[feature][0]}尚未获准向 {route["recipient"]} 发送内容，请在设置 → AI 服务确认。',
                              reason='consent_required')
    if profile.get('provider') == 'chatgpt':
        from .chatgpt import session_for
        session_for(store, profile)
        if feature in SCHEDULED:
            if (route['source'] != 'timer' or not route.get('rule_id') or
                    rule['trigger'] not in {'daily', 'interval'} or
                    plan_scope(profile, route['role'], route['generation'], route['stamp'])
                    not in rule.get('plan_connections', [])):
                raise ProviderFailure('仅允许本人授权的时间表按时使用 ChatGPT 套餐。', reason='schedule_required')
    return route


def audit_scope(profile):
    route = profile['route']
    # Custom URL paths and grant stamps must not be copied to exported usage records.
    return {k: route[k] for k in ('feature', 'role', 'source', 'rule_id', 'rule_revision') if k in route} | {
        'profile_revision': profile.get('revision'), 'connection_id': profile.get('connection_id'),
        'recipient_host': urlsplit(profile['base_url']).netloc, 'recipient_id': digest(route['recipient']),
        'grant_version': digest(route['stamp'])}


def guarded_http(store, profile, checkpoint=None):
    """The credential and content must go to the same validated endpoint, even on redirects."""
    base = httpx.URL(model_base_url(profile['base_url']))

    async def before(request):
        if checkpoint:
            checkpoint()
        check(store, profile, profile['route']['account'])
        url = request.url
        if (url.scheme, url.host, url.port) != (base.scheme, base.host, base.port) or not url.path.startswith(base.path.rstrip('/') + '/'):
            raise ProviderFailure('请求目的地与已授权的模型地址不一致。', reason='invalid_destination')

    if profile.get('provider') == 'chatgpt':
        from . import chatgpt
        return chatgpt._client(chatgpt.RESOURCE, timeout=90, event_hooks={'request': [before]})
    # The locked Anthropic SDK rejects legacy httpx transports.
    if profile['protocol'] == 'anthropic':
        from httpx2 import AsyncClient
    else:
        from httpx import AsyncClient
    return AsyncClient(trust_env=False, follow_redirects=False, timeout=90, event_hooks={'request': [before]})
