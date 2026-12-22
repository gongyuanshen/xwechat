"""Responses/SSE for the signed-in ChatGPT plan, separate from API-key adapters."""
from __future__ import annotations

import json
import re

import httpx
from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage, SystemMessage, ToolMessage, message_chunk_to_message

from . import chatgpt
from .model_access import check
from .providers import ProviderFailure

LIMIT = 'subscription_sharing_usage_limit_exceeded'
INELIGIBLE = 'subscription_sharing_user_not_eligible'


def identifier(value):
    return value if isinstance(value, str) and re.fullmatch(r'[a-zA-Z0-9_.-]{1,100}', value) else ''


async def http_error(response, store, key, generation):
    await response.aread()
    try:
        data = response.json()
    except ValueError:
        data = None
    error = (data.get('error') or data.get('detail')) if isinstance(data, dict) else None
    code = identifier(error.get('code')) if isinstance(error, dict) else ''
    status = response.status_code
    reason = code or f'http_{status}'
    if status in {401, 403, 429} or code in {LIMIT, INELIGIBLE}:
        await chatgpt.block(store, key, generation, reason)
    detail = chatgpt.PLAN_ERRORS.get(code) or chatgpt.PLAN_ERRORS.get(f'http_{status}', '服务请求未完成。')
    failure = ProviderFailure(f'ChatGPT HTTP {status}（{reason}）：{detail}', status in {401, 403}, reason)
    failure.status_code = status
    failure.request_id = identifier(response.headers.get('x-request-id'))
    return failure


def _input(messages):
    items, calls, answered = [], set(), set()
    for message in messages:
        if isinstance(message, SystemMessage):
            items.append(dict(role='developer', content=message.content))
        elif isinstance(message, HumanMessage):
            if isinstance(message.content, str):
                items.append(dict(role='user', content=message.content))
                continue
            parts = []
            for part in message.content:
                if part['type'] == 'text':
                    parts.append(dict(type='input_text', text=part['text']))
                elif part['type'] == 'image_url' and part['image_url']['url'].startswith('data:image/'):
                    parts.append(dict(type='input_image', image_url=part['image_url']['url'], detail='auto'))
                else:
                    raise ProviderFailure('套餐服务不支持此附件输入。', reason='unsupported_input')
            items.append(dict(role='user', content=parts))
        elif isinstance(message, AIMessage):
            if message.text:
                items.append(dict(role='assistant', content=str(message.text)))
            for call in message.tool_calls:
                if not identifier(call['id']) or call['id'] in calls:
                    raise ProviderFailure('工具调用编号无效或重复。', reason='invalid_tool_context')
                calls.add(call['id'])
                items.append(dict(type='function_call', namespace='xwechat', name=call['name'],
                                  call_id=call['id'], arguments=json.dumps(call['args'], ensure_ascii=False)))
        elif isinstance(message, ToolMessage):
            if message.tool_call_id not in calls or message.tool_call_id in answered:
                raise ProviderFailure('工具结果没有对应的调用或已重复。', reason='invalid_tool_context')
            answered.add(message.tool_call_id)
            items.append(dict(type='function_call_output', call_id=message.tool_call_id,
                              output=message.content if isinstance(message.content, str) else json.dumps(message.content)))
        else:
            raise ProviderFailure('不支持的套餐消息类型。', reason='unsupported_input')
    if calls != answered:
        raise ProviderFailure('工具结果不完整。', reason='invalid_tool_context')
    return items


async def _events(response):
    data = []
    async for line in response.aiter_lines():
        if line.startswith('data:'):
            data.append(line[5:].lstrip(' '))
        elif not line and data:
            raw, data = '\n'.join(data), []
            if raw == '[DONE]':
                break
            try:
                event = json.loads(raw)
                if not isinstance(event, dict) or not isinstance(event.get('type'), str):
                    raise ValueError
            except ValueError:
                raise ProviderFailure('ChatGPT 事件格式无效。', reason='output_invalid') from None
            yield event


def _usage(result):
    if result.get('usage') is None:
        return None
    usage = {name: result['usage'][name] for name in ('input_tokens', 'output_tokens', 'total_tokens')}
    if any(type(n) is not int or n < 0 for n in usage.values()):
        raise ProviderFailure('ChatGPT 用量格式无效。', reason='invalid_usage')
    return usage


def _completed(result, tools, usage):
    text, calls, ids = [], [], set()
    if result.get('status') != 'completed' or not isinstance(result.get('output'), list):
        raise ProviderFailure('套餐响应不完整。', reason='output_truncated')
    for item in result['output']:
        if item.get('status', 'completed') != 'completed':
            raise ProviderFailure('ChatGPT 输出项不完整。', reason='output_truncated')
        if item['type'] == 'message':
            for block in item['content']:
                if block['type'] == 'refusal':
                    raise ProviderFailure('ChatGPT 明确拒绝了本次请求。', reason='output_refused')
                if block['type'] != 'output_text' or not isinstance(block['text'], str):
                    raise ProviderFailure('ChatGPT 消息格式无效。', reason='output_invalid')
                text.append(block['text'])
        elif item['type'] == 'function_call':
            if (item.get('namespace') != 'xwechat' or item.get('name') not in tools or not identifier(item.get('call_id'))
                    or item['call_id'] in ids or not isinstance(json.loads(item['arguments']), dict)):
                raise ProviderFailure('ChatGPT 工具或参数不在本轮允许范围内。', reason='output_invalid')
            ids.add(item['call_id'])
            calls.append(dict(index=len(calls), id=item['call_id'], name=item['name'], args=item['arguments']))
        elif item['type'] != 'reasoning':
            raise ProviderFailure('收到未启用的 ChatGPT 输出类型。', reason='unsupported_output')
    if not ''.join(text).strip() and not calls:
        raise ProviderFailure('ChatGPT 未返回正文或工具调用。', reason='output_invalid')
    return AIMessageChunk(content=''.join(text), tool_call_chunks=calls, usage_metadata=usage,
        response_metadata={'status': 'completed', 'finish_reason': 'tool_calls' if calls else 'stop',
                           'plan_model': identifier(result.get('model'))})


class PlanClient:
    def __init__(self, store, profile, http):
        self.store, self.profile, self.http = store, profile, http
        self.tools = []
        self.choice = 'none'

    def bind_tools(self, tools, *, tool_choice):
        if self.profile['model_metadata'].get('tool_call') is False:
            raise ProviderFailure('此套餐模型不支持工具调用。', reason='tools_required')
        self.tools = [dict(type='function', **tool['function']) for tool in tools]
        self.choice = tool_choice
        return self

    async def _request(self, messages, *, max_tokens=None):
        profile = self.profile
        route = profile['route']
        # This endpoint rejects max_output_tokens, even when the caller supplies a local budget.
        body = dict(model=profile['model'], input=_input(messages), stream=True, store=False)
        if self.tools and self.choice != 'none':
            body['tools'] = [dict(type='namespace', name='xwechat', description='Selected local xwechat tools', tools=self.tools)]
        if profile.get('reasoning_effort'):
            body['reasoning'] = {'effort': profile['reasoning_effort']}
        check(self.store, profile, route['account'])
        usage, request_id, refused = None, '', False
        try:
            with chatgpt.request_scope(self.store, profile['connection_id']):
                token = await chatgpt.access_token(self.store, profile)
                async with self.http.stream('POST', chatgpt.RESOURCE + '/responses', json=body,
                        headers={'Authorization': 'Bearer ' + token, 'Accept': 'text/event-stream'}) as response:
                    request_id = identifier(response.headers.get('x-request-id'))
                    if response.status_code != 200:
                        raise await http_error(response, self.store, profile['connection_id'], route['generation'])
                    async for event in _events(response):
                        kind = event['type']
                        if kind in {'response.refusal.delta', 'response.refusal.done'}:
                            refused = True
                        if kind in {'response.completed', 'response.failed', 'response.cancelled', 'response.incomplete'}:
                            usage = _usage(event.get('response', {}))
                        if kind in {'error', 'response.failed', 'response.cancelled', 'response.incomplete'}:
                            result = event.get('response', {})
                            code = identifier((result.get('error') or event.get('error') or event).get('code'))
                            if code in {LIMIT, INELIGIBLE, 'subscription_sharing_invalid_user',
                                        'chatpass_v2_scope_not_authorized', 'chatpass_v2_invalid_authorization_context'}:
                                await chatgpt.block(self.store, profile['connection_id'], route['generation'], code)
                            if (result.get('incomplete_details') or {}).get('reason') == 'content_filter':
                                raise ProviderFailure('ChatGPT 内容过滤终止了本次响应。', reason='output_filtered')
                            reason = code or ('output_truncated' if kind == 'response.incomplete' else 'provider_failed')
                            raise ProviderFailure(chatgpt.PLAN_ERRORS.get(reason, f'ChatGPT 未完成请求（{reason}）。'), reason=reason)
                        if kind == 'response.completed':
                            if refused:
                                raise ProviderFailure('ChatGPT 明确拒绝了本次请求。', reason='output_refused')
                            # Never hand a partial label, tool argument or document to the application.
                            check(self.store, profile, route['account'])
                            allowed = {t['name'] for t in self.tools} if self.choice != 'none' else set()
                            return _completed(event['response'], allowed, usage)
                    if refused:
                        raise ProviderFailure('ChatGPT 明确拒绝了本次请求。', reason='output_refused')
                    raise ProviderFailure('ChatGPT 流缺少完成事件。', reason='output_truncated')
        except ProviderFailure as exc:
            exc.usage = usage
            exc.request_id = request_id
            raise
        except httpx.TimeoutException:
            failure = ProviderFailure('ChatGPT 请求超时，未重试。', reason='timeout')
        except httpx.HTTPError:
            failure = ProviderFailure('ChatGPT 连接中断，未重试。', reason='transport_error')
        except (AttributeError, ValueError, KeyError, TypeError):
            failure = ProviderFailure('ChatGPT 返回的数据格式无效。', reason='output_invalid')
        failure.usage, failure.request_id = usage, request_id
        raise failure from None

    async def astream(self, messages, config=None, **kwargs):
        yield await self._request(messages, **kwargs)

    async def ainvoke(self, messages, config=None, **kwargs):
        return message_chunk_to_message(await self._request(messages, **kwargs))
