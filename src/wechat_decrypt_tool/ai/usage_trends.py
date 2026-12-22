"""Account-scoped reporting from immutable call identities and their recorded destinations."""
from collections import defaultdict
from datetime import date, datetime, time, timedelta
import math
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .insight_schemas import Nonblank
from .model_selection import FEATURES
from .providers import PRESETS, validate_url

Service = Literal['local', 'api', 'chatgpt', 'unclassified']
STATUSES = ('running', 'success', 'failed', 'cancelled', 'interrupted')
API_PROVIDERS = {p['provider'] for p in PRESETS} - {'ollama', 'lmstudio', 'custom'}


class UsageError(ValueError):
    pass


def _local_day(timestamp: float) -> str:
    # Floor to whole seconds so sub-microsecond floats right before local
    # midnight cannot round up into the next day in datetime.fromtimestamp.
    return datetime.fromtimestamp(math.floor(timestamp)).date().isoformat()


class Call(BaseModel):
    model_config = ConfigDict(strict=True, allow_inf_nan=False)
    id: Nonblank
    account: Nonblank
    started_at: float = Field(ge=0)
    status: Nonblank
    model: Nonblank = Field(max_length=200)
    feature: Nonblank | None = None
    provider: str | None = None
    recipient_host: Nonblank | None = None
    usage: dict
    usage_known: bool | None = None
    history_hidden: int | bool = Field(default=False, ge=0, le=1)

    def service(self):
        if self.recipient_host:
            validate_url('https://' + self.recipient_host)
            endpoint = urlsplit('//' + self.recipient_host)
            if endpoint.path:
                raise ValueError('Invalid recorded destination')
        if self.provider == 'chatgpt':
            return 'chatgpt'
        if self.recipient_host:
            if endpoint.hostname in {'localhost', '127.0.0.1', '::1'}:
                return 'local'
            return 'api'
        if self.provider in API_PROVIDERS:
            return 'api'
        return 'unclassified'

    def public(self, key, account):
        if self.account != account or self.id != key or self.status not in STATUSES:
            raise ValueError('Inconsistent call identity or status')
        known = self.usage_known if 'usage_known' in self.model_fields_set else bool(self.usage)
        counts = {k: self.usage.get(k) for k in ('input_tokens', 'output_tokens')}
        if known is None or any((known or k in self.usage) and (type(n) is not int or n < 0) for k, n in counts.items()):
            raise ValueError('Invalid token counts')
        return dict(id=key, started_at=self.started_at, day=_local_day(self.started_at),
                    status=self.status, feature=self.feature if self.feature in FEATURES else 'unclassified',
                    model=self.model, service=self.service(), usage_known=known,
                    input_tokens=counts['input_tokens'] if known else None,
                    output_tokens=counts['output_tokens'] if known else None)


def _totals():
    return dict(calls=0, input_tokens=0, output_tokens=0, unknown_usage_calls=0, failed_calls=0,
                statuses=dict.fromkeys(STATUSES, 0))


def _add(totals, call):
    totals['calls'] += 1
    totals['statuses'][call['status']] += 1
    totals['failed_calls'] += call['status'] == 'failed'
    if call['usage_known']:
        totals['input_tokens'] += call['input_tokens']
        totals['output_tokens'] += call['output_tokens']
    else:
        totals['unknown_usage_calls'] += 1


_INVALID_STARTED_AT_SQL = """
    SELECT id, body FROM records
    WHERE kind='usage' AND account=? AND json_extract(body,'$.started_at') IS NULL
    UNION ALL
    SELECT id, body FROM records
    WHERE kind='usage' AND account=? AND json_extract(body,'$.started_at') < 0
    UNION ALL
    SELECT id, body FROM records
    WHERE kind='usage' AND account=? AND json_extract(body,'$.started_at') IN (0, 1)
      AND json_type(body,'$.started_at') NOT IN ('real','integer')
    UNION ALL
    SELECT id, body FROM records
    WHERE kind='usage' AND account=? AND json_extract(body,'$.started_at') >= ''
    LIMIT 1
"""

_WINDOW_USAGE_SQL = """
    SELECT id, body, json_extract(body,'$.started_at') AS started FROM records
    WHERE kind='usage' AND account=?
      AND json_extract(body,'$.started_at') >= ?
      AND json_extract(body,'$.started_at') < ?
    ORDER BY json_extract(body,'$.started_at') DESC, id DESC
"""


def trends(store, account, days, *, day=None, feature=None, model=None, service=None, offset=0, limit=10):
    today = date.today()
    first = today - timedelta(days=days - 1)
    daily = {(first + timedelta(days=n)).isoformat(): _totals() for n in range(days)}
    if day is not None and day not in daily:
        raise UsageError('请选择统计范围内的本地日期')
    if feature is not None and feature not in FEATURES and feature != 'unclassified':
        raise UsageError('未知的 AI 功能')
    if model is not None and (not model.strip() or any(ord(c) < 32 for c in model)):
        raise UsageError('模型筛选条件无效')
    start = int(datetime.combine(first, time.min).timestamp())
    stop = int(datetime.combine(today + timedelta(days=1), time.min).timestamp())
    start_day, end_day = first.isoformat(), today.isoformat()
    filters = dict(day=day, feature=feature, model=model, service=service)
    options = {key: set() for key in ('feature', 'model', 'service')}
    groups = {key: defaultdict(_totals) for key in options}
    total, items, visible = _totals(), [], 0
    # The records primary key is (kind,id). A retry has its own id even within the same task.
    with store.connection() as db:
        if db.execute(_INVALID_STARTED_AT_SQL, (account, account, account, account)).fetchone() is not None:
            raise UsageError('AI 调用记录损坏，无法核对账号、时间、状态或用量')
        rows = db.execute(_WINDOW_USAGE_SQL, (account, start, stop))
        for row in rows:
            try:
                record = Call.model_validate_json(row['body'])
                call = record.public(row['id'], account)
            except (ValidationError, ValueError, OSError, OverflowError):
                raise UsageError('AI 调用记录损坏，无法核对账号、时间、状态或用量') from None
            if not (start_day <= call['day'] <= end_day):
                continue
            for key in options:
                options[key].add(call[key])
            if any(filters[k] is not None and filters[k] != call[k] for k in options):
                continue
            _add(daily[call['day']], call)
            if day is not None and day != call['day']:
                continue
            _add(total, call)
            for key in groups:
                _add(groups[key][call[key]], call)
            if not record.history_hidden:
                if offset <= visible < offset + limit:
                    items.append(call)
                visible += 1
    return dict(account=account, days=days, start=first.isoformat(), end=today.isoformat(),
                filters=filters, options={k: sorted(v) for k, v in options.items()},
                daily=[dict(day=d, **t) for d, t in daily.items()], totals=total,
                groups={k: [dict(name=n, **v) for n, v in sorted(group.items())] for k, group in groups.items()},
                items=items, visible=visible, limit=limit, offset=offset)
