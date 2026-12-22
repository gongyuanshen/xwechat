"""Local attachment browsing, authoritative resolution and explicit text extraction."""
import hashlib
import json
import logging
import mimetypes
import os
import re
import shutil
import sqlite3
import threading
import time
import uuid
import zipfile
from collections import OrderedDict
from contextlib import closing, nullcontext
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable

from fastapi import HTTPException
from starlette.responses import FileResponse

from .account_workers import account_to_thread
from .app_paths import get_output_dir
from .chat_helpers import (
    _decode_message_content,
    _decode_sqlite_text,
    _extract_voice_transcript_from_packed_info,
    _extract_xml_attr,
    _load_contact_rows,
    _make_search_tokens,
    _make_snippet,
    _match_tokens,
    _pick_display_name,
    _quote_ident,
    _resolve_account_dir,
    _split_group_sender_prefix,
)
from .chat_search_index import get_chat_search_index_db_path, get_chat_search_index_status, start_chat_search_index_build
from .runtime_caches import register_lru_cache, register_runtime_cache_clearer
from .snapshot_registry import resolve_account_database_dir, snapshot_generation
from .sqlite_diagnostics import open_sqlite_readonly


DOCUMENT_SUFFIXES = {'.txt', '.md', '.csv', '.pdf', '.docx', '.xlsx', '.pptx'}
IMAGE_SUFFIXES = {'.png', '.jpg', '.jpeg', '.webp', '.bmp', '.tif', '.tiff'}
logger = logging.getLogger(__name__)
_ATTACHMENT_SUMMARY_LOCK = threading.RLock()


def _db_file_version(path: Path) -> tuple[int, int, int, int, bytes]:
    p = Path(path)
    wal_p = Path(f'{p}-wal')
    values: list[int] = []
    for candidate in (p, wal_p):
        try:
            st = candidate.stat()
            values.extend((int(st.st_mtime_ns), int(st.st_size)))
        except OSError:
            values.extend((0, 0))
    hdr_parts: list[bytes] = []
    try:
        with p.open('rb') as fh:
            hdr = fh.read(28)
        if len(hdr) >= 28:
            hdr_parts.append(hdr[24:28])
    except OSError:
        pass
    if values[3] > 0:
        try:
            with wal_p.open('rb') as fh:
                wh = fh.read(24)
            if len(wh) >= 24:
                hdr_parts.append(wh[8:24])
        except OSError:
            pass
        try:
            with Path(f'{p}-shm').open('rb') as fh:
                sh = fh.read(32)
            if len(sh) >= 32:
                hdr_parts.append(sh[16:32])
        except OSError:
            pass
    return values[0], values[1], values[2], values[3], b''.join(hdr_parts)


@lru_cache(maxsize=16)
def _load_attachment_meta_summary_cached(
    index_path_str: str,
    _mtime_ns: int,
    _size: int,
    _wal_mtime_ns: int,
    _wal_size: int,
    _hdr_token: bytes,
) -> tuple[tuple[str, str, str, int], ...]:
    with closing(open_sqlite_readonly(Path(index_path_str))) as db:
        rows = db.execute(
            "SELECT render_type, username, sender_username, COUNT(*) AS cnt "
            "FROM message_meta "
            "WHERE +is_hidden=0 AND +is_official=0 "
            "AND render_type IN ('file','image','video','voice') "
            "AND db_stem <> 'anti_revoke' "
            "GROUP BY render_type, username, sender_username"
        ).fetchall()
    return tuple((str(r[0]), str(r[1]), str(r[2] or ''), int(r[3])) for r in rows)


register_lru_cache('attachment_service.meta_summary', _load_attachment_meta_summary_cached)


def _get_attachment_meta_summary(index_path: Path) -> tuple[tuple[str, str, str, int], ...]:
    version = _db_file_version(index_path)
    with _ATTACHMENT_SUMMARY_LOCK:
        return _load_attachment_meta_summary_cached(str(index_path), *version)


@lru_cache(maxsize=32)
def _load_attachment_filters_cached(
    index_path_str: str,
    mtime_ns: int,
    size: int,
    wal_mtime_ns: int,
    wal_size: int,
    hdr_token: bytes,
    contact_db_str: str,
    _contact_mtime_ns: int,
    _contact_size: int,
    _contact_wal_mtime_ns: int,
    _contact_wal_size: int,
    _contact_hdr_token: bytes,
    kind: str,
) -> tuple[tuple[tuple[str, str], ...], tuple[tuple[str, str], ...]]:
    with _ATTACHMENT_SUMMARY_LOCK:
        summary = _load_attachment_meta_summary_cached(
            index_path_str, mtime_ns, size, wal_mtime_ns, wal_size, hdr_token,
        )
    wanted_types = {'voice'} if kind == 'voice' else ({'file', 'image', 'video'} if kind == 'all' else {kind})
    users = sorted({u for rtype, u, _s, _cnt in summary if rtype in wanted_types})
    senders = sorted({s for rtype, _u, s, _cnt in summary if rtype in wanted_types and s})
    contacts = _load_contact_rows(Path(contact_db_str), list(set(users + senders))) if (users or senders) else {}
    convs = tuple((u, _pick_display_name(contacts.get(u), u)) for u in users)
    sender_items = tuple((u, _pick_display_name(contacts.get(u), u)) for u in senders)
    return convs, sender_items


register_lru_cache('attachment_service.filters', _load_attachment_filters_cached)


def _load_attachment_filters(account_dir: Path, index_path: Path, kind: str) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    idx_ver = _db_file_version(index_path)
    contact_db = resolve_account_database_dir(account_dir) / 'contact.db'
    contact_ver = _db_file_version(contact_db)
    convs, senders = _load_attachment_filters_cached(
        str(index_path), *idx_ver, str(contact_db), *contact_ver, kind,
    )
    return (
        [{'value': u, 'label': lbl} for u, lbl in convs],
        [{'value': u, 'label': lbl} for u, lbl in senders],
    )


def _project_extraction_body(body_obj: dict[str, Any] | None, *, tokens: list[str], search_in: str) -> dict[str, Any] | None:
    if body_obj is None:
        return None
    text_val = body_obj.get('text')
    has_text_str = isinstance(text_val, str)
    return {
        'text_excerpt': _make_snippet(text_val, tokens if search_in in {'body', 'all'} else [], max_len=598) if has_text_str else None,
        'text_characters': len(text_val) if has_text_str else None,
        'complete': body_obj.get('complete') is True,
        'status': body_obj.get('status'),
        'message': body_obj.get('message') if body_obj.get('message') is not None else '',
        'extraction_method': body_obj.get('extraction_method') if body_obj.get('extraction_method') is not None else 'document_text',
        'ocr_units': body_obj.get('ocr_units') if body_obj.get('ocr_units') is not None else 0,
        'ocr_runtime': body_obj.get('ocr_runtime'),
        'ocr_engine': body_obj.get('ocr_engine'),
        'skipped_images': body_obj.get('skipped_images') if body_obj.get('skipped_images') is not None else 0,
    }


def _fetch_fts_payloads(db: sqlite3.Connection, rowids: list[int]) -> dict[int, str]:
    if not rowids:
        return {}
    out: dict[int, str] = {}
    for idx in range(0, len(rowids), 500):
        chunk = rowids[idx:idx + 500]
        marks = ','.join('?' for _ in chunk)
        for rid, payload_json in db.execute(f'SELECT rowid, payload_json FROM message_fts WHERE rowid IN ({marks})', chunk):
            out[int(rid)] = payload_json
    return out


def _resolve_store_path(store) -> Path | None:
    if store is None:
        return None
    if isinstance(store, (str, Path)):
        return Path(store)
    return getattr(store, 'path', None)


def _read_account_extraction_records(store, account: str) -> tuple[Path | None, dict[str, str]]:
    ai_path = _resolve_store_path(store)
    if ai_path is None or not ai_path.exists():
        return ai_path, {}
    with closing(open_sqlite_readonly(ai_path)) as ai_db:
        has_table = ai_db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='records' LIMIT 1").fetchone()
        if not has_table:
            return ai_path, {}
        rows = ai_db.execute(
            "SELECT id, body FROM records WHERE kind='local_media_text' AND account=?",
            (account,),
        ).fetchall()
    return ai_path, {str(r[0]): r[1] for r in rows}


@lru_cache(maxsize=16)
def _load_fallback_extraction_rowids_cached(
    index_path_str: str,
    _idx_mtime_ns: int,
    _idx_size: int,
    _idx_wal_mtime_ns: int,
    _idx_wal_size: int,
    _idx_hdr_token: bytes,
    ai_path_str: str,
    _ai_mtime_ns: int,
    _ai_size: int,
    _ai_wal_mtime_ns: int,
    _ai_wal_size: int,
    _ai_hdr_token: bytes,
    account: str,
    fallback_ids: tuple[str, ...],
) -> tuple[tuple[int, str], ...]:
    if not fallback_ids:
        return ()
    target_set = set(fallback_ids)
    hits: list[tuple[int, str]] = []
    with closing(open_sqlite_readonly(Path(index_path_str))) as db:
        for rid, username, db_stem, table_name, local_id in db.execute(
            "SELECT rowid, username, db_stem, table_name, local_id FROM message_meta "
            "WHERE +is_hidden=0 AND +is_official=0 "
            "AND render_type IN ('file','image','video') "
            "AND db_stem <> 'anti_revoke'"
        ):
            anchor = f'{db_stem}:{table_name}:{local_id}'
            rec_id = attachment_key(account, username, anchor)
            if rec_id in target_set:
                hits.append((int(rid), rec_id))
    return tuple(hits)


register_lru_cache('attachment_service.fallback_extractions', _load_fallback_extraction_rowids_cached)


def _parse_and_match_extraction(raw_body: Any, account: str, username: str, payload_obj: dict[str, Any]) -> dict[str, Any] | None:
    if raw_body is None:
        return None
    if isinstance(raw_body, str):
        body = json.loads(raw_body)
    elif isinstance(raw_body, dict):
        body = raw_body
    else:
        raise ValueError('附件正文缓存损坏')
    if not isinstance(body, dict):
        raise ValueError('附件正文缓存损坏')
    method = body.get('extraction_method')
    if method is None:
        method = 'document_text'
    if not extraction_source_matches(method, body.get('message_signature'), account, username, payload_obj):
        return None
    return body


def _resolve_matched_extractions(
    db: sqlite3.Connection,
    *,
    index_path: Path,
    ai_path: Path | None,
    account: str,
    raw_records: dict[str, str],
    kind: str,
    username_filter: str,
    sender_filter: str,
    start_time: int | None,
    end_time: int | None,
) -> dict[int, tuple[sqlite3.Row, dict[str, Any], dict[str, Any]]]:
    if not raw_records:
        return {}

    wanted_types = {'file', 'image', 'video'} if kind == 'all' else {kind}
    direct_by_user: dict[str, list[tuple[str, str, int, str, dict[str, Any]]]] = {}
    fallback_raw: dict[str, str] = {}

    for rec_id, raw_body in raw_records.items():
        parsed = None
        if isinstance(raw_body, str):
            try:
                candidate = json.loads(raw_body)
                if isinstance(candidate, dict):
                    parsed = candidate
            except Exception:
                parsed = None
        rec_user = parsed.get('username') if parsed else None
        rec_anchor = parsed.get('anchor') if parsed else None
        if (
            parsed is not None
            and isinstance(rec_user, str)
            and rec_user
            and isinstance(rec_anchor, str)
            and rec_anchor
            and attachment_key(account, rec_user, rec_anchor) == rec_id
        ):
            parts = rec_anchor.split(':')
            if len(parts) == 3 and parts[2].isdigit():
                if not username_filter or rec_user == username_filter:
                    direct_by_user.setdefault(rec_user, []).append((parts[0], parts[1], int(parts[2]), rec_anchor, parsed))
                continue
        fallback_raw[rec_id] = raw_body

    matched: dict[int, tuple[sqlite3.Row, dict[str, Any], dict[str, Any]]] = {}

    if direct_by_user:
        candidate_rows: list[tuple[sqlite3.Row, dict[str, Any]]] = []
        for rec_user, entries in direct_by_user.items():
            by_loc: dict[tuple[str, str, int], tuple[str, dict[str, Any]]] = {
                (stem, tbl, lid): (anc, body) for stem, tbl, lid, anc, body in entries
            }
            local_ids = sorted({lid for _s, _t, lid, _a, _b in entries})
            for idx in range(0, len(local_ids), 500):
                chunk = local_ids[idx:idx + 500]
                marks = ','.join('?' for _ in chunk)
                rows = db.execute(
                    f"SELECT m.* FROM message_meta m "
                    f"WHERE m.username=? AND m.local_id IN ({marks}) "
                    "AND m.is_hidden=0 AND m.is_official=0 AND m.db_stem <> 'anti_revoke'",
                    [rec_user, *chunk],
                ).fetchall()
                for row in rows:
                    if row['render_type'] not in wanted_types:
                        continue
                    if sender_filter and row['sender_username'] != sender_filter:
                        continue
                    if start_time is not None and row['create_time'] < start_time:
                        continue
                    if end_time is not None and row['create_time'] > end_time:
                        continue
                    hit = by_loc.get((row['db_stem'], row['table_name'], int(row['local_id'])))
                    if hit is not None:
                        candidate_rows.append((row, hit[1]))
        payloads = _fetch_fts_payloads(db, [int(r['rowid']) for r, _ in candidate_rows])
        for row, parsed_body in candidate_rows:
            rid = int(row['rowid'])
            raw_payload = payloads.get(rid)
            if not raw_payload:
                continue
            payload_obj = json.loads(raw_payload)
            if payload_obj.get('id') != f"{row['db_stem']}:{row['table_name']}:{row['local_id']}":
                if attachment_key(account, row['username'], payload_obj.get('id', '')) not in raw_records:
                    continue
            body = _parse_and_match_extraction(parsed_body, account, row['username'], payload_obj)
            if body is not None:
                matched[rid] = (row, payload_obj, body)

    if fallback_raw:
        idx_ver = _db_file_version(index_path)
        ai_ver = _db_file_version(ai_path) if ai_path is not None else (0, 0, 0, 0, b'')
        cached_hits = _load_fallback_extraction_rowids_cached(
            str(index_path), *idx_ver, str(ai_path or ''), *ai_ver, account, tuple(sorted(fallback_raw.keys())),
        )
        hit_rids = [rid for rid, _rec_id in cached_hits if rid not in matched]
        hit_rec_by_rid = {rid: rec_id for rid, rec_id in cached_hits}
        if hit_rids:
            scoped_hits: list[tuple[sqlite3.Row, str]] = []
            for idx in range(0, len(hit_rids), 500):
                chunk = hit_rids[idx:idx + 500]
                marks = ','.join('?' for _ in chunk)
                for row in db.execute(f'SELECT m.* FROM message_meta m WHERE m.rowid IN ({marks})', chunk).fetchall():
                    if row['render_type'] not in wanted_types:
                        continue
                    if username_filter and row['username'] != username_filter:
                        continue
                    if sender_filter and row['sender_username'] != sender_filter:
                        continue
                    if start_time is not None and row['create_time'] < start_time:
                        continue
                    if end_time is not None and row['create_time'] > end_time:
                        continue
                    rec_id = hit_rec_by_rid.get(int(row['rowid']))
                    if rec_id is not None and rec_id in fallback_raw:
                        scoped_hits.append((row, fallback_raw[rec_id]))
            payloads = _fetch_fts_payloads(db, [int(r['rowid']) for r, _ in scoped_hits])
            for row, raw_body in scoped_hits:
                rid = int(row['rowid'])
                raw_payload = payloads.get(rid)
                if not raw_payload:
                    continue
                payload_obj = json.loads(raw_payload)
                body = _parse_and_match_extraction(raw_body, account, row['username'], payload_obj)
                if body is not None:
                    matched[rid] = (row, payload_obj, body)

    return matched


def attachment_key(account, username, anchor):
    return hashlib.sha256(f'{account}:{username}:{anchor}'.encode()).hexdigest()


def extraction_state(body, *, kind='file', name=''):
    if body is not None:
        value = json.loads(body) if isinstance(body, str) else body
        if not isinstance(value, dict):
            raise ValueError('附件正文缓存损坏')
        if 'text' in value:
            if not isinstance(value['text'], str):
                raise ValueError('附件正文缓存损坏')
            excerpt, characters = value['text'][:600], len(value['text'])
        else:
            excerpt, characters = value.get('text_excerpt'), value.get('text_characters')
            if not isinstance(excerpt, str) or type(characters) is not int or characters < 0:
                raise ValueError('附件正文缓存损坏')
        status = value.get('status') if value.get('complete') is True else 'partial'
        if status not in {'partial', 'complete', 'no_text'}:
            raise ValueError('附件正文缓存状态损坏')
        return {'status': status, 'text_excerpt': excerpt, 'text_characters': characters, 'skipped_images': value.get('skipped_images', 0),
                'extraction_method': value.get('extraction_method', 'document_text'), 'ocr_units': value.get('ocr_units', 0),
                'runtime': value.get('ocr_runtime'), 'ocr_engine': value.get('ocr_engine'),
                'message': value.get('message', '') if status != 'partial' else '历史缓存可能只包含部分正文，请重新提取以确认完整范围。'}
    if kind == 'image' or (kind == 'file' and Path(name).suffix.lower() in IMAGE_SUFFIXES):
        return {'status': 'not_extracted', 'text_excerpt': '', 'text_characters': 0, 'message': '尚未识别图片文字。', 'skipped_images': 0}
    if kind != 'file' or Path(name).suffix.lower() not in DOCUMENT_SUFFIXES:
        return {'status': 'unsupported', 'text_excerpt': '', 'text_characters': 0, 'message': '此类型不支持本地文档正文提取。', 'skipped_images': 0}
    return {'status': 'not_extracted', 'text_excerpt': '', 'text_characters': 0, 'message': '尚未提取本地正文。', 'skipped_images': 0}


def extraction_source_matches(method, signature, account, username, message):
    if not isinstance(method, str) or method not in {'document_text', 'local_ocr'}:
        raise ValueError(f'附件正文缓存来源无效：{method}')
    # Released document-text caches predate source signatures. OCR must be
    # bound to the original message and its media identity.
    if signature is None and method == 'document_text':
        return True
    if not isinstance(signature, dict):
        raise ValueError('附件正文缓存缺少有效的原消息身份')
    from .ai.agent_tools import attachment_message_signature, normalize
    return signature == attachment_message_signature(normalize(account, username, message))


def validate_extracted_text(cached):
    """Validate full cache content and its extraction metadata at the storage edge."""
    if not isinstance(cached, dict):
        raise ValueError('附件正文缓存损坏')
    state = extraction_state(cached)
    if not isinstance(cached.get('text'), str):
        raise ValueError('附件正文缓存损坏，缺少完整文字')
    method = state['extraction_method']
    digest, version = cached.get('file_hash'), cached.get('version')
    if not isinstance(digest, str) or not re.fullmatch('[0-9a-f]{64}', digest) or type(version) is not int or version < 1:
        raise ValueError('附件正文缓存损坏，输入摘要或版本无效')
    units = cached.get('ocr_units') if method == 'local_ocr' else cached.get('ocr_units', 0)
    engine = cached.get('ocr_engine')
    if type(units) is not int or units < 0 or (method == 'local_ocr' and (not isinstance(engine, str) or not engine)):
        raise ValueError('附件正文缓存损坏，OCR 来源无效')
    return {**state, 'text': cached['text'], 'complete': cached.get('complete') is True,
            'file_hash': digest, 'version': version, 'ocr_units': units, 'ocr_engine': engine}


def read_extracted_text(db, account, username, message):
    """Read the full, source-checked cache in the caller's account transaction."""
    row = db.execute("SELECT body,updated FROM records WHERE kind='local_media_text' AND id=? AND account=?",
                     (attachment_key(account, username, message['id']), account)).fetchone()
    if row is None:
        raise HTTPException(404, '尚无提取或识别结果，请先提取正文或识别图片文字。')
    cached = json.loads(row['body'])
    content = validate_extracted_text(cached)
    if not extraction_source_matches(content['extraction_method'], cached.get('message_signature'), account, username, message):
        raise HTTPException(409, '原消息或附件来源已变化，请重新提取或识别后查看文字。')
    return {**content, 'cache_token': hashlib.sha256(row['body'].encode()).hexdigest(), 'updated': row['updated']}


def ready_index(account_dir):
    index = get_chat_search_index_status(account_dir, source='decrypted')['index']
    build = index.get('build', {})
    if not index.get('ready') and build.get('status') not in {'building', 'error'}:
        start_chat_search_index_build(account_dir, rebuild=bool(index.get('exists')), source='decrypted')
        index = get_chat_search_index_status(account_dir, source='decrypted')['index']
        build = index.get('build', {})
    if build.get('status') == 'error':
        return index, 'index_error', build['error']
    if not index.get('ready'):
        return index, 'index_building', '正在建立本地消息索引，完成后可重新查询。'
    return index, 'success', ''


def browse_attachments(store, account, *, kind='all', q='', search_in='name', username='', sender='',
                       start_time=None, end_time=None, min_duration=None, max_duration=None,
                       has_local_transcript=None, offset=0, limit=40, filters=False):
    if kind == 'voice':
        return _browse_voices(
            account,
            q=q,
            search_in=search_in,
            username=username,
            sender=sender,
            start_time=start_time,
            end_time=end_time,
            min_duration=min_duration,
            max_duration=max_duration,
            has_local_transcript=has_local_transcript,
            offset=offset,
            limit=limit,
            filters=filters,
        )
    account_dir = _resolve_account_dir(account)
    index, status, message = ready_index(account_dir)
    result = {'status': status, 'account': account, 'items': [], 'has_more': False, 'next_offset': offset,
              'snapshotGeneration': snapshot_generation(account_dir),
              'index': index, 'message': message, 'conversations': [], 'senders': []}
    if status != 'success':
        return result
    index_path = get_chat_search_index_db_path(account_dir)
    if filters and not username and not sender and start_time is None and end_time is None:
        convs, senders = _load_attachment_filters(account_dir, index_path, kind)
        return {**result, 'conversations': convs, 'senders': senders}

    tokens = _make_search_tokens(q)
    where = ["m.render_type IN ('file','image','video')", "m.db_stem <> 'anti_revoke'", "m.is_hidden=0", "m.is_official=0"]
    params: list[Any] = []
    for field, value in (('m.render_type', kind if kind != 'all' else ''), ('m.username', username), ('m.sender_username', sender)):
        if value:
            where.append(field + '=?')
            params.append(value)
    if start_time is not None:
        where.append('m.create_time>=?')
        params.append(start_time)
    if end_time is not None:
        where.append('m.create_time<=?')
        params.append(end_time)
    scope = ' AND '.join(where)

    if filters:
        with closing(open_sqlite_readonly(index_path)) as db:
            db.row_factory = sqlite3.Row
            rows = db.execute('SELECT DISTINCT m.username, m.sender_username FROM message_meta m WHERE ' + scope, params).fetchall()
        users = sorted({r['username'] for r in rows})
        senders_raw = sorted({r['sender_username'] for r in rows if r['sender_username']})
        contacts = _load_contact_rows(resolve_account_database_dir(account_dir) / 'contact.db', list(set(users + senders_raw))) if (users or senders_raw) else {}
        return {
            **result,
            'conversations': [{'value': u, 'label': _pick_display_name(contacts.get(u), u)} for u in users],
            'senders': [{'value': u, 'label': _pick_display_name(contacts.get(u), u)} for u in senders_raw],
        }

    ai_path, raw_extractions = _read_account_extraction_records(store, account)
    summary_rows = _get_attachment_meta_summary(index_path) if (start_time is None and end_time is None) else None

    with closing(open_sqlite_readonly(index_path)) as db:
        db.row_factory = sqlite3.Row
        matched_extractions = _resolve_matched_extractions(
            db,
            index_path=index_path,
            ai_path=ai_path,
            account=account,
            raw_records=raw_extractions,
            kind=kind,
            username_filter=username,
            sender_filter=sender,
            start_time=start_time,
            end_time=end_time,
        )

        if summary_rows is not None:
            wanted_types = {'file', 'image', 'video'} if kind == 'all' else {kind}
            total_files = 0
            total_images = 0
            total_scoped = 0
            for rtype, u, s, cnt in summary_rows:
                if rtype not in wanted_types:
                    continue
                if username and u != username:
                    continue
                if sender and s != sender:
                    continue
                total_scoped += cnt
                if rtype == 'file':
                    total_files += cnt
                elif rtype == 'image':
                    total_images += cnt
        else:
            cov_where = list(where) + ["m.render_type IN ('file','image')"]
            if not username and not sender:
                cov_where = ['+m.is_hidden=0' if c == 'm.is_hidden=0' else ('+m.is_official=0' if c == 'm.is_official=0' else c) for c in cov_where]
            cov_row = db.execute(
                "SELECT sum(m.render_type='file') AS total_files, sum(m.render_type='image') AS total_images "
                "FROM message_meta m WHERE " + ' AND '.join(cov_where),
                params,
            ).fetchone()
            total_files = int(cov_row['total_files'] or 0)
            total_images = int(cov_row['total_images'] or 0)
            total_scoped = None

        complete_count = 0
        partial_count = 0
        for row, _payload_obj, body_obj in matched_extractions.values():
            if row['render_type'] not in ('file', 'image'):
                continue
            if body_obj.get('complete') is True:
                complete_count += 1
            else:
                partial_count += 1

        result['coverage'] = {
            'total_files': total_files,
            'total_images': total_images,
            'complete': complete_count,
            'partial': partial_count,
            'message': '正文搜索仅覆盖已提取的文档文字和本地 OCR 结果；未提取或未识别的内容不在正文范围内。',
        }

        page_entries: list[tuple[sqlite3.Row, dict[str, Any], dict[str, Any] | None]] = []
        if total_scoped == 0:
            result['has_more'] = False
        elif not tokens:
            meta_rows = db.execute(
                'SELECT m.* FROM message_meta m WHERE ' + scope
                + ' ORDER BY m.create_time DESC, m.sort_seq DESC, m.local_id DESC, m.rowid DESC LIMIT ? OFFSET ?',
                [*params, limit + 1, offset],
            ).fetchall()
            result['has_more'] = len(meta_rows) > limit
            meta_rows = meta_rows[:limit]
            need_rids = [int(r['rowid']) for r in meta_rows if int(r['rowid']) not in matched_extractions]
            payloads = _fetch_fts_payloads(db, need_rids)
            for row in meta_rows:
                rid = int(row['rowid'])
                hit = matched_extractions.get(rid)
                if hit is not None:
                    page_entries.append((row, hit[1], hit[2]))
                else:
                    raw_p = payloads.get(rid)
                    if raw_p is None:
                        continue
                    page_entries.append((row, json.loads(raw_p), None))
        elif search_in == 'body':
            body_hits: list[tuple[sqlite3.Row, dict[str, Any], dict[str, Any]]] = []
            for row, payload_obj, body_obj in matched_extractions.values():
                if _match_tokens(str(body_obj.get('text') or ''), tokens):
                    body_hits.append((row, payload_obj, body_obj))
            body_hits.sort(
                key=lambda item: (
                    int(item[0]['create_time']),
                    int(item[0]['sort_seq']),
                    int(item[0]['local_id']),
                    int(item[0]['rowid']),
                ),
                reverse=True,
            )
            sliced = body_hits[offset:offset + limit + 1]
            result['has_more'] = len(sliced) > limit
            page_entries = sliced[:limit]
        else:
            search_where = list(where)
            order_prefix = 'm.create_time'
            if not username and not sender:
                search_where = ['+m.is_hidden=0' if c == 'm.is_hidden=0' else ('+m.is_official=0' if c == 'm.is_official=0' else c) for c in search_where]
                order_prefix = '+m.create_time'

            def _matches_attachment_row(rid: int, title_val: Any) -> int:
                name_text = '' if title_val is None else str(title_val)
                if search_in == 'name':
                    return int(_match_tokens(name_text, tokens))
                hit = matched_extractions.get(int(rid))
                if hit is None:
                    return int(_match_tokens(name_text, tokens))
                body_text = str(hit[2].get('text') or '')
                return int(_match_tokens(f'{name_text}\n{body_text}', tokens))

            db.create_function('attachment_row_matches', 2, _matches_attachment_row, deterministic=True)
            rows = db.execute(
                'SELECT m.*, f.payload_json FROM message_meta m '
                'CROSS JOIN message_fts f ON f.rowid=m.rowid WHERE '
                + ' AND '.join(search_where)
                + " AND attachment_row_matches(m.rowid, coalesce(json_extract(f.payload_json,'$.title'),'')) "
                + f'ORDER BY {order_prefix} DESC, m.sort_seq DESC, m.local_id DESC, m.rowid DESC LIMIT ? OFFSET ?',
                [*params, limit + 1, offset],
            ).fetchall()
            result['has_more'] = len(rows) > limit
            for row in rows[:limit]:
                rid = int(row['rowid'])
                hit = matched_extractions.get(rid)
                if hit is not None:
                    page_entries.append((row, hit[1], hit[2]))
                else:
                    page_entries.append((row, json.loads(row['payload_json']), None))

    contacts = _load_contact_rows(
        resolve_account_database_dir(account_dir) / 'contact.db',
        list({r['username'] for r, _, _ in page_entries} | {r['sender_username'] for r, _, _ in page_entries}),
    ) if page_entries else {}
    for row, payload, body_obj in page_entries:
        title = payload.get('title') or {'image': '图片', 'video': '视频', 'file': '文件'}[row['render_type']]
        projected = _project_extraction_body(body_obj, tokens=tokens, search_in=search_in)
        result['items'].append({
            'id': payload['id'],
            'username': row['username'],
            'conversation_name': _pick_display_name(contacts.get(row['username']), row['username']),
            'sender': row['sender_username'],
            'sender_name': _pick_display_name(contacts.get(row['sender_username']), row['sender_username']),
            'create_time': row['create_time'],
            'kind': row['render_type'],
            'name': title,
            'size': payload.get('fileSize'),
            'extraction': extraction_state(projected, kind=row['render_type'], name=title),
        })
    result['next_offset'] = offset + len(page_entries)
    return result


async def original_message(request, account, source):
    from .routers.library import validate_message_source
    from .routers.chat import get_chat_messages_around
    account_dir = _resolve_account_dir(account)
    await account_to_thread(account_dir, validate_message_source, account, source)
    evidence = await get_chat_messages_around(request=request, username=source.username, anchor_id=source.anchor,
                                             account=account, before=0, after=0, source=None)
    messages = evidence['messages']
    if (evidence['account'] != account or evidence['username'] != source.username or len(messages) != 1
            or evidence['anchorIndex'] != 0 or messages[0]['id'] != evidence['anchorId']
            or evidence['anchorId'].casefold() != source.anchor.casefold()):
        raise HTTPException(422, '消息来源与原始记录不一致')
    return messages[0]


async def authoritative_message(request, account, source):
    message = await original_message(request, account, source)
    if message['renderType'] not in {'file', 'image', 'video'}:
        raise HTTPException(422, '该消息不是文件、图片或视频附件')
    return message


def _file_check(account_dir, source, message, row):
    from xml.etree import ElementTree as ET
    from .chat_helpers import _decode_message_content, _split_group_sender_prefix
    from .routers.chat_media import _is_valid_md5

    if message['renderType'] != 'file':
        raise HTTPException(422, '原消息不是文件')
    raw = _decode_message_content(row['compress_content'], row['message_content']).strip()
    if source.username.endswith('@chatroom'):
        _, raw = _split_group_sender_prefix(raw, '')
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as exc:
        raise HTTPException(422, '原消息的文件信息无法解析，无法核实原件') from exc
    app = root if root.tag == 'appmsg' else root.find('appmsg')
    if app is None:
        raise HTTPException(422, '缺少原消息的文件信息，无法核实原件')
    # A quoted message or thumbnail can carry an unrelated digest.
    fields = [app, *app.findall('appattach')]
    hashes = {value.strip().lower() for node in fields for key in ('md5', 'filemd5', 'file_md5')
              for value in [node.get(key), *(child.text for child in node.findall(key))] if value and value.strip()}
    sizes = {node.text.strip() for field in fields for node in field.findall('totallen') if node.text and node.text.strip()}
    if len(sizes) > 1 or any(not re.fullmatch(r'[0-9]{1,16}', size) or int(size) > 2**53-1 for size in sizes):
        raise HTTPException(422, '原消息的文件大小无效，无法核实原件')
    size = int(sizes.pop()) if sizes else None
    digest = message['fileMd5'].strip().lower()
    if not _is_valid_md5(digest) or hashes != {digest}:
        digest = None
    identity = dict(account=account_dir.name, username=source.username, anchor=message['id'],
                    name=safe_filename(message['title'] or '附件'), size=size, digest=digest)
    stamp = None
    if digest:
        try:
            path = _local_media_path(account_dir, source.username, message)
        except HTTPException as exc:
            if exc.status_code != 404:
                raise
            path = None
        if path:
            info = Path(path).stat()
            stamp = [path, info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns]
    version = [identity, snapshot_generation(account_dir), message['serverIdStr'], message['createTime'], stamp]
    return dict(identity, local=stamp is not None,
                version=hashlib.sha256(json.dumps(version, sort_keys=True).encode()).hexdigest())


def read_media_message(account_dir, source):
    from .chat_helpers import _quote_ident
    from .routers.library import validated_message_location
    from .sqlite_diagnostics import open_sqlite_readonly

    shard, table, local_id = validated_message_location(account_dir, source)
    with closing(open_sqlite_readonly(shard)) as db:
        db.row_factory = sqlite3.Row
        db.text_factory = bytes
        rows = db.execute(f"SELECT m.*, '' AS sender_username FROM {_quote_ident(table)} m "
                          "WHERE local_id=? LIMIT 2", (local_id,)).fetchall()
    if not rows:
        raise HTTPException(404, '原消息不存在')
    if len(rows) != 1:
        raise HTTPException(409, '原消息标识不唯一')
    return shard, table, rows[0]


def inspect_media_path(account_dir, source, *, file_check=False):
    from .chat_helpers import _resource_lookup_chat_id
    from .routers.chat import _append_full_messages_from_rows

    try:
        shard, table, row = read_media_message(account_dir, source)
        # Never pass a revoke event to the history parser: it can archive the original.
        if (int(row['local_type']) & 0xFFFFFFFF) not in {3, 43, 47, 49, 62}:
            raise HTTPException(422, '该消息不是媒体附件')
        resource = resolve_account_database_dir(account_dir) / 'message_resource.db'
        messages = []
        with closing(open_sqlite_readonly(resource)) if resource.exists() else nullcontext() as resources:
            chat_id = _resource_lookup_chat_id(resources, source.username, strict=True) if resources else None
            _append_full_messages_from_rows(
                merged=messages, sender_usernames=[], quote_usernames=[], pat_usernames=set(), rows=[row],
                db_path=shard, table_name=table, username=source.username, account_dir=account_dir,
                is_group=source.username.endswith('@chatroom'), my_rowid=None,
                resource_conn=resources if chat_id is not None else None, resource_chat_id=chat_id,
            )
        message, = messages
        if message['renderType'] not in {'image', 'video', 'file', 'emoji'}:
            raise HTTPException(422, '该消息不是媒体附件')
        if file_check:
            return _file_check(account_dir, source, message, row)
        path = _local_media_path(account_dir, source.username, message)
    except (sqlite3.Error, OSError, ValueError, TypeError) as error:
        raise HTTPException(500, '无法读取本地媒体来源，请检查账号数据和文件权限') from error
    return {'account': account_dir.name, 'username': source.username, 'anchor': message['id'], 'createTime': message['createTime'],
            'serverIdStr': message['serverIdStr'], 'renderType': message['renderType'], 'localMediaPath': path}


def _local_media_path(account_dir, username, message):
    from .media_helpers import (_fallback_search_media_by_file_id, _resolve_account_db_storage_dir,
                                _resolve_account_wxid_dir, _resolve_media_path_for_kind, _try_find_decrypted_resource)
    from .routers.chat_media import (MediaSourceUnavailable, _fast_probe_image_path_in_chat_attach,
                                     _fast_probe_video_path_by_md5, _is_valid_md5)

    kind = message['renderType']
    digest = str(message.get(kind + 'Md5') or '').strip().lower()
    file_id = str(message.get(kind + 'FileId') or '').strip()
    if (digest and not _is_valid_md5(digest)) or not (digest or file_id):
        raise HTTPException(422, '原消息缺少有效的媒体定位信息')
    marker = account_dir / '_source.json'
    if marker.exists() and not isinstance(json.loads(marker.read_text(encoding='utf-8')), dict):
        raise HTTPException(500, '账号媒体来源配置损坏')
    path = _try_find_decrypted_resource(account_dir, digest)
    if path is not None:
        resolved = path.resolve()
        if not resolved.is_relative_to((account_dir / 'resource').resolve()):
            raise HTTPException(422, '本地媒体不属于当前账号')
        return str(path) if resolved.is_file() else None
    wxid = _resolve_account_wxid_dir(account_dir)
    storage = _resolve_account_db_storage_dir(account_dir)
    if not wxid and not storage and not (account_dir / 'resource').is_dir():
        raise MediaSourceUnavailable(404, '当前账号没有可访问的本地媒体来源')
    path = _resolve_media_path_for_kind(account_dir, kind, digest, username, allow_fallback_scan=False)
    if path is None and digest and kind == 'image' and wxid:
        path = _fast_probe_image_path_in_chat_attach(wxid_dir_str=str(wxid), username=username, md5=digest)
    if path is None and digest and kind == 'video':
        path = _fast_probe_video_path_by_md5(md5=digest, wxid_dir=wxid, db_storage_dir=storage,
                                             want_thumb=False, username=username, src_create_time=message['createTime'])
    if path is None and file_id and wxid:
        search_by_file_id = getattr(_fallback_search_media_by_file_id, '__wrapped__', _fallback_search_media_by_file_id)
        path = search_by_file_id(str(wxid), file_id, kind=kind, username=username, allow_global_scan=False)
    if path is None:
        return None
    resolved = Path(path).resolve()
    if not any(root and resolved.is_relative_to(root.resolve()) for root in (wxid, storage)):
        raise HTTPException(422, '本地媒体不属于当前账号')
    return str(resolved) if resolved.is_file() else None


def safe_filename(name):
    clean = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', name).strip(' .') or '附件'
    suffix = Path(clean).suffix
    return clean[:180 - len(suffix)] + suffix if len(clean) > 180 and len(suffix) < 180 else clean[:180]


async def resolve_attachment(request, account, username, message):
    from .routers import chat_media
    from .ai.agent_tools import local_request
    account_dir = _resolve_account_dir(account)
    kind = message['renderType']
    path, data = None, None
    variant = None
    if kind == 'file':
        try:
            path = await account_to_thread(account_dir, _local_media_path, account_dir, username, message)
        except chat_media.MediaSourceUnavailable as error:
            raise chat_media.MediaSourceUnavailable(
                404,
                '当前账号没有可访问的微信附件来源目录，无法查找本地原附件。请检查该账号的资源来源；仅导入聊天记录不能补齐未包含的附件。',
            ) from error
        except HTTPException:
            raise
        except (sqlite3.Error, ValueError, TypeError) as error:
            raise HTTPException(500, '无法读取本地媒体来源，请检查账号数据和文件权限') from error
        if path is None:
            raise HTTPException(404, '本机找不到该文件附件。请先在电脑版微信中打开对应消息并下载原附件，再返回重试；若仍未找到，请刷新当前账号数据后重试。')
        media_type = mimetypes.guess_type(message.get('title') or str(path))[0] or 'application/octet-stream'
    else:
        options = {'account': account, 'username': username, 'src_create_time': message['createTime'],
                   'server_id': message.get('serverId'), 'file_size': message.get('fileSize')}
        if kind == 'image':
            response = await chat_media.get_chat_image(local_request(), md5=message.get('imageMd5'),
                                                       file_id=message.get('imageFileId'), anchor=message['id'], **options)
            variant = response.headers['X-Image-Variant']
        else:
            response = await chat_media.get_chat_video(md5=message.get('videoMd5'), file_id=message.get('videoFileId'), **options)
        try:
            if isinstance(response, FileResponse):
                path = Path(response.path)
            else:
                if response.status_code != 200:
                    raise HTTPException(response.status_code, '无法读取原始附件')
                data = response.body
            media_type = response.media_type or response.headers['content-type'].split(';')[0]
        finally:
            # Reused media routes may already reserve a file response. The outer
            # account work owns the path until our new response/copy takes over.
            lease = getattr(response, '_account_lease', None)
            if lease is not None:
                lease.release()
    ext = mimetypes.guess_extension(media_type) or ''
    name = message.get('title') if kind == 'file' else f'{kind}_{message["localId"]}{ext}'
    return {'path': Path(path) if path is not None else None, 'data': data, 'kind': kind,
            'name': safe_filename(name or '附件'), 'media_type': media_type,
            'image_variant': variant,
            'preservation_note': f'保存本地图片副本（{chat_media.IMAGE_VARIANTS[variant]}）。' if kind == 'image' else '已保存本地附件副本。'}


def extract_document(ai, account, username, message, resolved, *, ocr=False):
    from .ai.agent_tools import attachment_message_signature, normalize
    suffix = Path(resolved['name']).suffix.lower()
    kind = message['renderType']
    if ocr and not (kind == 'image' or kind == 'file' and suffix in IMAGE_SUFFIXES | {'.pdf'}):
        raise HTTPException(422, '本地 OCR 支持图片消息、静态 PNG/JPEG/WebP/BMP/TIFF 文件和 PDF。')
    if not ocr and (kind != 'file' or suffix not in DOCUMENT_SUFFIXES):
        raise HTTPException(422, '本地正文提取支持 TXT、MD、CSV、PDF、DOCX、XLSX 和 PPTX。')
    path = resolved['path']
    if path is not None:
        try:
            size = path.stat().st_size
            if size > 200 * 1024 * 1024:
                raise HTTPException(413, '附件超过本地解析的 200 MB 单文件上限。')
            data = path.read_bytes()
        except FileNotFoundError as error:
            raise HTTPException(404, '本机找不到该文件附件。请先在电脑版微信中打开对应消息并下载原附件，再返回重试；若仍未找到，请刷新当前账号数据后重试。') from error
        except OSError as error:
            raise HTTPException(500, '无法读取本地附件，请检查文件权限。') from error
    else:
        data = resolved['data']
        if len(data) > 200 * 1024 * 1024:
            raise HTTPException(413, '附件超过本地解析的 200 MB 单文件上限。')
    body = document_text(data, suffix, kind=kind, ocr=ocr)
    body.update(username=username, anchor=message['id'],
                message_signature=attachment_message_signature(normalize(account, username, message)))
    # Publish only after parsing completes; interruption/error never exposes a
    # partly parsed document as a complete extraction.
    from .library_service import LibraryService
    from .routers.ai import account_name
    with LibraryService(ai, account_name).transaction(account) as (db, owner):
        import time
        key = attachment_key(owner, username, message['id'])
        if not ocr:
            previous = db.execute("SELECT body FROM records WHERE kind='local_media_text' AND id=? AND account=?", (key, owner)).fetchone()
            if previous is not None:
                previous = json.loads(previous[0])
                # A plain parser cannot replace an OCR result for the same
                # bytes with a less complete text layer. Changed files replace it.
                if (previous.get('extraction_method') == 'local_ocr' and previous.get('complete') is True
                        and previous['file_hash'] == body['file_hash'] and previous['message_signature'] == body['message_signature']):
                    return extraction_state(previous)
        db.execute('INSERT INTO records VALUES(?,?,?,?,?) ON CONFLICT(kind,id) DO UPDATE SET body=excluded.body,updated=excluded.updated',
                   ('local_media_text', key, owner, json.dumps(body, ensure_ascii=False), time.time()))
    return extraction_state(body)


def document_text(data, suffix, *, kind='file', ocr=False, max_characters=None):
    """Parse bytes without writing a chat extraction cache or inventing a message identity."""
    from .ai.media import iter_document
    from .local_ocr import OcrUnavailableError, recognize_image, ocr_job
    text, skipped, ocr_units, ocr_elapsed_ms = [], 0, 0, 0.0
    characters = 0
    parts = ({'label': '图片', 'image': data},) if kind == 'image' or suffix in IMAGE_SUFFIXES else iter_document(data, suffix, include_images=ocr, raw_images=ocr)
    try:
        with (ocr_job() if ocr else nullcontext()) as job:
            for part in parts:
                if part.get('skipped_image'):
                    skipped += 1
                    continue
                label = part['label']
                if 'image' in part:
                    started = time.perf_counter()
                    value = recognize_image(part['image'])
                    ocr_elapsed_ms += (time.perf_counter() - started) * 1000.0
                    ocr_units += 1
                    label += ' · 本地 OCR'
                else:
                    value = part['text']
                if value.strip():
                    line = f'[{label}] {value}'
                    characters += len(line) + bool(text)
                    if max_characters is not None and characters > max_characters:
                        raise HTTPException(413, f'文档正文超过 {max_characters} 字，请拆分后导入。')
                    text.append(line)
    except HTTPException:
        raise
    except OcrUnavailableError as error:
        raise HTTPException(503, str(error)) from error
    except Exception as error:
        raise HTTPException(422, f'{"本地 OCR" if ocr else "本地文档解析"}失败：{error}') from error
    finally:
        if kind == 'file' and suffix not in IMAGE_SUFFIXES:
            parts.close()
    ocr_runtime = None
    if ocr:
        ocr_runtime = {**job.metadata(), 'active': False}
        if ocr_units > 0:
            ocr_runtime['elapsed_ms'] = round(ocr_elapsed_ms, 1)
    body = {'text': '\n'.join(text),
            'file_hash': hashlib.sha256(data).hexdigest(), 'version': 2, 'complete': True,
            'extraction_method': 'local_ocr' if ocr else 'document_text', 'ocr_units': ocr_units,
            'ocr_engine': job.engine_name if ocr else None,
            'ocr_runtime': ocr_runtime,
            'status': 'complete' if text else 'no_text', 'skipped_images': skipped,
            'message': ('已提取本地文字，内嵌图片未识别。' if skipped else '已提取完整本地文字。') if text else '文件没有可提取文字；扫描图片未执行 OCR。'}
    if ocr:
        body['message'] = (f'已提取文字并识别 {ocr_units} 个图片部件；OCR 结果请核对原图。'
                           if text else f'已识别 {ocr_units} 个图片部件，未检测到文字；不代表图片一定没有文字。')
    return body


_VOICE_EXPORT_ID_RE = re.compile(r'^[0-9a-f]{32}$')


_VOICE_SHARD_CACHE_LOCK = threading.RLock()
_VOICE_SHARD_CACHE: OrderedDict[tuple[str, int, int, int, int, bytes, str], dict[int, tuple[str, str] | None]] = OrderedDict()
_VOICE_SHARD_CACHE_ENTRIES = 0
_VOICE_SHARD_CACHE_MAX_ENTRIES = 50_000


def _clear_voice_shard_cache() -> None:
    global _VOICE_SHARD_CACHE_ENTRIES
    with _VOICE_SHARD_CACHE_LOCK:
        _VOICE_SHARD_CACHE.clear()
        _VOICE_SHARD_CACHE_ENTRIES = 0


register_runtime_cache_clearer('attachment_service.voice_details', _clear_voice_shard_cache)


def _read_voice_source_details_batch(account_dir: Path, rows: list[sqlite3.Row]) -> dict[tuple[str, str, int], dict[str, Any]]:
    """Batch-read native transcripts and voicelength strictly read-only from decrypted shards.

    Uses primary-key `WHERE local_id IN (...)` lookups (never full-table scans) and merges
    results into a bounded per-table LRU cache keyed by shard WAL/SHM-aware version.
    """
    global _VOICE_SHARD_CACHE_ENTRIES

    db_dir = resolve_account_database_dir(account_dir)
    grouped_by_shard: dict[str, dict[str, set[int]]] = {}
    for row in rows:
        db_stem = str(row['db_stem'])
        table_name = str(row['table_name'])
        grouped_by_shard.setdefault(db_stem, {}).setdefault(table_name, set()).add(int(row['local_id']))

    details: dict[tuple[str, str, int], dict[str, Any]] = {}
    for db_stem, tables in grouped_by_shard.items():
        if not re.fullmatch(r'[A-Za-z0-9_.-]+', db_stem):
            first_tbl = next(iter(tables))
            raise ValueError(f'语音消息来源定位无效：{db_stem}:{first_tbl}')
        for table_name in tables:
            if not re.fullmatch(r'Msg_[0-9A-Fa-f]{32}', table_name):
                raise ValueError(f'语音消息来源定位无效：{db_stem}:{table_name}')
        shard = db_dir / f'{db_stem}.db'
        if not shard.is_file():
            raise FileNotFoundError(f'缺少语音所在消息分片：{shard.name}')
        shard_str = str(shard)
        shard_ver = _db_file_version(shard)

        missing_by_table: dict[str, list[int]] = {}
        resolved_maps: dict[str, dict[int, tuple[str, str] | None]] = {}
        with _VOICE_SHARD_CACHE_LOCK:
            for table_name, local_ids in tables.items():
                ckey = (shard_str, *shard_ver, table_name)
                hit = _VOICE_SHARD_CACHE.get(ckey)
                if hit is not None:
                    _VOICE_SHARD_CACHE.move_to_end(ckey)
                    missing = [lid for lid in local_ids if lid not in hit]
                    if missing:
                        missing_by_table[table_name] = sorted(missing)
                    else:
                        resolved_maps[table_name] = hit
                else:
                    missing_by_table[table_name] = sorted(local_ids)

        if missing_by_table:
            newly_loaded: dict[str, dict[int, tuple[str, str] | None]] = {}
            with closing(open_sqlite_readonly(shard)) as conn:
                conn.row_factory = sqlite3.Row
                conn.text_factory = bytes
                for table_name, id_list in missing_by_table.items():
                    quoted = _quote_ident(table_name)
                    cols = {_decode_sqlite_text(col[1]).lower() for col in conn.execute(f'PRAGMA table_info({quoted})')}
                    if not cols:
                        raise ValueError(f'消息分片缺少数据表：{shard.name}/{table_name}')
                    packed_expr = 'packed_info_data' if 'packed_info_data' in cols else 'NULL AS packed_info_data'
                    compress_expr = 'compress_content' if 'compress_content' in cols else 'NULL AS compress_content'
                    content_expr = 'message_content' if 'message_content' in cols else 'NULL AS message_content'
                    tmap: dict[int, tuple[str, str] | None] = {lid: None for lid in id_list}
                    for idx in range(0, len(id_list), 500):
                        chunk = id_list[idx:idx + 500]
                        marks = ','.join('?' for _ in chunk)
                        for msg_row in conn.execute(
                            f'SELECT local_id, {content_expr}, {compress_expr}, {packed_expr} '
                            f'FROM {quoted} WHERE local_id IN ({marks})',
                            chunk,
                        ):
                            lid = int(msg_row['local_id'])
                            raw = _decode_message_content(msg_row['compress_content'], msg_row['message_content']).strip()
                            voicelength = _extract_xml_attr(raw, 'voicelength')
                            packed = msg_row['packed_info_data']
                            native_text = _extract_voice_transcript_from_packed_info(packed) if packed else ''
                            tmap[lid] = (voicelength, native_text)
                    newly_loaded[table_name] = tmap
            with _VOICE_SHARD_CACHE_LOCK:
                for table_name, delta in newly_loaded.items():
                    ckey = (shard_str, *shard_ver, table_name)
                    existing = _VOICE_SHARD_CACHE.get(ckey)
                    if existing is None:
                        _VOICE_SHARD_CACHE[ckey] = delta
                        _VOICE_SHARD_CACHE_ENTRIES += len(delta)
                        resolved_maps[table_name] = delta
                    else:
                        before = len(existing)
                        existing.update(delta)
                        _VOICE_SHARD_CACHE_ENTRIES += len(existing) - before
                        _VOICE_SHARD_CACHE.move_to_end(ckey)
                        resolved_maps[table_name] = existing
                while _VOICE_SHARD_CACHE_ENTRIES > _VOICE_SHARD_CACHE_MAX_ENTRIES and len(_VOICE_SHARD_CACHE) > 1:
                    _evicted_key, evicted_map = _VOICE_SHARD_CACHE.popitem(last=False)
                    _VOICE_SHARD_CACHE_ENTRIES = max(0, _VOICE_SHARD_CACHE_ENTRIES - len(evicted_map))

        for table_name, local_ids in tables.items():
            tmap = resolved_maps[table_name]
            for lid in local_ids:
                entry = tmap.get(lid)
                if entry is not None:
                    details[(db_stem, table_name, lid)] = {
                        'voicelength': entry[0],
                        'native_transcript': entry[1],
                    }
    return details


def _build_voice_provenance(
    *,
    server_id: int,
    duration_ms: int | None,
    duration_seconds: int | None,
    local_entry: dict[str, Any] | None,
    native_text: str,
    tokens: list[str],
) -> dict[str, Any]:
    local_text = str(local_entry['text'] or '').strip() if local_entry else ''
    has_local = local_entry is not None
    has_native = bool(native_text)

    if has_local and has_native:
        transcript_source = 'both'
    elif has_local:
        transcript_source = 'local_asr'
    elif has_native:
        transcript_source = 'wechat_native'
    else:
        transcript_source = 'none'

    if local_text:
        primary_source = 'local_asr'
        primary_text = local_text
        primary_model = local_entry['model']
        primary_model_label = local_entry['model_label']
        primary_language = local_entry['detected_language'] or local_entry['language']
    elif has_native:
        primary_source = 'wechat_native'
        primary_text = native_text
        primary_model = 'wechat-native'
        primary_model_label = '微信原生转写'
        primary_language = ''
    elif has_local:
        primary_source = 'local_asr'
        primary_text = ''
        primary_model = local_entry['model']
        primary_model_label = local_entry['model_label']
        primary_language = local_entry['detected_language'] or local_entry['language']
    else:
        primary_source = 'none'
        primary_text = ''
        primary_model = ''
        primary_model_label = ''
        primary_language = ''

    excerpt_source = primary_text or native_text
    if tokens and has_local and has_native:
        if not _match_tokens(local_text, tokens) and _match_tokens(native_text, tokens):
            excerpt_source = native_text

    return {
        'server_id': str(server_id) if server_id > 0 else '',
        'duration_ms': duration_ms,
        'duration_seconds': duration_seconds,
        'has_local_transcript': has_local,
        'has_native_transcript': has_native,
        'transcript_source': transcript_source,
        'primary_transcript_source': primary_source,
        'transcript_text': primary_text,
        'transcript_excerpt': _make_snippet(excerpt_source, tokens, max_len=598) if excerpt_source else '',
        'transcript_model': primary_model,
        'transcript_model_label': primary_model_label,
        'transcript_language': primary_language,
        'local_transcript': {
            'text': local_text,
            'model': local_entry['model'],
            'model_label': local_entry['model_label'],
            'language': local_entry['detected_language'] or local_entry['language'],
            'duration': local_entry['duration'],
            'updated_at': local_entry['updated_at'],
        } if local_entry else None,
        'native_transcript': {
            'text': native_text,
            'source': 'wechat_native',
            'label': '微信原生转写',
        } if has_native else None,
    }


def _browse_voices(
    account: str,
    *,
    q: str = '',
    search_in: str = 'all',
    username: str = '',
    sender: str = '',
    start_time: int | None = None,
    end_time: int | None = None,
    min_duration: int | None = None,
    max_duration: int | None = None,
    has_local_transcript: bool | None = None,
    offset: int = 0,
    limit: int = 40,
    filters: bool = False,
) -> dict[str, Any]:
    tokens = _make_search_tokens(q)
    account_dir = _resolve_account_dir(account)
    index, status, message = ready_index(account_dir)
    result = {
        'status': status,
        'account': account,
        'items': [],
        'has_more': False,
        'next_offset': offset,
        'snapshotGeneration': snapshot_generation(account_dir),
        'index': index,
        'message': message,
        'conversations': [],
        'senders': [],
    }
    if status != 'success':
        return result

    index_path = get_chat_search_index_db_path(account_dir)
    if filters and not username and not sender and start_time is None and end_time is None:
        convs, senders = _load_attachment_filters(account_dir, index_path, 'voice')
        return {**result, 'conversations': convs, 'senders': senders}

    where = ["m.render_type = 'voice'", "m.db_stem <> 'anti_revoke'", 'm.is_hidden=0', 'm.is_official=0']
    params: list[Any] = []
    for field, value in (('m.username', username), ('m.sender_username', sender)):
        if value:
            where.append(field + '=?')
            params.append(value)
    if start_time is not None:
        where.append('m.create_time>=?')
        params.append(start_time)
    if end_time is not None:
        where.append('m.create_time<=?')
        params.append(end_time)
    if not username and not sender:
        where = ['+m.is_hidden=0' if c == 'm.is_hidden=0' else ('+m.is_official=0' if c == 'm.is_official=0' else c) for c in where]
    scope = ' AND '.join(where)

    if filters:
        with closing(open_sqlite_readonly(index_path)) as db:
            db.row_factory = sqlite3.Row
            rows = db.execute('SELECT DISTINCT m.username, m.sender_username FROM message_meta m WHERE ' + scope, params).fetchall()
        users = sorted({r['username'] for r in rows})
        senders_raw = sorted({r['sender_username'] for r in rows if r['sender_username']})
        contacts = _load_contact_rows(resolve_account_database_dir(account_dir) / 'contact.db', list(set(users + senders_raw))) if (users or senders_raw) else {}
        return {
            **result,
            'conversations': [{'value': u, 'label': _pick_display_name(contacts.get(u), u)} for u in users],
            'senders': [{'value': u, 'label': _pick_display_name(contacts.get(u), u)} for u in senders_raw],
        }

    if start_time is None and end_time is None:
        summary_rows = _get_attachment_meta_summary(index_path)
        has_any_voice = any(
            rtype == 'voice'
            and (not username or u == username)
            and (not sender or s == sender)
            for rtype, u, s, _cnt in summary_rows
        )
        if not has_any_voice:
            result['coverage'] = {
                'total_voices': 0,
                'local_transcribed': 0,
                'native_transcribed': 0,
                'untranscribed': 0,
                'message': '语音中心展示当前筛选范围内的本地已解密语音；关键词搜索仅覆盖已完成的本地 ASR 转写缓存与微信原生转写，不会自动触发模型识别。',
            }
            return result

    # Defer importing voice_transcription (which imports httpx) until we actually read voices.
    from .asr_models import cache_identity
    from .voice_transcription import (
        VoiceTranscriptionConfig,
        extract_voice_length_from_content,
        parse_voice_duration_seconds,
        read_completed_local_voice_transcripts,
        select_best_local_voice_transcript,
    )

    order_prefix = '+m.create_time' if (not username and not sender) else 'm.create_time'
    with closing(open_sqlite_readonly(index_path)) as db:
        db.row_factory = sqlite3.Row
        meta_rows = db.execute(
            'SELECT m.* FROM message_meta m WHERE '
            + scope
            + f' ORDER BY {order_prefix} DESC, m.sort_seq DESC, m.db_stem DESC, m.local_id DESC, m.rowid DESC',
            params,
        ).fetchall()
        fts_meta_by_rid: dict[int, tuple[Any, Any, Any]] = {}
        rids = [int(r['rowid']) for r in meta_rows]
        for idx in range(0, len(rids), 500):
            chunk = rids[idx:idx + 500]
            marks = ','.join('?' for _ in chunk)
            for rid, root_type, pid, content in db.execute(
                f"SELECT rowid, json_type(payload_json), json_extract(payload_json, '$.id'), "
                f"json_extract(payload_json, '$.content') FROM message_fts WHERE rowid IN ({marks})",
                chunk,
            ):
                fts_meta_by_rid[int(rid)] = (root_type, pid, content)

    seen_anchors: set[tuple[str, str]] = set()
    validated_rows: list[tuple[sqlite3.Row, str, Any]] = []
    for row in meta_rows:
        fts_entry = fts_meta_by_rid.get(int(row['rowid']))
        if fts_entry is None:
            raise ValueError('语音索引记录损坏：缺少消息定位')
        root_type, pid, content = fts_entry
        if root_type != 'object' or not isinstance(pid, str) or not pid:
            raise ValueError('语音索引记录损坏：缺少消息定位')
        expected_anchor = f"{row['db_stem']}:{row['table_name']}:{row['local_id']}"
        if pid != expected_anchor:
            raise ValueError('语音索引记录损坏：消息锚点不一致')
        identity = (row['username'], pid)
        if identity in seen_anchors:
            continue
        seen_anchors.add(identity)
        validated_rows.append((row, pid, content))

    source_details = _read_voice_source_details_batch(account_dir, [r for r, _pid, _c in validated_rows])
    server_ids = {int(r['server_id']) for r, _pid, _c in validated_rows if int(r['server_id'] or 0) > 0}
    local_map = read_completed_local_voice_transcripts(account_dir, server_ids=server_ids)
    cfg = VoiceTranscriptionConfig.from_env()
    current_cache_model = cache_identity(cfg.model)
    current_language = cfg.language

    scoped_records: list[dict[str, Any]] = []
    total_voices = 0
    local_transcribed = 0
    native_transcribed = 0
    untranscribed = 0

    for row, pid, content in validated_rows:
        sid = int(row['server_id'] or 0)
        local_entries = local_map.get(sid) if sid > 0 else None
        local_entry = (
            select_best_local_voice_transcript(
                local_entries,
                current_cache_model=current_cache_model,
                current_language=current_language,
            )
            if local_entries
            else None
        )
        detail = source_details.get((str(row['db_stem']), str(row['table_name']), int(row['local_id']))) or {}
        native_text = str(detail.get('native_transcript') or '').strip()
        raw_len = detail.get('voicelength') or extract_voice_length_from_content(content)
        duration_ms, duration_seconds = parse_voice_duration_seconds(
            raw_len,
            fallback_seconds=local_entry['duration'] if local_entry else None,
        )

        if has_local_transcript is True and local_entry is None:
            continue
        if has_local_transcript is False and local_entry is not None:
            continue
        if min_duration is not None and (duration_seconds is None or duration_seconds < min_duration):
            continue
        if max_duration is not None and (duration_seconds is None or duration_seconds > max_duration):
            continue

        total_voices += 1
        if local_entry is not None:
            local_transcribed += 1
        if native_text:
            native_transcribed += 1
        if local_entry is None and not native_text:
            untranscribed += 1

        title = f'语音消息 · {duration_seconds}秒' if duration_seconds else '语音消息'

        if tokens:
            parts = []
            if local_entry and local_entry['text']:
                parts.append(local_entry['text'])
            if native_text:
                parts.append(native_text)
            if search_in != 'body':
                parts.append(title)
            if not _match_tokens('\n'.join(parts), tokens):
                continue

        scoped_records.append({
            'row': row,
            'id': pid,
            'title': title,
            'sid': sid,
            'duration_ms': duration_ms,
            'duration_seconds': duration_seconds,
            'local_entry': local_entry,
            'native_text': native_text,
        })

    result['coverage'] = {
        'total_voices': total_voices,
        'local_transcribed': local_transcribed,
        'native_transcribed': native_transcribed,
        'untranscribed': untranscribed,
        'message': '语音中心展示当前筛选范围内的本地已解密语音；关键词搜索仅覆盖已完成的本地 ASR 转写缓存与微信原生转写，不会自动触发模型识别。',
    }

    page_slice = scoped_records[offset:offset + limit + 1]
    result['has_more'] = len(page_slice) > limit
    page_items = page_slice[:limit]
    contacts = _load_contact_rows(
        resolve_account_database_dir(account_dir) / 'contact.db',
        list({rec['row']['username'] for rec in page_items} | {rec['row']['sender_username'] for rec in page_items}),
    ) if page_items else {}

    for rec in page_items:
        row = rec['row']
        voice_meta = _build_voice_provenance(
            server_id=rec['sid'],
            duration_ms=rec['duration_ms'],
            duration_seconds=rec['duration_seconds'],
            local_entry=rec['local_entry'],
            native_text=rec['native_text'],
            tokens=tokens,
        )
        result['items'].append({
            'id': rec['id'],
            'username': row['username'],
            'conversation_name': _pick_display_name(contacts.get(row['username']), row['username']),
            'sender': row['sender_username'],
            'sender_name': _pick_display_name(contacts.get(row['sender_username']), row['sender_username']),
            'create_time': row['create_time'],
            'kind': 'voice',
            'name': rec['title'],
            'size': None,
            'voice': voice_meta,
        })
    result['next_offset'] = offset + len(page_items)
    return result


def resolve_voice_message(account_dir: Path, source) -> dict[str, Any]:
    """Authoritatively validate and read one voice message directly from read-only shards."""

    from .routers.library import validated_message_location
    from .voice_transcription import parse_voice_duration_seconds

    shard, table, local_id = validated_message_location(account_dir, source)
    quoted = _quote_ident(table)
    with closing(open_sqlite_readonly(shard)) as db:
        db.row_factory = sqlite3.Row
        db.text_factory = bytes
        cols = {_decode_sqlite_text(col[1]).lower() for col in db.execute(f'PRAGMA table_info({quoted})')}
        has_name2id = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='Name2Id' LIMIT 1").fetchone()
        if has_name2id and 'real_sender_id' in cols:
            rows = db.execute(
                f"SELECT m.*, coalesce(n.user_name, '') AS sender_username "
                f"FROM {quoted} m LEFT JOIN Name2Id n ON m.real_sender_id = n.rowid "
                "WHERE m.local_id=? LIMIT 2",
                (local_id,),
            ).fetchall()
        else:
            rows = db.execute(
                f"SELECT m.*, '' AS sender_username FROM {quoted} m WHERE m.local_id=? LIMIT 2",
                (local_id,),
            ).fetchall()
    if not rows:
        raise HTTPException(404, '原语音消息不存在')
    if len(rows) != 1:
        raise HTTPException(409, '原语音消息标识不唯一')
    row = rows[0]
    if (int(row['local_type']) & 0xFFFFFFFF) != 34:
        raise HTTPException(422, '该消息不是语音消息')

    server_id = int(row['server_id'] or 0)
    if server_id <= 0:
        raise HTTPException(422, '该语音消息缺少有效的服务端标识')

    raw = _decode_message_content(row['compress_content'], row['message_content']).strip()
    sender_username = _decode_sqlite_text(row['sender_username']).strip()
    if source.username.endswith('@chatroom') and raw and not raw.startswith('<') and not raw.startswith('"<'):
        prefix, raw = _split_group_sender_prefix(raw, sender_username)
        if prefix and not sender_username:
            sender_username = prefix
    if not sender_username and not source.username.endswith('@chatroom'):
        sender_username = source.username

    voicelength = _extract_xml_attr(raw, 'voicelength')
    duration_ms, duration_seconds = parse_voice_duration_seconds(voicelength)
    packed_info = row['packed_info_data'] if 'packed_info_data' in row.keys() else None
    native_text = _extract_voice_transcript_from_packed_info(packed_info)

    return {
        'account': account_dir.name,
        'username': source.username,
        'anchor': f'{shard.stem}:{table}:{local_id}',
        'local_id': local_id,
        'server_id': server_id,
        'server_id_str': str(server_id),
        'create_time': int(row['create_time'] or 0),
        'sender': sender_username,
        'duration_ms': duration_ms,
        'duration_seconds': duration_seconds,
        'native_transcript': native_text,
    }


def load_voice_audio_for_message(account_dir: Path, source, *, fmt: str = 'browser') -> dict[str, Any]:
    """Read and decode authoritative audio bytes for one verified voice message."""

    from .media_helpers import _convert_silk_to_browser_audio
    from .voice_transcription import VoiceTranscriptionError, decode_voice_audio_for_export, load_voice_data_strict

    meta = resolve_voice_message(account_dir, source)
    try:
        raw_data = load_voice_data_strict(account_dir, meta['server_id'])
    except VoiceTranscriptionError as exc:
        raise HTTPException(500, exc.user_message) from exc
    if not raw_data:
        raise HTTPException(404, '未在本地语音数据库中找到该语音的音频数据。')

    fmt_key = str(fmt or 'browser').strip().lower()
    if fmt_key == 'browser':
        payload, ext, media_type = _convert_silk_to_browser_audio(raw_data, preferred_format='mp3')
        if not payload:
            payload, ext, media_type = raw_data, 'silk', 'audio/silk'
    else:
        try:
            payload, ext, media_type = decode_voice_audio_for_export(raw_data, target_format=fmt_key)
        except VoiceTranscriptionError as exc:
            status_code = 503 if exc.code == 'mp3_encode_failed' else 422
            raise HTTPException(status_code, exc.user_message) from exc

    return {
        'data': payload,
        'ext': ext,
        'media_type': media_type,
        'filename': safe_filename(f"voice_{meta['server_id_str']}.{ext}"),
        'meta': meta,
    }


def _voice_exports_root(account_name_str: str) -> Path:
    from .voice_transcription import _path_is_link_or_junction

    output_dir = get_output_dir()
    exports_dir = output_dir / 'exports'
    account_exports = exports_dir / account_name_str
    voice_exports = account_exports / 'voice_exports'
    for candidate in (output_dir, exports_dir, account_exports, voice_exports):
        if candidate.exists() and _path_is_link_or_junction(candidate):
            raise HTTPException(400, '语音导出目录路径不安全，已拒绝写入。')
    return voice_exports


def _format_voice_companion_txt(
    *,
    meta: dict[str, Any],
    conversation_name: str,
    sender_name: str,
    duration_seconds: int | None,
    local_entry: dict[str, Any] | None,
    native_text: str,
    privacy_mode: bool,
) -> tuple[str, str]:
    """Return `(txt_content, transcript_source)` for a voice companion `.txt` file."""

    has_local = local_entry is not None and bool(str(local_entry.get('text') or '').strip())
    has_native = bool(native_text)
    if has_local and has_native:
        source_code = 'both'
        provenance_line = f"本地 ASR（{local_entry['model_label']}） + 微信原生转写"
    elif has_local:
        source_code = 'local_asr'
        provenance_line = f"本地 ASR（{local_entry['model_label']}）"
    elif has_native:
        source_code = 'wechat_native'
        provenance_line = '微信原生转写'
    else:
        return '', 'none'

    time_str = (
        datetime.fromtimestamp(meta['create_time']).strftime('%Y-%m-%d %H:%M:%S')
        if meta['create_time'] > 0 else '未知'
    )
    duration_str = f'{duration_seconds}秒' if duration_seconds else '未知'
    conv_line = '已脱敏（隐私模式）' if privacy_mode else f"{conversation_name} ({meta['username']})"
    sender_line = '已脱敏（隐私模式）' if privacy_mode else (f"{sender_name} ({meta['sender']})" if meta['sender'] else '未知')

    lines = [
        f'会话: {conv_line}',
        f'发送者: {sender_line}',
        f'时间: {time_str}',
        f'时长: {duration_str}',
        f"消息锚点: {'已脱敏（隐私模式）' if privacy_mode else meta['anchor']}",
        f"服务端ID: {meta['server_id_str']}",
        f'转写来源: {provenance_line}',
    ]
    if has_local:
        lines.append(f"本地模型: {local_entry['model_label']} ({local_entry['model']})")
    lines.append('---')
    if has_local and has_native:
        lines.append(f"[本地 ASR · {local_entry['model_label']}]")
        lines.append(str(local_entry['text']).strip())
        lines.append('')
        lines.append('[微信原生转写]')
        lines.append(native_text)
    elif has_local:
        lines.append(str(local_entry['text']).strip())
    else:
        lines.append(native_text)
    return '\n'.join(lines) + '\n', source_code


def _extract_error_message(exc: Exception) -> str:
    if isinstance(exc, HTTPException):
        detail = exc.detail
        if isinstance(detail, dict):
            return str(detail.get('detail') or detail.get('message') or detail)
        return str(detail or f'HTTP {exc.status_code}')
    user_msg = getattr(exc, 'user_message', None)
    if isinstance(user_msg, str) and user_msg.strip():
        return user_msg.strip()
    return str(exc) or type(exc).__name__


def _rebuild_voice_export_zip(bundle_dir: Path, zip_path: Path, bundle_meta: dict[str, Any]) -> None:
    files_dir = bundle_dir / 'files'
    tmp_zip = zip_path.with_suffix('.zip.tmp')
    is_private = bool(bundle_meta.get('privacy_mode'))
    manifest_items = (
        [
            {
                **entry,
                'username': 'redacted',
                'anchor': 'redacted',
            }
            for entry in bundle_meta['entries']
        ]
        if is_private
        else bundle_meta['entries']
    )
    manifest = {
        'export_id': bundle_meta['export_id'],
        'account': 'redacted' if is_private else bundle_meta['account'],
        'format': bundle_meta['format'],
        'include_transcript': bundle_meta['include_transcript'],
        'snapshotGeneration': bundle_meta['snapshotGeneration'],
        'privacy_mode': is_private,
        'created_at': bundle_meta['created_at'],
        'updated_at': time.time(),
        'items': manifest_items,
    }
    try:
        with zipfile.ZipFile(tmp_zip, 'w') as zf:
            for entry in bundle_meta['entries']:
                if entry.get('status') != 'exported':
                    continue
                audio_name = entry.get('audio_file')
                if audio_name:
                    audio_path = files_dir / audio_name
                    if audio_path.is_file():
                        compress = zipfile.ZIP_STORED if audio_name.lower().endswith('.mp3') else zipfile.ZIP_DEFLATED
                        zf.write(audio_path, arcname=audio_name, compress_type=compress)
                txt_name = entry.get('transcript_file')
                if txt_name:
                    txt_path = files_dir / txt_name
                    if txt_path.is_file():
                        zf.write(txt_path, arcname=txt_name, compress_type=zipfile.ZIP_DEFLATED)
            zf.writestr('manifest.json', json.dumps(manifest, ensure_ascii=False, indent=2), compress_type=zipfile.ZIP_DEFLATED)
        os.replace(tmp_zip, zip_path)
    finally:
        if tmp_zip.exists():
            try:
                tmp_zip.unlink()
            except OSError as exc:
                logger.warning('Failed to remove temporary voice export archive %s: %s', tmp_zip, exc)


def export_voice_batch(
    account: str,
    *,
    items: list[Any],
    fmt: str,
    include_transcript: bool = True,
    snapshot_generation_expected: str = '',
    export_id: str | None = None,
    privacy_mode: bool = False,
    check_lock: Callable[[], None] | None = None,
    is_cancelled: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    """Batch-export selected voice messages to `.wav` or `.mp3` with optional `.txt` companions.

    Individual item failures are isolated and reported per item. App lock (HTTP 423)
    or cancellation immediately aborts unstarted items.
    """

    from .asr_models import cache_identity
    from .voice_transcription import (
        VoiceTranscriptionConfig,
        VoiceTranscriptionError,
        decode_voice_audio_for_export,
        load_voice_data_strict,
        parse_voice_duration_seconds,
        read_completed_local_voice_transcripts,
        select_best_local_voice_transcript,
    )

    if fmt not in {'wav', 'mp3'}:
        raise HTTPException(422, '导出音频格式仅支持 wav 或 mp3。')
    if not items:
        raise HTTPException(422, '请至少选择一条语音消息进行导出。')

    account_dir = _resolve_account_dir(account)
    current_generation = snapshot_generation(account_dir)
    if snapshot_generation_expected and snapshot_generation_expected != current_generation:
        raise HTTPException(409, '资料快照已变化，请重新查询语音后再导出。')

    if check_lock is not None:
        check_lock()

    exports_root = _voice_exports_root(account_dir.name)
    exports_root.mkdir(parents=True, exist_ok=True)
    is_new_bundle = export_id is None
    if is_new_bundle:
        resolved_export_id = uuid.uuid4().hex
        bundle_dir = exports_root / resolved_export_id
        files_dir = bundle_dir / 'files'
        files_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime('%Y%m%d_%H%M%S')
        bundle_meta: dict[str, Any] = {
            'export_id': resolved_export_id,
            'account': account_dir.name,
            'format': fmt,
            'include_transcript': bool(include_transcript),
            'snapshotGeneration': current_generation,
            'privacy_mode': bool(privacy_mode),
            'created_at': time.time(),
            'archive_filename': safe_filename(f'voices_{stamp}_{fmt}.zip'),
            'seq': 0,
            'entries': [],
        }
    else:
        if not _VOICE_EXPORT_ID_RE.fullmatch(str(export_id)):
            raise HTTPException(422, '导出任务标识无效。')
        resolved_export_id = str(export_id)
        bundle_dir = exports_root / resolved_export_id
        meta_path = bundle_dir / 'bundle_meta.json'
        if not meta_path.is_file():
            raise HTTPException(404, '语音导出批次不存在或不属于当前账号。')
        try:
            bundle_meta = json.loads(meta_path.read_text(encoding='utf-8'))
        except (OSError, json.JSONDecodeError) as exc:
            raise HTTPException(500, f'语音导出批次元数据损坏：{exc}') from exc
        if (
            not isinstance(bundle_meta, dict)
            or bundle_meta.get('account') != account_dir.name
            or bundle_meta.get('format') != fmt
            or bool(bundle_meta.get('include_transcript')) != bool(include_transcript)
            or bool(bundle_meta.get('privacy_mode')) != bool(privacy_mode)
            or bundle_meta.get('snapshotGeneration') != current_generation
        ):
            raise HTTPException(409, '导出批次参数、账号或快照与当前请求不一致，请重新开始导出。')
        files_dir = bundle_dir / 'files'
        files_dir.mkdir(parents=True, exist_ok=True)

    zip_path = exports_root / f'{resolved_export_id}.zip'
    local_map = read_completed_local_voice_transcripts(account_dir) if include_transcript else {}
    cfg = VoiceTranscriptionConfig.from_env()
    current_cache_model = cache_identity(cfg.model)
    current_language = cfg.language

    contacts_cache: dict[str, Any] = {}
    contact_db = resolve_account_database_dir(account_dir) / 'contact.db'
    batch_results: list[dict[str, Any]] = []
    exported_count = 0
    failed_count = 0
    aborted_count = 0
    transcripts_exported = 0
    cancelled_triggered = False

    def _cleanup_new_bundle() -> None:
        if not is_new_bundle:
            return
        shutil.rmtree(bundle_dir, ignore_errors=True)
        try:
            zip_path.unlink(missing_ok=True)
        except OSError as exc:
            logger.warning('Failed to remove aborted voice export archive %s: %s', zip_path, exc)

    for index, source in enumerate(items):
        if check_lock is not None:
            try:
                check_lock()
            except HTTPException:
                _cleanup_new_bundle()
                raise
        if is_cancelled is not None and is_cancelled():
            cancelled_triggered = True
            for remaining in items[index:]:
                aborted_count += 1
                batch_results.append({
                    'username': remaining.username,
                    'anchor': remaining.anchor,
                    'server_id': '',
                    'status': 'aborted',
                    'audio_file': None,
                    'transcript_file': None,
                    'transcript_source': 'none',
                    'transcript_model': '',
                    'transcript_model_label': '',
                    'error': '导出已取消，未开始处理。',
                })
            break

        meta: dict[str, Any] | None = None
        try:
            meta = resolve_voice_message(account_dir, source)
            raw_data = load_voice_data_strict(account_dir, meta['server_id'])
            if not raw_data:
                raise VoiceTranscriptionError('voice_not_found', '本地语音数据库中未找到该语音音频数据。')
            if check_lock is not None:
                check_lock()
            if is_cancelled is not None and is_cancelled():
                cancelled_triggered = True
                for remaining in items[index:]:
                    aborted_count += 1
                    batch_results.append({
                        'username': remaining.username,
                        'anchor': remaining.anchor,
                        'server_id': meta['server_id_str'] if remaining is source else '',
                        'status': 'aborted',
                        'audio_file': None,
                        'transcript_file': None,
                        'transcript_source': 'none',
                        'transcript_model': '',
                        'transcript_model_label': '',
                        'error': '导出已取消，未开始处理。',
                    })
                break

            audio_bytes, ext, _media_type = decode_voice_audio_for_export(raw_data, target_format=fmt)
            if check_lock is not None:
                check_lock()
            local_entries = local_map.get(meta['server_id']) if include_transcript else None
            local_entry = (
                select_best_local_voice_transcript(
                    local_entries,
                    current_cache_model=current_cache_model,
                    current_language=current_language,
                )
                if local_entries
                else None
            )
            _, duration_seconds = parse_voice_duration_seconds(
                meta['duration_ms'],
                fallback_seconds=local_entry['duration'] if local_entry else None,
            )

            lookup_names = [u for u in (meta['username'], meta['sender']) if u and u not in contacts_cache]
            if lookup_names and contact_db.exists():
                contacts_cache.update(_load_contact_rows(contact_db, lookup_names))
            conv_name = _pick_display_name(contacts_cache.get(meta['username']), meta['username'])
            sender_name = _pick_display_name(contacts_cache.get(meta['sender']), meta['sender']) if meta['sender'] else ''

            bundle_meta['seq'] = int(bundle_meta.get('seq', 0)) + 1
            seq = bundle_meta['seq']
            time_tag = (
                datetime.fromtimestamp(meta['create_time']).strftime('%Y%m%d_%H%M%S')
                if meta['create_time'] > 0 else 'unknown_time'
            )
            if privacy_mode:
                stem = safe_filename(f"{seq:03d}_{time_tag}_voice_{meta['server_id_str']}")
            else:
                conv_part = safe_filename(conv_name)[:40]
                stem = safe_filename(f"{seq:03d}_{time_tag}_{conv_part}_{meta['server_id_str']}")
            stem = stem[:140]

            audio_filename = f'{stem}.{ext}'
            (files_dir / audio_filename).write_bytes(audio_bytes)

            transcript_filename = None
            transcript_source = 'none'
            transcript_model = ''
            transcript_model_label = ''
            if include_transcript:
                txt_content, transcript_source = _format_voice_companion_txt(
                    meta=meta,
                    conversation_name=conv_name,
                    sender_name=sender_name,
                    duration_seconds=duration_seconds,
                    local_entry=local_entry,
                    native_text=meta['native_transcript'],
                    privacy_mode=bool(privacy_mode),
                )
                if txt_content:
                    transcript_filename = f'{stem}.txt'
                    (files_dir / transcript_filename).write_text(txt_content, encoding='utf-8')
                    transcripts_exported += 1
                    if local_entry and str(local_entry.get('text') or '').strip():
                        transcript_model = local_entry['model']
                        transcript_model_label = local_entry['model_label']
                    elif meta['native_transcript']:
                        transcript_model = 'wechat-native'
                        transcript_model_label = '微信原生转写'

            item_record = {
                'username': meta['username'],
                'anchor': meta['anchor'],
                'server_id': meta['server_id_str'],
                'status': 'exported',
                'audio_file': audio_filename,
                'transcript_file': transcript_filename,
                'transcript_source': transcript_source,
                'transcript_model': transcript_model,
                'transcript_model_label': transcript_model_label,
                'audio_bytes': len(audio_bytes),
                'sha256': hashlib.sha256(audio_bytes).hexdigest(),
                'error': '',
            }
            exported_count += 1
            batch_results.append(item_record)
            bundle_meta['entries'].append(item_record)
        except (HTTPException, VoiceTranscriptionError, ValueError, OSError, sqlite3.Error) as exc:
            if isinstance(exc, HTTPException) and exc.status_code == 423:
                _cleanup_new_bundle()
                raise
            failed_count += 1
            failed_record = {
                'username': source.username,
                'anchor': source.anchor,
                'server_id': meta['server_id_str'] if meta else '',
                'status': 'failed',
                'audio_file': None,
                'transcript_file': None,
                'transcript_source': 'none',
                'transcript_model': '',
                'transcript_model_label': '',
                'error': _extract_error_message(exc),
            }
            batch_results.append(failed_record)
            bundle_meta['entries'].append(failed_record)

    bundle_exported_total = sum(1 for entry in bundle_meta['entries'] if entry.get('status') == 'exported')
    (bundle_dir / 'bundle_meta.json').write_text(json.dumps(bundle_meta, ensure_ascii=False, indent=2), encoding='utf-8')
    if bundle_exported_total > 0:
        _rebuild_voice_export_zip(bundle_dir, zip_path, bundle_meta)

    if cancelled_triggered:
        batch_status = 'aborted'
    elif exported_count == len(items):
        batch_status = 'completed'
    elif exported_count > 0:
        batch_status = 'partial'
    else:
        batch_status = 'failed'

    return {
        'status': batch_status,
        'export_id': resolved_export_id,
        'account': account_dir.name,
        'format': fmt,
        'include_transcript': bool(include_transcript),
        'snapshotGeneration': current_generation,
        'total': len(items),
        'exported': exported_count,
        'failed': failed_count,
        'aborted': aborted_count,
        'transcripts_exported': transcripts_exported,
        'bundle_exported_total': bundle_exported_total,
        'archive_filename': bundle_meta['archive_filename'],
        'download_url': (
            f'/api/attachments/voice/export/{resolved_export_id}/download'
            if bundle_exported_total > 0 else None
        ),
        'items': batch_results,
    }


def resolve_voice_export_archive(account: str, export_id: str) -> tuple[Path, Path, str]:
    """Validate and resolve a generated voice export ZIP strictly within the account directory."""

    if not _VOICE_EXPORT_ID_RE.fullmatch(str(export_id or '')):
        raise HTTPException(422, '导出任务标识无效。')
    account_dir = _resolve_account_dir(account)
    exports_root = _voice_exports_root(account_dir.name).resolve()
    bundle_dir = (exports_root / export_id).resolve()
    zip_path = (exports_root / f'{export_id}.zip').resolve()
    if not bundle_dir.is_relative_to(exports_root) or not zip_path.is_relative_to(exports_root):
        raise HTTPException(422, '导出路径不属于当前账号。')
    meta_path = bundle_dir / 'bundle_meta.json'
    if not meta_path.is_file() or not zip_path.is_file():
        raise HTTPException(404, '语音导出文件不存在或已被清理。')
    try:
        meta = json.loads(meta_path.read_text(encoding='utf-8'))
    except (OSError, json.JSONDecodeError) as exc:
        raise HTTPException(500, f'语音导出的元数据损坏：{exc}') from exc
    if not isinstance(meta, dict) or meta.get('account') != account_dir.name:
        raise HTTPException(404, '语音导出文件不属于当前账号。')
    filename = safe_filename(str(meta.get('archive_filename') or f'voices_{export_id}.zip'))
    return account_dir, zip_path, filename
