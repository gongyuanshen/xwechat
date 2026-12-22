"""Account-scoped strategy cards. Only approved card fields enter reply context."""
from dataclasses import dataclass, field, replace
import time
from typing import Annotated, Literal
import unicodedata

from pydantic import ConfigDict, Field, field_validator

from ..agent_budget import size
from ..insight_live import digest
from ..insight_schemas import Nonblank, StrictModel
from .catalog import PACKS, ROWS

KIND = 'knowledge_registry'
CARD_BUDGET = 4096


def _normalize(text):
    return ''.join(unicodedata.normalize('NFKC', text).casefold().split())


class Card(StrictModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    title: Nonblank = Field(max_length=60)
    triggers: list[Annotated[str, Field(min_length=2, max_length=32)]] = Field(min_length=1, max_length=8)
    claim: Nonblank = Field(max_length=240)
    glossary: Nonblank = Field(max_length=120)
    evidence: Nonblank = Field(max_length=160)

    @field_validator('triggers')
    @classmethod
    def keywords(cls, values):
        words = {_normalize(word) for word in values}
        if len(words) != len(values) or any(len(word) < 2 for word in words):
            raise ValueError('触发词须有至少两个非空白字符，且不能重复')
        return values


class Source(StrictModel):
    filename: Nonblank = Field(max_length=180)
    file_hash: str = Field(pattern=r'^[a-f0-9]{64}$')


class Imported(StrictModel):
    action: Literal['import']
    card: Card
    source: Source


class Toggle(StrictModel):
    action: Literal['enable', 'disable', 'withdraw', 'restore']
    id: Nonblank = Field(max_length=80)


class Rollback(StrictModel):
    action: Literal['rollback']
    target: int = Field(ge=0)


class _Registry(StrictModel):
    account: Nonblank
    catalog: str
    events: list[Annotated[Imported | Toggle | Rollback, Field(discriminator='action')]]
    checksum: str

    def content_digest(self):
        return digest([self.account, self.catalog, [event.model_dump() for event in self.events]])


class InvalidRegistry(ValueError):
    """Storage or ownership failure. Never expose the underlying document in a diagnostic."""


class Conflict(ValueError):
    """Stale browser revision or edit that no longer applies."""


BUILTINS = {
    f'{pack_id}:{i}': (pack_id, Card(title=title, triggers=keywords.split(), claim=claim,
                                    glossary=glossary, evidence=evidence))
    for pack_id, cards in ROWS.items()
    for i, (title, keywords, claim, glossary, evidence) in enumerate(cards, 1)
}
CATALOG = digest([PACKS, ROWS])


@dataclass(frozen=True)
class _State:
    summary: str = '初始版本 · 全部停用'
    enabled: frozenset[str] = frozenset()
    withdrawn: frozenset[str] = frozenset()
    custom: dict[str, Imported] = field(default_factory=dict)

    def cards(self):
        for key, (pack, card) in BUILTINS.items():
            yield key, pack, card, None
        for key, item in self.custom.items():
            yield key, 'custom', item.card, item.source


def _apply(states, event):
    # Rollback is a new revision: it must not validate an old draft or discard later edits.
    current = states[-1]
    if isinstance(event, Rollback):
        if event.target >= len(states) - 1:
            raise ValueError('只能回滚到历史版本')
        return replace(states[event.target], summary=f'回滚至版本 {event.target}')
    if isinstance(event, Imported):
        # A renamed copy of the same file is not a second rule. Do not expose the source hash as the id.
        key = 'custom:' + digest([event.source.file_hash, event.card.model_dump()])
        if key in current.custom:
            raise Conflict('同一文档的这张策略卡已入库')
        return replace(current, custom=current.custom | {key: event},
                       summary=f'校对入库 · {event.card.title}')
    key = event.id
    if event.action in ('enable', 'disable'):
        if key not in PACKS:
            raise ValueError('知识包不存在')
        if (key in current.enabled) == (event.action == 'enable'):
            raise Conflict('知识包启用状态未变化')
        label = '启用' if event.action == 'enable' else '停用'
        return replace(current, enabled=current.enabled ^ {key}, summary=f'{label} · {PACKS[key]}')
    if key not in BUILTINS and key not in current.custom:
        raise ValueError('策略卡不存在')
    if (key in current.withdrawn) == (event.action == 'withdraw'):
        raise Conflict('策略卡撤回状态未变化')
    title = BUILTINS[key][1].title if key in BUILTINS else current.custom[key].card.title
    label = '撤回' if event.action == 'withdraw' else '恢复'
    return replace(current, withdrawn=current.withdrawn ^ {key}, summary=f'{label} · {title}')


def _load(db, account):
    rows = db.execute('SELECT id,account,body FROM records WHERE kind=? AND (account=? OR id=?)',
                      (KIND, account, account)).fetchall()
    states = [_State()]
    if not rows:
        return _Registry(account=account, catalog=CATALOG, events=[], checksum=''), states
    try:
        row = rows[0]
        record = _Registry.model_validate_json(row['body'])
        if len(rows) != 1 or (row['id'], row['account'], record.account) != (account,) * 3:
            raise ValueError
        if not record.events or record.catalog != CATALOG or record.content_digest() != record.checksum:
            raise ValueError
        for event in record.events:
            states.append(_apply(states, event))
    except (ValueError, TypeError):
        raise InvalidRegistry('知识包历史损坏、账号不符或内置版本不匹配，未覆盖原记录') from None
    return record, states


def snapshot(db, account, expected=None, event=None, *, options_only=False):
    if event is not None:
        db.execute('BEGIN IMMEDIATE')
    record, states = _load(db, account)
    if event is not None:
        if expected != len(record.events):
            raise Conflict('知识包版本已变化，请刷新并重新核对')
        states.append(_apply(states, event))
        record.events.append(event)
        record.checksum = record.content_digest()
        db.execute('''INSERT INTO records(kind,id,account,body,updated) VALUES(?,?,?,?,?)
                      ON CONFLICT(kind,id) DO UPDATE SET body=excluded.body,updated=excluded.updated''',
                   (KIND, account, account, record.model_dump_json(), time.time()))
    state = states[-1]
    result = dict(account=account, revision=len(record.events),
                  packs=[dict(id=key, title=title, enabled=key in state.enabled) for key, title in PACKS.items()])
    if not options_only:
        result['cards'] = [dict(id=key, pack_id=pack, withdrawn=key in state.withdrawn,
                                source=source.model_dump() if source else None, **card.model_dump())
                           for key, pack, card, source in state.cards()]
        result['history'] = [dict(revision=i, summary=state.summary) for i, state in enumerate(states)][::-1]
    return result


def revision(store, account: str) -> int:
    with store.connection() as db:
        record, _ = _load(db, account)
    return len(record.events)


def match(store, account: str, pack_ids: list[str], text: str) -> dict:
    with store.connection() as db:
        record, states = _load(db, account)
    state = states[-1]
    if len(set(pack_ids)) != len(pack_ids) or not set(pack_ids) <= state.enabled:
        raise ValueError('所选知识包重复、不存在或已停用，请重新选择')
    query = _normalize(text)
    ranked = []
    for key, pack, card, _ in state.cards():
        if pack not in pack_ids or key in state.withdrawn:
            continue
        # One span is one signal, even for overlapping alternatives such as 含税 / 不含税.
        remaining, hits = query, []
        for word in sorted(map(_normalize, card.triggers), key=len, reverse=True):
            if word in remaining:
                hits.append(len(word))
                remaining = remaining.replace(word, ' ')
        if hits:
            ranked.append(((-len(hits), -max(hits), pack_ids.index(pack)),
                           dict(id=key, pack_id=pack, **card.model_dump(exclude={'triggers'}))))
    # Include whole rules only: truncating a constraint can reverse its meaning.
    cards = []
    for _, card in sorted(ranked, key=lambda item: item[0]):
        if size([*cards, card]) <= CARD_BUDGET:
            cards.append(card)
        if len(cards) == 3:
            break
    return dict(revision=len(record.events), cards=cards)
