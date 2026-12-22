"""Tests for Batch 9 Item 36 (F12): citation-bound structured visual cards."""
from __future__ import annotations

import json
import pytest

from wechat_decrypt_tool.ai import agent_references
from wechat_decrypt_tool.ai.agent_service import AgentService
from wechat_decrypt_tool.ai.service import AIService
from wechat_decrypt_tool.ai.storage import AIStore


SRC_A = 'a' * 24
SRC_B = 'b' * 24
SRC_C = 'c' * 24
SRC_BOGUS = 'f' * 24

VERIFIED_EVIDENCE = {
    SRC_A: {'source': SRC_A, 'username': 'chat_a', 'name': '项目群', 'sender': '林舟', 'time': 1700000001, 'text': '报价 12800 元'},
    SRC_B: {'source': SRC_B, 'username': 'chat_b', 'name': '供应商甲', 'sender': '陈青', 'time': 1700000002, 'text': '周五前交付'},
    SRC_C: {'source': SRC_C, 'username': 'chat_c', 'name': '财务群', 'sender': '周敏', 'time': 1700000003, 'text': '已确认付款安排'},
}


def _card_block(payload, tag='xwechat-card') -> str:
    body = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False, indent=2)
    return f'```{tag}\n{body}\n```'


def test_valid_answer_references_and_continuation_support_source_prefix():
    refs = {
        '1' * 24: {
            'id': '1' * 24,
            'kind': 'public_web',
            'url': 'https://example.com/news',
            'unverified': True,
        }
    }
    assert agent_references.valid_answer_references(f'结论 [[source:{SRC_A}]] [[{SRC_B}]]', VERIFIED_EVIDENCE, refs) is True
    assert agent_references.valid_answer_references(f'伪造 [[source:{SRC_BOGUS}]]', VERIFIED_EVIDENCE, refs) is False
    assert agent_references.valid_answer_references('格式错误 [[source:not24hex]]', VERIFIED_EVIDENCE, refs) is False

    suffixes = agent_references.continuation_suffixes('正文 [[source:aaa', VERIFIED_EVIDENCE, refs)
    assert suffixes == [f'{SRC_A[3:]}]]']


def test_all_four_whitelisted_visual_card_types_validate_and_normalize():
    metrics = {
        'type': 'metrics',
        'title': '本周项目指标',
        'subtitle': '来源范围：近 7 天聊天记录',
        'items': [
            {
                'label': '最新报价',
                'value': 12800,
                'unit': '元',
                'delta': '-5%',
                'trend': 'down',
                'note': '周三更新',
                'sources': [f'[[source:{SRC_A}]]', f'[[source:{SRC_A.upper()}]]'],
            },
            {
                'label': '未确认项',
                'value': 0,
                'source': f'[[source:{SRC_B}]]',
            },
        ],
        'conclusions': [
            {'text': '价格与交期均已核对完成', 'sources': [f'[[source:{SRC_A}]]', f'[[source:{SRC_B}]]']},
        ],
    }
    comparison = {
        'type': 'comparison_table',
        'title': '多会话方案对比',
        'columns': ['会话', '报价', '交付节点'],
        'rows': [
            {'cells': ['项目群', '12,800 元', '周五前'], 'sources': [f'[[source:{SRC_A}]]']},
            {'cells': ['供应商甲', 11500, '下周一'], 'sources': [f'[[source:{SRC_B}]]']},
        ],
    }
    breakdown = {
        'type': 'breakdown',
        'title': '议题占比分布',
        'unit': '条',
        'total_label': '共 10 条已核对记录',
        'items': [
            {'label': '报价讨论', 'value': 6, 'note': '含两次调价', 'sources': [f'[[source:{SRC_A}]]']},
            {'label': '交付排期', 'value': 4, 'sources': [f'[[source:{SRC_B}]]']},
            {'label': '取消项', 'value': 0, 'sources': [f'[[source:{SRC_C}]]']},
        ],
    }
    timeline = {
        'type': 'timeline',
        'title': '关键进展时间轴',
        'events': [
            {
                'time': '2026-03-10 10:00',
                'title': '提交初版报价',
                'actor': '项目群 · 林舟',
                'detail': '初步报价 12800 元',
                'status': 'info',
                'sources': [f'[[source:{SRC_A}]]'],
            },
            {
                'time': '2026-03-11 16:30',
                'title': '确认周五前交付',
                'status': 'confirmed',
                'sources': [f'[[source:{SRC_B}]]', f'[[source:{SRC_C}]]'],
            },
        ],
    }

    answer = '\n\n'.join([
        f'总览 [[source:{SRC_A}]]',
        _card_block(metrics),
        _card_block(comparison, tag='visual-card'),
        _card_block(breakdown),
        _card_block(timeline),
        '```json\n{"type": "metrics", "title": "示例不应渲染"}\n```',
    ])

    segments = agent_references.parse_visual_card_blocks(answer, VERIFIED_EVIDENCE)
    cards = [seg['card'] for seg in segments if seg['kind'] == 'card']
    assert [c['type'] for c in cards] == ['metrics', 'comparison_table', 'breakdown', 'timeline']

    # Deduplicated lowercase sources and normalized numeric scalars
    assert cards[0]['items'][0]['sources'] == [SRC_A]
    assert cards[0]['items'][0]['value'] == '12800'
    assert cards[0]['items'][1]['value'] == '0'
    assert cards[0]['items'][1]['sources'] == [SRC_B]
    assert cards[0]['conclusions'][0]['sources'] == [SRC_A, SRC_B]

    # Breakdown computes exact percentages from values
    assert [item['percent'] for item in cards[2]['items']] == [60.0, 40.0, 0.0]
    assert [item['display_value'] for item in cards[2]['items']] == ['6 条', '4 条', '0 条']

    # Regular ```json code block stays intact inside markdown segment
    md_text = '\n'.join(seg['text'] for seg in segments if seg['kind'] == 'markdown')
    assert '```json' in md_text
    assert '示例不应渲染' in md_text


def test_mandatory_citation_binding_rejects_missing_invalid_or_public_web_sources():
    public_web_id = 'd' * 24
    citations_with_web = [
        {'source': SRC_A, 'text': '本地消息'},
        {'source': public_web_id, 'kind': 'public_web', 'text': '公开网页'},
    ]

    invalid_payloads = [
        # Missing sources on second metric item
        {
            'type': 'metrics',
            'title': '缺引用',
            'items': [
                {'label': '有效项', 'value': '1', 'sources': [f'[[source:{SRC_A}]]']},
                {'label': '漏引项', 'value': '2'},
            ],
        },
        # Empty sources array
        {
            'type': 'metrics',
            'title': '空引用',
            'items': [{'label': '项', 'value': '1', 'sources': []}],
        },
        # Unverified 24-hex source ID
        {
            'type': 'metrics',
            'title': '伪造引用',
            'items': [{'label': '项', 'value': '1', 'sources': [f'[[source:{SRC_A}]]', f'[[source:{SRC_BOGUS}]]']}],
        },
        # Bare 24-hex without [[source:...]] wrapper
        {
            'type': 'metrics',
            'title': '裸编号',
            'items': [{'label': '项', 'value': '1', 'sources': [SRC_A]}],
        },
        # [[<24-hex>]] missing explicit source: prefix
        {
            'type': 'metrics',
            'title': '无前缀',
            'items': [{'label': '项', 'value': '1', 'sources': [f'[[{SRC_A}]]']}],
        },
        # [[person:...]] or public_web cannot satisfy message source binding
        {
            'type': 'timeline',
            'title': '非消息引用',
            'events': [{'time': '今天', 'title': '节点', 'sources': [f'[[person:{SRC_A}]]']}],
        },
        {
            'type': 'timeline',
            'title': '公开网页引用',
            'events': [{'time': '今天', 'title': '节点', 'sources': [f'[[source:{public_web_id}]]']}],
        },
        # Uncited conclusion point
        {
            'type': 'metrics',
            'title': '结论无引用',
            'items': [{'label': '项', 'value': '1', 'sources': [f'[[source:{SRC_A}]]']}],
            'conclusions': [{'text': '无依据结论', 'sources': []}],
        },
        # Both source and sources supplied simultaneously
        {
            'type': 'metrics',
            'title': '冲突字段',
            'items': [{'label': '项', 'value': '1', 'source': f'[[source:{SRC_A}]]', 'sources': [f'[[source:{SRC_A}]]']}],
        },
    ]

    for payload in invalid_payloads:
        with pytest.raises(ValueError):
            agent_references.validate_visual_card(payload, citations_with_web)

        segments = agent_references.parse_visual_card_blocks(_card_block(payload), citations_with_web)
        assert all(seg['kind'] == 'markdown' for seg in segments)
        assert any(seg.get('fallback') is True for seg in segments)
        # Valid [[source:SRC_A]] tokens are preserved outside code fences when present
        joined = '\n'.join(seg['text'] for seg in segments)
        assert '```' not in joined
        if f'[[source:{SRC_A}]]' in json.dumps(payload):
            assert f'[[source:{SRC_A}]]' in joined


@pytest.mark.parametrize('bad_text', [
    '<script>alert(1)</script>',
    '<img src=x onerror=alert(1)>',
    '<svg onload=alert(1)>',
    '<iframe src="https://evil.example"></iframe>',
    '&lt;script&gt;alert(1)&lt;/script&gt;',
    '&#60;script&#62;alert(1)',
    'javascript:alert(1)',
    'vbscript:msgbox(1)',
    'data:text/html,<script>alert(1)</script>',
    'onclick=alert(1)',
    f'正文偷带 [[source:{SRC_A}]]',
    '控制字符\x00注入',
    '方向覆盖\u202e字符',
])
def test_xss_injection_and_unsafe_text_always_rejected_and_degraded(bad_text):
    payload = {
        'type': 'metrics',
        'title': '安全检查',
        'items': [
            {'label': bad_text, 'value': '100', 'sources': [f'[[source:{SRC_A}]]']},
        ],
    }
    with pytest.raises(ValueError):
        agent_references.validate_visual_card(payload, VERIFIED_EVIDENCE)

    segments = agent_references.parse_visual_card_blocks(_card_block(payload), VERIFIED_EVIDENCE)
    assert len(segments) == 1
    assert segments[0]['kind'] == 'markdown'
    assert segments[0]['fallback'] is True
    assert f'[[source:{SRC_A}]]' in segments[0]['text']
    assert '```' not in segments[0]['text']


def test_schema_violations_out_of_range_and_malformed_json_degrade_safely():
    bad_cases = [
        # Unknown card type with nested data holding a valid citation
        {'type': 'custom_html', 'title': '未知', 'data': [{'note': '保留引用', 'sources': [f'[[source:{SRC_A}]]']}]},
        # Unknown extra key (html/style/url)
        {'type': 'metrics', 'title': '多字段', 'html': '<b>x</b>', 'items': [{'label': 'a', 'value': '1', 'sources': [f'[[source:{SRC_A}]]']}]},
        # Breakdown percent out of range
        {'type': 'breakdown', 'title': '越界', 'items': [{'label': 'a', 'percent': 120, 'sources': [f'[[source:{SRC_A}]]']}]},
        {'type': 'breakdown', 'title': '负值', 'items': [{'label': 'a', 'percent': -5, 'sources': [f'[[source:{SRC_A}]]']}]},
        {'type': 'breakdown', 'title': '总和超限', 'items': [
            {'label': 'a', 'percent': 70, 'sources': [f'[[source:{SRC_A}]]']},
            {'label': 'b', 'percent': 40, 'sources': [f'[[source:{SRC_B}]]']},
        ]},
        {'type': 'breakdown', 'title': '全零无百分比', 'items': [{'label': 'a', 'value': 0, 'sources': [f'[[source:{SRC_A}]]']}]},
        # Boolean masquerading as int
        {'type': 'metrics', 'title': '布尔', 'items': [{'label': 'a', 'value': True, 'sources': [f'[[source:{SRC_A}]]']}]},
        {'type': 'breakdown', 'title': '布尔占比', 'items': [{'label': 'a', 'percent': True, 'sources': [f'[[source:{SRC_A}]]']}]},
        # Comparison table column count mismatch
        {'type': 'comparison_table', 'title': '列错位', 'columns': ['会话', '报价'], 'rows': [{'cells': ['仅一列'], 'sources': [f'[[source:{SRC_A}]]']}]},
        # Invalid trend/status enums
        {'type': 'metrics', 'title': '非法趋势', 'items': [{'label': 'a', 'value': '1', 'trend': 'moon', 'sources': [f'[[source:{SRC_A}]]']}]},
        {'type': 'timeline', 'title': '非法状态', 'events': [{'time': 't', 'title': 'e', 'status': 'evil', 'sources': [f'[[source:{SRC_A}]]']}]},
    ]
    for payload in bad_cases:
        with pytest.raises(ValueError):
            agent_references.validate_visual_card(payload, VERIFIED_EVIDENCE)
        segments = agent_references.parse_visual_card_blocks(_card_block(payload), VERIFIED_EVIDENCE)
        assert all(seg['kind'] == 'markdown' for seg in segments)
        assert f'[[source:{SRC_A}]]' in '\n'.join(seg['text'] for seg in segments)

    # Duplicate keys, prototype pollution key, NaN, malformed JSON
    for raw in (
        f'{{"type":"metrics","title":"重复","items":[{{"label":"a","value":"1","sources":["[[source:{SRC_A}]]"],"sources":["[[source:{SRC_A}]]"]}}]}}',
        f'{{"__proto__":{{"polluted":true}},"type":"metrics","title":"原型","items":[{{"label":"a","value":"1","sources":["[[source:{SRC_A}]]"]}}]}}',
        f'{{"type":"breakdown","title":"NaN","items":[{{"label":"a","percent":NaN,"sources":["[[source:{SRC_A}]]"]}}]}}',
        f'{{ broken json <script>alert(1)</script> [[source:{SRC_A}]] [[source:{SRC_BOGUS}]]',
    ):
        segments = agent_references.parse_visual_card_blocks(_card_block(raw), VERIFIED_EVIDENCE)
        assert all(seg['kind'] == 'markdown' for seg in segments)
        assert any(seg.get('fallback') is True for seg in segments)
        assert f'[[source:{SRC_A}]]' in '\n'.join(seg['text'] for seg in segments)


def test_streaming_unclosed_fence_and_outer_code_fence_safety():
    unclosed = f'前置结论 [[source:{SRC_A}]]\n\n```xwechat-card\n{{"type":"metrics","title":"流式中","items":[{{"label":"项","sources":["[[source:{SRC_A}]]"]'
    streaming_segs = agent_references.parse_visual_card_blocks(unclosed, VERIFIED_EVIDENCE, streaming=True)
    assert [s['kind'] for s in streaming_segs] == ['markdown', 'streaming_card']

    finished_segs = agent_references.parse_visual_card_blocks(unclosed, VERIFIED_EVIDENCE, streaming=False)
    assert all(s['kind'] == 'markdown' for s in finished_segs)
    assert any(s.get('fallback') is True and s.get('reason') == 'unclosed_card_fence' for s in finished_segs)
    assert f'[[source:{SRC_A}]]' in finished_segs[-1]['text']

    # Nested card block inside 4-backtick outer markdown example must NOT render as a card
    doc_example = f'````markdown\n```xwechat-card\n{{"type":"metrics","title":"文档示例","items":[{{"label":"a","value":"1","sources":["[[source:{SRC_A}]]"]}}]}}\n```\n````'
    example_segs = agent_references.parse_visual_card_blocks(doc_example, VERIFIED_EVIDENCE)
    assert len(example_segs) == 1
    assert example_segs[0]['kind'] == 'markdown'
    assert not example_segs[0].get('fallback')


def test_agent_service_citations_extracts_card_source_bindings(tmp_path):
    ai = AIService(AIStore(tmp_path / 'ai'))
    svc = AgentService(ai)
    run_id = 'run-card-citations'
    evidence = svc.workspace.evidence(run_id)
    for key, val in VERIFIED_EVIDENCE.items():
        evidence[key] = val

    card_answer = _card_block({
        'type': 'metrics',
        'title': '指标',
        'items': [
            {'label': '报价', 'value': '12800', 'sources': [f'[[source:{SRC_A}]]']},
            {'label': '付款', 'value': '已确认', 'sources': [f'[[source:{SRC_C}]]']},
        ],
    })
    extracted = svc.citations({'account': 'acc1', 'answer': card_answer, 'timeline': [], 'evidence': evidence, 'references': {}})
    extracted_ids = {item['source'] for item in extracted}
    assert {SRC_A, SRC_C}.issubset(extracted_ids)
