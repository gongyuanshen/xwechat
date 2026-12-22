"""Local, per-contact writing habits. Samples and related messages stay transient."""
from collections import Counter
from contextlib import closing
from hashlib import md5
import json
import sqlite3
import time
import re
from typing import Annotated, Literal

from pydantic import Field, ValidationError, field_validator

from ..account_identity import resolve_message_self_rowid
from ..chat_helpers import _iter_message_db_paths, _resolve_msg_table_name
from ..snapshot_registry import resolve_account_database_dir
from ..wrapped.cards.card_04_emoji_universe import (
    _extract_unicode_emoji_tokens, _load_wechat_text_emoji_matcher, _normalize_index_text_for_emoji_match,
)
from ..wrapped.cards.card_05_keywords_wordcloud import _weflow_common_phrase_or_empty
from .insight_live import digest
from .insight_schemas import Nonblank, StrictModel


WINDOW = 200
EXCERPTS = 12
EXCERPT_LENGTH = 120
Note = Annotated[str, Field(max_length=120)]
FeedbackTag = Literal['不像我', '太正式', '不该追问', '意思理解错了']
FEEDBACK = 'reply_feedback'
ROLLBACK = 'reply_style_rollback'


def _valid_private_username(value: str) -> str:
    if (not isinstance(value, str) or not value.strip() or value != value.strip()
            or value.endswith('@chatroom') or len(value) > 256
            or any(ord(c) < 32 or c in ',/\\' for c in value)):
        raise ValueError('请选择私聊联系人')
    return value


class StyleScope(StrictModel):
    account: Nonblank
    owner: Nonblank
    username: Nonblank
    snapshotGeneration: Nonblank

    @field_validator('username')
    @classmethod
    def private_chat(cls, value):
        return _valid_private_username(value)


class RelatedGroup(StyleScope):
    group: str = Field(max_length=256, pattern=r'^[^\s/\\\x00]+@chatroom$')


class Preferences(StrictModel):
    relationship: Note = ''
    tone: Note
    phrasing: Note
    address: Note
    avoid: Note


class StyleEdit(StyleScope):
    version: int = Field(ge=0)
    preferences: Preferences


class _Record(StrictModel):
    account: Nonblank
    owner: Nonblank
    username: Nonblank
    version: int = Field(gt=0)
    preferences: Preferences


class _RollbackRecord(StrictModel):
    account: Nonblank
    owner: Nonblank
    username: Nonblank
    adopted_version: int = Field(gt=0)
    previous_version: int = Field(ge=0)
    previous_preferences: Preferences
    extraction_id: Nonblank | None = Field(default=None, max_length=128)
    adopted_at: float


class AdoptStyle(StyleScope):
    version: int = Field(ge=0)
    preferences: Preferences
    extraction_id: Nonblank | None = Field(default=None, max_length=128)
    target_usernames: list[Nonblank] | None = Field(default=None, min_length=1, max_length=20)
    expected_versions: dict[Nonblank, int] | None = None
    confirmed: Literal[True]

    @field_validator('target_usernames')
    @classmethod
    def valid_targets(cls, values):
        if values is None:
            return None
        if len(set(values)) != len(values):
            raise ValueError('采用范围不能包含重复联系人')
        for item in values:
            _valid_private_username(item)
        return values


class RollbackStyle(StyleScope):
    version: int = Field(ge=1)
    confirmed: Literal[True]


class Feedback(StrictModel):
    id: Nonblank
    owner: Nonblank
    username: Nonblank
    account: Nonblank
    tags: list[FeedbackTag] = Field(max_length=4)
    legacy_tags: list[FeedbackTag] = Field(default_factory=list, max_length=4)
    updated_at: float


def feedback_record(store, scope):
    key = digest([scope.account, scope.owner, scope.username])
    with store.connection() as db:
        row = db.execute("SELECT account,body FROM records WHERE kind=? AND id=?", (FEEDBACK, key)).fetchone()
    if row is None:
        return None
    try:
        saved = Feedback.model_validate_json(row['body'])
    except (ValidationError, TypeError, ValueError):
        raise InvalidStyleRecord('联系人反馈记录损坏') from None
    if row['account'] != scope.account or (saved.id, saved.account, saved.owner, saved.username) != (
            key, scope.account, scope.owner, scope.username):
        raise InvalidStyleRecord('联系人反馈与账号不匹配')
    if not set(saved.legacy_tags) <= set(saved.tags) or len(set(saved.tags)) != len(saved.tags):
        raise InvalidStyleRecord('联系人反馈来源记录损坏')
    return saved


def feedback(store, scope):
    saved = feedback_record(store, scope)
    return saved.tags if saved else []


class StyleConflict(Exception):
    """The current snapshot, identity or edit version is no longer applicable."""


class InvalidStyleRecord(Exception):
    """Never include stored preferences in an error response or diagnostic."""


def _read_style_row(db, account, owner, username):
    key = digest([account, username])
    row = db.execute("SELECT account,body,updated FROM records WHERE kind='reply_style' AND id=?", (key,)).fetchone()
    if row is None:
        return key, 0, Preferences(tone='', phrasing='', address='', avoid=''), None
    try:
        saved = _Record.model_validate_json(row['body'])
    except (ValidationError, TypeError, ValueError):
        raise InvalidStyleRecord('表达偏好记录损坏，未覆盖原记录') from None
    if row['account'] != account or (saved.account, saved.username) != (account, username):
        raise InvalidStyleRecord('表达偏好与当前账号或联系人不匹配')
    if saved.owner != owner:
        raise StyleConflict('表达偏好属于不同的本人身份，已停止读写')
    return key, saved.version, saved.preferences, row['updated']


def _read_rollback_row(db, account, owner, username):
    key = digest([account, username])
    row = db.execute("SELECT account,body FROM records WHERE kind=? AND id=?", (ROLLBACK, key)).fetchone()
    if row is None:
        return key, None
    try:
        saved = _RollbackRecord.model_validate_json(row['body'])
    except (ValidationError, TypeError, ValueError):
        raise InvalidStyleRecord('表达偏好回滚记录损坏') from None
    if row['account'] != account or (saved.account, saved.username) != (account, username):
        raise InvalidStyleRecord('表达偏好回滚记录与当前账号或联系人不匹配')
    if saved.owner != owner:
        raise StyleConflict('表达偏好回滚记录属于不同的本人身份，已停止读写')
    return key, saved


def preferences_with_timestamp(store, scope, checkpoint):
    with store.connection() as db:
        checkpoint()
        _, version, prefs, updated = _read_style_row(db, scope.account, scope.owner, scope.username)
    return dict(version=version, preferences=prefs.model_dump(), updated=updated)


def rollback_status(store, scope, checkpoint=None):
    with store.connection() as db:
        if checkpoint:
            checkpoint()
        _, saved = _read_rollback_row(db, scope.account, scope.owner, scope.username)
    if saved is None:
        return dict(can_rollback=False, rollback_previous_version=None, rollback_adopted_version=None)
    return dict(can_rollback=True, rollback_previous_version=saved.previous_version,
                rollback_adopted_version=saved.adopted_version)


def preferences(store, scope, checkpoint):
    edit = isinstance(scope, StyleEdit)
    with store.connection() as db:
        if edit:
            db.execute('BEGIN IMMEDIATE')
        checkpoint()
        key, version, prefs, _ = _read_style_row(db, scope.account, scope.owner, scope.username)
        if edit:
            if version != scope.version:
                raise StyleConflict('表达偏好已在其他窗口修改，请重新读取')
            version, prefs = version + 1, scope.preferences
            record = _Record(account=scope.account, owner=scope.owner, username=scope.username,
                             version=version, preferences=prefs)
            checkpoint()
            db.execute("""INSERT INTO records(kind,id,account,body,updated) VALUES('reply_style',?,?,?,?)
                          ON CONFLICT(kind,id) DO UPDATE SET body=excluded.body,updated=excluded.updated""",
                       (key, scope.account, record.model_dump_json(), time.time()))
    return dict(version=version, preferences=prefs.model_dump())


def adopt_preferences(root, store, body: AdoptStyle, checkpoint):
    targets = list(body.target_usernames) if body.target_usernames else [body.username]
    for target in targets:
        if target == body.owner:
            raise ValueError('采用范围不能包含本人账号')
        if verified_owner(root, target, checkpoint) != body.owner:
            raise StyleConflict('采用范围中的会话与当前本人身份不一致')
    expected = dict(body.expected_versions or {})
    if body.username in targets:
        if body.username in expected and expected[body.username] != body.version:
            raise ValueError('当前联系人期望版本不一致')
        expected[body.username] = body.version

    now = time.time()
    applied = []
    with store.connection() as db:
        db.execute('BEGIN IMMEDIATE')
        checkpoint()
        if body.extraction_id:
            ext = db.execute(
                "SELECT account,body FROM records WHERE kind='reply_style_extract' AND id=?",
                (body.extraction_id,),
            ).fetchone()
            if ext is None:
                raise ValueError('指定的风格提炼记录不存在')
            if ext['account'] != body.account:
                raise StyleConflict('风格提炼记录与当前账号不匹配')
            try:
                parsed = json.loads(ext['body'])
            except (TypeError, ValueError):
                raise InvalidStyleRecord('风格提炼记录损坏') from None
            if not isinstance(parsed, dict) or not isinstance(parsed.get('account'), str) or not parsed['account'].strip() or not isinstance(parsed.get('owner'), str) or not parsed['owner'].strip():
                raise InvalidStyleRecord('风格提炼记录损坏')
            if parsed['account'] != body.account:
                raise StyleConflict('风格提炼记录与当前账号不匹配')
            if parsed['owner'] != body.owner:
                raise StyleConflict('风格提炼记录与当前本人身份不匹配')
        staged = []
        for target in targets:
            key, version, prev_prefs, _ = _read_style_row(db, body.account, body.owner, target)
            if target in expected and version != expected[target]:
                raise StyleConflict('表达偏好已在其他窗口修改，请重新读取')
            new_version = version + 1
            rollback_rec = _RollbackRecord(
                account=body.account, owner=body.owner, username=target,
                adopted_version=new_version, previous_version=version,
                previous_preferences=prev_prefs, extraction_id=body.extraction_id,
                adopted_at=now,
            )
            new_rec = _Record(
                account=body.account, owner=body.owner, username=target,
                version=new_version, preferences=body.preferences,
            )
            staged.append((target, key, version, new_version, rollback_rec, new_rec))
        checkpoint()
        for target, key, prev_version, new_version, rollback_rec, new_rec in staged:
            db.execute(
                """INSERT INTO records(kind,id,account,body,updated) VALUES(?,?,?,?,?)
                   ON CONFLICT(kind,id) DO UPDATE SET body=excluded.body,updated=excluded.updated""",
                (ROLLBACK, key, body.account, rollback_rec.model_dump_json(), now),
            )
            db.execute(
                """INSERT INTO records(kind,id,account,body,updated) VALUES('reply_style',?,?,?,?)
                   ON CONFLICT(kind,id) DO UPDATE SET body=excluded.body,updated=excluded.updated""",
                (key, body.account, new_rec.model_dump_json(), now),
            )
            applied.append(dict(username=target, version=new_version, previous_version=prev_version))
        _, current_version, current_prefs, _ = _read_style_row(db, body.account, body.owner, body.username)
        _, current_rb = _read_rollback_row(db, body.account, body.owner, body.username)
    return dict(
        version=current_version,
        preferences=current_prefs.model_dump(),
        can_rollback=current_rb is not None,
        rollback_previous_version=current_rb.previous_version if current_rb else None,
        applied_targets=applied,
    )


def rollback_preferences(store, body: RollbackStyle, checkpoint):
    now = time.time()
    with store.connection() as db:
        db.execute('BEGIN IMMEDIATE')
        checkpoint()
        key, version, _, _ = _read_style_row(db, body.account, body.owner, body.username)
        if version != body.version:
            raise StyleConflict('表达偏好已在其他窗口修改，请重新读取')
        _, saved = _read_rollback_row(db, body.account, body.owner, body.username)
        if saved is None:
            raise ValueError('当前没有可回滚的历史表达偏好')
        new_version = version + 1
        restored = _Record(
            account=body.account, owner=body.owner, username=body.username,
            version=new_version, preferences=saved.previous_preferences,
        )
        checkpoint()
        db.execute(
            """INSERT INTO records(kind,id,account,body,updated) VALUES('reply_style',?,?,?,?)
               ON CONFLICT(kind,id) DO UPDATE SET body=excluded.body,updated=excluded.updated""",
            (key, body.account, restored.model_dump_json(), now),
        )
        db.execute("DELETE FROM records WHERE kind=? AND id=?", (ROLLBACK, key))
    return dict(
        version=new_version,
        preferences=saved.previous_preferences.model_dump(),
        restored_from_version=saved.previous_version,
        can_rollback=False,
        rollback_previous_version=None,
    )


def verified_owner(account_dir, username, checkpoint):
    # Legacy imports may have live WAL pages: unlike a frozen send snapshot, open read-only, not immutable.
    suffix = md5(username.encode()).hexdigest()
    owner = None
    for path in _iter_message_db_paths(account_dir):
        checkpoint()
        with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)) as db:
            table = _resolve_msg_table_name(db, username)
            if table is None:
                continue
            matches = db.execute("SELECT name FROM sqlite_master WHERE type='table' AND lower(name) IN (?,?)",
                                 ('msg_' + suffix, 'chat_' + suffix)).fetchall()
            if matches != [(table,)]:
                raise StyleConflict('无法精确定位会话消息表')
            rowid, matched = resolve_message_self_rowid(db, account_dir)
            if rowid is None or (owner is not None and owner != matched):
                raise StyleConflict('消息分库中无法确认一致的本人身份')
            owner = matched
    if owner is None:
        raise StyleConflict('当前快照没有该会话的消息表')
    return owner


def verify_scope(root, scope, checkpoint):
    from ..routers.chat_contacts import _session_detail_snapshot_generation
    if root.name != scope.account or _session_detail_snapshot_generation(
            root, resolve_account_database_dir(root)) != scope.snapshotGeneration:
        raise StyleConflict('账号或快照已更新，请刷新会话详情')
    if verified_owner(root, scope.username, checkpoint) != scope.owner:
        raise StyleConflict('本人身份已变化，请刷新会话详情')
    if scope.username == scope.owner:
        raise ValueError('请选择其他联系人')


def shared_groups(root, scope, cancelled):
    from ..routers.chat_contacts import _load_common_groups_for_contact
    groups = _load_common_groups_for_contact(
        account_dir=root, contact_db_path=resolve_account_database_dir(root) / 'contact.db',
        target_username=scope.username, self_candidates=[scope.owner], cancel_event=cancelled)
    return {group['username'] for group in groups}


def read_window(reader, account, username, owner, checkpoint, *, limit=WINDOW, kind='text'):
    with closing(reader(account, username, None, None, descending=True, message_kind=kind,
                        page_size=limit, checkpoint=checkpoint)) as pages:
        page = next(pages)
    checkpoint()
    return verified_messages(page, username, owner, kind), page['has_more']


def verified_messages(page, username, owner, kind):
    if page['source'] != 'decrypted' or page['warning'] or page['username'] != username:
        raise StyleConflict('消息来源或会话不匹配，请刷新会话详情')
    messages = []
    for msg in page['messages']:
        media = msg['media']
        if media['type'] != (1 if kind == 'text' else 3) or media['isRevoked']:
            continue
        if (msg['username'] != username or msg['kind'] != kind
                or media['isSent'] != (msg['sender_id'] == owner)
                or (not username.endswith('@chatroom') and msg['sender_id'] not in (owner, username))):
            raise StyleConflict('消息归属与当前账号不符')
        if kind == 'image':
            messages.append(msg)
        elif text := media['content'].strip():
            messages.append(dict(sender=msg['sender_id'], time=msg['time'], source=msg['source'], text=text))
    return messages


def describe(messages, owner, has_more, window=WINDOW):
    texts = [m['text'] for m in messages if m['sender'] == owner]
    phrases = Counter(phrase for text in texts if (phrase := _weflow_common_phrase_or_empty(text)))
    punctuation = Counter(c for text in texts for c in text if c in '。！？，、；：…～.!?,;:~')
    emoji, _ = _load_wechat_text_emoji_matcher()
    return dict(
        samples=len(texts), window=window, has_more=has_more,
        polite=sum(bool(re.search(r'您|请问|劳烦|麻烦您|敬请|感谢|辛苦了', text)) for text in texts),
        casual=sum(bool(re.search(r'哈哈|嘿嘿|[呀啦哒哦哈嘛诶呗呢][！。～~!?？]*$', text)) for text in texts),
        average_length=round(sum(map(len, texts)) / len(texts), 1) if texts else None,
        multiline=sum('\n' in text for text in texts),
        with_emoji=sum(bool(emoji.search(_normalize_index_text_for_emoji_match(text))
                            or _extract_unicode_emoji_tokens(text)) for text in texts),
        punctuation=punctuation.most_common(5),
        phrases=[(p, n) for p, n in phrases.most_common(5) if n >= 2],
    )


def excerpts(messages, username, has_more):
    matched = [(m['time'], m['text']) for m in messages if m['sender'] == username]
    return dict(window=WINDOW, has_more=has_more or len(matched) > EXCERPTS,
                messages=[dict(time=timestamp, text=text[:EXCERPT_LENGTH], truncated=len(text) > EXCERPT_LENGTH)
                          for timestamp, text in matched[:EXCERPTS]])


def session_not_hidden(root, session):
    path = resolve_account_database_dir(root) / 'session.db'
    if not path.exists():
        return
    with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)) as db:
        rows = db.execute('SELECT is_hidden FROM SessionTable WHERE username=?', (session,)).fetchall()
    if rows and rows[0][0] != 0:
        raise StyleConflict('所选会话已隐藏，请重新选择')


def is_plain_text(msg, username, owner, *, expected_sender=None, require_owner=False):
    """Return stripped plain text for a verified non-revoked type==1 text message, or None if excluded."""
    media = msg['media']
    if media.get('isRevoked'):
        return None
    if media.get('type') != 1 or msg.get('kind') != 'text' or media.get('renderType', 'text') != 'text':
        return None
    if (msg.get('username') != username
            or media.get('isSent') != (msg.get('sender_id') == owner)
            or (not username.endswith('@chatroom') and msg.get('sender_id') not in (owner, username))):
        raise StyleConflict('消息归属与当前账号不符')
    if (media.get('quoteContent') or media.get('quoteServerId') or media.get('quoteTitle')
            or media.get('quoteUsername') or media.get('recordItem')
            or media.get('isForward') or media.get('forwarded')):
        return None
    if require_owner and (not media.get('isSent') or msg.get('sender_id') != owner):
        return None
    if expected_sender is not None and msg.get('sender_id') != expected_sender:
        return None
    content = media.get('content')
    if not isinstance(content, str):
        return None
    text = content.strip()
    if not text:
        return None
    lowered = text.lstrip().lower()
    if lowered.startswith('<msg') or (lowered.startswith('<?xml') and ('<appmsg' in lowered or '<recordinfo' in lowered)):
        return None
    return text
