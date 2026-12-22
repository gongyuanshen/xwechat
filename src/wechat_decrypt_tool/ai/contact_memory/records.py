"""Contact-local statements, evidence, review and a reproducible offline vec0 index."""
from collections import defaultdict
from datetime import datetime
import hashlib
import re
import sqlite3
from typing import Literal
import unicodedata

from pydantic import Field, model_validator
import sqlite_vec

from ..insight_schemas import Nonblank, StrictModel

VECTOR_SQL = 'CREATE VIRTUAL TABLE vectors USING vec0(embedding float[512] distance_metric=cosine, chunk_size=16)'
SCHEMA = """
CREATE TABLE memories(
    id INTEGER PRIMARY KEY, category TEXT NOT NULL, label TEXT NOT NULL, text TEXT NOT NULL, due_at INTEGER,
    status TEXT NOT NULL, source TEXT UNIQUE, quote TEXT, source_time INTEGER, created INTEGER NOT NULL,
    updated INTEGER NOT NULL
) STRICT;
CREATE TABLE history(id INTEGER PRIMARY KEY, action TEXT NOT NULL, memory_id INTEGER, at INTEGER NOT NULL) STRICT;
CREATE TABLE settings(id INTEGER PRIMARY KEY CHECK(id=1), observe INTEGER NOT NULL, automatic INTEGER NOT NULL,
                      checked INTEGER) STRICT;
INSERT INTO settings VALUES(1,0,0,NULL);
"""
Categories = Literal['fact', 'preference', 'commitment', 'relationship', 'timeline']


class Statement(StrictModel):
    category: Categories
    label: Nonblank = Field(max_length=60)
    text: Nonblank = Field(max_length=640)
    due_at: int | None = Field(default=None, gt=0, le=253402300799)

    @model_validator(mode='after')
    def validate_statement(self):
        if self.due_at is not None and self.category != 'commitment':
            raise ValueError('只有承诺事项可设置截止时间')
        if '\0' in self.label + self.text:
            raise ValueError('记忆中包含无效字符')
        return self


class Entry(Statement):
    id: int = Field(gt=0, le=2**63-1)
    status: Literal['pending', 'active', 'rejected', 'expired']
    source: str | None = Field(pattern=r'^[a-f0-9]{24}$')
    quote: Nonblank | None = Field(max_length=640)
    source_time: int | None = Field(ge=0, le=253402300799)
    created: int = Field(gt=0, le=253402300799)
    updated: int = Field(gt=0, le=253402300799)

    @model_validator(mode='after')
    def validate_source(self):
        if (self.source is None) != (self.quote is None) or (self.source is None) != (self.source_time is None):
            raise ValueError('记忆来源不完整')
        return self


def history(db, action, now, item=None):
    db.execute('INSERT INTO history(action,memory_id,at) VALUES(?,?,?)', (action, item, now))


def _normalize(text):
    return ''.join(unicodedata.normalize('NFKC', text).casefold().split())


def vector(text):
    # Character n-grams keep Chinese lexical recall entirely local, without a model download.
    text = _normalize(text)
    values = [0.0] * 512
    for width in (1, 2, 3):
        for i in range(len(text) - width + 1):
            code = hashlib.blake2s(text[i:i+width].encode(), digest_size=2).digest()
            values[int.from_bytes(code, 'little') % len(values)] += width
    return sqlite_vec.serialize_float32(values)


def _embedding(row):
    return vector(row['label'] + ':' + row['text'])


def _index(db, row):
    if row['status'] == 'active':
        db.execute('INSERT INTO vectors(rowid, embedding) VALUES(?,?)', (row['id'], _embedding(row)))


def _row(db, item):
    row = db.execute('SELECT * FROM memories WHERE id=?', (item,)).fetchone()
    if not row:
        raise ValueError('指定的记忆不存在')
    return row


def add(db, entry, now, *, message=None, automatic=False):
    status = 'active' if message is None or automatic else 'pending'
    source = (message['source'], message['text'], message['time']) if message else (None, None, None)
    item = db.execute('INSERT INTO memories VALUES(NULL,?,?,?,?,?,?,?,?,?,?)',
                      (entry.category, entry.label, entry.text, entry.due_at, status, *source, now, now)).lastrowid
    _index(db, _row(db, item))
    history(db, 'manual' if message is None else 'auto_approve' if automatic else 'candidate', now, item)


def change(db, command, now):
    item = command.id
    current = _row(db, item)
    if command.action == 'approve' and current['status'] != 'pending':
        raise ValueError('只有待审记忆可以通过')
    if current['status'] in ('rejected', 'expired'):
        raise ValueError('驳回或过期的记忆不可直接修改')
    if current['status'] == 'active':
        db.execute('DELETE FROM vectors WHERE rowid=?', (item,))
    if command.action == 'edit':
        entry = command.entry
        db.execute('UPDATE memories SET category=?,label=?,text=?,due_at=?,updated=? WHERE id=?',
                   (entry.category, entry.label, entry.text, entry.due_at, now, item))
    else:
        status = 'active' if command.action == 'approve' else 'rejected'
        db.execute('UPDATE memories SET status=?,updated=? WHERE id=?', (status, now, item))
    _index(db, _row(db, item))
    history(db, command.action, now, item)


# Extract only explicit, first-person peer statements. Never infer a claim from a question or someone else's quote.
_PATTERNS = [
    ('fact', '姓名', r'我叫(?!了|你|他|她|人|车|外卖)([\u3400-\u9fffA-Za-z·]{1,24})'),
    ('fact', '居住地', r'我(?:现在|目前)?住在(.+)'),
    ('fact', '生日', r'我的生日(?:是|在)(.+)'),
    ('fact', '职业', r'我的工作是(.+)'),
    ('relationship', '关系', r'我是你(?:的)?(.+)'),
    ('relationship', '关系', r'我们是(.+)'),
    ('preference', '喜好', r'我(?:最|比较|很)?(?:喜欢|爱吃|偏好)(.+)'),
    ('preference', '忌讳', r'我(?:不喜欢|讨厌|不吃|不能吃|对.+过敏)(.*)'),
    ('commitment', '对方承诺', r'我(?:答应|保证|承诺|会在|会帮|一定会)(.+)'),
    ('timeline', '时间线', r'我(?:今天|昨天|上周|上个月|去年|在\d{4}年)(.+)'),
]
_DATE = re.compile(r'(\d{4})[-年/](\d{1,2})[-月/](\d{1,2})日?')


def candidate(text):
    text = text.strip()
    if len(text) > 640 or re.search(r'''[?？“”「」‘’"'\r\n]|是不是|什么|哪里|哪儿|怎么|(?:吗|么|吧|呢)[。！!]*$''', text):
        return None
    statement = text.rstrip('。！!')
    if re.search(r'[。！!；;]', statement):
        return None
    for category, label, rule in _PATTERNS:
        match = re.fullmatch(rule, statement)
        if not match:
            continue
        due = None
        if category == 'commitment' and (date := _DATE.search(text)):
            try:
                due = int(datetime(*map(int, date.groups()), 23, 59, 59).timestamp())
            except (OSError, OverflowError, ValueError):
                return None
            if due <= 0:
                return None
        if category in {'fact', 'relationship'} and not match.group(1).strip():
            return None
        return Statement(category=category, label=label, due_at=due,
                         text=match.group(1).strip() if category in {'fact', 'relationship'} else text)
    return None


def extract(db, messages, username, now):
    automatic = db.execute('SELECT automatic FROM settings').fetchone()[0]
    count = 0
    for msg in reversed(messages):
        if msg['sender'] != username or db.execute('SELECT 1 FROM memories WHERE source=?', (msg['source'],)).fetchone():
            continue
        if entry := candidate(msg['text']):
            add(db, entry, now, message=msg, automatic=automatic)
            count += 1
    return count


def health(db, now):
    groups = defaultdict(lambda: defaultdict(list))
    expired, expected = [], {}
    for row in db.execute("SELECT * FROM memories WHERE status='active' ORDER BY id"):
        if row['category'] in ('fact', 'relationship'):
            groups[row['category'], _normalize(row['label'])][_normalize(row['text'])].append(row['id'])
        if row['category'] == 'commitment' and row['due_at'] is not None and row['due_at'] <= now:
            expired.append(row['id'])
        expected[row['id']] = _embedding(row)
    conflicts = [item for group in groups.values() if len(group) > 1 for ids in group.values() for item in ids]
    schema = db.execute("SELECT sql FROM sqlite_master WHERE name='vectors'").fetchone()
    damaged = not schema or schema[0] != VECTOR_SQL
    present = {}
    if not damaged:
        try:
            present = dict(db.execute('SELECT rowid, embedding FROM vectors'))
        except sqlite3.DatabaseError:
            # An unreadable index is a reported repair condition, never a successful empty search.
            damaged = True
    return dict(conflicts=conflicts, expired=expired, damaged=damaged,
                orphaned=sorted(present.keys() - expected.keys()),
                invalid=[i for i, v in expected.items() if present.get(i) != v])


def repair(db, report, now):
    for key, status in [('conflicts', 'pending'), ('expired', 'expired')]:
        for item in report[key]:
            db.execute('UPDATE memories SET status=?,updated=? WHERE id=?', (status, now, item))
            history(db, 'quarantine' if status == 'pending' else 'expire', now, item)
    db.execute('DROP TABLE IF EXISTS vectors')
    db.execute(VECTOR_SQL)
    for row in db.execute("SELECT * FROM memories WHERE status='active'"):
        _index(db, row)
    history(db, 'repair', now)
    if any(health(db, now).values()):
        raise ValueError('重建后的记忆体检未通过，原数据未替换')


def _terms(text):
    return set(re.findall(r'[\u3400-\u9fff]|[^\W_\u3400-\u9fff]+', unicodedata.normalize('NFKC', text).casefold()))


def search(db, query, now, *, limit=6):
    report = health(db, now)
    if report['damaged'] or report['orphaned'] or report['invalid']:
        raise ValueError('记忆向量索引异常，请先执行记忆修复')
    excluded = set(report['conflicts'] + report['expired'])
    terms = _terms(query)
    if not terms:
        return []
    phrase = _normalize(query)
    hits = db.execute('SELECT rowid,distance FROM vectors WHERE embedding MATCH ? AND k=? ORDER BY distance',
                      (vector(query), min(4096, limit * 8 + len(excluded))))
    result = []
    for item, distance in hits:
        if item not in excluded and distance < 1:
            row = _row(db, item)
            # Hash collisions are not evidence. Require literal overlap before revealing a fact to a model.
            text = row['label'] + ' ' + row['text']
            shared = terms & _terms(text)
            if not shared or not (phrase in _normalize(text) or _normalize(row['label']) in phrase
                                  or len(shared) >= 2 or any(len(word) > 1 for word in shared)):
                continue
            result.append(dict(id=item, category=row['category'], label=row['label'], text=row['text'],
                               due_at=row['due_at'], source_time=row['source_time']))
            if len(result) == limit:
                break
    return result
