"""Account-scoped literal search over existing message indexes and saved records."""
from collections import OrderedDict
import hashlib
import json
from datetime import datetime, timedelta
import math
import sqlite3
import threading
import time
from contextlib import closing
from pathlib import Path

from .attachment_service import attachment_key, extraction_source_matches, validate_extracted_text, ready_index
from .chat_helpers import (_resolve_account_dir, _make_search_tokens, _match_tokens, _make_snippet,
                           _build_fts_query, _load_contact_rows, _pick_display_name)
from .local_ocr import IMAGE_SUFFIXES
from .chat_search_index import get_chat_search_index_db_path
from .library_service import LibraryService
from .runtime_caches import register_runtime_cache_clearer
from .sqlite_diagnostics import open_sqlite_readonly
from .snapshot_registry import resolve_account_database_dir, snapshot_generation
from .snapshot_retention import snapshot_file_inventory
from .voice_transcription import search_voice_transcripts


MESSAGE_FIELDS = ('content', 'title', 'url', 'quoteTitle', 'quoteContent', 'amount')
_RECORDS_FTS_SCHEMA_VERSION = '2'
_LIBRARY_ITEM_KINDS = frozenset({'message', 'report', 'attachment', 'extracted_text', 'favorite', 'biz'})
_MEDIA_METHODS = frozenset({'document_text', 'local_ocr'})
_COVERAGE_CACHE_MAXSIZE = 64
_COVERAGE_CACHE_LOCK = threading.Lock()
_ATTACHMENT_COVERAGE_CACHE: OrderedDict[tuple, tuple[int, int, dict[str, int]]] = OrderedDict()

_RECORDS_FTS_DDL = """
    CREATE TABLE IF NOT EXISTS records_fts_state (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS records_fts_map (
        kind TEXT NOT NULL,
        id TEXT NOT NULL,
        fts_rowid INTEGER UNIQUE,
        account TEXT NOT NULL,
        updated REAL NOT NULL,
        updated_at REAL,
        folder_id TEXT,
        item_kind TEXT,
        username TEXT,
        anchor TEXT,
        extraction_method TEXT,
        status TEXT,
        has_text INTEGER NOT NULL DEFAULT 0,
        sig_json TEXT,
        invalid INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY(kind, id)
    );
    CREATE INDEX IF NOT EXISTS idx_records_fts_map_scope
        ON records_fts_map(kind, account, updated_at, updated DESC, id DESC);
    CREATE INDEX IF NOT EXISTS idx_records_fts_map_invalid
        ON records_fts_map(kind, account, invalid);
    CREATE INDEX IF NOT EXISTS idx_records_fts_map_folder
        ON records_fts_map(kind, account, folder_id);
    CREATE INDEX IF NOT EXISTS idx_records_fts_map_anchor
        ON records_fts_map(kind, account, username, anchor);
    CREATE INDEX IF NOT EXISTS idx_records_fts_map_fts_rowid
        ON records_fts_map(fts_rowid);
    CREATE TABLE IF NOT EXISTS records_fts_dirty (
        kind TEXT NOT NULL,
        id TEXT NOT NULL
    );
    CREATE VIRTUAL TABLE IF NOT EXISTS records_fts USING fts5(
        text,
        tokenize='unicode61'
    );
    CREATE TRIGGER IF NOT EXISTS records_fts_ai AFTER INSERT ON records
    WHEN NEW.kind IN ('local_media_text', 'library_item')
    BEGIN
        INSERT INTO records_fts_dirty(kind, id) VALUES (NEW.kind, NEW.id);
    END;
    CREATE TRIGGER IF NOT EXISTS records_fts_au AFTER UPDATE ON records
    WHEN NEW.kind IN ('local_media_text', 'library_item') OR OLD.kind IN ('local_media_text', 'library_item')
    BEGIN
        INSERT INTO records_fts_dirty(kind, id) VALUES (OLD.kind, OLD.id);
        INSERT INTO records_fts_dirty(kind, id) VALUES (NEW.kind, NEW.id);
    END;
    CREATE TRIGGER IF NOT EXISTS records_fts_ad AFTER DELETE ON records
    WHEN OLD.kind IN ('local_media_text', 'library_item')
    BEGIN
        INSERT INTO records_fts_dirty(kind, id) VALUES (OLD.kind, OLD.id);
    END;
"""


def clear_unified_search_caches() -> None:
    """Clear bounded in-memory caches used by unified search."""
    with _COVERAGE_CACHE_LOCK:
        _ATTACHMENT_COVERAGE_CACHE.clear()


register_runtime_cache_clearer("unified_search.attachment_coverage", clear_unified_search_caches)


def _fast_char_token_text(text: str) -> str:
    if not text:
        return ''
    compact = ''.join(text.lower().split())
    return ' '.join(compact) if compact else ''


def _prepare_library_item_index(row) -> tuple[tuple, str | None]:
    kind, rec_id, account, body, updated = row['kind'], row['id'], row['account'], row['body'], row['updated']
    try:
        record = LibraryService.decode({'id': rec_id, 'body': body}, 'library_item', account)
        timestamp = record['updated_at']
        valid_ts = type(timestamp) in (int, float) and math.isfinite(timestamp)
        folder_id = record['folder_id']
        item_kind = record['kind']
        if (not valid_ts or not isinstance(folder_id, str)
                or not isinstance(item_kind, str) or item_kind not in _LIBRARY_ITEM_KINDS
                or any(not isinstance(record[key], str) for key in ('title', 'content', 'notes'))
                or not isinstance(record['tags'], list) or any(not isinstance(tag, str) for tag in record['tags'])):
            return (kind, rec_id, account, updated, float(timestamp) if valid_ts else None,
                    folder_id if isinstance(folder_id, str) else None,
                    item_kind if isinstance(item_kind, str) else None,
                    None, None, None, None, 0, None, 1), None
        text = '\n'.join((record['title'], record['content'], record['notes'], '\n'.join(record['tags'])))
        has_text = 1 if text.strip() else 0
        fts_text = _fast_char_token_text(text) if has_text else None
        return (kind, rec_id, account, updated, float(timestamp), folder_id, item_kind,
                None, None, None, None, has_text, None, 0), fts_text
    except Exception:
        return (kind, rec_id, account, updated, None, None, None, None, None, None, None, 0, None, 1), None


def _prepare_media_text_index(row) -> tuple[tuple, str | None]:
    kind, rec_id, account, body, updated = row['kind'], row['id'], row['account'], row['body'], row['updated']
    try:
        cached = json.loads(body)
        state = validate_extracted_text(cached)
        method = state['extraction_method']
        if not isinstance(method, str) or method not in _MEDIA_METHODS:
            raise ValueError('invalid extraction method')
        sig = cached.get('message_signature')
        if sig is None and method == 'document_text':
            sig_json = None
        elif isinstance(sig, dict):
            sig_json = json.dumps(sig, sort_keys=True, separators=(',', ':'), ensure_ascii=False)
        else:
            raise ValueError('invalid message signature')
        username = cached.get('username')
        if not isinstance(username, str) or not username:
            username = sig.get('username') if isinstance(sig, dict) and isinstance(sig.get('username'), str) else None
        anchor = cached.get('anchor')
        if not isinstance(anchor, str) or not anchor:
            anchor = sig.get('anchor') if isinstance(sig, dict) and isinstance(sig.get('anchor'), str) else None
        text = state['text']
        has_text = 1 if text.strip() else 0
        fts_text = _fast_char_token_text(text) if has_text else None
        return (kind, rec_id, account, updated, None, None, None,
                username, anchor, method, state['status'], has_text, sig_json, 0), fts_text
    except Exception:
        return (kind, rec_id, account, updated, None, None, None, None, None, None, None, 0, None, 1), None


def _upsert_fts_entry(db: sqlite3.Connection, row) -> None:
    kind, rec_id = row['kind'], row['id']
    old = db.execute('SELECT fts_rowid FROM records_fts_map WHERE kind=? AND id=?', (kind, rec_id)).fetchone()
    if old is not None and old[0] is not None:
        db.execute('DELETE FROM records_fts WHERE rowid=?', (old[0],))
    meta, fts_text = (_prepare_library_item_index(row) if kind == 'library_item'
                      else _prepare_media_text_index(row))
    fts_rowid = None
    if fts_text:
        fts_rowid = db.execute('INSERT INTO records_fts(text) VALUES (?)', (fts_text,)).lastrowid
    db.execute(
        """INSERT INTO records_fts_map(
               kind, id, fts_rowid, account, updated, updated_at, folder_id, item_kind,
               username, anchor, extraction_method, status, has_text, sig_json, invalid
           ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(kind, id) DO UPDATE SET
               fts_rowid=excluded.fts_rowid, account=excluded.account, updated=excluded.updated,
               updated_at=excluded.updated_at, folder_id=excluded.folder_id, item_kind=excluded.item_kind,
               username=excluded.username, anchor=excluded.anchor,
               extraction_method=excluded.extraction_method, status=excluded.status,
               has_text=excluded.has_text, sig_json=excluded.sig_json, invalid=excluded.invalid""",
        (meta[0], meta[1], fts_rowid, *meta[2:]),
    )


def _sync_records_fts(store) -> str:
    """Idempotently ensure FTS5 tables/triggers exist and incrementally apply dirty record writes."""
    with store.connection() as db:
        has_state = db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='records_fts_state'"
        ).fetchone()
        version_row = (
            db.execute("SELECT value FROM records_fts_state WHERE key='schema_version'").fetchone()
            if has_state else None
        )
        if version_row is None or version_row[0] != _RECORDS_FTS_SCHEMA_VERSION:
            db.execute('DROP TRIGGER IF EXISTS records_fts_ai')
            db.execute('DROP TRIGGER IF EXISTS records_fts_au')
            db.execute('DROP TRIGGER IF EXISTS records_fts_ad')
            db.execute('DROP TABLE IF EXISTS records_fts')
            db.execute('DROP TABLE IF EXISTS records_fts_map')
            db.execute('DROP TABLE IF EXISTS records_fts_dirty')
            db.executescript(_RECORDS_FTS_DDL)
            rows = db.execute(
                "SELECT kind, id, account, body, updated FROM records WHERE kind IN ('local_media_text', 'library_item')"
            ).fetchall()
            for row in rows:
                _upsert_fts_entry(db, row)
            db.execute('DELETE FROM records_fts_dirty')
            db.execute(
                "INSERT OR REPLACE INTO records_fts_state(key, value) VALUES ('schema_version', ?)",
                (_RECORDS_FTS_SCHEMA_VERSION,),
            )
            rev = '1'
            db.execute("INSERT OR REPLACE INTO records_fts_state(key, value) VALUES ('sync_rev', ?)", (rev,))
            return rev

        dirty = db.execute('SELECT DISTINCT kind, id FROM records_fts_dirty').fetchall()
        rev_row = db.execute("SELECT value FROM records_fts_state WHERE key='sync_rev'").fetchone()
        rev_num = int(rev_row[0]) if rev_row and str(rev_row[0]).isdigit() else 1
        if not dirty:
            return str(rev_num)

        for drow in dirty:
            dkind, did = drow['kind'], drow['id']
            if dkind not in ('local_media_text', 'library_item'):
                continue
            current = db.execute(
                'SELECT kind, id, account, body, updated FROM records WHERE kind=? AND id=?',
                (dkind, did),
            ).fetchone()
            if current is None:
                old = db.execute('SELECT fts_rowid FROM records_fts_map WHERE kind=? AND id=?', (dkind, did)).fetchone()
                if old is not None and old[0] is not None:
                    db.execute('DELETE FROM records_fts WHERE rowid=?', (old[0],))
                db.execute('DELETE FROM records_fts_map WHERE kind=? AND id=?', (dkind, did))
            else:
                _upsert_fts_entry(db, current)
        db.execute('DELETE FROM records_fts_dirty')
        rev_num += 1
        db.execute("INSERT OR REPLACE INTO records_fts_state(key, value) VALUES ('sync_rev', ?)", (str(rev_num),))
        return str(rev_num)


def _sqlite_file_stamp(path: Path) -> tuple:
    resolved = path.resolve()
    st = resolved.stat()
    with resolved.open('rb') as fp:
        header = fp.read(40)
    change_bytes = header[24:40] if len(header) >= 40 else header
    wal = Path(f'{resolved}-wal')
    try:
        wst = wal.stat()
        wal_sig = (wst.st_size, wst.st_mtime_ns)
    except FileNotFoundError:
        wal_sig = None
    return (st.st_size, st.st_mtime_ns, change_bytes, wal_sig)


def _payload(body):
    value = json.loads(body)
    if not isinstance(value, dict) or not isinstance(value.get('id'), str) or not value['id']:
        raise ValueError('消息索引来源损坏：缺少消息定位')
    for key in MESSAGE_FIELDS:
        types = (str, int, float) if key == 'amount' else (str,)
        if key in value and type(value[key]) not in types:
            raise ValueError(f'消息索引字段损坏：{key}')
    return value


def _fields(payload):
    return {key: str(payload[key]) for key in MESSAGE_FIELDS if payload.get(key) is not None}


def _matched_fields(fields, tokens):
    return [key for key, text in fields.items() if any(token.lower() in text.lower() for token in tokens)]


def _message_item(row, payload, source, text, tokens, matched_fields):
    if any(payload[key] != row['username'] for key in ('username', 'conversationUsername') if key in payload):
        raise ValueError('消息索引来源损坏：会话身份不一致')
    if row['db_stem'] == 'anti_revoke':
        # This is the identity written by format_revoked_message_as_chat_item;
        # its original database/table may differ from the archive's meta row.
        if row['server_id']:
            source_id = payload.get('serverIdStr') or str(row['server_id'])
            if not isinstance(source_id, str) or not source_id.isdigit() or int(source_id) != row['server_id']:
                raise ValueError('消息索引来源损坏：撤回存档服务端标识不一致')
        elif payload.get('db') and payload.get('table'):
            source_id = f"{payload['db']}:{payload['table']}:{row['local_id']}"
        else:
            source_id = str(row['local_id'])
        expected = f"anti_revoke:{row['username']}:{source_id}"
        if row['table_name'] != 'revoked_messages' or payload.get('isRevoked') is not True:
            raise ValueError('消息索引来源损坏：撤回存档类型不一致')
    else:
        expected = f"{row['db_stem']}:{row['table_name']}:{row['local_id']}"
    if payload['id'] != expected:
        raise ValueError('消息索引来源损坏：消息定位与索引记录不一致')
    return {'id': payload['id'], 'source': source, 'title': payload.get('title') or payload.get('content', '')[:80] or row['render_type'],
            'snippet': _make_snippet(text, tokens, max_len=240), 'matched_fields': matched_fields,
            'timestamp': row['create_time'], 'username': row['username'], 'anchor': payload['id'],
            'conversation_name': payload.get('conversationName') or row['username'],
            'sender': row['sender_username'], 'sender_name': payload.get('senderDisplayName') or row['sender_username'],
            'is_revoked': payload.get('isRevoked', False), 'revoke_time': payload.get('revokeTime')}


def _time_scope(start_time, end_time):
    clauses = ['m.is_hidden=0', 'm.is_official=0']
    params = []
    for expression, value in (('m.create_time>=?', start_time), ('m.create_time<=?', end_time)):
        if value is not None:
            clauses.append(expression)
            params.append(value)
    return clauses, params


def review_messages(directory, view, days, cursor, limit):
    """Snapshot facts only: no unread, send ledger, or model state."""
    index, status, message = ready_index(directory)
    generation = snapshot_generation(directory)
    result = dict(account=directory.name, snapshotGeneration=generation, view=view, days=days)
    if status != 'success':
        return dict(result, status=status, message=message)
    if index['build'].get('status') == 'building':
        return dict(result, status='index_building', message='正在更新消息索引，完成后请刷新。')
    if not index['upToDate'] or index['schemaVersion'] is None:
        return dict(result, status='index_stale', message='聊天快照已更新或索引版本过旧，请更新索引后再回顾。')

    today = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    start = int((today - timedelta(days=days - 1)).timestamp())
    end = int((today + timedelta(days=1)).timestamp())
    # Cross-shard same-second ordering: db_stem precedes per-shard local_id (matches chat.py).
    order_cols = 'create_time DESC, sort_seq DESC, db_stem DESC, local_id DESC, table_name DESC'
    page_order = 'page.create_time DESC, page.sort_seq DESC, page.db_stem DESC, page.local_id DESC, page.table_name DESC'
    with snapshot_file_inventory(), closing(open_sqlite_readonly(index['path'])) as db:
        db.row_factory = sqlite3.Row
        db.execute('BEGIN')
        build = db.execute("SELECT value FROM meta WHERE key='build_id'").fetchone()
        if not build or not build[0]:
            raise ValueError('消息索引缺少构建标识')
        stamp = [directory.name, generation, index['schemaVersion'], build[0], view, start, end]
        version = hashlib.sha256(json.dumps(stamp).encode()).hexdigest()
        offset = 0
        if cursor:
            previous, position = cursor.split(':')
            if previous != version:
                return dict(result, status='changed', message='快照、索引或日期已变化，请刷新消息回顾。')
            offset = int(position)

        if view == 'direct':
            # Single CTE/window query replaces dual NOT EXISTS subqueries:
            # For each direct conversation active in [start, end), rank all non-system messages
            # with create_time >= start (which necessarily contains its snapshot-wide latest row).
            fetched = db.execute(f"""
                WITH active_users AS (
                    SELECT DISTINCT username
                    FROM message_meta
                    WHERE is_hidden=0 AND is_official=0 AND db_stem!='anti_revoke'
                      AND local_type!=10000 AND render_type!='system'
                      AND username NOT LIKE '%@chatroom'
                      AND create_time>=? AND create_time<?
                ),
                ranked AS (
                    SELECT m.*,
                           RANK() OVER (
                               PARTITION BY m.username
                               ORDER BY m.create_time DESC, m.sort_seq DESC,
                                        m.db_stem DESC, m.local_id DESC, m.table_name DESC
                           ) AS _rn
                    FROM message_meta m
                    JOIN active_users u ON u.username=m.username
                    WHERE m.db_stem!='anti_revoke' AND m.local_type!=10000 AND m.render_type!='system'
                      AND m.create_time>=?
                ),
                scoped AS (
                    SELECT *
                    FROM ranked
                    WHERE _rn=1 AND is_hidden=0 AND is_official=0
                      AND create_time>=? AND create_time<?
                ),
                stats AS (
                    SELECT count(*) AS _examined,
                           count(*) FILTER (WHERE is_sent IS NULL) AS _unknown
                    FROM scoped
                ),
                page AS (
                    SELECT s.*, f.payload_json
                    FROM scoped s
                    LEFT JOIN message_fts f ON f.rowid=s.rowid
                    WHERE s.is_sent=0
                    ORDER BY {order_cols}
                    LIMIT ? OFFSET ?
                )
                SELECT stats._examined, stats._unknown, page.rowid AS _page_rowid, page.*
                FROM stats
                LEFT JOIN page ON 1=1
                ORDER BY {page_order}
            """, (start, end, start, start, end, limit + 1, offset)).fetchall()
        else:
            fetched = db.execute(f"""
                WITH scoped AS (
                    SELECT m.*
                    FROM message_meta m
                    WHERE m.is_hidden=0 AND m.is_official=0 AND m.db_stem!='anti_revoke'
                      AND m.local_type!=10000 AND m.render_type!='system'
                      AND m.create_time>=? AND m.create_time<?
                      AND m.username LIKE '%@chatroom'
                ),
                stats AS (
                    SELECT count(*) AS _examined,
                           count(*) FILTER (WHERE is_sent IS NULL OR (is_sent=0 AND mentions_self IS NULL)) AS _unknown
                    FROM scoped
                ),
                page AS (
                    SELECT s.*, f.payload_json
                    FROM scoped s
                    LEFT JOIN message_fts f ON f.rowid=s.rowid
                    WHERE s.is_sent=0 AND s.mentions_self=1
                    ORDER BY {order_cols}
                    LIMIT ? OFFSET ?
                )
                SELECT stats._examined, stats._unknown, page.rowid AS _page_rowid, page.*
                FROM stats
                LEFT JOIN page ON 1=1
                ORDER BY {page_order}
            """, (start, end, limit + 1, offset)).fetchall()
        examined = fetched[0]['_examined'] if fetched else 0
        unknown = fetched[0]['_unknown'] if fetched else 0
        rows = [row for row in fetched if row['_page_rowid'] is not None]
    items = []
    for row in rows[:limit]:
        if row['payload_json'] is None:
            raise ValueError('消息索引缺少原消息记录')
        payload = _payload(row['payload_json'])
        items.append(_message_item(row, payload, 'chat', payload.get('content') or payload.get('title', ''), [], []))
    contacts = _load_contact_rows(resolve_account_database_dir(directory) / 'contact.db',
                                  [item[key] for item in items for key in ('username', 'sender')])
    for item in items:
        item['conversation_name'] = _pick_display_name(contacts.get(item['username']), item['username'])
        item['sender_name'] = _pick_display_name(contacts.get(item['sender']), item['sender'])
    return dict(result, status='success', items=items, version=version,
                coverage=dict(start=start, end=end, examined=examined, unknown=unknown),
                nextCursor=f'{version}:{offset + limit}' if len(rows) > limit else None)


def _chat(db, tokens, offset, limit, start_time, end_time):
    clauses, params = _time_scope(start_time, end_time)
    # A file card belongs to Files. Keep real mentions and archive-only messages.
    clauses.append("(m.render_type <> 'file' OR m.db_stem = 'anti_revoke')")
    scope = ' AND '.join(clauses)
    available = db.execute('SELECT count(*) FROM message_meta m WHERE ' + scope, params).fetchone()[0]
    # Punctuation-only terms cannot produce unicode61 candidates. This query
    # shape is selected up front; query failures never switch execution modes.
    candidate_terms = [token for token in tokens if any(char.isalnum() for char in token)]
    fts_query = _build_fts_query(' '.join(candidate_terms))
    mode = 'fts' if fts_query else 'literal_scan'
    if fts_query:
        clauses.append('message_fts MATCH ?')
        params.append(fts_query)
    rows = db.execute('SELECT m.*,f.payload_json FROM message_meta m JOIN message_fts f ON f.rowid=m.rowid WHERE '
        + ' AND '.join(clauses) + ' ORDER BY m.create_time DESC,m.sort_seq DESC,m.local_id DESC,m.rowid DESC', params)
    items = []
    matched = 0
    for row in rows:
        payload = _payload(row['payload_json'])
        fields = _fields(payload)
        text = '\n'.join(fields.values())
        if not _match_tokens(text, tokens):
            continue
        matched += 1
        if matched <= offset:
            continue
        items.append(_message_item(row, payload, 'chat', text, tokens, _matched_fields(fields, tokens)))
        if len(items) > limit:
            break
    return items[:limit], len(items) > limit, {'available': available, 'searched': available,
        'message': '本地聊天索引，不含隐藏会话和公众号。文件卡片归入文件组，聊天中提及的文件名仍可查找。'}, mode


def _compute_attachment_coverage(db, account, source, clauses, params, documents, has_unanchored_cache):
    if has_unanchored_cache:
        db.create_function('attachment_key', 2, lambda username, anchor: attachment_key(account, username, anchor), deterministic=True)
        join_clause = (
            "LEFT JOIN ai.records_fts_map e "
            "ON e.kind='local_media_text' AND e.account=? "
            "AND e.id=attachment_key(m.username, json_extract(f.payload_json,'$.id'))"
        )
    else:
        join_clause = (
            "LEFT JOIN ai.records_fts_map e "
            "ON e.kind='local_media_text' AND e.account=? "
            "AND e.username=m.username AND e.anchor=(m.db_stem || ':' || m.table_name || ':' || m.local_id)"
        )
    sql = (
        "SELECT m.username, m.render_type, f.payload_json, "
        "e.id AS rec_id, e.extraction_method, e.status, e.has_text, e.sig_json, e.invalid "
        "FROM message_meta m JOIN message_fts f ON f.rowid=m.rowid "
        + join_clause + " WHERE " + ' AND '.join(clauses)
        + " ORDER BY m.create_time DESC,m.sort_seq DESC,m.local_id DESC,m.rowid DESC"
    )
    counts = dict.fromkeys(('complete', 'partial', 'no_text', 'not_extracted', 'stale', 'document_text', 'local_ocr'), 0)
    available = searched = 0
    seen = set()
    for row in db.execute(sql, [account, *params]):
        payload = _payload(row['payload_json'])
        title = payload.get('title', '')
        if not documents and row['render_type'] == 'file' and Path(title).suffix.lower() not in IMAGE_SUFFIXES | {'.pdf'}:
            continue
        identity = (row['username'], payload['id'])
        if identity in seen:
            continue
        seen.add(identity)
        available += 1
        has_searchable = bool(documents and title.strip())
        if row['rec_id'] is None:
            counts['not_extracted'] += 1
        else:
            if row['invalid']:
                raw_row = db.execute(
                    "SELECT body FROM ai.records WHERE kind='local_media_text' AND id=?",
                    (row['rec_id'],),
                ).fetchone()
                cached = json.loads(raw_row[0]) if raw_row is not None else None
                state = validate_extracted_text(cached)
                extraction_source_matches(state['extraction_method'], cached.get('message_signature'),
                                          account, row['username'], payload)
                raise ValueError('附件正文缓存损坏')
            method = row['extraction_method']
            sig = json.loads(row['sig_json']) if row['sig_json'] is not None else None
            if not extraction_source_matches(method, sig, account, row['username'], payload):
                counts['stale'] += 1
            else:
                counts[method] += 1
                counts[row['status']] += 1
                if (documents or method == 'local_ocr') and row['has_text']:
                    has_searchable = True
        if has_searchable:
            searched += 1
    return available, searched, counts


def _attachment_coverage(db, index_path, store, sync_rev, account, source, images_only, start_time, end_time,
                         clauses, params, documents, has_unanchored_cache):
    stamp = _sqlite_file_stamp(index_path)
    cache_key = (
        account, str(index_path.resolve()), stamp, str(store.path.resolve()), sync_rev,
        source, bool(images_only), start_time, end_time,
    )
    with _COVERAGE_CACHE_LOCK:
        cached = _ATTACHMENT_COVERAGE_CACHE.get(cache_key)
        if cached is not None:
            _ATTACHMENT_COVERAGE_CACHE.move_to_end(cache_key)
            available, searched, counts = cached
            return available, searched, dict(counts)
    available, searched, counts = _compute_attachment_coverage(
        db, account, source, clauses, params, documents, has_unanchored_cache
    )
    with _COVERAGE_CACHE_LOCK:
        _ATTACHMENT_COVERAGE_CACHE[cache_key] = (available, searched, dict(counts))
        _ATTACHMENT_COVERAGE_CACHE.move_to_end(cache_key)
        while len(_ATTACHMENT_COVERAGE_CACHE) > _COVERAGE_CACHE_MAXSIZE:
            _ATTACHMENT_COVERAGE_CACHE.popitem(last=False)
    return available, searched, counts


def _eval_attachment_row(row, account, source, documents, tokens):
    payload = _payload(row['payload_json'])
    if not documents and row['render_type'] == 'file' and Path(payload.get('title', '')).suffix.lower() not in IMAGE_SUFFIXES | {'.pdf'}:
        return None
    fields = {'filename': payload.get('title', '')} if documents else {}
    state = None
    if row['extraction_body'] is not None:
        cached = json.loads(row['extraction_body'])
        state = validate_extracted_text(cached)
        method = state['extraction_method']
        if not extraction_source_matches(method, cached.get('message_signature'), account, row['username'], payload):
            state = None
        elif (documents or method == 'local_ocr') and state['text'].strip():
            fields['extracted_text'] = state['text']
    text = '\n'.join(fields.values())
    if not text.strip():
        return None
    if not _match_tokens(text, tokens):
        return None
    return payload, fields, state, text


def _build_attachment_item(row, payload, fields, state, text, source, tokens):
    item = _message_item(row, payload, source, text, tokens, _matched_fields(fields, tokens))
    if state:
        item['extraction'] = {**{key: value for key, value in state.items() if key != 'text'}, 'updated': row['extraction_updated']}
    return item


def _parse_anchor_tuple(anchor: str):
    parts = anchor.split(':', 2)
    if len(parts) != 3 or not parts[0] or not parts[1]:
        return None
    try:
        return parts[0], parts[1], int(parts[2])
    except ValueError:
        return None


def _attachments(db, index_path, store, account, source, tokens, offset, limit, start_time, end_time, images_only):
    sync_rev = _sync_records_fts(store)
    clauses, params = _time_scope(start_time, end_time)
    documents = source == 'documents'
    # With both groups selected, a scanned file belongs to Files before either page is cut.
    clauses.append("m.db_stem <> 'anti_revoke'")
    if documents:
        clauses.append("m.render_type='file'")
        description = '文件名可直接搜索，正文仅含已提取或识别且来源有效的文字。'
    elif images_only:
        clauses.append("m.render_type='image'")
        description = '仅含已识别的图片消息，作为文件发送的图片与 PDF 文字归入文件组。'
    else:
        clauses.append("m.render_type IN ('file','image')")
        description = '仅搜索文件和图片中已识别且来源有效的文字，不会自动识别。'
    db.execute('ATTACH DATABASE ? AS ai', (store.path.resolve().as_uri() + '?mode=ro',))

    has_unanchored_cache = db.execute(
        "SELECT 1 FROM ai.records_fts_map WHERE kind='local_media_text' AND account=? "
        "AND (username IS NULL OR anchor IS NULL) LIMIT 1",
        (account,),
    ).fetchone() is not None

    available, searched, counts = _attachment_coverage(
        db, index_path, store, sync_rev, account, source, images_only, start_time, end_time,
        clauses, params, documents, has_unanchored_cache,
    )
    coverage = {'available': available, 'searched': searched, 'counts': counts, 'message': description}

    candidate_terms = [token for token in tokens if any(char.isalnum() for char in token)]
    fts_query = _build_fts_query(' '.join(candidate_terms)) if candidate_terms else ''
    use_fts = bool(fts_query) and not has_unanchored_cache
    mode = 'fts' if use_fts else 'literal_scan'

    items = []
    matched = 0
    seen = set()

    if use_fts:
        if not documents:
            # OCR only searches extracted_text from local_ocr records.
            ocr_hits = db.execute(
                "SELECT m.username, m.anchor FROM ai.records_fts f "
                "JOIN ai.records_fts_map m ON m.fts_rowid=f.rowid "
                "WHERE f.text MATCH ? AND m.kind='local_media_text' AND m.account=? "
                "AND m.extraction_method='local_ocr' AND m.invalid=0 AND m.has_text=1",
                (fts_query, account),
            ).fetchall()
            candidate_pairs = {(r['username'], r['anchor']) for r in ocr_hits}
        elif len(candidate_terms) == 1:
            # Single token: match in filename (message_fts) OR extracted_text (ai.records_fts).
            term_q = fts_query
            body_hits = db.execute(
                "SELECT m.username, m.anchor FROM ai.records_fts f "
                "JOIN ai.records_fts_map m ON m.fts_rowid=f.rowid "
                "WHERE f.text MATCH ? AND m.kind='local_media_text' AND m.account=? "
                "AND m.invalid=0 AND m.has_text=1",
                (term_q, account),
            ).fetchall()
            name_hits = db.execute(
                "SELECT m.username, (m.db_stem || ':' || m.table_name || ':' || m.local_id) AS anchor "
                "FROM message_meta m JOIN message_fts f ON f.rowid=m.rowid "
                "WHERE " + ' AND '.join([*clauses, 'message_fts MATCH ?']),
                [*params, term_q],
            ).fetchall()
            candidate_pairs = {(r['username'], r['anchor']) for r in body_hits} | {
                (r['username'], r['anchor']) for r in name_hits
            }
        else:
            # Multi-token documents query: each token may hit filename OR extracted_text.
            candidate_pairs = None
            for term in candidate_terms:
                term_q = _build_fts_query(term)
                if not term_q:
                    continue
                body_hits = db.execute(
                    "SELECT m.username, m.anchor FROM ai.records_fts f "
                    "JOIN ai.records_fts_map m ON m.fts_rowid=f.rowid "
                    "WHERE f.text MATCH ? AND m.kind='local_media_text' AND m.account=? "
                    "AND m.invalid=0 AND m.has_text=1",
                    (term_q, account),
                ).fetchall()
                name_hits = db.execute(
                    "SELECT m.username, (m.db_stem || ':' || m.table_name || ':' || m.local_id) AS anchor "
                    "FROM message_meta m JOIN message_fts f ON f.rowid=m.rowid "
                    "WHERE " + ' AND '.join([*clauses, 'message_fts MATCH ?']),
                    [*params, term_q],
                ).fetchall()
                term_pairs = {(r['username'], r['anchor']) for r in body_hits} | {
                    (r['username'], r['anchor']) for r in name_hits
                }
                candidate_pairs = term_pairs if candidate_pairs is None else (candidate_pairs & term_pairs)
                if not candidate_pairs:
                    break
            candidate_pairs = candidate_pairs or set()

        if not candidate_pairs:
            return [], False, coverage, mode

        if len(candidate_pairs) <= 1000:
            db.execute(
                'CREATE TEMP TABLE IF NOT EXISTS _unified_att_cand('
                'username TEXT NOT NULL, db_stem TEXT NOT NULL, table_name TEXT NOT NULL, local_id INTEGER NOT NULL, '
                'PRIMARY KEY(username, db_stem, table_name, local_id)) WITHOUT ROWID'
            )
            db.execute('DELETE FROM _unified_att_cand')
            tuples = []
            for uname, anc in candidate_pairs:
                parsed = _parse_anchor_tuple(anc)
                if parsed is not None:
                    tuples.append((uname, parsed[0], parsed[1], parsed[2]))
            if not tuples:
                return [], False, coverage, mode
            db.executemany('INSERT OR IGNORE INTO _unified_att_cand VALUES(?,?,?,?)', tuples)
            rows = db.execute(
                "SELECT m.*, f.payload_json, e.body AS extraction_body, e.updated AS extraction_updated "
                "FROM _unified_att_cand c "
                "JOIN message_meta m ON m.username=c.username AND m.db_stem=c.db_stem "
                "AND m.table_name=c.table_name AND m.local_id=c.local_id "
                "JOIN message_fts f ON f.rowid=m.rowid "
                "LEFT JOIN ai.records_fts_map em ON em.kind='local_media_text' AND em.account=? "
                "AND em.username=m.username AND em.anchor=(m.db_stem || ':' || m.table_name || ':' || m.local_id) "
                "LEFT JOIN ai.records e ON e.kind='local_media_text' AND e.id=em.id "
                "WHERE " + ' AND '.join(clauses)
                + ' ORDER BY m.create_time DESC,m.sort_seq DESC,m.local_id DESC,m.rowid DESC',
                [account, *params],
            )
            for row in rows:
                payload_id = f"{row['db_stem']}:{row['table_name']}:{row['local_id']}"
                identity = (row['username'], payload_id)
                if identity in seen:
                    continue
                seen.add(identity)
                evaluated = _eval_attachment_row(row, account, source, documents, tokens)
                if evaluated is None:
                    continue
                payload, fields, state, text = evaluated
                if offset <= matched < offset + limit:
                    items.append(_build_attachment_item(row, payload, fields, state, text, source, tokens))
                matched += 1
                if matched > offset + limit:
                    break
            return items, matched > offset + limit, coverage, mode

        # Large candidate set (>1000 matches, e.g. common terms): stream in exact DESC order
        # and only fetch records.body for rows in candidate_pairs, stopping once page+1 is found.
        stream = db.execute(
            "SELECT m.*, f.payload_json, em.id AS rec_id "
            "FROM message_meta m JOIN message_fts f ON f.rowid=m.rowid "
            "LEFT JOIN ai.records_fts_map em ON em.kind='local_media_text' AND em.account=? "
            "AND em.username=m.username AND em.anchor=(m.db_stem || ':' || m.table_name || ':' || m.local_id) "
            "WHERE " + ' AND '.join(clauses)
            + ' ORDER BY m.create_time DESC,m.sort_seq DESC,m.local_id DESC,m.rowid DESC',
            [account, *params],
        )
        batch_buf = []

        def _flush_batch():
            nonlocal matched
            if not batch_buf:
                return False
            rec_ids = list({r['rec_id'] for r in batch_buf if r['rec_id'] is not None})
            bodies = {}
            if rec_ids:
                marks = ','.join('?' for _ in rec_ids)
                for br in db.execute(
                    f"SELECT id, body, updated FROM ai.records WHERE kind='local_media_text' AND id IN ({marks})",
                    rec_ids,
                ):
                    bodies[br['id']] = (br['body'], br['updated'])
            for r in batch_buf:
                rec_info = bodies.get(r['rec_id']) if r['rec_id'] is not None else None
                row_dict = dict(r)
                row_dict['extraction_body'] = rec_info[0] if rec_info else None
                row_dict['extraction_updated'] = rec_info[1] if rec_info else None
                evaluated = _eval_attachment_row(row_dict, account, source, documents, tokens)
                if evaluated is None:
                    continue
                payload, fields, state, text = evaluated
                if offset <= matched < offset + limit:
                    items.append(_build_attachment_item(row_dict, payload, fields, state, text, source, tokens))
                matched += 1
                if matched > offset + limit:
                    return True
            batch_buf.clear()
            return False

        batch_size = max(limit + 1, 64) if offset == 0 else 256
        for row in stream:
            anchor = f"{row['db_stem']}:{row['table_name']}:{row['local_id']}"
            identity = (row['username'], anchor)
            if identity in seen or identity not in candidate_pairs:
                continue
            seen.add(identity)
            batch_buf.append(row)
            if len(batch_buf) >= batch_size:
                if _flush_batch():
                    break
        else:
            _flush_batch()
        return items, matched > offset + limit, coverage, mode

    # Literal scan fallback (punctuation/emoji-only terms or legacy unanchored cache rows).
    db.create_function('attachment_key', 2, lambda username, anchor: attachment_key(account, username, anchor), deterministic=True)
    rows = db.execute(
        "SELECT m.*,f.payload_json,e.body AS extraction_body,e.updated AS extraction_updated "
        "FROM message_meta m JOIN message_fts f ON f.rowid=m.rowid LEFT JOIN ai.records e "
        "ON e.kind='local_media_text' AND e.account=? AND e.id=attachment_key(m.username,json_extract(f.payload_json,'$.id')) WHERE "
        + ' AND '.join(clauses) + ' ORDER BY m.create_time DESC,m.sort_seq DESC,m.local_id DESC,m.rowid DESC',
        [account, *params],
    )
    for row in rows:
        payload = _payload(row['payload_json'])
        if not documents and row['render_type'] == 'file' and Path(payload.get('title', '')).suffix.lower() not in IMAGE_SUFFIXES | {'.pdf'}:
            continue
        identity = (row['username'], payload['id'])
        if identity in seen:
            continue
        seen.add(identity)
        evaluated = _eval_attachment_row(row, account, source, documents, tokens)
        if evaluated is None:
            continue
        payload, fields, state, text = evaluated
        if offset <= matched < offset + limit:
            items.append(_build_attachment_item(row, payload, fields, state, text, source, tokens))
        matched += 1
        if matched > offset + limit:
            break
    return items, matched > offset + limit, coverage, mode


def _notes_validate_record(row, account, folders):
    record = LibraryService.decode(row, 'library_item', account)
    timestamp = record['updated_at']
    if (type(timestamp) not in (int, float) or not math.isfinite(timestamp)
            or not isinstance(record['folder_id'], str) or record['folder_id'] not in folders
            or not isinstance(folders[record['folder_id']], str)
            or not isinstance(record['kind'], str) or record['kind'] not in _LIBRARY_ITEM_KINDS
            or any(not isinstance(record[key], str) for key in ('title', 'content', 'notes'))
            or not isinstance(record['tags'], list) or any(not isinstance(tag, str) for tag in record['tags'])):
        raise ValueError(f'资料检索字段或资料夹来源损坏：{record["id"]}')
    return record


def _notes(store, account, tokens, offset, limit, start_time, end_time):
    _sync_records_fts(store)
    map_scope, map_params = ["m.kind='library_item'", 'm.account=?'], [account]
    date_clauses, date_params = [], []
    # HTTP timestamps denote whole seconds; saved items use time.time() and
    # therefore retain fractional seconds through the inclusive final second.
    if start_time is not None:
        date_clauses.append('m.updated_at>=?')
        date_params.append(start_time)
    if end_time is not None:
        date_clauses.append('m.updated_at<?')
        date_params.append(end_time + 1)
    if date_clauses:
        # Preserve malformed/missing timestamps in scope so validation reports them.
        map_scope.append('(m.updated_at IS NULL OR (' + ' AND '.join(date_clauses) + '))')
        map_params.extend(date_params)
    scope_sql = ' AND '.join(map_scope)

    candidate_terms = [token for token in tokens if any(char.isalnum() for char in token)]
    fts_query = _build_fts_query(' '.join(candidate_terms)) if candidate_terms else ''
    mode = 'fts' if fts_query else 'literal_scan'

    with store.connection() as db:
        folders = {row['id']: LibraryService.decode(row, 'library_folder', account)['name'] for row in
            db.execute("SELECT id,body FROM records WHERE kind='library_folder' AND account=?", (account,))}

        bad = db.execute(
            f'SELECT m.id FROM records_fts_map m WHERE {scope_sql} AND m.invalid=1 LIMIT 1',
            map_params,
        ).fetchone()
        if bad is not None:
            bad_row = db.execute(
                "SELECT id, body FROM records WHERE kind='library_item' AND id=? AND account=?",
                (bad['id'], account),
            ).fetchone()
            if bad_row is not None:
                _notes_validate_record(bad_row, account, folders)
            raise ValueError(f'资料检索字段或资料夹来源损坏：{bad["id"]}')

        distinct_folders = db.execute(
            f'SELECT DISTINCT m.folder_id FROM records_fts_map m WHERE {scope_sql}',
            map_params,
        ).fetchall()
        for frow in distinct_folders:
            fid = frow['folder_id']
            if not isinstance(fid, str) or fid not in folders or not isinstance(folders[fid], str):
                bad_item = db.execute(
                    f'SELECT m.id FROM records_fts_map m WHERE {scope_sql} AND m.folder_id IS ? LIMIT 1',
                    [*map_params, fid],
                ).fetchone()
                raise ValueError(f'资料检索字段或资料夹来源损坏：{bad_item["id"] if bad_item else fid}')

        available = db.execute(f'SELECT count(*) FROM records_fts_map m WHERE {scope_sql}', map_params).fetchone()[0]

        if fts_query:
            cursor = db.execute(
                "SELECT r.id, r.body "
                "FROM records_fts f "
                "JOIN records_fts_map m ON m.fts_rowid=f.rowid "
                "JOIN records r ON r.kind=m.kind AND r.id=m.id "
                f"WHERE f.text MATCH ? AND {scope_sql} "
                "ORDER BY m.updated DESC, m.id DESC",
                [fts_query, *map_params],
            )
        else:
            cursor = db.execute(
                "SELECT r.id, r.body "
                "FROM records_fts_map m "
                "JOIN records r ON r.kind=m.kind AND r.id=m.id "
                f"WHERE {scope_sql} "
                "ORDER BY m.updated DESC, m.id DESC",
                map_params,
            )

        matched = 0
        items = []
        for row in cursor:
            record = _notes_validate_record(row, account, folders)
            fields = {key: record[key] for key in ('title', 'content', 'notes')}
            fields['tags'] = '\n'.join(record['tags'])
            text = '\n'.join(fields.values())
            if not _match_tokens(text, tokens):
                continue
            if offset <= matched < offset + limit:
                items.append({'id': record['id'], 'source': 'notes', 'title': record['title'],
                    'snippet': _make_snippet(text, tokens, max_len=240), 'matched_fields': _matched_fields(fields, tokens),
                    'timestamp': record['updated_at'], 'library_item_id': record['id'], 'folder_id': record['folder_id'],
                    'folder_name': folders[record['folder_id']], 'item_kind': record['kind']})
            matched += 1
            if matched > offset + limit:
                break

    return items, matched > offset + limit, {'available': available, 'searched': available,
        'message': '搜索当前资料的标题、正文、备注和标签，包括已保存报告及文字副本；按资料更新时间筛选，不包含历史专题版本，不要求原聊天仍存在。'}, mode


def _contacts(directory):
    from .routers.chat_contacts import _collect_contacts_for_account

    # These are the initially selected contact types on the Contacts page.
    contacts = _collect_contacts_for_account(
        account_dir=directory, base_url='', keyword=None, source='decrypted',
        include_friends=True, include_groups=False, include_officials=False,
        include_enterprise_friends=False, include_enterprise_groups=False)
    for contact in contacts:
        fields = {key: contact[key] for key in ('nickname', 'remark', 'alias', 'username', 'region', 'source')}
        yield fields, dict(id=contact['username'], username=contact['username'], contact_type=contact['type'],
                           title=contact['displayName'], timestamp=None)


def _favorites(directory):
    from .chat_accounts import resolve_chat_account_context
    from .routers.favorites import read_favorite_items

    items, _, _ = read_favorite_items(resolve_chat_account_context(directory.name), 'decrypted')
    for item in items:
        local_id, server_id = item['localId'], item['serverIdStr']
        if local_id <= 0:
            raise ValueError('收藏记录缺少有效的本地标识')
        fields = {'title': item['title'], 'content': '\n'.join(item['textBlocks']),
                  'tags': '\n'.join(tag['name'] for tag in item['tags']),
                  'attachments': '\n'.join(part[key] for part in item['attachments']
                      for key in ('title', 'description', 'dataFormat', 'url') if part.get(key))}
        yield fields, dict(id=f'{local_id}:{server_id}', localId=local_id, serverId=server_id,
                           title=item['title'], timestamp=item['updateTime'])


def _moments(directory):
    from .routers.sns import _decode_sns_text_blob, _timeline_create_time, _timeline_xml_root, _to_unsigned_i64_str

    path = resolve_account_database_dir(directory) / 'sns.db'
    with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as db:
        for tid, user, content in db.execute('SELECT tid,user_name,content FROM SnsTimeLine ORDER BY tid DESC'):
            root = _timeline_xml_root(_decode_sns_text_blob(content))
            if root is None or not isinstance(tid, int):
                raise ValueError('朋友圈记录缺少有效的动态标识或内容')
            post = root if root.tag == 'TimelineObject' else root.find('.//TimelineObject')
            if post is None:
                raise ValueError('朋友圈内容缺少动态正文节点')
            if (post.findtext('ContentObject/type') or post.findtext('.//type') or '').strip() == '7':
                continue  # The timeline presents cover history separately, never as posts.
            fields = {'contentDesc': post.findtext('contentDesc') or '', 'title': post.findtext('ContentObject/title') or ''}
            yield fields, dict(id=_to_unsigned_i64_str(tid), username=user,
                               title=fields['title'] or fields['contentDesc'][:80], timestamp=_timeline_create_time(root))


LOCAL_SOURCES = {
    'contacts': ('contact.db', _contacts, '按联系人页默认范围搜索好友的昵称、备注、账号、地区和来源，不受日期限制。'),
    'favorites': ('favorite.db', _favorites, '按收藏更新时间筛选标题、文字、标签和附件信息。'),
    'sns': ('sns.db', _moments, '按发布时间搜索本地已保存的朋友圈动态和分享标题。'),
}


def _local_page(records, source, description, tokens, offset, limit, start_time, end_time):
    items = []
    available = matched = 0
    for fields, record in records:
        timestamp = record['timestamp']
        if source != 'contacts' and (start_time is not None or end_time is not None):
            if not timestamp or (start_time is not None and timestamp < start_time) or (end_time is not None and timestamp > end_time):
                continue
        available += 1
        text = '\n'.join(fields.values())
        if not _match_tokens(text, tokens):
            continue
        if offset <= matched < offset + limit:
            items.append({**record, 'source': source, 'snippet': _make_snippet(text, tokens, max_len=240),
                          'matched_fields': _matched_fields(fields, tokens)})
        matched += 1
    coverage = {'available': available, 'searched': available, 'message': description}
    return items, matched > offset + limit, coverage, 'records_scan'


def search_source(store, account, *, source, q, offset=0, limit=20, start_time=None, end_time=None, images_only=False):
    """The HTTP boundary validates the query and holds the account/snapshot lease."""
    started = time.perf_counter()
    tokens = _make_search_tokens(q)
    result = {'account': account, 'query': q, 'source': source, 'status': 'ready', 'items': [],
              'has_more': False, 'next_offset': offset}
    if source != 'notes':
        directory = _resolve_account_dir(account)
        result['snapshotGeneration'] = snapshot_generation(directory)
    if source in LOCAL_SOURCES:
        filename, read, description = LOCAL_SOURCES[source]
        try:
            (resolve_account_database_dir(directory) / filename).stat()
        except FileNotFoundError:
            return {**result, 'status': 'unavailable', 'coverage': {'available': None, 'searched': None,
                    'message': f'当前账号尚未导入 {filename}，此来源不可用。'},
                    'elapsed_ms': round((time.perf_counter() - started) * 1000, 3)}
        items, has_more, coverage, mode = _local_page(read(directory), source, description, tokens, offset, limit, start_time, end_time)
    elif source == 'notes':
        items, has_more, coverage, mode = _notes(store, account, tokens, offset, limit, start_time, end_time)
    elif source == 'biz':
        from .routers.biz import search_biz_records
        biz_result = search_biz_records(
            directory,
            q=q,
            offset=offset,
            limit=limit,
            start_time=start_time,
            end_time=end_time,
            allow_contact_warning=True,
        )
        return {
            **result,
            'status': biz_result['status'],
            'items': biz_result['items'],
            'has_more': biz_result['has_more'],
            'next_offset': biz_result['next_offset'],
            'coverage': biz_result['coverage'],
            'query_mode': biz_result['query_mode'],
            'elapsed_ms': round((time.perf_counter() - started) * 1000, 3),
        }
    else:
        index, status, message = ready_index(directory)
        if status != 'success':
            return {**result, 'status': status, 'coverage': {'available': None, 'searched': None, 'index': index, 'message': message},
                    'elapsed_ms': round((time.perf_counter() - started) * 1000, 3)}
        index_path = get_chat_search_index_db_path(directory)
        with closing(sqlite3.connect(index_path.resolve().as_uri() + '?mode=ro', uri=True)) as db:
            db.row_factory = sqlite3.Row
            if source == 'chat':
                items, has_more, coverage, mode = _chat(db, tokens, offset, limit, start_time, end_time)
            elif source == 'voice':
                items, has_more, coverage, mode = search_voice_transcripts(
                    db, directory, account, tokens, offset, limit, start_time, end_time)
            else:
                items, has_more, coverage, mode = _attachments(
                    db, index_path, store, account, source, tokens, offset, limit, start_time, end_time, images_only)
        coverage['index'] = index
        # Names are supplementary. A broken contacts DB must not hide valid message anchors.
        try:
            names = {item[field] for item in items for field in ('username', 'sender')}
            contacts = _load_contact_rows(resolve_account_database_dir(directory) / 'contact.db', list(names))
            for item in items:
                item['conversation_name'] = _pick_display_name(contacts.get(item['username']), item['conversation_name'])
                item['sender_name'] = _pick_display_name(contacts.get(item['sender']), item['sender_name'])
        except (sqlite3.Error, OSError) as exc:
            coverage['identity_warning'] = f'联系人名称读取失败，已保留索引中的来源标识：{exc}'
    return {**result, 'items': items, 'has_more': has_more, 'next_offset': offset + len(items), 'coverage': coverage,
            'query_mode': mode, 'elapsed_ms': round((time.perf_counter() - started) * 1000, 3)}
