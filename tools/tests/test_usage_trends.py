"""Exercise local date boundaries and detail visibility on the real audit store."""
from datetime import date, datetime, time, timedelta
import math
from types import SimpleNamespace

from fastapi.testclient import TestClient
import pytest

from test_chat_export_formats import ACCOUNT, SECOND, rig
from test_contact_memory import environment
from wechat_decrypt_tool import application_accounts
from wechat_decrypt_tool.ai.usage_trends import _INVALID_STARTED_AT_SQL, _WINDOW_USAGE_SQL
from wechat_decrypt_tool.api import app
from wechat_decrypt_tool.routers import ai

URL = '/api/ai/usage/trends'
TODAY = date.today()
MIDNIGHT = datetime.combine(TODAY, time.min).timestamp()


@pytest.fixture
def audit(environment, monkeypatch):
    service = SimpleNamespace(store=environment.ai)
    for module in (ai, application_accounts):
        monkeypatch.setattr(module, 'get_ai_service', lambda: service)
    return environment


def call(index, **changes):
    return dict(id=f'call-{index}', account=ACCOUNT, model='retired-model', feature='auto_reply', task_id='same-task',
                started_at=MIDNIGHT + index, status='success', usage_known=True,
                usage=dict(input_tokens=10, output_tokens=4), provider='custom', recipient_host='127.0.0.1:11434',
                recipient_id='private-target', prompt='private-query', api_key='private-key') | changes


def test_account_usage_is_independent_of_audit_paging_and_deletion(audit):
    def read(**kwargs):
        result = audit.client.get(URL, params=dict(account=ACCOUNT) | kwargs)
        assert result.status_code == 200, result.text[:220]
        assert result.headers['cache-control'] == 'no-store'
        assert all(x not in result.text for x in ('private-', '127.0.0.1', 'recipient', 'prompt', 'api_key', 'task_id'))
        return result.json()

    store = audit.ai
    assert read()['totals']['calls'] == 0
    for i in range(47):
        store.put('usage', call(i))
    store.put('usage', call(0))
    store.put('usage', call(47, status='failed', attempt=1, provider='openai', recipient_host='api.openai.com'))
    store.put('usage', call(48, attempt=2, feature='agent', started_at=MIDNIGHT - 60,
                            finished_at=MIDNIGHT + 60, provider='chatgpt', recipient_host='chatgpt.com'))
    store.put('usage', call(49, status='cancelled', provider=None, recipient_host=None))
    store.put('usage', call(50, status='interrupted', usage_known=False, usage={}))
    store.put('usage', call(51, account=SECOND))
    start = datetime.combine(TODAY - timedelta(days=6), time.min).timestamp()
    store.put('usage', call(52, started_at=start - 1))
    store.put('usage', call(53, started_at=MIDNIGHT + 86400))
    assert read(limit=50)['visible'] == 51
    assert len(read(limit=50, offset=50)['items']) == 1
    assert audit.client.delete('/api/ai/usage/records/call-0').status_code == 200
    store.hide_usage_records('call-1')
    page = read()
    assert page['start'] == (TODAY - timedelta(days=6)).isoformat() and page['end'] == TODAY.isoformat()
    assert page['totals'] == dict(calls=51, failed_calls=1, unknown_usage_calls=1, input_tokens=500,
        output_tokens=200, statuses=dict(running=0, success=48, cancelled=1, failed=1, interrupted=1))
    assert [d['calls'] for d in page['daily']] == [0, 0, 0, 0, 0, 1, 50]
    assert page['visible'] == 49 and page['items'][0]['input_tokens'] is None
    assert {r['name']: r['calls'] for r in page['groups']['service']} == dict(local=48, api=1, chatgpt=1, unclassified=1)
    ids = []
    for offset in range(0, page['visible'], 10):
        other = read(offset=offset)
        assert other['totals'] == page['totals'] and other['groups'] == page['groups']
        ids.extend(x['id'] for x in other['items'])
    assert len(set(ids)) == 49 and {'call-0', 'call-1', 'call-51', 'call-52', 'call-53'}.isdisjoint(ids)
    only = read(day=page['daily'][-2]['day'], model='retired-model', feature='agent', service='chatgpt')
    assert only['totals']['calls'] == 1 and only['items'][0]['id'] == 'call-48'
    assert read(service='api')['totals']['failed_calls'] == 1
    assert read(days=30)['totals']['calls'] == 52
    assert audit.client.get('/api/ai/usage').json()['calls'] == 54
    store.hide_usage_records()
    assert read()['visible'] == 0 and read()['totals'] == page['totals']


@pytest.mark.parametrize('invalid', [
    dict(usage={'input_tokens': -1, 'output_tokens': 1}), dict(usage={}), dict(usage_known='false'),
    dict(status='done'), dict(history_hidden=2), dict(started_at='bad'), dict(started_at=True), dict(started_at=None),
    dict(model=' '), dict(usage=None), dict(recipient_host='127.0.0.1:invalid'),
])
def test_corrupt_usage_fails_instead_of_showing_zero(audit, invalid):
    audit.ai.put('usage', call(1, **invalid))
    result = audit.client.get(URL, params=dict(account=ACCOUNT))
    assert result.status_code == 422 and '损坏' in result.text and 'private-' not in result.text


def test_no_cross_account_or_remote_trend_reads(audit):
    remote = TestClient(app, client=('192.0.2.34', 1234))
    assert remote.get(URL, params=dict(account=ACCOUNT)).status_code == 403
    for params in [dict(days=8), dict(service='other'), dict(day='invalid'), dict(model='  '), dict(feature='other'),
                   dict(day='2000-02-30'), dict(offset=-1), dict(limit=51), dict(account='../'), dict(extra='x')]:
        assert audit.client.get(URL, params=dict(account=ACCOUNT) | params).status_code == 422
    assert audit.client.get(URL + '?account=' + ACCOUNT + '&account=' + SECOND).status_code == 422
    audit.ai.put('usage', call(1, account=SECOND), account=ACCOUNT)
    result = audit.client.get(URL, params=dict(account=ACCOUNT))
    assert result.status_code == 422 and SECOND not in result.text


def test_sub_microsecond_local_midnight_boundaries_do_not_round_across_days(audit):
    today = date.today()
    first = today - timedelta(days=6)
    yesterday = today - timedelta(days=1)
    start = datetime.combine(first, time.min).timestamp()
    today_midnight = datetime.combine(today, time.min).timestamp()
    stop = datetime.combine(today + timedelta(days=1), time.min).timestamp()

    # Sub-microsecond floats right before local midnight pass SQLite `started < stop`,
    # while datetime.fromtimestamp(ts) rounds them to the next day 00:00:00 on Windows Python 3.11.
    before_start = math.nextafter(start, 0.0)
    before_today = math.nextafter(today_midnight, 0.0)
    before_stop_ulp = math.nextafter(stop, 0.0)
    before_stop_sub_half_us = stop - 4e-7
    before_stop_one_us = stop - 1e-6

    assert before_stop_ulp < stop
    assert before_start < start

    store = audit.ai
    store.put('usage', call(1, id='call-before-start', started_at=before_start, usage=dict(input_tokens=1, output_tokens=1)))
    store.put('usage', call(2, id='call-at-start', started_at=start, usage=dict(input_tokens=2, output_tokens=3)))
    store.put('usage', call(3, id='call-before-today', started_at=before_today, usage=dict(input_tokens=4, output_tokens=5)))
    store.put('usage', call(4, id='call-before-stop-1us', started_at=before_stop_one_us, usage=dict(input_tokens=6, output_tokens=7)))
    store.put('usage', call(5, id='call-before-stop-400ns', started_at=before_stop_sub_half_us, usage=dict(input_tokens=8, output_tokens=9)))
    store.put('usage', call(6, id='call-before-stop-ulp', started_at=before_stop_ulp, usage=dict(input_tokens=10, output_tokens=11)))
    store.put('usage', call(7, id='call-at-stop', started_at=stop, usage=dict(input_tokens=100, output_tokens=100)))

    response = audit.client.get(URL, params=dict(account=ACCOUNT, days=7, limit=20))
    assert response.status_code == 200, response.text[:220]
    page = response.json()
    assert page['start'] == first.isoformat() and page['end'] == today.isoformat()

    expected_days = {
        'call-before-stop-ulp': today.isoformat(),
        'call-before-stop-400ns': today.isoformat(),
        'call-before-stop-1us': today.isoformat(),
        'call-before-today': yesterday.isoformat(),
        'call-at-start': first.isoformat(),
    }
    assert page['visible'] == len(expected_days)
    assert len(page['items']) == len(expected_days)
    assert {item['id']: item['day'] for item in page['items']} == expected_days
    assert 'call-before-start' not in {item['id'] for item in page['items']}
    assert 'call-at-stop' not in {item['id'] for item in page['items']}

    assert page['totals']['calls'] == 5
    assert page['totals']['input_tokens'] == 2 + 4 + 6 + 8 + 10
    assert page['totals']['output_tokens'] == 3 + 5 + 7 + 9 + 11
    assert sum(bucket['calls'] for bucket in page['daily']) == page['totals']['calls']
    assert sum(bucket['input_tokens'] for bucket in page['daily']) == page['totals']['input_tokens']
    assert sum(bucket['output_tokens'] for bucket in page['daily']) == page['totals']['output_tokens']

    by_day = {bucket['day']: bucket for bucket in page['daily']}
    assert by_day[first.isoformat()]['calls'] == 1
    assert by_day[yesterday.isoformat()]['calls'] == 1
    assert by_day[today.isoformat()]['calls'] == 3
    assert by_day[today.isoformat()]['input_tokens'] == 6 + 8 + 10
    assert by_day[today.isoformat()]['output_tokens'] == 7 + 9 + 11

    today_only = audit.client.get(URL, params=dict(account=ACCOUNT, days=7, day=today.isoformat(), limit=20))
    assert today_only.status_code == 200, today_only.text[:220]
    today_page = today_only.json()
    assert today_page['totals']['calls'] == 3
    assert today_page['visible'] == 3
    assert {item['id'] for item in today_page['items']} == {
        'call-before-stop-ulp', 'call-before-stop-400ns', 'call-before-stop-1us',
    }

    # In the 30-day window, before_start lands on first - 1 day (not rounded up into first).
    month_response = audit.client.get(URL, params=dict(account=ACCOUNT, days=30, limit=20))
    assert month_response.status_code == 200, month_response.text[:220]
    month_page = month_response.json()
    assert month_page['totals']['calls'] == 6
    month_by_day = {bucket['day']: bucket for bucket in month_page['daily']}
    assert month_by_day[(first - timedelta(days=1)).isoformat()]['calls'] == 1
    assert month_by_day[first.isoformat()]['calls'] == 1
    assert next(item for item in month_page['items'] if item['id'] == 'call-before-start')['day'] == (
        first - timedelta(days=1)
    ).isoformat()


def test_usage_trends_queries_use_started_at_expression_index_without_full_scan(audit):
    store = audit.ai
    start = int(datetime.combine(TODAY - timedelta(days=6), time.min).timestamp())
    stop = int(datetime.combine(TODAY + timedelta(days=1), time.min).timestamp())
    with store.connection() as db:
        window_plan = [
            row[3]
            for row in db.execute('EXPLAIN QUERY PLAN ' + _WINDOW_USAGE_SQL, (ACCOUNT, start, stop))
        ]
        corrupt_plan = [
            row[3]
            for row in db.execute(
                'EXPLAIN QUERY PLAN ' + _INVALID_STARTED_AT_SQL,
                (ACCOUNT, ACCOUNT, ACCOUNT, ACCOUNT),
            )
        ]

    assert any(
        'SEARCH records USING INDEX records_started_at' in step and '<expr>>?' in step and '<expr><?' in step
        for step in window_plan
    ), window_plan
    assert not any('SCAN records' in step for step in window_plan), window_plan
    assert not any('TEMP B-TREE' in step for step in window_plan), window_plan

    assert sum('SEARCH records USING INDEX records_started_at' in step for step in corrupt_plan) == 4, corrupt_plan
    assert not any('SCAN records' in step for step in corrupt_plan), corrupt_plan
    assert not any('TEMP B-TREE' in step for step in corrupt_plan), corrupt_plan


@pytest.mark.parametrize('corrupt_started', [
    {'started_at': -1},
    {'started_at': -0.01},
    {'started_at': False},
    {'started_at': ''},
    {'started_at': []},
    {'started_at': {}},
    'missing',
])
def test_corrupt_started_at_variants_fail_via_indexed_probe(audit, corrupt_started):
    payload = call(1)
    if corrupt_started == 'missing':
        payload.pop('started_at')
    else:
        payload.update(corrupt_started)
    audit.ai.put('usage', payload)
    result = audit.client.get(URL, params=dict(account=ACCOUNT))
    assert result.status_code == 422 and '损坏' in result.text


def test_valid_zero_or_one_started_at_outside_window_is_not_flagged_corrupt(audit):
    audit.ai.put('usage', call(1, started_at=0))
    audit.ai.put('usage', call(2, started_at=1))
    audit.ai.put('usage', call(3, started_at=MIDNIGHT + 10))
    result = audit.client.get(URL, params=dict(account=ACCOUNT))
    assert result.status_code == 200, result.text[:220]
    assert result.json()['totals']['calls'] == 1
