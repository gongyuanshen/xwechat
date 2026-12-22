"""Manual, confirmation-gated public web search for chat agent drafts.

Design invariants:
- Never runs automatically and is never wired into auto-reply.
- Preview is strictly local (0 network requests) and binds a digest to
  (provider, endpoint_url, trimmed_query).
- Confirmed execution sends ONLY the confirmed query string (plus the configured
  search service API key header when required by Tavily/Brave or custom header);
  chat text, contact memories, and attachments are never accepted or transmitted.
- All returned URLs are whitelisted to http/https and all text fields are
  HTML/script-stripped and tagged unverified=True with an explicit prompt-injection
  boundary.
"""
from __future__ import annotations

import json
import secrets
import time
from typing import Any, Literal
from urllib.parse import urlparse

import httpx
from pydantic import Field, ValidationError, field_validator, model_validator

from ..credential_vault import get_credential_vault
from .agent_references import (
    PUBLIC_WEB_BOUNDARY,
    normalize_public_web_item,
    public_web_reference_id,
    public_web_references,
    validate_public_http_url,
)
from .insight_live import digest
from .insight_schemas import Nonblank, StrictModel

CONFIG_KIND = 'public_search_config'
CONFIG_ID = 'global'
VAULT_SCOPE = 'public_search_config:global'
VAULT_FIELD = 'api_key'

MAX_RESPONSE_BYTES = 2 * 1024 * 1024
MAX_RESULTS = 8
DEFAULT_TIMEOUT_SECONDS = 10.0

ProviderName = Literal['custom_json', 'searxng', 'tavily', 'brave']

DEFAULT_ENDPOINTS: dict[str, str] = {
    'custom_json': '',
    'searxng': '',
    'tavily': 'https://api.tavily.com/search',
    'brave': 'https://api.search.brave.com/res/v1/web/search',
}

PROVIDER_LABELS: dict[str, str] = {
    'custom_json': '自定义 JSON 接口',
    'searxng': 'SearXNG（JSON）',
    'tavily': 'Tavily Search',
    'brave': 'Brave Search',
}

REQUIRES_API_KEY = {'tavily', 'brave'}


class PublicSearchError(RuntimeError):
    outcome: str = 'error'
    status_code: int = 502

    def __init__(self, message: str, *, outcome: str | None = None, status_code: int | None = None):
        super().__init__(message)
        if outcome is not None:
            self.outcome = outcome
        if status_code is not None:
            self.status_code = status_code


class PublicSearchConfigError(ValueError):
    status_code: int = 422


class PublicSearchConfirmationError(ValueError):
    def __init__(self, message: str, *, status_code: int = 422):
        super().__init__(message)
        self.status_code = status_code


class PublicSearchTimeoutError(PublicSearchError):
    outcome = 'timeout'
    status_code = 504


class PublicSearchCancelledError(PublicSearchError):
    outcome = 'cancelled'
    status_code = 499


class PublicSearchUpstreamError(PublicSearchError):
    outcome = 'error'
    status_code = 502


def validate_endpoint_url(value: str) -> str:
    if not isinstance(value, str):
        raise PublicSearchConfigError('搜索服务地址必须为字符串')
    cleaned = value.strip()
    if not cleaned or len(cleaned) > 2048:
        raise PublicSearchConfigError('搜索服务地址不能为空且长度不能超过 2048 字符')
    if '\\' in cleaned or any(ord(ch) < 33 for ch in cleaned):
        raise PublicSearchConfigError('搜索服务地址包含非法字符')
    parsed = urlparse(cleaned)
    if parsed.scheme.lower() not in ('http', 'https'):
        raise PublicSearchConfigError('搜索服务地址仅支持 http 或 https 协议')
    if not parsed.hostname or parsed.username is not None or parsed.password is not None:
        raise PublicSearchConfigError('搜索服务地址缺少有效主机名或包含凭据')
    if parsed.query or parsed.fragment:
        raise PublicSearchConfigError('搜索服务地址不能包含查询参数或锚点片段')
    try:
        port = parsed.port
    except ValueError:
        raise PublicSearchConfigError('搜索服务地址端口无效') from None
    if port == 0:
        raise PublicSearchConfigError('搜索服务地址端口无效')
    return cleaned


class PublicSearchSettingsInput(StrictModel):
    provider: ProviderName
    endpoint_url: str = Field(default='', max_length=2048)
    api_key: str | None = Field(default=None, max_length=512)
    clear_api_key: bool = False
    timeout_seconds: float | int = Field(default=DEFAULT_TIMEOUT_SECONDS)

    @field_validator('timeout_seconds')
    @classmethod
    def check_timeout(cls, value):
        if isinstance(value, bool):
            raise ValueError('超时时间必须为 1 到 60 秒之间的数字')
        numeric = float(value)
        if not (1.0 <= numeric <= 60.0):
            raise ValueError('超时时间必须在 1 到 60 秒之间')
        return round(numeric, 2)

    @model_validator(mode='after')
    def check_endpoint_and_key(self):
        raw_url = self.endpoint_url.strip()
        if not raw_url:
            raw_url = DEFAULT_ENDPOINTS[self.provider]
        if not raw_url:
            raise ValueError('当前搜索服务必须填写有效的 http/https 接口地址')
        self.endpoint_url = validate_endpoint_url(raw_url)
        if self.clear_api_key and self.api_key:
            raise ValueError('不能同时设置新密钥和清除密钥')
        return self


class PublicSearchPreviewInput(StrictModel):
    query: Nonblank = Field(max_length=300)


class PublicSearchQueryInput(StrictModel):
    query: Nonblank = Field(max_length=300)
    confirmed: bool
    preview_digest: Nonblank = Field(min_length=16, max_length=128)


class PublicWebReferenceInput(StrictModel):
    id: str | None = Field(default=None, pattern=r'^[a-f0-9]{24}$')
    kind: Literal['public_web'] = 'public_web'
    title: Nonblank = Field(max_length=200)
    source: str = Field(default='', max_length=100)
    url: Nonblank = Field(max_length=2048)
    published_date: str = Field(default='', max_length=40)
    snippet: str = Field(default='', max_length=600)
    unverified: Literal[True] = True
    boundary: str | None = Field(default=None, max_length=200)

    @model_validator(mode='after')
    def validate_reference(self):
        validated = validate_public_http_url(self.url)
        self.url = validated
        expected_id = public_web_reference_id(validated)
        if self.id is not None and self.id != expected_id:
            raise ValueError('公开资料引用标识与原网页链接不一致')
        self.id = expected_id
        return self


def _load_stored_config(store) -> dict[str, Any] | None:
    with store.connection() as db:
        row = db.execute(
            'SELECT body FROM records WHERE kind=? AND id=?',
            (CONFIG_KIND, CONFIG_ID),
        ).fetchone()
    if row is None:
        return None
    try:
        parsed = json.loads(row['body'])
    except (TypeError, json.JSONDecodeError):
        raise PublicSearchConfigError('公开搜索服务配置损坏，请重新保存有效配置') from None
    if not isinstance(parsed, dict):
        raise PublicSearchConfigError('公开搜索服务配置损坏，请重新保存有效配置')
    provider = parsed.get('provider')
    if provider not in PROVIDER_LABELS:
        raise PublicSearchConfigError('公开搜索服务配置损坏：未知搜索服务类型')
    raw_url = parsed.get('endpoint_url', '')
    if not isinstance(raw_url, str) or not raw_url.strip():
        raise PublicSearchConfigError('公开搜索服务配置损坏：缺少服务地址')
    endpoint_url = validate_endpoint_url(raw_url)
    timeout_raw = parsed.get('timeout_seconds', DEFAULT_TIMEOUT_SECONDS)
    if isinstance(timeout_raw, bool) or not isinstance(timeout_raw, (int, float)) or not (1.0 <= float(timeout_raw) <= 60.0):
        raise PublicSearchConfigError('公开搜索服务配置损坏：超时配置无效')
    raw_key = parsed.get('api_key', '')
    vault = get_credential_vault()
    api_key = vault.unseal_value(
        raw_key,
        scope=VAULT_SCOPE,
        field=VAULT_FIELD,
        output_dir=store.root.parent,
    ) if raw_key not in (None, '') else ''
    if api_key is None:
        api_key = ''
    if not isinstance(api_key, str):
        raise PublicSearchConfigError('公开搜索服务配置损坏：密钥格式无效')
    return {
        'provider': provider,
        'endpoint_url': endpoint_url,
        'api_key': api_key.strip(),
        'timeout_seconds': round(float(timeout_raw), 2),
        'updated_at': parsed.get('updated_at'),
    }


def _public_view(config: dict[str, Any] | None) -> dict[str, Any]:
    if config is None:
        return {
            'configured': False,
            'provider': 'custom_json',
            'provider_label': PROVIDER_LABELS['custom_json'],
            'endpoint_url': '',
            'timeout_seconds': DEFAULT_TIMEOUT_SECONDS,
            'has_api_key': False,
            'updated_at': None,
        }
    provider = config['provider']
    has_key = bool(config.get('api_key'))
    configured = bool(config.get('endpoint_url')) and (provider not in REQUIRES_API_KEY or has_key)
    return {
        'configured': configured,
        'provider': provider,
        'provider_label': PROVIDER_LABELS[provider],
        'endpoint_url': config['endpoint_url'],
        'timeout_seconds': config['timeout_seconds'],
        'has_api_key': has_key,
        'updated_at': config.get('updated_at'),
    }


def get_settings(store) -> dict[str, Any]:
    return _public_view(_load_stored_config(store))


def save_settings(store, data: PublicSearchSettingsInput, *, commit_guard=None) -> dict[str, Any]:
    existing = None
    try:
        existing = _load_stored_config(store)
    except PublicSearchConfigError:
        # Allow overwriting a corrupted config when the user explicitly submits a new valid one.
        existing = None

    if data.clear_api_key:
        api_key = ''
    elif data.api_key is not None:
        api_key = data.api_key.strip()
    elif existing is not None and existing.get('provider') == data.provider:
        api_key = existing.get('api_key', '')
    else:
        api_key = ''

    if data.provider in REQUIRES_API_KEY and not api_key:
        raise PublicSearchConfigError(f'{PROVIDER_LABELS[data.provider]} 需要填写 API Key 后才可使用')

    vault = get_credential_vault()
    sealed_key = vault.seal_value(
        api_key,
        scope=VAULT_SCOPE,
        field=VAULT_FIELD,
        output_dir=store.root.parent,
    ) if api_key else ''

    now = time.time()
    stored = {
        'id': CONFIG_ID,
        'provider': data.provider,
        'endpoint_url': data.endpoint_url,
        'api_key': sealed_key,
        'timeout_seconds': float(data.timeout_seconds),
        'updated_at': now,
    }
    with store.transaction() as db:
        db.execute(
            'INSERT INTO records(kind,id,account,body,updated) VALUES(?,?,?,?,?) '
            'ON CONFLICT(kind,id) DO UPDATE SET body=excluded.body, updated=excluded.updated',
            (CONFIG_KIND, CONFIG_ID, '', json.dumps(stored, ensure_ascii=False), now),
        )
        if commit_guard is not None and not commit_guard(db.commit):
            db.rollback()
            raise PermissionError('应用锁状态已变化，未保存搜索服务配置')
    return _public_view({
        'provider': data.provider,
        'endpoint_url': data.endpoint_url,
        'api_key': api_key,
        'timeout_seconds': float(data.timeout_seconds),
        'updated_at': now,
    })


def _require_configured(store) -> dict[str, Any]:
    cfg = _load_stored_config(store)
    if cfg is None or not cfg.get('endpoint_url'):
        raise PublicSearchConfigError('请先配置公开资料搜索服务后再预览或查询')
    if cfg['provider'] in REQUIRES_API_KEY and not cfg.get('api_key'):
        raise PublicSearchConfigError(f"{PROVIDER_LABELS[cfg['provider']]} 缺少 API Key，请先在搜索服务设置中填写")
    return cfg


def _preview_digest(provider: str, endpoint_url: str, trimmed_query: str) -> str:
    return digest(['public_search_preview', 1, provider, endpoint_url, trimmed_query])


def preview_search(store, query: str) -> dict[str, Any]:
    """Pure local preview (0 network requests)."""
    if not isinstance(query, str) or not query.strip():
        raise PublicSearchConfigError('请输入要查询的公开资料关键词')
    trimmed = query.strip()
    if len(trimmed) > 300:
        raise PublicSearchConfigError('查询词长度不能超过 300 字符')
    cfg = _require_configured(store)
    provider = cfg['provider']
    endpoint_url = cfg['endpoint_url']
    parsed = urlparse(endpoint_url)
    return {
        'provider': provider,
        'target_service': PROVIDER_LABELS[provider],
        'target_host': parsed.netloc,
        'target_url': endpoint_url,
        'http_method': 'GET' if provider in ('searxng', 'brave') else 'POST',
        'outgoing_payload': {'query': trimmed},
        'uses_api_key': bool(cfg.get('api_key')),
        'timeout_seconds': cfg['timeout_seconds'],
        'privacy_notice': '仅外发上述已确认查询词，不附带聊天记录、联系人记忆或附件。',
        'boundary': PUBLIC_WEB_BOUNDARY,
        'preview_digest': _preview_digest(provider, endpoint_url, trimmed),
    }


def _extract_raw_entries(provider: str, data: Any) -> list[dict[str, Any]]:
    if provider == 'brave':
        if not isinstance(data, dict):
            raise PublicSearchUpstreamError('Brave 搜索返回格式无效')
        web = data.get('web')
        if isinstance(web, dict) and isinstance(web.get('results'), list):
            entries = web['results']
        elif isinstance(data.get('results'), list):
            entries = data['results']
        else:
            entries = []
        mapped = []
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            profile = entry.get('profile') if isinstance(entry.get('profile'), dict) else {}
            meta_url = entry.get('meta_url') if isinstance(entry.get('meta_url'), dict) else {}
            extra = entry.get('extra_snippets') if isinstance(entry.get('extra_snippets'), list) else []
            snippet = entry.get('description') or (extra[0] if extra and isinstance(extra[0], str) else '')
            mapped.append({
                'title': entry.get('title', ''),
                'url': entry.get('url', ''),
                'source': profile.get('name') or meta_url.get('hostname') or '',
                'published_date': entry.get('page_age') or entry.get('age') or '',
                'snippet': snippet,
            })
        return mapped

    if provider == 'tavily':
        if not isinstance(data, dict):
            raise PublicSearchUpstreamError('Tavily 搜索返回格式无效')
        entries = data.get('results')
        if entries is None:
            entries = []
        if not isinstance(entries, list):
            raise PublicSearchUpstreamError('Tavily 搜索结果字段格式无效')
        return [
            {
                'title': entry.get('title', ''),
                'url': entry.get('url', ''),
                'source': entry.get('source', ''),
                'published_date': entry.get('published_date') or entry.get('publishedDate') or '',
                'snippet': entry.get('content') or entry.get('snippet') or '',
            }
            for entry in entries
            if isinstance(entry, dict)
        ]

    if provider == 'searxng':
        if not isinstance(data, dict):
            raise PublicSearchUpstreamError('SearXNG 返回格式无效')
        entries = data.get('results')
        if entries is None:
            entries = []
        if not isinstance(entries, list):
            raise PublicSearchUpstreamError('SearXNG 结果列表格式无效')
        mapped = []
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            engines = entry.get('engines') if isinstance(entry.get('engines'), list) else []
            source = entry.get('source') or entry.get('engine') or (engines[0] if engines else '')
            mapped.append({
                'title': entry.get('title', ''),
                'url': entry.get('url', ''),
                'source': str(source) if isinstance(source, str) else '',
                'published_date': entry.get('publishedDate') or entry.get('published_date') or entry.get('pubdate') or '',
                'snippet': entry.get('content') or entry.get('snippet') or '',
            })
        return mapped

    # custom_json
    if isinstance(data, list):
        entries = data
    elif isinstance(data, dict):
        raw_list = data.get('results') if 'results' in data else data.get('items', [])
        if raw_list is None:
            raw_list = []
        if not isinstance(raw_list, list):
            raise PublicSearchUpstreamError('自定义搜索服务返回的结果列表格式无效')
        entries = raw_list
    else:
        raise PublicSearchUpstreamError('自定义搜索服务返回格式无效')
    return [
        {
            'title': entry.get('title', ''),
            'url': entry.get('url') or entry.get('link') or '',
            'source': entry.get('source') or entry.get('site_name') or entry.get('domain') or '',
            'published_date': entry.get('published_date') or entry.get('publishedDate') or entry.get('date') or '',
            'snippet': entry.get('snippet') or entry.get('content') or entry.get('description') or '',
        }
        for entry in entries
        if isinstance(entry, dict)
    ]


def _normalize_results(provider: str, data: Any, *, max_results: int = MAX_RESULTS) -> tuple[list[dict[str, Any]], int]:
    raw_entries = _extract_raw_entries(provider, data)
    items: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    rejected = 0
    for entry in raw_entries:
        if len(items) >= max_results:
            break
        try:
            normalized = normalize_public_web_item(entry)
        except ValueError:
            rejected += 1
            continue
        if normalized['id'] in seen_ids:
            continue
        seen_ids.add(normalized['id'])
        items.append(normalized)
    return items, rejected


async def execute_search(store, payload: PublicSearchQueryInput, *, max_results: int = MAX_RESULTS) -> dict[str, Any]:
    if payload.confirmed is not True:
        raise PublicSearchConfirmationError('必须先预览并明确确认外发内容，才可发起公开资料查询', status_code=422)

    cfg = _require_configured(store)
    trimmed = payload.query.strip()
    provider = cfg['provider']
    endpoint_url = cfg['endpoint_url']
    expected_digest = _preview_digest(provider, endpoint_url, trimmed)
    if not secrets.compare_digest(payload.preview_digest.strip(), expected_digest):
        raise PublicSearchConfirmationError('查询词或搜索服务配置已变化，请重新预览并确认后再查询', status_code=409)

    timeout_seconds = cfg['timeout_seconds']
    api_key = cfg.get('api_key', '')
    parsed_endpoint = urlparse(endpoint_url)
    host = (parsed_endpoint.hostname or '').lower()
    trust_env = host not in ('127.0.0.1', 'localhost', '::1')

    headers: dict[str, str] = {'Accept': 'application/json'}
    method = 'POST'
    params: dict[str, str] | None = None
    json_body: dict[str, str] | None = None

    if provider == 'tavily':
        headers['Content-Type'] = 'application/json'
        headers['Authorization'] = f'Bearer {api_key}'
        json_body = {'query': trimmed}
    elif provider == 'brave':
        method = 'GET'
        headers['X-Subscription-Token'] = api_key
        params = {'q': trimmed}
    elif provider == 'searxng':
        method = 'GET'
        if api_key:
            headers['Authorization'] = f'Bearer {api_key}'
        params = {'q': trimmed, 'format': 'json'}
    else:
        headers['Content-Type'] = 'application/json'
        if api_key:
            headers['Authorization'] = f'Bearer {api_key}'
        json_body = {'query': trimmed}

    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(timeout_seconds),
            follow_redirects=False,
            trust_env=trust_env,
        ) as client:
            if method == 'GET':
                response = await client.get(endpoint_url, params=params, headers=headers)
            else:
                response = await client.post(endpoint_url, json=json_body, headers=headers)
    except (httpx.TimeoutException, TimeoutError):
        raise PublicSearchTimeoutError(
            f'公开资料查询超时（超过 {timeout_seconds:g} 秒），当前草稿未修改。'
        ) from None
    except httpx.HTTPError:
        raise PublicSearchUpstreamError('无法连接到公开搜索服务，请检查服务地址和网络后重试。') from None

    if response.status_code < 200 or response.status_code >= 300:
        raise PublicSearchUpstreamError(
            f'公开搜索服务返回异常状态（HTTP {response.status_code}），当前草稿未修改。'
        )
    if len(response.content) > MAX_RESPONSE_BYTES:
        raise PublicSearchUpstreamError('公开搜索服务返回内容过大，已拒绝处理。')
    try:
        body = response.json()
    except (ValueError, json.JSONDecodeError):
        raise PublicSearchUpstreamError('公开搜索服务返回了无法解析的 JSON 数据。') from None

    items, rejected = _normalize_results(provider, body, max_results=max_results)
    if not items:
        return {
            'outcome': 'empty',
            'query': trimmed,
            'provider': provider,
            'target_service': PROVIDER_LABELS[provider],
            'target_host': parsed_endpoint.netloc,
            'items': [],
            'rejected_count': rejected,
            'message': '未找到可用的公开资料来源，请调整查询词后重试。',
            'boundary': PUBLIC_WEB_BOUNDARY,
        }
    return {
        'outcome': 'ok',
        'query': trimmed,
        'provider': provider,
        'target_service': PROVIDER_LABELS[provider],
        'target_host': parsed_endpoint.netloc,
        'items': items,
        'rejected_count': rejected,
        'message': '',
        'boundary': PUBLIC_WEB_BOUNDARY,
    }


def prepare_attached_references(
    account: str,
    items: list[PublicWebReferenceInput] | list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    validated: list[dict[str, Any]] = []
    for item in items or []:
        if isinstance(item, PublicWebReferenceInput):
            validated.append(item.model_dump())
        else:
            try:
                validated.append(PublicWebReferenceInput.model_validate(item).model_dump())
            except ValidationError:
                raise ValueError('附带的公开资料引用格式或链接无效') from None
    refs_map = public_web_references(account, validated)
    ordered = list(refs_map.values())
    return ordered, refs_map
