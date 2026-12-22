import hashlib
import html
import json
import re
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone
from typing import Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field, model_validator, field_validator

from ..access_control import local_only
from ..application_accounts import application_account_name as account_name, application_account_work, list_application_accounts
from ..chat_accounts import list_chat_account_names
from ..chat_helpers import (
    _extract_xml_tag_text,
    _load_contact_rows,
    _pick_display_name,
    _quote_ident,
    _resolve_msg_table_name_by_map,
    _resource_lookup_chat_id,
)
from .chat import (
    _append_full_messages_from_rows,
    _iter_message_db_paths,
    _parse_message_anchor_local_id,
    _postprocess_full_messages,
    _resolve_account_dir,
    _resolve_msg_table_name,
    search_chat_messages,
)
from ..account_identity import resolve_account_username, resolve_message_self_rowid
from ..sqlite_diagnostics import open_sqlite_readonly
from ..ai.service import get_ai_service
from ..library_service import LibraryService, LibraryFileResponse, _validate_structured_source
from ..chat_minutes_docx import build_report_docx, validate_report_document
from ..account_workers import account_to_thread
from ..snapshot_registry import account_work, resolve_account_database_dir

router = APIRouter(prefix='/api/library', dependencies=[Depends(local_only)])


class Input(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)


class Name(Input):
    name: str = Field(min_length=1, max_length=200)

    @field_validator('name')
    @classmethod
    def nonblank(cls, value):
        if not value.strip():
            raise ValueError('名称不能为空')
        return value.strip()


class Criteria(Input):
    scope: Literal['conversation', 'global']
    username: str
    query: str
    retrieval_mode: Literal['keyword', 'hybrid']
    render_types: Literal['', 'text', 'image', 'emoji', 'video', 'voice', 'file', 'link', 'quote',
                          'chatHistory', 'transfer', 'redPacket', 'location', 'voip', 'system'] = 'text'
    sender: str = ''
    session_type: Literal['', 'group', 'single'] = ''
    start_time: int | None = Field(default=None, ge=0)
    end_time: int | None = Field(default=None, ge=0)
    relative_days: int | None = Field(default=None, ge=1, le=3650)

    @model_validator(mode='after')
    def valid_range(self):
        if self.scope == 'conversation' and not self.username.strip():
            raise ValueError('会话搜索必须指定会话')
        if self.start_time is not None and self.end_time is not None and self.start_time > self.end_time:
            raise ValueError('开始时间不能晚于结束时间')
        if self.relative_days is not None and (self.start_time is not None or self.end_time is not None):
            raise ValueError('滚动日期不能同时保存固定起止时间')
        if not self.query.strip() and (self.retrieval_mode != 'keyword' or not self.render_types):
            raise ValueError('请输入关键词，或在关键词模式下选择具体消息类型')
        return self


class Search(Name):
    criteria: Criteria


class DossierVersion(Name):
    expected_token: str = Field(pattern='^[0-9a-f]{64}$')
    arrangements: str = Field(default='', max_length=20000)
    conclusions: str = Field(default='', max_length=20000)


class SearchEdit(Input):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    criteria: Criteria | None = None

    @model_validator(mode='after')
    def valid_fields(self):
        for field in self.model_fields_set:
            if getattr(self, field) is None:
                raise ValueError('不能保存空值')
        if self.name is not None and not self.name.strip():
            raise ValueError('名称不能为空')
        return self


class OriginalChatSource(Input):
    username: str = Field(min_length=1)
    anchor: str = Field(min_length=1)
    server_id: str = ''


_NON_CHAT_SOURCE_FIELDS = (
    'title', 'url', 'local_id', 'article_index', 'biz_name', 'biz_type', 'item_kind',
    'favorite_id', 'server_id', 'favorite_type', 'type_label', 'original_chat',
)


class Source(Input):
    username: str = Field(min_length=1)
    anchor: str = Field(min_length=1)
    text: str | None = None
    sender: str | None = None
    create_time: int | None = None
    render_type: str | None = None
    source_kind: Literal['chat', 'favorite', 'biz'] | None = None
    title: str | None = None
    url: str | None = None
    local_id: int | None = None
    article_index: int | None = None
    biz_name: str | None = None
    biz_type: int | None = None
    item_kind: str | None = None
    favorite_id: str | None = None
    server_id: str | None = None
    favorite_type: int | None = None
    type_label: str | None = None
    original_chat: OriginalChatSource | None = None


class Item(Input):
    folder_id: str = Field(min_length=1)
    kind: Literal['message', 'report', 'attachment', 'extracted_text', 'favorite', 'biz']
    title: str = Field(default='', max_length=200)
    notes: str = ''
    tags: list[str] = Field(default_factory=list, max_length=100)
    source: Source | None = None
    run_id: str | None = None
    cache_token: str | None = Field(default=None, pattern='^[0-9a-f]{64}$')

    @model_validator(mode='after')
    def provenance(self):
        if self.kind in {'message', 'attachment', 'extracted_text'}:
            if self.source is None or self.run_id is not None:
                raise ValueError('消息资料必须提供来源')
            anchor_lc = self.source.anchor.lower()
            if (self.source.source_kind not in (None, 'chat')
                    or anchor_lc.startswith(('favorite:', 'biz:'))
                    or any(getattr(self.source, field) is not None for field in _NON_CHAT_SOURCE_FIELDS)):
                raise ValueError('聊天资料来源格式无效')
        elif self.kind == 'favorite':
            if self.source is None or self.run_id is not None:
                raise ValueError('收藏资料必须提供来源')
            if self.source.source_kind not in (None, 'favorite') or not self.source.anchor.lower().startswith('favorite:'):
                raise ValueError('收藏资料来源定位无效')
        elif self.kind == 'biz':
            if self.source is None or self.run_id is not None:
                raise ValueError('公众号资料必须提供来源')
            if self.source.source_kind not in (None, 'biz') or not self.source.anchor.lower().startswith('biz:'):
                raise ValueError('公众号资料来源定位无效')
        elif self.kind == 'report' and (not self.run_id or self.source is not None):
            raise ValueError('报告资料必须提供任务编号')
        if self.kind == 'extracted_text' and self.cache_token is None:
            raise ValueError('提取文字资料必须提供当前缓存版本')
        if self.kind != 'extracted_text' and self.cache_token is not None:
            raise ValueError('只有提取文字资料能提供缓存版本')
        return self


class ItemEdit(Input):
    folder_id: str | None = Field(default=None, min_length=1)
    title: str | None = Field(default=None, max_length=200)
    content: str | None = None
    notes: str | None = None
    tags: list[str] | None = Field(default=None, max_length=100)
    verified: bool | None = None

    @model_validator(mode='after')
    def nonnull(self):
        if any(getattr(self, key) is None for key in self.model_fields_set):
            raise ValueError('不能保存空值')
        return self


def service():
    return LibraryService(get_ai_service(), account_name)


@router.get('/accounts')
def accounts():
    return list_application_accounts()


def validate_message_source(account, source):
    return validated_message_location(_resolve_account_dir(account), source)


def validated_message_location(account_dir, source):
    stem, table, local_id = _parse_message_anchor_local_id(source.anchor)
    paths = [path for path in _iter_message_db_paths(account_dir) if path.stem == stem]
    if len(paths) != 1:
        raise HTTPException(404, '消息来源数据库不存在')
    with closing(sqlite3.connect(paths[0].resolve().as_uri() + '?mode=ro', uri=True)) as db:
        actual_table = _resolve_msg_table_name(db, source.username)
    if not table or not actual_table or table.casefold() != actual_table.casefold():
        raise HTTPException(422, '消息来源不属于指定会话')
    return paths[0], actual_table, local_id


@router.get('/folders')
def folders(account: str):
    return service().list('library_folder', account_name(account))


@router.post('/folders')
def create_folder(body: Name, account: str):
    return service().create('library_folder', account, body.model_dump())


@router.patch('/folders/{id}')
def edit_folder(id: str, body: Name, account: str):
    return service().update('library_folder', id, account, body.model_dump())


@router.delete('/folders/{id}')
def delete_folder(id: str, account: str):
    return service().delete('library_folder', id, account)


@router.get('/folders/{id}/dossier')
def dossier(id: str, account: str):
    return service().dossier(account_name(account), id)


class TopicSearch(Input):
    search_id: str | None = Field(min_length=1)


class TopicCheck(Input):
    search_id: str = Field(min_length=1)
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=20, ge=1, le=50)
    as_of: int | None = Field(default=None, ge=0)
    token: str | None = Field(default=None, pattern='^[0-9a-f]{64}$')
    selected: list[str] = Field(default_factory=list, max_length=50)


@router.put('/folders/{id}/search')
def bind_topic_search(id: str, body: TopicSearch, account: str):
    return service().update('library_folder', id, account, body.model_dump())


def _is_anti_revoke_hit(hit):
    return (
        hit.get('db') == 'anti_revoke'
        or hit.get('source') == 'anti_revoke'
        or str(hit.get('id') or '').startswith('anti_revoke:')
    )


def _resolve_conversation_names(owner: str, usernames: list[str]) -> dict[str, str]:
    targets = list(dict.fromkeys(u.strip() for u in usernames if isinstance(u, str) and u.strip()))
    if not targets or owner not in list_chat_account_names():
        return {}
    directory = _resolve_account_dir(owner)
    with account_work(directory):
        contact_db_path = resolve_account_database_dir(directory) / 'contact.db'
        if not contact_db_path.is_file():
            return {}
        rows = _load_contact_rows(contact_db_path, targets)
    return {username: _pick_display_name(rows.get(username), username) for username in targets}


def _load_original_messages_batch(account_dir, base_url: str, locators: list[Source]) -> dict[int, dict]:
    """Resolve and validate up to 50 topic-match locators batched by (db_stem, table_name)."""
    if not locators:
        return {}
    db_by_stem: dict[str, list] = {}
    for db_path in _iter_message_db_paths(account_dir):
        db_by_stem.setdefault(db_path.stem, []).append(db_path)

    grouped_by_stem: dict[str, list[tuple[int, Source, str, int]]] = {}
    for idx, locator in enumerate(locators):
        stem, table_in, local_id = _parse_message_anchor_local_id(locator.anchor)
        paths = db_by_stem.get(stem, [])
        if len(paths) != 1:
            raise HTTPException(404, '消息来源数据库不存在')
        grouped_by_stem.setdefault(stem, []).append((idx, locator, table_in, local_id))

    database_dir = resolve_account_database_dir(account_dir)
    contact_db_path = database_dir / 'contact.db'
    head_image_db_path = database_dir / 'head_image.db'
    message_resource_db_path = database_dir / 'message_resource.db'
    self_username = resolve_account_username(account_dir)

    resource_conn: sqlite3.Connection | None = None
    resource_chat_ids: dict[str, int | None] = {}
    try:
        if message_resource_db_path.exists():
            try:
                resource_conn = open_sqlite_readonly(message_resource_db_path)
                resource_conn.row_factory = sqlite3.Row
            except Exception:
                if resource_conn is not None:
                    resource_conn.close()
                resource_conn = None

        results: dict[int, dict] = {}
        for stem, entries in grouped_by_stem.items():
            db_path = db_by_stem[stem][0]
            with closing(open_sqlite_readonly(db_path)) as conn:
                conn.row_factory = sqlite3.Row
                trows = conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
                lower_to_actual = {str(r[0]).lower(): str(r[0]) for r in trows if r and r[0]}

                # Validate every locator belongs to the resolved table for its username in this shard.
                actual_by_user: dict[str, str | None] = {}
                grouped_by_table: dict[tuple[str, str], list[tuple[int, Source, int]]] = {}
                for idx, locator, table_in, local_id in entries:
                    if locator.username not in actual_by_user:
                        actual_by_user[locator.username] = _resolve_msg_table_name_by_map(lower_to_actual, locator.username)
                    actual_table = actual_by_user[locator.username]
                    if not table_in or not actual_table or table_in.casefold() != actual_table.casefold():
                        raise HTTPException(422, '消息来源不属于指定会话')
                    grouped_by_table.setdefault((actual_table, locator.username), []).append((idx, locator, local_id))

                my_rowid, matched_self = resolve_message_self_rowid(conn, account_dir)
                db_self_username = matched_self or self_username

                for (actual_table, username), table_entries in grouped_by_table.items():
                    quoted_table = _quote_ident(actual_table)
                    cols = conn.execute(f'PRAGMA table_info({quoted_table})').fetchall()
                    col_names = {str(c[1] or '').strip().lower() for c in cols}
                    packed_select = 'm.packed_info_data AS packed_info_data, ' if 'packed_info_data' in col_names else 'NULL AS packed_info_data, '
                    source_select = 'm.source AS msg_source, ' if 'source' in col_names else 'NULL AS msg_source, '

                    unique_ids = list(dict.fromkeys(lid for _, _, lid in table_entries))
                    fetched_rows: list[sqlite3.Row] = []
                    conn.text_factory = bytes
                    for chunk_start in range(0, len(unique_ids), 500):
                        id_chunk = unique_ids[chunk_start:chunk_start + 500]
                        placeholders = ','.join('?' for _ in id_chunk)
                        sql_with_join = (
                            'SELECT m.local_id, m.server_id, m.local_type, m.sort_seq, m.real_sender_id, m.create_time, '
                            'm.message_content, m.compress_content, '
                            + packed_select
                            + source_select
                            + 'n.user_name AS sender_username '
                            f'FROM {quoted_table} m '
                            'LEFT JOIN Name2Id n ON m.real_sender_id = n.rowid '
                            f'WHERE m.local_id IN ({placeholders})'
                        )
                        sql_no_join = (
                            'SELECT m.local_id, m.server_id, m.local_type, m.sort_seq, m.real_sender_id, m.create_time, '
                            'm.message_content, m.compress_content, '
                            + packed_select
                            + source_select
                            + "'' AS sender_username "
                            f'FROM {quoted_table} m '
                            f'WHERE m.local_id IN ({placeholders})'
                        )
                        try:
                            fetched_rows.extend(conn.execute(sql_with_join, id_chunk).fetchall())
                        except sqlite3.OperationalError:
                            fetched_rows.extend(conn.execute(sql_no_join, id_chunk).fetchall())

                    rows_by_id = {int(r['local_id'] or 0): r for r in fetched_rows}
                    missing = [lid for lid in unique_ids if lid not in rows_by_id]
                    if missing:
                        raise HTTPException(404, 'Anchor message not found.')

                    if resource_conn is not None and username not in resource_chat_ids:
                        try:
                            resource_chat_ids[username] = _resource_lookup_chat_id(resource_conn, username)
                        except Exception:
                            resource_chat_ids[username] = None

                    merged: list[dict] = []
                    sender_usernames: list[str] = []
                    quote_usernames: list[str] = []
                    pat_usernames: set[str] = set()
                    _append_full_messages_from_rows(
                        merged=merged,
                        sender_usernames=sender_usernames,
                        quote_usernames=quote_usernames,
                        pat_usernames=pat_usernames,
                        rows=[rows_by_id[lid] for lid in unique_ids],
                        db_path=db_path,
                        table_name=actual_table,
                        username=username,
                        account_dir=account_dir,
                        is_group=bool(username.endswith('@chatroom')),
                        my_rowid=my_rowid,
                        resource_conn=resource_conn,
                        resource_chat_id=resource_chat_ids.get(username),
                        self_username=db_self_username,
                    )

                    sender_win = [str(m.get('senderUsername') or '').strip() for m in merged if str(m.get('senderUsername') or '').strip()]
                    quote_win = [str(m.get('quoteUsername') or '').strip() for m in merged if str(m.get('quoteUsername') or '').strip()]
                    pat_win: set[str] = set()
                    for m in merged:
                        if int(m.get('type') or 0) != 266287972401:
                            continue
                        raw = str(m.get('_rawText') or '')
                        if not raw:
                            continue
                        template = _extract_xml_tag_text(raw, 'template')
                        if template:
                            pat_win.update(mm.group(1) for mm in re.finditer(r'\$\{([^}]+)\}', template) if mm.group(1))

                    _postprocess_full_messages(
                        merged=merged,
                        sender_usernames=sender_win,
                        quote_usernames=quote_win,
                        pat_usernames=pat_win,
                        account_dir=account_dir,
                        username=username,
                        base_url=base_url,
                        contact_db_path=contact_db_path,
                        head_image_db_path=head_image_db_path,
                    )

                    msg_by_local_id = {int(m.get('localId') or 0): m for m in merged}
                    for idx, locator, lid in table_entries:
                        msg = msg_by_local_id.get(lid)
                        if msg is None or str(msg.get('id') or '').casefold() != locator.anchor.casefold():
                            raise HTTPException(422, '消息来源与原始记录不一致')
                        results[idx] = msg
        return results
    finally:
        if resource_conn is not None:
            resource_conn.close()


@router.post('/folders/{id}/matches')
async def topic_matches(id: str, body: TopicCheck, request: Request, account: str):
    from ..snapshot_registry import snapshot_generation

    svc, owner = service(), account_name(account)
    if (body.offset or body.selected) and (body.token is None or body.as_of is None):
        raise HTTPException(422, '请先检查新匹配，确定本轮搜索范围。')
    with svc.store.connection() as db:
        folder = svc.get(db, 'library_folder', id, owner)
        if folder.get('search_id') != body.search_id:
            raise HTTPException(409, '资料夹关联的搜索已变化，请刷新。')
        search = svc.get(db, 'library_search', body.search_id, owner)
    criteria = Criteria.model_validate(search['criteria'])
    if criteria.retrieval_mode != 'keyword':
        raise HTTPException(422, '请选择已保存的关键词搜索。')
    start, end = criteria.start_time, criteria.end_time
    as_of = body.as_of if body.as_of is not None else int(datetime.now(timezone.utc).timestamp())
    if criteria.relative_days is not None:
        start, end = max(0, as_of - criteria.relative_days * 86400), as_of
    directory = _resolve_account_dir(owner)
    with account_work(directory):
        result = await search_chat_messages(request, account=owner, q=criteria.query,
            username=criteria.username if criteria.scope == 'conversation' else None,
            session_type=criteria.session_type if criteria.scope == 'global' else None,
            sender=criteria.sender, render_types=criteria.render_types, start_time=start, end_time=end,
            source='decrypted', limit=body.limit, offset=body.offset, retrieval_mode='keyword')
        if result['status'] != 'success':
            raise HTTPException(409 if result['status'] == 'index_building' else 503, result['message'])
        if result['account'] != owner:
            raise HTTPException(409, '搜索返回的账号不一致。')
        index = result['index']
        build_id = index['meta'].get('build_id')
        if not build_id:
            raise HTTPException(409, '缺少索引版本，请重建消息索引。')
        stamp = [owner, id, search, snapshot_generation(directory), build_id, as_of, start, end]
        token = hashlib.sha256(json.dumps(stamp, sort_keys=True).encode()).hexdigest()
        if body.token is not None and token != body.token:
            raise HTTPException(409, '搜索条件、资料快照或索引已变化，请重新检查。')
        normal_hits = []
        locators: list[Source] = []
        excluded = 0
        for hit in result['hits']:
            if _is_anti_revoke_hit(hit):
                excluded += 1
                continue
            normal_hits.append(hit)
            locators.append(Source(username=hit['username'], anchor=hit['id']))

        base_url = str(request.base_url).rstrip('/')
        messages_by_idx = await account_to_thread(
            directory, _load_original_messages_batch, directory, base_url, locators,
        )
        sources = {}
        display_by_signature = {}
        for idx, (hit, locator) in enumerate(zip(normal_hits, locators)):
            message = messages_by_idx[idx]
            source = _message_source(locator, message)
            signature = hashlib.sha256(json.dumps(source, sort_keys=True).encode()).hexdigest()
            sources[signature] = source
            display_by_signature[signature] = {
                'conversation_name': str(hit.get('conversationName') or '').strip() or hit['username'],
                'sender_name': str(hit.get('senderDisplayName') or '').strip(),
            }
        scanned = result['total'] - body.offset - int(result['hasMore']) - excluded
        if not set(body.selected) <= sources.keys() or len(set(body.selected)) != len(body.selected):
            raise HTTPException(409, '所选消息已变化或不属于本页，请重新检查。')
        remaining = await account_to_thread(directory, svc.compare_topic, owner, id, search, sources, body.selected)
        candidates = []
        for item in remaining:
            meta = display_by_signature.get(item['signature'])
            if meta:
                enriched_item = {**item, 'conversation_name': meta['conversation_name']}
                if meta['sender_name']:
                    enriched_item['sender_name'] = meta['sender_name']
                candidates.append(enriched_item)
            else:
                candidates.append(item)
        payload = dict(account=owner, folder_id=id, search_id=body.search_id, start=start, end=end, token=token,
                       as_of=as_of, offset=body.offset, scanned=scanned, has_more=result['hasMore'],
                       complete=index['upToDate'] and scanned == len(sources), candidates=candidates)
        if criteria.scope == 'conversation' and criteria.username:
            conv_name = next(
                (
                    str(hit.get('conversationName') or '').strip()
                    for hit in result['hits']
                    if hit.get('username') == criteria.username and str(hit.get('conversationName') or '').strip()
                ),
                '',
            )
            if not conv_name:
                contact_db_path = resolve_account_database_dir(directory) / 'contact.db'
                if contact_db_path.is_file():
                    rows = _load_contact_rows(contact_db_path, [criteria.username])
                    conv_name = _pick_display_name(rows.get(criteria.username), criteria.username)
            payload['conversation_name'] = conv_name or criteria.username
        return payload


@router.post('/folders/{id}/versions')
def save_version(id: str, body: DossierVersion, account: str):
    return service().save_version(account, id, body.model_dump())


@router.get('/folders/{id}/versions/{version_id}')
def get_version(id: str, version_id: str, account: str):
    return service().version(account_name(account), id, version_id)


@router.get('/folders/{id}/versions/{version_id}/attachments/{item_id}')
def version_attachment(id: str, version_id: str, item_id: str, account: str, download: bool = True):
    owner = account_name(account)
    with application_account_work(owner) as account_dir:
        svc = service()
        with svc.store.connection() as db:
            item = svc.version_attachment(db, owner, id, version_id, item_id)
            return attachment_response(svc, item, account_dir, download)


@router.get('/searches')
def searches(account: str):
    owner = account_name(account)
    entries = service().list('library_search', owner)
    usernames = [
        str(entry['criteria'].get('username') or '').strip()
        for entry in entries
        if isinstance(entry.get('criteria'), dict)
        and entry['criteria'].get('scope') == 'conversation'
        and str(entry['criteria'].get('username') or '').strip()
    ]
    names = _resolve_conversation_names(owner, usernames)
    if not names:
        return entries
    enriched = []
    for entry in entries:
        criteria = entry.get('criteria')
        if isinstance(criteria, dict) and criteria.get('scope') == 'conversation':
            username = str(criteria.get('username') or '').strip()
            if username in names:
                entry = {**entry, 'conversation_name': names[username]}
        enriched.append(entry)
    return enriched


@router.post('/searches')
def create_search(body: Search, account: str):
    return service().create('library_search', account, body.model_dump())


@router.patch('/searches/{id}')
def edit_search(id: str, body: SearchEdit, account: str):
    return service().update('library_search', id, account, body.model_dump(exclude_unset=True))


@router.delete('/searches/{id}')
def delete_search(id: str, account: str):
    return service().delete('library_search', id, account)


@router.get('/items')
def items(account: str, folder_id: str | None = None):
    return service().list('library_item', account_name(account), folder_id)


@router.get('/items/{id}')
def get_item(id: str, account: str):
    svc = service()
    with svc.store.connection() as db:
        return svc.get(db, 'library_item', id, account_name(account))


def _message_source(requested, message):
    source = {'username': requested.username, 'anchor': message['id'], 'text': message['content'],
              'sender': message['senderUsername'], 'create_time': message['createTime'], 'render_type': message['renderType']}
    dumped = requested.model_dump()
    if dumped.get('source_kind') not in (None, 'chat') or any(dumped.get(k) is not None for k in _NON_CHAT_SOURCE_FIELDS):
        raise HTTPException(422, '聊天消息来源字段无效')
    if any(value is not None and value != source[key] for key, value in dumped.items()
           if key not in ('anchor', 'username', 'source_kind') and key not in _NON_CHAT_SOURCE_FIELDS):
        raise HTTPException(422, '消息内容或身份与原始记录不一致')
    return source


def resolve_favorite_provenance(account_dir, account: str, source: Source, *, mismatch_status: int = 409) -> dict:
    from .favorites import resolve_favorite_source

    expected = {
        key: value
        for key, value in source.model_dump().items()
        if value is not None and key not in ('anchor', 'username')
    }
    result = resolve_favorite_source(
        account_dir,
        account,
        source.username,
        source.anchor,
        expected=expected or None,
        mismatch_status=mismatch_status,
    )
    try:
        _validate_structured_source('favorite', result, result.get('anchor', ''))
    except ValueError as exc:
        raise HTTPException(500, str(exc)) from exc
    return result


def resolve_biz_provenance(account_dir, source: Source, *, mismatch_status: int = 409) -> dict:
    from . import biz as biz_router

    resolver = getattr(biz_router, 'resolve_biz_source', None)
    if not callable(resolver):
        raise HTTPException(501, '当前版本未启用公众号来源核验能力。')
    expected = {
        key: value
        for key, value in source.model_dump().items()
        if value is not None and key not in ('anchor', 'username')
    }
    result = resolver(account_dir, source.username, source.anchor, expected=expected or None)
    if not isinstance(result, dict):
        raise HTTPException(500, '公众号来源核验返回无效结果。')
    try:
        _validate_structured_source('biz', result, result.get('anchor', ''))
    except ValueError as exc:
        raise HTTPException(500, str(exc)) from exc
    if result['username'] != source.username or result['anchor'].casefold() != source.anchor.casefold():
        raise HTTPException(422, '公众号来源与请求不一致')
    if expected:
        for key, value in expected.items():
            if result.get(key) != value:
                raise HTTPException(mismatch_status, '原公众号内容已变化，请重新查看后确认。')
    return result


def _attachment_fields(body, source, message, resolved):
    return {'folder_id': body.folder_id, 'kind': 'attachment', 'title': body.title or resolved['name'],
            'content': message['content'], 'notes': body.notes, 'tags': body.tags, 'verified': False,
            'user_edited': False, 'source': source, 'report': None}


class ArchiveRequest(Input):
    folder_id: str = Field(min_length=1)
    source: Source
    snapshot_generation: str = Field(min_length=1)
    action: Literal['check', 'copy']


def _check_readable(path):
    with path.open('rb') as fp:
        fp.read(1)


@router.post('/attachment-archive')
async def archive_attachment(body: ArchiveRequest, account: str, request: Request):
    from ..attachment_service import authoritative_message, resolve_attachment
    from ..snapshot_registry import snapshot_generation
    from .chat_media import MediaSourceUnavailable

    owner = account_name(account)
    directory = _resolve_account_dir(owner)
    svc = service()
    src = body.source
    result = dict(account=owner, username=src.username, anchor=src.anchor, folder_id=body.folder_id)

    def saved(item):
        media = item['attachment']
        # Existing library copies predate explicit image variants.
        return dict(result, state='saved', item_id=item['id'], image_variant=media.get('image_variant', 'unknown'),
                    message=media['preservation_note'])

    with account_work(directory):
        if snapshot_generation(directory) != body.snapshot_generation:
            raise HTTPException(409, '资料快照已更换，请重新查询附件。')
        existing = await account_to_thread(directory, svc.archived_attachment, owner, body.folder_id, src.model_dump())
        if existing:
            return saved(existing)
        stage = 'source'
        try:
            message = await authoritative_message(request, owner, src)
            source = _message_source(src, message)
            stage = 'resolve'
            resolved = await resolve_attachment(request, owner, src.username, message)
            if resolved['path'] is not None:
                await account_to_thread(directory, _check_readable, resolved['path'])
            if body.action == 'check':
                return dict(result, state='located', image_variant=resolved['image_variant'])
            stage = 'write'
            item = Item(kind='attachment', folder_id=body.folder_id, source=src)
            fields = _attachment_fields(item, source, message, resolved)
            return saved(await account_to_thread(directory, svc.create_attachment, owner, fields, resolved, once=True))
        except MediaSourceUnavailable:
            return dict(result, state='unavailable', message='当前账号的附件来源目录不可用。')
        except HTTPException as exc:
            if stage == 'write' or exc.status_code >= 500:
                raise
            state = 'missing' if stage == 'resolve' and exc.status_code == 404 else 'unavailable'
            return dict(result, state=state, message=exc.detail)
        except OSError as exc:
            if stage == 'write':
                raise HTTPException(500, '保存附件副本失败，请检查磁盘和文件权限。') from exc
            if stage == 'source':
                return dict(result, state='unavailable', message='无法读取原消息。')
            if isinstance(exc, FileNotFoundError):
                return dict(result, state='missing', message='未找到本地附件。')
            return dict(result, state='unreadable', message=f'附件读取失败（系统错误 {exc.errno}）。')


_DOCX_MEDIA_TYPE = 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'
_ITEM_KIND_LABELS = {
    'report': 'AI 报告',
    'message': '聊天原文',
    'attachment': '附件副本',
    'extracted_text': '识别/提取文字',
    'favorite': '微信收藏',
    'biz': '公众号 / 服务号',
}
_COVERAGE_STATE_LABELS = {
    'complete': '范围已处理完成',
    'partial': '仅覆盖部分范围',
    'not_applicable': '不适用完整覆盖',
    'unknown': '覆盖情况未知',
}
_GROUPED_CITATION_RE = re.compile(
    r'\[\[\s*(?:source\s*:\s*)?[a-f0-9]{24}\s*(?:\]\s*[,，]\s*\[\s*(?:source\s*:\s*)?[a-f0-9]{24}\s*)+\]\]',
    re.I,
)
_INLINE_CITATION_RE = re.compile(
    r'\[\[(?:(person|image|source):)?([a-f0-9]{24})\]\]'
    r'|\(\s*source\s*:\s*([a-f0-9]{24})\s*\)'
    r'|（\s*source\s*[:：]\s*([a-f0-9]{24})\s*）'
    r'|\[source\s*:\s*([a-f0-9]{24})\]',
    re.I,
)


def _extract_report_from_run(svc, owner: str, run_id: str, *, action: str = '保存'):
    run = svc.store.get('agent_run', run_id)
    if run is None or run['account'] != owner:
        raise HTTPException(404, '分析任务不存在')
    if run['status'] != 'completed' or not run.get('answer'):
        raise HTTPException(409, f'只能{action}已完成且有回答的分析任务')
    from ..ai.agent_service import get_agent_service

    agent = get_agent_service()
    public = agent.public_run(run_id, owner)
    cited_ids = [
        citation['source']
        for citation in public.get('citations', [])
        if isinstance(citation, dict) and citation.get('source')
    ]
    # Public citations are UI excerpts. Copy complete authority records while
    # the source workspace still exists, so deleting its thread loses no evidence.
    originals = agent.workspace.evidence(run_id).get_many(cited_ids) if cited_ids else {}
    if set(originals) != set(cited_ids):
        raise HTTPException(409, '分析报告的原始引用证据缺失')
    content = run['answer']
    metadata_fields = (
        'id', 'version', 'created', 'started_at', 'finished_at', 'query_scope', 'query_filters', 'time_range',
        'timezone_offset', 'read_count', 'coverage_state', 'coverage_warnings', 'source_count', 'references', 'citations',
        'library_scope', 'topic_coverage', 'public_references',
    )
    report = {key: public[key] for key in metadata_fields if key in public}
    report['answer'] = content
    evidence_keys = (
        'source', 'username', 'name', 'sender', 'sender_id', 'time', 'text', 'anchor', 'kind', 'media',
        'library_scope', 'library_item_id', 'material_kind', 'component', 'title', 'verified', 'coverage', 'original_source', 'extraction',
    )
    report['evidence'] = [{key: original[key] for key in evidence_keys if key in original} for original in originals.values()]
    report['model_metadata'] = {
        role: {key: run[role][key] for key in ('name', 'provider', 'model', 'model_id') if key in run[role]}
        for role in ('profile', 'vision') if role in run and isinstance(run[role], dict)
    }
    return run, content, report


def _default_run_title(svc, owner: str, run: dict, content: str) -> str:
    digest = str(run.get('input_digest') or '').strip()
    if digest:
        clean_digest = re.sub(r'\s+', ' ', digest)[:80].strip()
        if clean_digest:
            return clean_digest
    thread_id = run.get('thread_id')
    if thread_id:
        thread = svc.store.get('agent_thread', thread_id)
        if isinstance(thread, dict) and thread.get('account') == owner:
            title = str(thread.get('title') or '').strip()
            if title and title not in {'新的对话', '新对话'}:
                return title[:80]
    plain = re.sub(r'\[\[[^\]]+\]\]', '', content).strip()
    first_line = plain.splitlines()[0].strip() if plain else ''
    return first_line[:80] or 'AI 分析回答'


def _format_export_timestamp(value, timezone_offset=None) -> str:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if isinstance(timezone_offset, (int, float)) and not isinstance(timezone_offset, bool):
            tz = timezone(timedelta(seconds=int(timezone_offset)))
            return datetime.fromtimestamp(value, tz).strftime('%Y-%m-%d %H:%M:%S')
        return datetime.fromtimestamp(value, timezone.utc).strftime('%Y-%m-%d %H:%M:%S (UTC)')
    if isinstance(value, str):
        return value.strip()
    return ''


def _collect_export_usernames(item: dict) -> list[str]:
    usernames: list[str] = []
    source = item.get('source')
    if isinstance(source, dict):
        username = str(source.get('username') or '').strip()
        if username and not username.lower().startswith(('favorite:', 'biz:')):
            usernames.append(username)
        original_chat = source.get('original_chat')
        if isinstance(original_chat, dict) and original_chat.get('username'):
            usernames.append(str(original_chat['username']))
    report = item.get('report')
    if isinstance(report, dict):
        for chat in report.get('query_scope') or []:
            if isinstance(chat, str) and chat.strip():
                usernames.append(chat.strip())
            elif isinstance(chat, dict) and chat.get('username') and not chat.get('name'):
                usernames.append(str(chat['username']))
        for collection in (report.get('citations') or [], report.get('evidence') or []):
            for entry in collection:
                if isinstance(entry, dict) and entry.get('username') and not entry.get('name'):
                    usernames.append(str(entry['username']))
    return usernames


def _readable_report_text(text: str, report: dict | None, conv_names: dict[str, str] | None = None) -> str:
    if not isinstance(text, str) or report is None:
        return str(text or '')
    names_map = conv_names or {}
    citations_list = [c for c in (report.get('citations') or []) if isinstance(c, dict) and c.get('source')]
    citations = {str(c['source']).lower(): c for c in citations_list}
    numbers = {source_id: index for index, source_id in enumerate(citations, 1)}
    refs_raw = report.get('references', [])
    refs = list(refs_raw.values()) if isinstance(refs_raw, dict) else list(refs_raw or [])
    references = {str(r['id']).lower(): r for r in refs if isinstance(r, dict) and r.get('id')}

    def normalize_group(match):
        ids = [m.lower() for m in re.findall(r'[a-f0-9]{24}', match.group(0), flags=re.I)]
        if ids and all(cid in citations for cid in ids):
            return ' '.join(f'[[{cid}]]' for cid in ids)
        return match.group(0)

    normalized = _GROUPED_CITATION_RE.sub(normalize_group, text)

    def replace(match):
        kind = (match.group(1) or 'source').lower()
        ref_id = (match.group(2) or match.group(3) or match.group(4) or match.group(5) or '').lower()
        if kind in ('person', 'image'):
            ref = references.get(ref_id)
            if ref is None:
                return f'〔来源待核实：{ref_id}〕'
            return str(ref.get('name') or ref.get('label') or ref_id)
        citation = citations.get(ref_id)
        if citation is None:
            return f'〔来源待核实：{ref_id}〕'
        conv_label = str(citation.get('name') or names_map.get(str(citation.get('username') or ''), '') or citation.get('username') or '').strip()
        sender = str(citation.get('sender') or '').strip()
        parts = [str(numbers[ref_id])]
        if conv_label:
            parts.append(conv_label)
        if sender:
            parts.append(sender)
        return '〔' + ' · '.join(parts) + '〕'

    return _INLINE_CITATION_RE.sub(replace, normalized)


def _format_report_scope(report: dict, conv_names: dict[str, str]) -> str:
    library_scope = report.get('library_scope')
    if isinstance(library_scope, dict) and library_scope:
        folder_name = str(library_scope.get('folder_name') or '').strip()
        version_number = library_scope.get('version_number')
        version_name = str(library_scope.get('version_name') or '').strip()
        pieces = []
        if folder_name:
            pieces.append(folder_name)
        if version_number is not None:
            pieces.append(f'第 {version_number} 版')
        if version_name:
            pieces.append(version_name)
        if pieces:
            return '专题版本：' + ' · '.join(pieces)
    chats = report.get('query_scope') or []
    if isinstance(chats, list) and chats:
        labels = []
        for chat in chats:
            if isinstance(chat, str):
                labels.append(conv_names.get(chat, chat))
            elif isinstance(chat, dict):
                username = str(chat.get('username') or '')
                labels.append(str(chat.get('name') or conv_names.get(username, username) or ''))
        labels = [label for label in labels if label]
        if labels:
            return f"{len(labels)} 个聊天：{'、'.join(labels)}"
    return '未记录查询聊天范围'


def _format_report_time_range(report: dict) -> str:
    interval = report.get('time_range')
    if isinstance(interval, dict) and interval.get('start') is not None and interval.get('end') is not None:
        tz_offset = report.get('timezone_offset')
        start_raw, end_raw = interval['start'], interval['end']
        end_adj = (
            max(start_raw, end_raw - 1)
            if isinstance(start_raw, (int, float)) and isinstance(end_raw, (int, float))
            and not isinstance(start_raw, bool) and not isinstance(end_raw, bool)
            else end_raw
        )
        return f"{_format_export_timestamp(start_raw, tz_offset)} 至 {_format_export_timestamp(end_adj, tz_offset)}"
    return '未限定时间或未记录时间范围'


def _build_export_document(item: dict, *, saved: bool = True) -> dict:
    owner = str(item.get('account') or '')
    conv_names = _resolve_conversation_names(owner, _collect_export_usernames(item)) if owner else {}
    report = item.get('report')
    kind = str(item.get('kind') or 'report')
    kind_label = 'AI 助手回答' if (not saved and report is not None) else _ITEM_KIND_LABELS.get(kind, '资料')
    title = str(item.get('title') or '').strip() or kind_label

    subtitle_parts = [kind_label]
    if owner:
        subtitle_parts.append(f'账号：{owner}')
    if saved:
        subtitle_parts.append('已人工核验' if item.get('verified') else '待人工核验')
    else:
        subtitle_parts.append('未保存到资料夹（直接导出）')
    subtitle = ' · '.join(subtitle_parts)

    edit_notice = ''
    if report is not None:
        if saved:
            if item.get('user_edited'):
                edit_notice = '正文编辑标识：当前正文已由人工编辑，原始 AI 分析回答保留在下方「原始分析回答」章节。'
            else:
                edit_notice = '正文编辑标识：当前正文未人工编辑，与原始 AI 分析回答一致。'
        else:
            edit_notice = '正文编辑标识：未保存的 AI 助手原始回答（未人工编辑）。'

    warnings: list[str] = []
    seen_warnings: set[str] = set()

    def add_warning(text: str) -> None:
        clean = str(text or '').strip()
        if clean and clean not in seen_warnings:
            seen_warnings.add(clean)
            warnings.append(clean)

    metadata: list[dict] = [{'label': '资料类型', 'value': kind_label}]
    if saved:
        metadata.append({'label': '核验状态', 'value': '已人工核验' if item.get('verified') else '待人工核验'})
    if report is not None:
        metadata.append({
            'label': '正文编辑状态',
            'value': '已人工编辑（原始分析回答保留）' if item.get('user_edited') else '未人工编辑（与原始回答一致）',
        })
        if report.get('id'):
            metadata.append({'label': '原始任务', 'value': str(report['id'])})
        metadata.append({'label': '查询范围', 'value': _format_report_scope(report, conv_names)})
        metadata.append({'label': '时间范围', 'value': _format_report_time_range(report)})
        if report.get('query_filters'):
            qf = report['query_filters']
            metadata.append({
                'label': '检索条件',
                'value': json.dumps(qf, ensure_ascii=False) if isinstance(qf, (dict, list)) else str(qf),
            })
        coverage_label = _COVERAGE_STATE_LABELS.get(report.get('coverage_state'), '未记录覆盖情况')
        read_count = report.get('read_count')
        if isinstance(read_count, int) and not isinstance(read_count, bool):
            coverage_label = f'{coverage_label} · 已读取 {read_count} 条'
        metadata.append({'label': '覆盖状态', 'value': coverage_label})
        if report.get('source_count') is not None:
            metadata.append({'label': '来源数量', 'value': str(report['source_count'])})
        for role, model in (report.get('model_metadata') or {}).items():
            if isinstance(model, dict) and model:
                metadata.append({
                    'label': f'分析模型（{role}）',
                    'value': ' · '.join(str(v) for v in model.values() if v not in (None, '')),
                })
        tz_offset = report.get('timezone_offset')
        for key, label in (('created', '创建时间'), ('finished_at', '完成时间')):
            if report.get(key) is not None:
                formatted = _format_export_timestamp(report[key], tz_offset)
                if formatted:
                    metadata.append({'label': label, 'value': formatted})
        for warning in report.get('coverage_warnings') or []:
            add_warning(str(warning))
        if report.get('coverage_state') == 'partial' and not warnings:
            add_warning('当前分析仅覆盖部分范围，请结合原消息核对完整上下文。')
        topic_cov = report.get('topic_coverage')
        if isinstance(topic_cov, dict) and topic_cov.get('warning'):
            add_warning(str(topic_cov['warning']))

    sections: list[dict] = [
        {'title': '正文内容', 'body': _readable_report_text(str(item.get('content') or ''), report, conv_names)},
    ]
    if saved and str(item.get('notes') or '').strip():
        sections.append({'title': '笔记', 'body': str(item['notes'])})
    if saved and item.get('tags'):
        sections.append({'title': '标签', 'body': ', '.join(str(t) for t in item['tags'] if str(t).strip())})

    if kind == 'attachment' and isinstance(item.get('attachment'), dict):
        attachment = item['attachment']
        preservation = str(attachment.get('preservation_note') or '').strip()
        if preservation:
            add_warning(preservation)
        att_lines = [
            f"文件名：{attachment.get('name', '')}",
            f"大小：{attachment.get('size', '')} 字节",
            f"SHA-256：{attachment.get('sha256', '')}",
        ]
        if preservation:
            att_lines.append(preservation)
        att_lines.append('附件实体请在资料夹中单独下载；本文档未嵌入文件。')
        sections.append({'title': '附件副本', 'body': '\n'.join(att_lines)})

    if kind == 'extracted_text' and isinstance(item.get('extraction'), dict):
        extraction = item['extraction']
        is_ocr = extraction.get('extraction_method') == 'local_ocr'
        ext_lines = [
            f"提取方式：{'本地 OCR' if is_ocr else '本地文档正文提取'}",
            f"缓存时间：{_format_export_timestamp(extraction.get('updated'))}",
            f"输入文件 SHA-256：{extraction.get('file_hash', '')}",
            f"缓存版本：{extraction.get('version', '')}",
            f"结果标识：{extraction.get('cache_token', '')}",
            '保存的是完整提取文字副本，未包含附件实体。',
        ]
        if is_ocr:
            ext_lines.append(f"OCR 引擎：{extraction.get('ocr_engine', '')}")
            ext_lines.append(f"识别页 / 图片数：{extraction.get('ocr_units', '')}")
            add_warning('OCR 文字可能有误，请核对原图；图片来源可能是缩略图。')
        sections.append({'title': '本地提取来源', 'body': '\n'.join(ext_lines)})

    if kind == 'favorite' and isinstance(item.get('source'), dict):
        source = item['source']
        fav_lines = [
            f"收藏编号：{source.get('favorite_id', '')}",
            f"收藏类型：{source.get('type_label', '') or '微信收藏'}",
            f"来源发送者：{source.get('sender', '')}",
            f"收藏时间：{_format_export_timestamp(source.get('create_time'))}",
        ]
        if source.get('url'):
            fav_lines.append(f"外部链接：{source['url']}")
        original_chat = source.get('original_chat')
        if isinstance(original_chat, dict) and original_chat.get('username') and original_chat.get('anchor'):
            oc_name = conv_names.get(str(original_chat['username']), str(original_chat['username']))
            fav_lines.append(f"原始聊天消息：{oc_name} · {original_chat['anchor']}")
        metadata.append({'label': '收藏编号', 'value': str(source.get('favorite_id', ''))})
        if source.get('type_label'):
            metadata.append({'label': '收藏类型', 'value': str(source['type_label'])})
        if source.get('url'):
            metadata.append({'label': '外部链接', 'value': str(source['url'])})
        sections.append({'title': '微信收藏来源', 'body': '\n'.join(fav_lines)})

    if kind == 'biz' and isinstance(item.get('source'), dict):
        source = item['source']
        biz_name = str(source.get('biz_name') or source.get('sender') or source.get('username') or '').strip()
        biz_lines = [
            f"公众号 / 服务号：{biz_name}",
            f"账号标识：{source.get('username', '')}",
            f"发布时间：{_format_export_timestamp(source.get('create_time'))}",
            f"定位：{source.get('anchor', '')}",
        ]
        if source.get('url'):
            biz_lines.append(f"原文链接：{source['url']}")
        metadata.append({'label': '来源公众号', 'value': biz_name})
        if source.get('url'):
            metadata.append({'label': '原文链接', 'value': str(source['url'])})
        sections.append({'title': '公众号 / 服务号来源', 'body': '\n'.join(biz_lines)})

    if report is not None and item.get('user_edited'):
        sections.append({
            'title': '原始分析回答',
            'body': _readable_report_text(str(report.get('answer') or ''), report, conv_names),
        })

    citations: list[dict] = []
    if report is not None:
        tz_offset = report.get('timezone_offset')
        evidence_list = [e for e in (report.get('evidence') or []) if isinstance(e, dict)]
        evidence_by_source = {
            str(e['source']).lower(): e for e in evidence_list if e.get('source')
        }
        ordered_sources: list[dict] = []
        seen_source_ids: set[str] = set()
        for c in (report.get('citations') or []):
            if not isinstance(c, dict):
                continue
            sid = str(c.get('source') or '').lower()
            merged = {**c, **(evidence_by_source.get(sid) or {})}
            if sid:
                if sid in seen_source_ids:
                    continue
                seen_source_ids.add(sid)
            ordered_sources.append(merged)
        for e in evidence_list:
            sid = str(e.get('source') or '').lower()
            if sid and sid in seen_source_ids:
                continue
            if sid:
                seen_source_ids.add(sid)
            ordered_sources.append(e)

        for index, entry in enumerate(ordered_sources, 1):
            username = str(entry.get('username') or '').strip()
            conv = str(entry.get('name') or conv_names.get(username, username) or '').strip()
            sender = str(entry.get('sender') or entry.get('sender_id') or '').strip()
            time_str = _format_export_timestamp(entry.get('time'), tz_offset)
            citations.append({
                'number': index,
                'conversation': conv,
                'sender': sender,
                'time': time_str,
                'text': str(entry.get('text') or ''),
                'anchor': str(entry.get('anchor') or ''),
                'source_id': str(entry.get('source') or ''),
                'account': owner,
            })
    elif isinstance(item.get('source'), dict):
        source = item['source']
        username = str(source.get('username') or '').strip()
        source_kind = str(source.get('source_kind') or 'chat')
        if source_kind == 'favorite':
            conv_label = f"微信收藏 · {source.get('type_label') or '收藏'} ({source.get('favorite_id') or ''})"
        elif source_kind == 'biz':
            conv_label = str(source.get('biz_name') or source.get('sender') or username)
        else:
            conv_label = conv_names.get(username, username)
        citations.append({
            'number': 1,
            'conversation': conv_label,
            'sender': str(source.get('sender') or ''),
            'time': _format_export_timestamp(source.get('create_time')),
            'text': str(source.get('text') or ''),
            'anchor': str(source.get('anchor') or ''),
            'source_id': str(source.get('favorite_id') or '') if source_kind == 'favorite' else '',
            'account': owner,
        })

    references: list[dict] = []
    if report is not None:
        seen_ref_keys: set[tuple[str, str]] = set()
        raw_refs = report.get('references', [])
        ref_entries = list(raw_refs.values()) if isinstance(raw_refs, dict) else list(raw_refs or [])
        for pub in (report.get('public_references') or []):
            if isinstance(pub, dict):
                ref_entries.append({**pub, 'kind': 'public_web'})
        for ref in ref_entries:
            if not isinstance(ref, dict):
                continue
            ref_kind = str(ref.get('kind') or '').strip()
            ref_id = str(ref.get('id') or '').strip()
            if ref_kind == 'public_web':
                label = str(ref.get('title') or ref.get('label') or ref_id or '公开资料').strip()
                key = ('public_web', ref_id or label)
                if key in seen_ref_keys:
                    continue
                seen_ref_keys.add(key)
                detail_parts = [
                    str(part).strip()
                    for part in (ref.get('source'), ref.get('published_date'), ref.get('url'))
                    if str(part or '').strip()
                ]
                detail = ' · '.join(detail_parts)
                snippet = str(ref.get('snippet') or '').strip()
                if snippet:
                    detail = f'{detail}\n{snippet}' if detail else snippet
                references.append({'label': label, 'kind': '公开资料依据（待核实）', 'detail': detail})
            else:
                label = str(ref.get('name') or ref.get('label') or ref_id or '').strip()
                if not label:
                    continue
                key = (ref_kind, ref_id or label)
                if key in seen_ref_keys:
                    continue
                seen_ref_keys.add(key)
                src_text = str(ref.get('source') or ', '.join(str(s) for s in (ref.get('sources') or []) if s))
                detail = f'来源：{src_text}' if src_text else ''
                kind_cn = {'person': '人物', 'image': '图片'}.get(ref_kind, ref_kind)
                references.append({'label': label, 'kind': kind_cn, 'detail': detail})

    return {
        'title': title,
        'subtitle': subtitle,
        'edit_notice': edit_notice,
        'warnings': warnings,
        'metadata': metadata,
        'sections': sections,
        'citations': citations,
        'references': references,
    }


def _export_filename_stem(title: str) -> str:
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', str(title or '')).strip(' .')[:100] or '资料'


def _render_item_export(item: dict, format: Literal['markdown', 'html', 'docx', 'pdf'], *, saved: bool = True):
    filename = _export_filename_stem(item.get('title') or '')
    if format in ('docx', 'pdf'):
        document = _build_export_document(item, saved=saved)
        if format == 'pdf':
            try:
                validated = validate_report_document(document)
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
            return {'filename': f'{filename}.pdf', 'document': validated}
        try:
            docx_bytes = build_report_docx(document)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return Response(
            docx_bytes,
            media_type=_DOCX_MEDIA_TYPE,
            headers={
                'Content-Disposition': f"attachment; filename=library.docx; filename*=UTF-8''{quote(filename + '.docx')}",
                'X-Content-Type-Options': 'nosniff',
            },
        )

    report = item['report']
    readable = lambda text: _readable_report_text(text, report)
    sections = [('内容', readable(item['content'])), ('核验', '已人工核验' if item['verified'] else '未核验'),
                ('笔记', item['notes']), ('标签', ', '.join(item['tags']))]
    if item['kind'] == 'attachment':
        attachment = item['attachment']
        sections += [('附件副本', f"文件名：{attachment['name']}\n大小：{attachment['size']} 字节\nSHA-256：{attachment['sha256']}\n{attachment['preservation_note']}\n附件实体请在资料夹中单独下载；本文档未嵌入文件。")]
    if item['kind'] == 'extracted_text':
        extraction = item['extraction']
        is_ocr = extraction['extraction_method'] == 'local_ocr'
        metadata = [f"提取方式：{'本地 OCR' if is_ocr else '本地文档正文提取'}",
                    f"缓存时间：{datetime.fromtimestamp(extraction['updated'], timezone.utc).isoformat()}",
                    f"输入文件 SHA-256：{extraction['file_hash']}", f"缓存版本：{extraction['version']}",
                    f"结果标识：{extraction['cache_token']}", '保存的是完整提取文字副本，未包含附件实体。']
        if is_ocr:
            metadata += [f"OCR 引擎：{extraction['ocr_engine']}", f"识别页 / 图片数：{extraction['ocr_units']}",
                         'OCR 文字可能有误，请核对原图；图片来源可能是缩略图。']
        sections += [('本地提取来源', '\n'.join(metadata))]
    if item.get('user_edited'):
        sections += [('编辑说明', '当前内容已由用户编辑；原始分析回答保留在下方。')]
    if item['source'] is not None:
        source = item['source']
        if item['kind'] == 'favorite':
            fav_meta = [
                f"账号：{item['account']}",
                f"收藏编号：{source.get('favorite_id', '')}",
                f"收藏类型：{source.get('type_label', '') or '微信收藏'}",
                f"来源发送者：{source.get('sender', '')}",
                f"收藏时间：{source.get('create_time', '')}",
                f"定位：{source.get('anchor', '')}",
            ]
            if source.get('url'):
                fav_meta.append(f"外部链接：{source['url']}")
            original_chat = source.get('original_chat')
            if isinstance(original_chat, dict) and original_chat.get('username') and original_chat.get('anchor'):
                fav_meta.append(f"原始聊天会话：{original_chat['username']}")
                fav_meta.append(f"原始聊天定位：{original_chat['anchor']}")
            sections += [('微信收藏来源', '\n'.join(fav_meta))]
        elif item['kind'] == 'biz':
            biz_meta = [
                f"账号：{item['account']}",
                f"公众号 / 服务号：{source.get('biz_name') or source.get('sender', '')}",
                f"账号标识：{source.get('username', '')}",
                f"发布时间：{source.get('create_time', '')}",
                f"定位：{source.get('anchor', '')}",
            ]
            if source.get('url'):
                biz_meta.append(f"原文链接：{source['url']}")
            sections += [('公众号 / 服务号来源', '\n'.join(biz_meta))]
        else:
            sections += [('原始消息来源', f"账号：{item['account']}\n会话：{source['username']}\n发送者：{source['sender']}\n消息时间：{source['create_time']}\n定位：{source['anchor']}")]
    if report is not None:
        metadata = [f"原始任务：{report['id']}"]
        for key, label in (('created', '创建时间'), ('finished_at', '完成时间')):
            if report.get(key) is not None:
                metadata.append(f"{label}：{datetime.fromtimestamp(report[key], timezone.utc).isoformat()}")
        for key, label in (('query_scope', '会话范围'), ('time_range', '时间范围'), ('query_filters', '检索条件'),
                           ('coverage_state', '覆盖状态'), ('source_count', '来源数量')):
            if key in report:
                value = report[key]
                metadata.append(f"{label}：{json.dumps(value, ensure_ascii=False) if isinstance(value, (dict, list)) else value}")
        for role, model in (report.get('model_metadata') or {}).items():
            metadata.append(f"模型（{role}）：" + ' · '.join(str(value) for value in model.values()))
        sections += [('分析范围与模型', '\n'.join(metadata)), ('覆盖提醒', '\n'.join(report.get('coverage_warnings', [])))]
        sources = []
        numbers = {citation['source']: index for index, citation in enumerate(report.get('citations', []), 1) if isinstance(citation, dict) and citation.get('source')}
        for fallback_index, citation in enumerate(report.get('evidence', report.get('citations', [])), 1):
            num = numbers.get(citation.get('source'), fallback_index)
            sources.append(f"[{num}] {citation.get('name') or citation.get('username', '')} · {citation.get('sender', '')} · {citation.get('time', '')}\n{citation.get('text', '')}\n账号：{item['account']}\n会话：{citation.get('username', '')}\n定位：{citation.get('anchor', '')}\n来源编号：{citation.get('source', '')}")
        refs = report.get('references', [])
        for ref in (refs.values() if isinstance(refs, dict) else refs):
            sources.append(f"{ref.get('name') or ref.get('label', '')} · {ref.get('kind', '')}\n来源：{ref.get('source') or ', '.join(ref.get('sources', []))}")
        sections += [('引用来源', '\n\n'.join(sources))]
        if item.get('user_edited'):
            sections += [('原始分析回答', readable(report['answer']))]
    text = f"# {item['title']}\n\n" + '\n\n'.join(f'## {title}\n\n{body}' for title, body in sections)
    if format == 'html':
        text = ('<!doctype html><html lang="zh"><meta charset="utf-8">'
                '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'">'
                f'<title>{html.escape(item["title"])}</title><body><h1>{html.escape(item["title"])}</h1>'
                + ''.join(f'<section><h2>{html.escape(title)}</h2><p style="white-space:pre-wrap">{html.escape(body)}</p></section>' for title, body in sections)
                + '</body></html>')
    suffix = 'html' if format == 'html' else 'md'
    return Response(text, media_type='text/html' if format == 'html' else 'text/markdown',
        headers={'Content-Disposition': f"attachment; filename=library.{suffix}; filename*=UTF-8''{quote(filename + '.' + suffix)}"})


@router.post('/items')
async def create_item(body: Item, account: str, request: Request):
    owner = account_name(account)
    svc = service()
    if body.kind in {'attachment', 'extracted_text'}:
        from ..attachment_service import authoritative_message, resolve_attachment
        account_dir = _resolve_account_dir(owner)
        with account_work(account_dir):
            message = await authoritative_message(request, owner, body.source)
            source = _message_source(body.source, message)
            if body.kind == 'extracted_text':
                return await account_to_thread(account_dir, svc.create_extracted_text, owner, {
                    'folder_id': body.folder_id, 'kind': 'extracted_text', 'title': body.title,
                    'notes': body.notes, 'tags': body.tags, 'verified': False, 'user_edited': False,
                    'source': source, 'report': None}, message, body.cache_token)
            resolved = await resolve_attachment(request, owner, body.source.username, message)
            return await account_to_thread(account_dir, svc.create_attachment, owner,
                                           _attachment_fields(body, source, message, resolved), resolved)
    source, report = None, None
    default_title = ''
    if body.kind == 'message':
        from ..attachment_service import original_message
        message = await original_message(request, owner, body.source)
        source = _message_source(body.source, message)
        content = source['text']
    elif body.kind == 'favorite':
        account_dir = _resolve_account_dir(owner)
        with account_work(account_dir):
            source = await account_to_thread(
                account_dir, resolve_favorite_provenance, account_dir, owner, body.source, mismatch_status=422,
            )
        content = source['text']
        default_title = str(source.get('title') or '').strip()[:200] or '微信收藏'
    elif body.kind == 'biz':
        account_dir = _resolve_account_dir(owner)
        with account_work(account_dir):
            source = await account_to_thread(
                account_dir, resolve_biz_provenance, account_dir, body.source, mismatch_status=422,
            )
        content = source['text']
        default_title = str(source.get('title') or '').strip()[:200] or '公众号内容'
    else:
        _run, content, report = _extract_report_from_run(svc, owner, body.run_id, action='保存')
    return await run_in_threadpool(svc.create, 'library_item', owner, {'folder_id': body.folder_id, 'kind': body.kind,
        'title': body.title or default_title or re.sub(r'\[\[[^\]]+\]\]', '', content).strip()[:80] or '消息资料', 'content': content, 'notes': body.notes,
        'tags': body.tags, 'verified': False, 'user_edited': False, 'source': source, 'report': report})


@router.patch('/items/{id}')
def edit_item(id: str, body: ItemEdit, account: str):
    return service().update('library_item', id, account, body.model_dump(exclude_unset=True))


@router.delete('/items/{id}')
def delete_item(id: str, account: str):
    return service().delete('library_item', id, account)


@router.get('/items/{id}/export')
def export_item(id: str, account: str, format: Literal['markdown', 'html', 'docx', 'pdf'] = 'markdown'):
    item = get_item(id, account)
    return _render_item_export(item, format, saved=True)


@router.get('/runs/{run_id}/export')
def export_run(run_id: str, account: str, format: Literal['markdown', 'html', 'docx', 'pdf'] = 'docx'):
    owner = account_name(account)
    svc = service()
    run, content, report = _extract_report_from_run(svc, owner, run_id, action='导出')
    synthetic_item = {
        'id': run_id,
        'account': owner,
        'kind': 'report',
        'title': _default_run_title(svc, owner, run, content),
        'content': content,
        'notes': '',
        'tags': [],
        'verified': False,
        'user_edited': False,
        'source': None,
        'report': report,
    }
    return _render_item_export(synthetic_item, format, saved=False)


@router.get('/items/{id}/attachment')
def download_attachment(id: str, account: str, download: bool = True):
    owner = account_name(account)
    with application_account_work(owner) as account_dir:
        svc = service()
        with svc.store.connection() as db:
            item = svc.get(db, 'library_item', id, owner)
            if item['kind'] != 'attachment':
                raise HTTPException(422, '此资料不包含附件副本')
            return attachment_response(svc, item, account_dir, download)


def attachment_response(svc, item, account_dir, download):
    path = svc.attachment_path(item['account'], item['id'])
    if not path.is_file():
        raise HTTPException(410, '资料附件副本缺失，请检查本地数据目录。')
    attachment = item['attachment']
    disposition = 'attachment' if download or attachment['kind'] == 'file' else 'inline'
    return LibraryFileResponse(path, store=svc.store, account_dir=account_dir, media_type=attachment['media_type'],
        headers={'Content-Disposition': f"{disposition}; filename*=UTF-8''{quote(attachment['name'])}", 'X-Content-Type-Options': 'nosniff'})
