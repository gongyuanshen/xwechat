"""One saved model registry and one set of role bindings. No implicit first model."""
from __future__ import annotations

from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .providers import ProviderFailure

# Titles and disclosures are also the authoritative list used by the settings UI.
FEATURES = {
    'agent': ('Agent 对话', '问题、选定聊天上下文、附件、工具结果、专员协作和报告'),
    'library': ('资料库与专题问答', '问题、专题版本、选定材料、引用和报告'),
    'summary': ('手动总结', '所选消息、发言人、时间、引用和分段摘要'),
    'schedule': ('定时总结', '时间表内的会话消息、发言人、时间、引用和增量摘要'),
    'alert': ('关注提醒', '提醒条件、增量消息、匹配上下文及引用'),
    'minutes': ('聊天纪要', '所选消息文本或类型、发言人、时间、引用编号及分段纪要'),
    'draft': ('输入框 AI 建议', '最近对话和拟回复的消息，仅生成可编辑草稿'),
    'preview': ('拟人回复试写', '最近对话、风格、选定关联资料、知识包、专员及启用的联系人记忆片段'),
    'auto_reply': ('好友来信自动回复', '来信及对话上下文、风格、关联资料、知识包、专员、启用的记忆；审查还会收到草稿'),
    'followup': ('主动跟进', '对话、跟进计划及启用的风格、关联资料和记忆；审查还会收到草稿'),
    'recognition': ('新消息情感与意图', '会话中对方的消息、关联上下文和来源编号'),
    'portrait': ('人物分类画像', '所选成员的聊天记录、特征、行为、标签及引用证据'),
    'referral': ('转介绍辅助判断', '申请人标识、昵称、验证内容、推荐原文及相关消息'),
    'connection': ('连接测试', '合成测试提示词及可选的纯色图片'),
    'trial': ('识别效果测试', '本次主动提交的预设或自定义测试文本和临时编号'),
}
VISION = {'agent', 'library', 'summary', 'schedule', 'alert', 'preview', 'auto_reply', 'followup'}
REVIEW = {'auto_reply', 'followup'}
SCHEDULED = {'schedule', 'alert'}
BACKGROUND = {'recognition', 'auto_reply', 'followup', 'referral', *SCHEDULED}
BINDINGS = {'default', 'vision', 'review', *FEATURES,
            *(f'{name}.vision' for name in VISION), *(f'{name}.review' for name in REVIEW)}


class SelectedModel(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    profile_id: str = Field(min_length=1, max_length=200)
    model_id: str = Field(min_length=1, max_length=200)
    revision: int | None = Field(None, gt=0)
    reasoning_effort: str | None = Field(None, max_length=40)
    thinking_mode: Literal['enabled', 'disabled'] | None = None
    thinking_budget: int | None = Field(None, ge=0, le=10000000)


class MissingDefault(BaseModel):
    """A legacy profile ID with no model ID; not an instruction to inherit."""
    model_config = ConfigDict(extra='forbid', strict=True)
    profile_id: str = Field(min_length=1, max_length=200)
    unavailable: Literal[True]


class Routing(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    version: int = Field(ge=0)
    bindings: dict[str, SelectedModel | MissingDefault]

    @model_validator(mode='after')
    def check_keys(self):
        if self.bindings.keys() - BINDINGS:
            raise ValueError('存在未知功能或模型角色')
        return self


def reference(profile):
    return SelectedModel(profile_id=profile['id'], model_id=profile['model'],
                         revision=profile.get('revision'), reasoning_effort=profile.get('reasoning_effort'),
                         thinking_mode=profile.get('thinking_mode'), thinking_budget=profile.get('thinking_budget'))


def routing(store):
    saved = store.get('model_routing', 'global')
    if saved is not None:
        return Routing.model_validate({k: v for k, v in saved.items() if k != 'id'})
    # Never infer consent or a default from an old, conflicting Agent selection.
    legacy = store.get('selected_model', 'global')
    defaults = store.get('defaults', 'global')
    bindings = {}
    for role, key in (('default', 'text'), ('vision', 'vision')):
        if defaults is None or defaults.get(key, '') == '':
            continue
        profile = store.get('profile', defaults[key])
        bindings[role] = reference(profile) if profile else MissingDefault(profile_id=defaults[key], unavailable=True)
    if legacy:
        if legacy.get('unavailable'):
            bindings.pop('default', None)
        else:
            choice = SelectedModel.model_validate({k: v for k, v in legacy.items() if k != 'id'})
            profile = store.get('profile', choice.profile_id)
            if (not profile or (defaults and defaults.get('text') and
                    (choice.profile_id != defaults['text'] or choice.model_id != profile['model']))):
                bindings.pop('default', None)
            else:
                bindings['default'] = choice.model_copy(update={'revision': profile.get('revision')})
    return Routing(version=0, bindings=bindings)


def binding(config, feature, role='text'):
    if feature not in FEATURES or role not in {'text', 'vision', 'review'}:
        raise ValueError('未知功能或模型角色')
    if feature == 'connection' and role == 'vision':
        # A connection test checks the chosen service itself, never a separate visual helper.
        return config.bindings.get(feature) or config.bindings.get('default')
    if role != 'text':
        specific = f'{feature}.{role}'
        if specific not in BINDINGS:
            raise ValueError('此功能不支持该模型角色')
        if specific in config.bindings or role in config.bindings:
            return config.bindings.get(specific) or config.bindings[role]
        if role == 'review':
            return None
    return config.bindings.get(feature) or config.bindings.get('default')


def resolve_reference(models, choice, role='text'):
    if isinstance(choice, MissingDefault):
        raise ProviderFailure('原默认服务已删除，请在设置 → AI 服务重新选择。', reason='unknown_model')
    profile = models.resolve_turn(choice.profile_id, choice.model_id, reasoning_effort=choice.reasoning_effort,
                                  thinking_mode=choice.thinking_mode, thinking_budget=choice.thinking_budget)
    if choice.revision is not None and choice.revision != profile.get('revision'):
        raise ProviderFailure('模型配置版本已变化，请刷新后重新选择。', reason='stale_configuration')
    if profile.get('provider') == 'chatgpt':
        from .chatgpt import session_for
        session_for(models.store, profile)
    if role == 'vision' and not profile.get('vision'):
        raise ProviderFailure('当前模型不支持图片，请在设置 → AI 服务指定视觉模型。', reason='vision_required')
    return profile


def selected_profile(models, feature, role='text', explicit=None, *, config=None):
    choice = explicit or binding(config or routing(models.store), feature, role)
    title = FEATURES[feature][0]
    if not choice:
        label = {'vision': '视觉', 'review': '独立审查', 'text': '文本'}[role]
        raise ProviderFailure(f'{title}没有可用的{label}模型，请前往设置 → AI 服务。', reason='selection_required')
    try:
        return resolve_reference(models, choice, role)
    except ProviderFailure as exc:
        raise ProviderFailure(f'{title}：{exc}', reason=exc.reason) from None


def profile_choices(store):
    from .chatgpt import session_for

    # A disconnected plan remains removable and its grants revocable, never a model choice.
    available, inactive = [], []
    for profile in store.list('profile'):
        if profile.get('provider') == 'chatgpt':
            try:
                session_for(store, profile)
            except ProviderFailure as exc:
                item = {k: profile[k] for k in ('id', 'name', 'provider', 'model', 'revision')}
                inactive.append(item | {'unavailable': str(exc)})
                continue
        available.append(profile)
    return available, inactive


def settings_view(models):
    config = routing(models.store)
    effective, errors = {}, {}
    for feature in FEATURES:
        roles = ['text']
        if feature in VISION and ('vision' in config.bindings or feature + '.vision' in config.bindings):
            roles.append('vision')
        if feature in REVIEW:
            roles.append('review')
        for role in roles:
            key = feature if role == 'text' else feature + '.' + role
            try:
                effective[key] = reference(selected_profile(models, feature, role, config=config)).model_dump(exclude_none=True)
            except ProviderFailure as exc:
                errors[key] = str(exc)
    features = {name: dict(label=label, disclosure=scope, vision=name in VISION, review=name in REVIEW,
                           background=name in BACKGROUND) for name, (label, scope) in FEATURES.items()}
    return {**config.model_dump(exclude_none=True), 'effective': effective, 'errors': errors, 'features': features}
