"""Filter direct-call facts without treating voice messages or unknown outcomes as missed calls."""

from contextlib import closing
import hashlib
from itertools import groupby
import json
from operator import itemgetter
import re
import sqlite3

from .attachment_service import ready_index
from .chat_helpers import (
    _iter_message_db_paths, _load_contact_rows, _pick_display_name, _quote_ident,
    _resolve_msg_table_name_by_map, _row_to_search_hit,
)
from .chat_search_index import _VOIP_INDEX_NAME, ensure_chat_search_voip_index
from .snapshot_registry import resolve_account_database_dir, snapshot_generation
from .snapshot_retention import snapshot_file_inventory
from .sqlite_diagnostics import open_sqlite_readonly
from .unified_search import _time_scope


_SQL_BATCH = 900
_DIRECTIONS = {'呼入': 'incoming', '呼出': 'outgoing'}
# Only these exact labels have been checked in both directions on direct voice calls.
_AUDIO_DIRECTIONS = {
    '未应答': 'incoming', '对方无应答': 'outgoing',
    '对方已取消': 'incoming', '已取消': 'outgoing',
}
_RESULTS = {
    '已接通': 'connected',
    '未接听': 'missed', '未接': 'missed', '忙线未接听': 'missed',
    '未应答': 'missed', '对方无应答': 'missed', '无应答': 'missed',
    '已取消': 'cancelled', '对方已取消': 'cancelled', '取消': 'cancelled',
    '已拒绝': 'rejected', '对方已拒绝': 'rejected', '已在其它设备拒绝': 'rejected', '拒绝': 'rejected',
}
_DURATION = re.compile(r'通话时长\s*(?:([0-9]+):)?([0-5]?[0-9]):([0-5][0-9])')


def _call_facts(text, media):
    direction = _DIRECTIONS.get(text[:2], 'unknown')
    if direction != 'unknown':
        text = text[2:].lstrip(' :：')
    elif media == 'audio':
        direction = _AUDIO_DIRECTIONS.get(text, 'unknown')
    match = _DURATION.fullmatch(text)
    if match:
        # The raw duration element can be zero even when the summary records a connected call.
        hours, minutes, seconds = map(int, match.groups('0'))
        return direction, 'connected', hours * 3600 + minutes * 60 + seconds
    return direction, _RESULTS.get(text, 'unknown'), None


def _direction_possible(text, desired):
    explicit = _DIRECTIONS.get(text[:2], 'unknown')
    if explicit != 'unknown':
        return explicit == desired
    audio_dir = _AUDIO_DIRECTIONS.get(text, 'unknown')
    if audio_dir == 'unknown':
        return desired == 'unknown'
    return desired in (audio_dir, 'unknown')


def _voip_meta_query(start_time, end_time):
    clauses, params = _time_scope(start_time, end_time)
    sql = (
        "SELECT m.db_stem, m.table_name, m.username, m.local_id, "
        "m.server_id, m.create_time, m.sort_seq, f.payload_json "
        "FROM message_meta m "
        "LEFT JOIN message_fts f ON f.rowid = m.rowid "
        f"WHERE {' AND '.join(clauses)} "
        "AND m.local_type=50 AND m.render_type='voip' AND m.db_stem!='anti_revoke' "
        "AND m.username NOT LIKE '%@chatroom' "
        "ORDER BY m.create_time DESC, m.sort_seq DESC, m.local_id DESC"
    )
    return sql, params


def _parse_indexed_payload(row):
    raw = row['payload_json']
    if not isinstance(raw, str) or not raw:
        raise ValueError('通话索引缺少消息内容')
    try:
        payload = json.loads(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError('通话索引内容损坏') from exc
    if not isinstance(payload, dict) or not isinstance(payload.get('content'), str):
        raise ValueError('通话索引内容损坏')
    return payload


def _read_indexed_calls(index_path, *, directory_name, generation, schema_version, q, start_time, end_time,
                        media, direction, result, cursor):
    for attempt in range(2):
        need_backfill = False
        with snapshot_file_inventory(), closing(open_sqlite_readonly(index_path)) as db:
            db.row_factory = sqlite3.Row
            if attempt == 0 and db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='index' AND name=?",
                (_VOIP_INDEX_NAME,),
            ).fetchone() is None:
                need_backfill = True
            else:
                db.execute('BEGIN')
                build = db.execute("SELECT value FROM meta WHERE key='build_id'").fetchone()
                if not build or not build[0]:
                    raise ValueError('消息索引缺少构建标识')
                stamp = [directory_name, generation, schema_version, build[0], q, start_time, end_time,
                         media, direction, result]
                version = hashlib.sha256(json.dumps(stamp).encode()).hexdigest()
                offset = 0
                if cursor:
                    previous, position = cursor.split(':')
                    if previous != version:
                        return None, None, None
                    offset = int(position)
                sql, params = _voip_meta_query(start_time, end_time)
                rows = db.execute(sql, params).fetchall()
                return version, offset, rows
        if need_backfill:
            ensure_chat_search_voip_index(index_path)
    raise ValueError('通话索引初始化失败')


def _matching_contact_names(directory, rows, q):
    usernames = list(dict.fromkeys(row['username'] for row in rows))
    names = {}
    contact_db = resolve_account_database_dir(directory) / 'contact.db'
    for start in range(0, len(usernames), _SQL_BATCH):
        batch = usernames[start:start + _SQL_BATCH]
        contacts = _load_contact_rows(contact_db, batch)
        for username in batch:
            name = _pick_display_name(contacts.get(username), username)
            if q in username.casefold() or q in name.casefold():
                names[username] = name
    return names


def _table_hits(directory, db, path, username, table, entries):
    pending = {row['local_id']: (row, payload) for row, payload in entries}
    if len(pending) != len(entries):
        raise ValueError('通话索引存在重复的消息定位')
    ids = list(pending)
    for start in range(0, len(ids), _SQL_BATCH):
        batch = ids[start:start + _SQL_BATCH]
        # Use the search parser's no-join projection: sender identity is not evidence of direction.
        sql = f"""SELECT local_id, server_id, local_type, create_time, sort_seq,
            message_content, compress_content, '' AS sender_username
            FROM {_quote_ident(table)} WHERE local_type=50
            AND local_id IN ({','.join('?' for _ in batch)})"""
        for row in db.execute(sql, batch):
            hit = _row_to_search_hit(row, db_path=path, table_name=table, username=username,
                                     account_dir=directory, is_group=False, my_rowid=None,
                                     self_username=directory.name)
            matched = pending.pop(hit['localId'], None)
            if matched is None:
                raise ValueError('通话索引与当前快照不一致：原消息已变化')
            indexed, payload = matched
            if ((hit['serverId'], hit['createTime'], hit['sortSeq']) != (
                    indexed['server_id'], indexed['create_time'], indexed['sort_seq'])
                    or hit['content'] != payload['content']
                    or ('voipType' in payload and (hit['voipType'] or '') != str(payload['voipType'] or ''))):
                raise ValueError('通话索引与当前快照不一致：原消息已变化')
            yield hit
    if pending:
        raise ValueError('通话索引与当前快照不一致：原消息缺失或类型已变化')


def _hydrate_rows(directory, entries, names):
    """Hydrate only the requested call anchors from their pinned message shards."""
    if not entries:
        return
    paths = {path.stem: path for path in _iter_message_db_paths(directory)}
    ordered = sorted(entries, key=lambda pair: (pair[0]['db_stem'], pair[0]['username'], pair[0]['table_name']))
    for stem, db_entries in groupby(ordered, key=lambda pair: pair[0]['db_stem']):
        if stem not in paths:
            raise ValueError('通话索引与当前快照不一致：原消息库缺失')
        with closing(open_sqlite_readonly(paths[stem])) as db:
            tables = {name.lower(): name for name, in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            db.row_factory = sqlite3.Row
            db.text_factory = bytes
            for (username, table), group in groupby(db_entries, key=lambda pair: (pair[0]['username'], pair[0]['table_name'])):
                if _resolve_msg_table_name_by_map(tables, username) != table:
                    raise ValueError('通话索引与当前快照不一致：会话来源错误')
                for hit in _table_hits(directory, db, paths[stem], username, table, list(group)):
                    direction, result, duration = _call_facts(hit['content'], hit['voipType'])
                    order = (hit['createTime'], hit['sortSeq'], hit['localId'], stem, table)
                    yield order, dict(
                        anchor=hit['id'], username=username, conversationName=names[username],
                        serverIdStr=str(hit['serverId']) if hit['serverId'] else '', timestamp=hit['createTime'],
                        media=hit['voipType'] or 'unknown', direction=direction, result=result, durationSeconds=duration,
                    )


def _summarize(facts):
    total = len(facts)
    connected = 0
    known_seconds = 0
    unknown_duration = 0
    unknown_result = 0
    for outcome, duration in facts:
        if outcome == 'connected':
            connected += 1
            if duration is None:
                unknown_duration += 1
            else:
                known_seconds += duration
        elif outcome == 'unknown':
            unknown_result += 1
    return dict(
        total=total,
        connected=connected,
        knownSeconds=known_seconds,
        unknownDuration=unknown_duration,
        unknownResult=unknown_result,
    )


def read_calls(directory, *, q, start_time, end_time, media, direction, result, limit, cursor):
    index, status, message = ready_index(directory)
    generation = snapshot_generation(directory)
    base = dict(account=directory.name, snapshotGeneration=generation)
    if status != 'success':
        return dict(base, status=status, message=message)
    if index['build'].get('status') == 'building':
        return dict(base, status='index_building', message='正在更新消息索引，完成后请刷新。')
    if not index['upToDate'] or index['schemaVersion'] is None:
        return dict(base, status='index_stale', message='聊天快照已更新或索引版本过旧，请更新索引后再查看通话记录。')

    version, offset, rows = _read_indexed_calls(
        index['path'],
        directory_name=directory.name,
        generation=generation,
        schema_version=index['schemaVersion'],
        q=q,
        start_time=start_time,
        end_time=end_time,
        media=media,
        direction=direction,
        result=result,
        cursor=cursor,
    )
    if version is None:
        return dict(base, status='changed', message='快照、索引或筛选条件已变化，请刷新通话记录。')

    names = _matching_contact_names(directory, rows, q)
    selected = [(row, _parse_indexed_payload(row)) for row in rows if row['username'] in names]
    filters = {k: v for k, v in dict(media=media, direction=direction, result=result).items() if v is not None}
    needs_voip_type = media is not None or direction is not None
    has_indexed_voip_type = all('voipType' in payload for _, payload in selected)

    if not needs_voip_type or has_indexed_voip_type:
        matched = []
        for row, payload in selected:
            voip_type = str(payload.get('voipType') or '') if has_indexed_voip_type else ''
            item_media = voip_type or 'unknown'
            fact_dir, fact_res, fact_dur = _call_facts(payload['content'], voip_type)
            if result is not None and fact_res != result:
                continue
            if media is not None and item_media != media:
                continue
            if direction is not None and fact_dir != direction:
                continue
            order = (row['create_time'], row['sort_seq'], row['local_id'], row['db_stem'], row['table_name'])
            matched.append((order, row, payload, fact_res, fact_dur))
        matched.sort(key=itemgetter(0), reverse=True)
        summary = _summarize([(fact_res, fact_dur) for _, _, _, fact_res, fact_dur in matched])
        end = offset + limit
        page_entries = [(row, payload) for _, row, payload, _, _ in matched[offset:end]]
        hydrated = sorted(_hydrate_rows(directory, page_entries, names), key=itemgetter(0), reverse=True)
        return dict(base, status='success', items=[item for _, item in hydrated], summary=summary,
                    nextCursor=f'{version}:{end}' if end < len(matched) else None)

    # Legacy index without payload voipType: narrow candidates by result/direction before opening shards.
    candidates = []
    for row, payload in selected:
        _, fact_res, _ = _call_facts(payload['content'], '')
        if result is not None and fact_res != result:
            continue
        if direction is not None and not _direction_possible(payload['content'], direction):
            continue
        candidates.append((row, payload))
    matches = [(order, item) for order, item in _hydrate_rows(directory, candidates, names)
               if all(item[key] == value for key, value in filters.items())]
    matches.sort(key=itemgetter(0), reverse=True)
    summary = _summarize([(item['result'], item['durationSeconds']) for _, item in matches])
    end = offset + limit
    return dict(base, status='success', items=[item for _, item in matches[offset:end]], summary=summary,
                nextCursor=f'{version}:{end}' if end < len(matches) else None)
