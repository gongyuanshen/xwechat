"""models.dev 公共能力目录；请求不携带服务密钥或聊天内容。"""
import asyncio
import json
import hashlib
import time
import uuid
from urllib.parse import urlparse, quote

import httpx

PROVIDER_IDS = {
    'claude': 'anthropic', 'gemini': 'google', 'kimi': 'moonshotai-cn',
    'qwen': 'alibaba-cn', 'zhipu': 'zhipuai', 'doubao': 'volcengine',
    'siliconflow': 'siliconflow-cn',
}

# 原生 SDK 供应商在 models.dev 中省略 api；复用官方入口做服务匹配，不补造模型档位。
CATALOG_DEFAULT_APIS = {
    'openai': 'https://api.openai.com/v1', 'anthropic': 'https://api.anthropic.com',
    'google': 'https://generativelanguage.googleapis.com', 'groq': 'https://api.groq.com/openai/v1',
    'mistral': 'https://api.mistral.ai/v1',
}


def catalog_api(provider, entry):
    return entry.get('api') or CATALOG_DEFAULT_APIS.get(provider, '')


def documented_metadata(profile, model):
    """仅补充官方文档明确确认、公共目录可能未列出的能力。"""
    endpoint = urlparse(profile.get('base_url', ''))
    # Bailian Beijing documents JSON Schema for these Chat Completions models, including thinking mode.
    if (profile.get('protocol') == 'openai' and endpoint.scheme == 'https'
            and endpoint.hostname == 'dashscope.aliyuncs.com' and endpoint.port in (None, 443)
            and endpoint.path.rstrip('/') in ('/compatible-mode/v1', '/compatible-mode/v1/chat/completions', '/compatible-mode/v1/models')
            and model in ('deepseek-v4.1-flash', 'deepseek-v4.1-flash-1017')):
        return {'structured_output': True,
                'documentation_url': 'https://help.aliyun.com/zh/model-studio/qwen-structured-output'}
    # DeepSeek 官方思考模式开关；deepseek-flash 别名也通过官方接口实测确认。
    if (profile.get('protocol') == 'openai' and endpoint.scheme == 'https'
            and endpoint.hostname == 'api.deepseek.com' and endpoint.port in (None, 443)
            and endpoint.path.rstrip('/') in ('', '/v1', '/v1/chat/completions', '/v1/models')
            and model in ('deepseek-flash', 'deepseek-v4-flash', 'deepseek-v4-pro', 'deepseek-v4-flash-vision-exp')):
        return {'thinking_types': ['enabled', 'disabled'], 'thinking_default': 'enabled',
            'thinking_documentation_url': 'https://api-docs.deepseek.com/guides/thinking_mode/'}
    # 不将官方接口的能力套到同名代理模型，也不按模型前缀推断新版本。
    if (profile.get('protocol') == 'openai' and endpoint.scheme == 'https'
            and endpoint.hostname == 'api.xiaomimimo.com'
            and endpoint.port in (None, 443)
            and endpoint.path.rstrip('/') in ('', '/v1', '/v1/chat/completions', '/v1/models')
            and model in ('mimo-v2.5', 'mimo-v2.5-pro', 'mimo-v2.6-flash', 'mimo-v2.6-pro', 'mimo-v2.6-pro-ultraspeed')):
        if model in ('mimo-v2.6-flash', 'mimo-v2.6-pro', 'mimo-v2.6-pro-ultraspeed'):
            return {
                'structured_output': True,
                'documentation_url': 'https://mimo.mi.com/docs/en-US/quick-start/usage-guide/text-generation/structured-output',
            }
        return {
            'structured_output': True,
            'tool_call': True,
            'reasoning_content_required': True,
            'limit': {'context': 1048576, 'output': 131072},
            'limits_documentation_url': 'https://mimo.mi.com/docs/en-US/quick-start/summary/model',
            'thinking_types': ['enabled', 'disabled'],
            'thinking_default': 'enabled',
            'thinking_documentation_url': 'https://platform.xiaomimimo.com/docs/en-US/usage-guide/passing-back-reasoning_content',
            'documentation_url': 'https://mimo.mi.com/docs/en-US/quick-start/usage-guide/text-generation/structured-output',
        }
    return {}


class ModelCatalog:
    def __init__(self, root, store=None):
        self.store = store
        self.previews = {}
        self.notice = ''
        self.path = root / 'models-dev.json'
        self.data, self.checked_at, self.updated_at = {}, 0, 0
        self.lock = asyncio.Lock()
        self.refresh_task = None
        try:
            raw = self.path.read_text(encoding='utf-8')
        except FileNotFoundError:
            return
        cached = json.loads(raw)
        if not isinstance(cached['data'], dict) or type(cached['updated_at']) not in (int, float):
            raise ValueError('公共模型目录缓存格式无效。')
        self.data = cached['data']
        self.updated_at = self.checked_at = cached['updated_at']

    def refresh_in_background(self):
        """界面优先读取本地配置，目录更新不占用提交消息的关键路径。"""
        if self.refresh_task is None or self.refresh_task.done():
            self.refresh_task = asyncio.create_task(self.refresh())

    async def refresh(self):
        async with self.lock:
            if time.time() - self.checked_at < (86400 if self.data else 300):
                return
            self.checked_at = time.time()
            try:
                async with httpx.AsyncClient(timeout=10, follow_redirects=False) as client:
                    response = await client.get('https://models.dev/api.json')
                    response.raise_for_status()
                    data = response.json()
                if not isinstance(data, dict) or not any(isinstance(p, dict) and isinstance(p.get('models'), dict) for p in data.values()):
                    raise ValueError('公共目录未提供模型数据。')
                updated = time.time()
                temporary = self.path.with_suffix('.tmp')
                temporary.write_text(json.dumps({'data': data, 'updated_at': updated}, ensure_ascii=False), encoding='utf-8')
                temporary.replace(self.path)
                self.data, self.updated_at, self.notice = data, updated, ''
            except (httpx.HTTPError, OSError, ValueError) as exc:
                # An optional public catalog is not the user's chosen inference service.
                detail = '保留上次目录。' if self.data else '没有可用缓存。'
                self.notice = f'公共模型目录更新失败（{type(exc).__name__}）。{detail}可手动配置模型能力。'

    def lookup(self, profile, model=None):
        if profile.get('provider') == 'chatgpt':
            # API key prices and capabilities do not describe the subscribed workspace.
            return None
        model = model or profile.get('model', '')
        provider = PROVIDER_IDS.get(profile.get('provider'), profile.get('provider'))
        host = urlparse(profile.get('base_url', '')).hostname
        # 优先按实际接口主机匹配，避免自定义代理误用官方供应商的价格和窗口。
        matches = []
        path = urlparse(profile.get('base_url', '')).path.rstrip('/')
        for key, value in self.data.items():
            if not isinstance(value, dict):
                continue
            endpoint = urlparse(catalog_api(key, value))
            prefix = endpoint.path.rstrip('/')
            if host and endpoint.hostname == host and (path == prefix or path.startswith(prefix + '/') or not prefix):
                matches.append((len(prefix), key))
        if matches:
            provider = max(matches, key=lambda match: (match[0], match[1] == provider))[1]
        entry = self.data.get(provider, {})
        item = entry.get('models', {}).get(model)
        match_kind = 'provider'
        if not isinstance(item, dict) and provider in (None, '', 'custom', 'ollama', 'lmstudio'):
            # 自定义兼容接口仅使用唯一精确匹配；不靠名称前缀猜测模型系列或版本。
            matches = []
            for key in ('openai', 'anthropic', 'google', 'deepseek', 'moonshotai', 'alibaba', 'zhipuai', 'mistral', 'xai', 'groq'):
                candidate = self.data.get(key, {})
                candidate_id = model.removeprefix(key + '/')
                candidate_item = candidate.get('models', {}).get(candidate_id)
                if isinstance(candidate_item, dict):
                    matches.append((key, candidate, candidate_item))
            if len(matches) == 1:
                provider, entry, item = matches[0]
                match_kind = 'canonical'
        if not isinstance(item, dict):
            return None
        modalities = item.get('modalities', {})
        limits = item.get('limit', {})
        from .model_reasoning import options
        return {**{key: item[key] for key in ('name', 'family', 'description', 'reasoning', 'tool_call', 'structured_output', 'temperature', 'attachment', 'open_weights', 'knowledge', 'release_date', 'last_updated', 'cost') if key in item},
                # 参数属于实际服务接口，不能从同名官方模型移植到未知代理。
                **({'reasoning_options': options(item['reasoning_options'])} if match_kind == 'provider'
                   and (not host or host == urlparse(catalog_api(provider, entry)).hostname) and 'reasoning_options' in item else {}),
                'id': model, 'provider_id': provider, 'provider_name': entry.get('name', provider),
                'logo_url': f'https://models.dev/logos/{quote(provider, safe="")}.svg',
                'modalities': modalities, 'limit': limits,
                'vision': 'image' in modalities['input'] if isinstance(modalities.get('input'), list) else None,
                'source': 'models.dev', 'match_kind': match_kind, 'updated_at': self.updated_at}

    @staticmethod
    def upstream_key(profile, model):
        identity = [profile.get('id', ''), profile.get('base_url', '').rstrip('/'), profile.get('protocol', 'openai'), model]
        return hashlib.sha256(json.dumps(identity).encode()).hexdigest()

    def remember(self, profile, items):
        if self.store:
            for item in items:
                self.store.put('model_capabilities', {'metadata': item}, id=self.upstream_key(profile, item['id']))

    @staticmethod
    def _target(profile):
        # This fingerprint stays in memory; never put a verifier for the API key on disk.
        fields = [profile['provider'], profile['base_url'].rstrip('/'), profile['protocol'], profile.get('api_key') or '']
        return hashlib.sha256(json.dumps(fields).encode()).digest()

    def preview(self, profile, items):
        ticket = uuid.uuid4().hex
        if len(self.previews) >= 16:
            del self.previews[next(iter(self.previews))]
        self.previews[ticket] = (self._target(profile), {item['id']: item for item in items})
        details = [item | (self.automatic(profile, item['id'], upstream=item) or {}) for item in items]
        return dict(catalog_id=ticket, models=[item['id'] for item in items], model_details=details, notice=self.notice)

    def save_capabilities(self, profile, old, ticket, *, manual=False):
        selected = {profile['model'], *profile.get('saved_models', [])} if profile else set()
        if ticket:
            target, items = self.previews.get(ticket, (None, None))
            if target != self._target(profile):
                raise ValueError('模型列表已过期或服务发生变化，请重新获取。')
            if manual and profile['model'] not in items:
                selected.remove(profile['model'])
            if not selected.issubset(items):
                raise ValueError('所选模型不在本次服务列表中，请重新选择或明确手动输入。')
        if old:
            keep = selected if profile and self._target(profile) == self._target(old) else set()
            for model in {old['model'], *old.get('saved_models', [])} - keep:
                self.store.delete('model_capabilities', self.upstream_key(old, model))
        if ticket:
            self.remember(profile, [items[m] for m in selected])

    def automatic(self, profile, model=None, *, upstream=None):
        model = model or profile.get('model', '')
        catalog = self.lookup(profile, model) or {}
        if upstream is None:
            saved = self.store.get('model_capabilities', self.upstream_key(profile, model)) if self.store and profile.get('id') else None
            upstream = saved['metadata'] if saved else {}
        metadata = documented_metadata(profile, model)
        sources = {key: 'provider-docs' for key in metadata}
        metadata.update({key: value for key, value in catalog.items() if value is not None})
        sources.update({key: 'models.dev' for key in catalog if catalog[key] is not None})
        sources.update({f'limit.{key}': 'models.dev' for key in catalog.get('limit', {})})
        for key, value in upstream.items():
            if value is None or key == 'id':
                continue
            if isinstance(value, dict):
                metadata[key] = {**metadata.get(key, {}), **value}
                sources.update({f'{key}.{field}': 'upstream' for field in value})
            else:
                metadata[key] = value
            sources[key] = 'upstream'
        if not metadata:
            return None
        source = next((value for value in ('upstream', 'models.dev', 'provider-docs') if value in sources.values()), 'models.dev')
        from .model_reasoning import controls
        return {**metadata, 'id': model, 'field_sources': sources, 'source': source,
                'reasoning_controls': controls(profile, metadata)}

    def enrich(self, profile):
        automatic = self.automatic(profile)
        metadata = json.loads(json.dumps(automatic or {'id': profile.get('model', '')}))
        overrides = {key: value for key, value in (profile.get('model_overrides') or {}).items() if value is not None}
        sources = metadata.setdefault('field_sources', {})
        for key, value in overrides.items():
            field = {'context_window': 'context', 'max_output_tokens': 'output'}.get(key)
            if field:
                metadata.setdefault('limit', {})[field] = value
                sources[f'limit.{field}'] = 'manual'
            else:
                metadata[key] = value
                sources[key] = 'manual'
        from .model_reasoning import controls
        metadata['reasoning_controls'] = controls(profile, metadata)
        result = {**profile, 'automatic_metadata': automatic, 'model_overrides': overrides, 'model_metadata': metadata}
        if metadata.get('vision') is not None:
            result['vision'] = metadata['vision']
        window = metadata.get('limit', {}).get('context')
        if isinstance(window, int) and window > 0:
            result['context_window'] = window
        return result
