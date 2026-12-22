"""Account-scoped local collections in the existing AI records database."""
import json
import hashlib
import shutil
import time
import uuid
from contextlib import contextmanager

from fastapi import HTTPException
from .account_workers import AccountFileResponse


_attachment_downloads = {}
LIBRARY_ITEM_KINDS = frozenset({'message', 'report', 'attachment', 'extracted_text', 'favorite', 'biz'})


def _validate_structured_source(item_kind, source, row_id):
    if item_kind == 'favorite':
        required = {'source_kind', 'favorite_id', 'local_id', 'server_id', 'username', 'anchor',
                    'text', 'sender', 'create_time', 'render_type'}
        if (not isinstance(source, dict) or not required.issubset(source)
                or source['source_kind'] != 'favorite'
                or not isinstance(source['favorite_id'], str) or not source['favorite_id'].strip()
                or type(source['local_id']) is not int or source['local_id'] < 1
                or not isinstance(source['server_id'], str) or not source['server_id'].removeprefix('-').isdigit()
                or not isinstance(source['username'], str) or not source['username'].strip()
                or not isinstance(source['anchor'], str) or not source['anchor'].lower().startswith('favorite:')
                or not isinstance(source['text'], str) or not isinstance(source['sender'], str)
                or not isinstance(source['render_type'], str) or not source['render_type'].strip()
                or type(source['create_time']) is not int or source['create_time'] < 0):
            raise ValueError(f'微信收藏资料来源损坏: {row_id}')
        original_chat = source.get('original_chat')
        if original_chat is not None:
            if (not isinstance(original_chat, dict)
                    or not isinstance(original_chat.get('username'), str) or not original_chat['username'].strip()
                    or not isinstance(original_chat.get('anchor'), str) or not original_chat['anchor'].strip()):
                raise ValueError(f'微信收藏原消息定位损坏: {row_id}')
    elif item_kind == 'biz':
        required = {'source_kind', 'username', 'anchor', 'biz_name', 'local_id', 'article_index',
                    'text', 'sender', 'create_time', 'render_type'}
        if (not isinstance(source, dict) or not required.issubset(source)
                or source['source_kind'] != 'biz'
                or not isinstance(source['username'], str) or not source['username'].strip()
                or not isinstance(source['anchor'], str) or not source['anchor'].lower().startswith('biz:')
                or not isinstance(source['biz_name'], str)
                or type(source['local_id']) is not int or source['local_id'] < 1
                or type(source['article_index']) is not int or source['article_index'] < 0
                or not isinstance(source['text'], str) or not isinstance(source['sender'], str)
                or not isinstance(source['render_type'], str) or not source['render_type'].strip()
                or type(source['create_time']) is not int or source['create_time'] < 0):
            raise ValueError(f'公众号资料来源损坏: {row_id}')


class LibraryFileResponse(AccountFileResponse):
    """Reserve a saved copy until its last response read, without a DB transaction."""
    def __init__(self, path, *, store, **kwargs):
        self.store, self.copy_key = store, str(path.resolve())
        with store.lock:
            super().__init__(path, **kwargs)
            _attachment_downloads[self.copy_key] = _attachment_downloads.get(self.copy_key, 0) + 1

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            with self.store.lock:
                _attachment_downloads[self.copy_key] -= 1
                if not _attachment_downloads[self.copy_key]:
                    del _attachment_downloads[self.copy_key]


class LibraryService:
    def __init__(self, ai, resolve_account):
        self.ai = ai
        self.store = ai.store
        self.resolve_account = resolve_account

    @contextmanager
    def transaction(self, account):
        with self.ai.account_lifecycle_lock:
            # Resolve while deletion is excluded: a missing account must never
            # reactivate writes, while a genuinely reimported snapshot may do so.
            owner = self.resolve_account(account)
            self.ai.deleted_accounts.discard(owner)
            self.store.revoked_accounts.discard(owner)
            with self.store.connection() as db:
                yield db, owner

    @staticmethod
    def decode(row, kind, account):
        value = json.loads(row['body'])
        required = {'id', 'account', 'created_at', 'updated_at'} | {
            'library_folder': {'name'}, 'library_search': {'name', 'criteria'},
            'library_item': {'kind', 'folder_id', 'title', 'content', 'source', 'report', 'notes', 'tags', 'verified'},
            'library_version': {'folder_id', 'folder_name', 'number', 'name', 'arrangements', 'conclusions', 'previous_id', 'items'},
        }[kind]
        if not isinstance(value, dict) or not required.issubset(value) or value['account'] != account or value['id'] != row['id']:
            raise ValueError(f'资料记录损坏: {kind}/{row["id"]}')
        if kind == 'library_version':
            if (not isinstance(value['items'], list) or type(value['number']) is not int or value['number'] < 1
                    or any(not isinstance(value[key], str) for key in ('folder_id', 'folder_name', 'name', 'arrangements', 'conclusions'))):
                raise ValueError(f'专题版本损坏: {row["id"]}')
            for item in value['items']:
                if not isinstance(item, dict) or 'id' not in item:
                    raise ValueError(f'专题版本资料损坏: {row["id"]}')
                LibraryService.decode({'id': item['id'], 'body': json.dumps(item)}, 'library_item', account)
        if kind == 'library_item':
            if not isinstance(value['kind'], str) or value['kind'] not in LIBRARY_ITEM_KINDS:
                raise ValueError(f'资料类型不支持: {kind}/{row["id"]}')
            if value['kind'] == 'extracted_text':
                extraction, source = value.get('extraction'), value['source']
                if (not isinstance(extraction, dict) or not {'status', 'complete', 'extraction_method', 'ocr_units',
                        'file_hash', 'version', 'ocr_engine', 'cache_token', 'updated'}.issubset(extraction)
                        or not isinstance(source, dict) or not {'username', 'anchor', 'text', 'sender', 'create_time', 'render_type'}.issubset(source)
                        or not isinstance(value['content'], str)):
                    raise ValueError(f'提取文字资料来源损坏: {row["id"]}')
            elif value['kind'] in {'favorite', 'biz'}:
                if not isinstance(value['content'], str):
                    raise ValueError(f'资料正文损坏: {row["id"]}')
                _validate_structured_source(value['kind'], value['source'], row['id'])
        return value

    @staticmethod
    def _ensure_indexes(db):
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='index' AND name='records_library_folder'").fetchone() is None:
            db.execute(
                "CREATE INDEX IF NOT EXISTS records_library_folder "
                "ON records(kind, account, json_extract(body, '$.folder_id'), updated)"
            )

    @staticmethod
    def decode_summary(row, account):
        value = json.loads(row['body'])
        required = {'id', 'account', 'created_at', 'updated_at', 'kind', 'folder_id',
                    'title', 'source', 'report', 'notes', 'tags', 'verified'}
        content_type = row['content_type']
        if (not isinstance(value, dict) or not required.issubset(value) or content_type is None
                or value['account'] != account or value['id'] != row['id']):
            raise ValueError(f'资料记录损坏: library_item/{row["id"]}')
        if not isinstance(value['kind'], str) or value['kind'] not in LIBRARY_ITEM_KINDS:
            raise ValueError(f'资料类型不支持: library_item/{row["id"]}')
        if value['kind'] == 'extracted_text':
            extraction, source = value.get('extraction'), value['source']
            if (not isinstance(extraction, dict) or not {'status', 'complete', 'extraction_method', 'ocr_units',
                    'file_hash', 'version', 'ocr_engine', 'cache_token', 'updated'}.issubset(extraction)
                    or not isinstance(source, dict) or not {'username', 'anchor', 'text', 'sender', 'create_time', 'render_type'}.issubset(source)
                    or content_type != 'text'):
                raise ValueError(f'提取文字资料来源损坏: {row["id"]}')
        elif value['kind'] in {'favorite', 'biz'}:
            if content_type != 'text':
                raise ValueError(f'资料正文损坏: {row["id"]}')
            _validate_structured_source(value['kind'], value['source'], row['id'])
        value.pop('content', None)
        value['content_preview'] = row['content_preview'] if row['content_preview'] is not None else ''
        value['content_length'] = int(row['content_length']) if row['content_length'] is not None else 0
        value['content_omitted'] = True
        return value

    def get(self, db, kind, id, account):
        row = db.execute('SELECT id,body FROM records WHERE kind=? AND id=? AND account=?', (kind, id, account)).fetchone()
        if row is None:
            raise HTTPException(404, '资料记录不存在')
        return self.decode(row, kind, account)

    def list(self, kind, account, folder_id=None, *, include_content=None):
        with self.store.connection() as db:
            self._ensure_indexes(db)
            if folder_id is not None:
                self.get(db, 'library_folder', folder_id, account)
            where = 'kind=? AND account=?'
            params = [kind, account]
            if folder_id is not None:
                where += " AND json_extract(body,'$.folder_id')=?"
                params.append(folder_id)
            if kind == 'library_item' and not include_content:
                rows = db.execute(
                    "SELECT id, "
                    "json_remove(body, '$.content', '$.report.answer', '$.report.evidence') AS body, "
                    "CASE WHEN json_type(body, '$.content')='text' THEN substr(json_extract(body, '$.content'), 1, 240) ELSE NULL END AS content_preview, "
                    "CASE WHEN json_type(body, '$.content')='text' THEN length(json_extract(body, '$.content')) ELSE NULL END AS content_length, "
                    "json_type(body, '$.content') AS content_type "
                    f"FROM records WHERE {where} ORDER BY updated DESC",
                    params,
                ).fetchall()
                return [self.decode_summary(row, account) for row in rows]
            rows = db.execute(f'SELECT id,body FROM records WHERE {where} ORDER BY updated DESC', params).fetchall()
            return [self.decode(row, kind, account) for row in rows]

    @staticmethod
    def put(db, kind, record):
        db.execute('INSERT INTO records VALUES(?,?,?,?,?) ON CONFLICT(kind,id) DO UPDATE SET body=excluded.body,updated=excluded.updated',
                   (kind, record['id'], record['account'], json.dumps(record, ensure_ascii=False), record['updated_at']))
        return record

    def create(self, kind, account, fields):
        with self.transaction(account) as (db, account):
            if kind == 'library_item':
                self.get(db, 'library_folder', fields['folder_id'], account)
                if fields['kind'] == 'report':
                    report = fields['report']
                    row = db.execute("SELECT body FROM records WHERE kind='agent_run' AND id=? AND account=?", (report['id'], account)).fetchone()
                    if row is None:
                        raise HTTPException(404, '分析任务不存在')
                    run = json.loads(row['body'])
                    if run['status'] != 'completed' or run['answer'] != report['answer'] or run.get('version') != report.get('version'):
                        raise HTTPException(409, '分析任务已变化，请重新保存')
            now = time.time()
            return self.put(db, kind, {**fields, 'id': uuid.uuid4().hex, 'account': account, 'created_at': now, 'updated_at': now})

    def create_extracted_text(self, account, fields, message, cache_token):
        from .attachment_service import read_extracted_text
        with self.transaction(account) as (db, owner):
            self.get(db, 'library_folder', fields['folder_id'], owner)
            cached = read_extracted_text(db, owner, fields['source']['username'], message)
            if cached['cache_token'] != cache_token:
                raise HTTPException(409, '提取文字已变化，请重新打开全文后保存。')
            if not cached['complete'] or not cached['text'].strip():
                raise HTTPException(422, '只能保存已完整提取且有文字的结果；请先重新提取或识别。')
            extraction = {key: cached[key] for key in ('status', 'complete', 'extraction_method', 'ocr_units',
                          'file_hash', 'version', 'ocr_engine', 'cache_token', 'updated')}
            now = time.time()
            return self.put(db, 'library_item', {**fields, 'content': cached['text'], 'extraction': extraction,
                'title': fields['title'] or ('图片识别文字' if cached['extraction_method'] == 'local_ocr' else '附件提取正文'),
                'id': uuid.uuid4().hex, 'account': owner, 'created_at': now, 'updated_at': now})

    def update(self, kind, id, account, fields):
        with self.transaction(account) as (db, account):
            record = self.get(db, kind, id, account)
            if kind == 'library_folder' and fields.get('search_id') is not None:
                search = self.get(db, 'library_search', fields['search_id'], account)
                if search['criteria']['retrieval_mode'] != 'keyword':
                    raise HTTPException(422, '只能关联关键词搜索。')
            if kind == 'library_item':
                if 'content' in fields and record['kind'] != 'report':
                    detail = {
                        'extracted_text': '提取文字不能修改；可在笔记中记录人工更正。',
                        'favorite': '原始收藏内容不能修改；可在笔记中记录补充说明。',
                        'biz': '原始公众号内容不能修改；可在笔记中记录补充说明。',
                    }.get(record['kind'], '原始消息内容不能修改')
                    raise HTTPException(422, detail)
                if 'content' in fields:
                    fields = {**fields, 'user_edited': fields['content'] != record['report']['answer']}
                if 'folder_id' in fields:
                    self.get(db, 'library_folder', fields['folder_id'], account)
            return self.put(db, kind, {**record, **fields, 'updated_at': time.time()})

    def attachment_path(self, account, id):
        import re
        if not re.fullmatch('[0-9a-f]{32}', id):
            raise ValueError('附件副本编号无效')
        root = self.store.root.resolve()
        path = root / 'library' / hashlib.sha256(account.encode()).hexdigest() / id / 'content'
        if not path.resolve().is_relative_to(root):
            raise ValueError('附件副本路径不属于本地资料库')
        return path

    @staticmethod
    def compare_items(previous, current):
        before = {item['id']: item for item in previous}
        after = {item['id']: item for item in current}
        changed = []
        for id in before.keys() & after.keys():
            fields = sorted(key for key in before[id].keys() | after[id].keys()
                            if key not in {'updated_at', 'created_at', 'folder_id'} and before[id].get(key) != after[id].get(key))
            if fields:
                changed.append({'before': before[id], 'after': after[id], 'fields': fields})
        return {'added': [item for item in current if item['id'] not in before],
                'removed': [item for item in previous if item['id'] not in after],
                'changed': sorted(changed, key=lambda change: change['after']['id'])}

    def dossier_state(self, db, account, folder_id):
        self._ensure_indexes(db)
        folder = self.get(db, 'library_folder', folder_id, account)
        rows = db.execute("SELECT id,body FROM records WHERE kind='library_item' AND account=? "
                          "AND json_extract(body,'$.folder_id')=? ORDER BY id", (account, folder_id)).fetchall()
        items = [self.decode(row, 'library_item', account) for row in rows]
        row = db.execute("SELECT id,body FROM records WHERE kind='library_version' AND account=? "
                         "AND json_extract(body,'$.folder_id')=? ORDER BY json_extract(body,'$.number') DESC LIMIT 1",
                         (account, folder_id)).fetchone()
        latest = self.decode(row, 'library_version', account) if row is not None else None
        token = hashlib.sha256(json.dumps([folder, items, latest['id'] if latest else None],
                               sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        return folder, items, latest, token

    def dossier(self, account, folder_id):
        with self.store.connection() as db:
            folder, items, latest, token = self.dossier_state(db, account, folder_id)
            rows = db.execute("SELECT json_extract(body,'$.id') AS id,json_extract(body,'$.name') AS name,"
                              "json_extract(body,'$.number') AS number,json_extract(body,'$.created_at') AS created_at "
                              "FROM records WHERE kind='library_version' AND account=? AND json_extract(body,'$.folder_id')=? "
                              "ORDER BY json_extract(body,'$.number') DESC", (account, folder_id)).fetchall()
            return {'folder_name': folder['name'], 'item_count': len(items), 'token': token, 'search_id': folder.get('search_id'),
                    'versions': [dict(row) for row in rows],
                    'previous_folder_name': latest['folder_name'] if latest else None,
                    'changes': self.compare_items(latest['items'] if latest else [], items)}

    def compare_topic(self, account, folder_id, search, sources, selected):
        with self.transaction(account) as (db, owner):
            folder = self.get(db, 'library_folder', folder_id, owner)
            if folder.get('search_id') != search['id'] or self.get(db, 'library_search', search['id'], owner) != search:
                raise HTTPException(409, '已关联的搜索已变化，请重新检查。')
            previous = {}
            for row in db.execute("SELECT id,body FROM records WHERE kind='library_item' AND account=? "
                                  "AND json_extract(body,'$.folder_id')=? AND json_extract(body,'$.kind')='message'",
                                  (owner, folder_id)):
                source = self.decode(row, 'library_item', owner)['source']
                previous.setdefault((source['username'], source['anchor']), []).append(source)
            remaining = []
            for signature, source in sources.items():
                saved = previous.get((source['username'], source['anchor']), [])
                if source in saved:
                    continue
                if signature not in selected:
                    remaining.append(dict(signature=signature, source=source, changed=bool(saved)))
                    continue
                now = time.time()
                self.put(db, 'library_item', dict(id=uuid.uuid4().hex, account=owner, folder_id=folder_id,
                    kind='message', title=source['text'].strip()[:80] or '消息资料', content=source['text'],
                    source=source, notes='', tags=[], verified=False, user_edited=False, report=None, created_at=now, updated_at=now))
            return remaining

    def save_version(self, account, folder_id, fields):
        with self.transaction(account) as (db, owner):
            folder, items, latest, token = self.dossier_state(db, owner, folder_id)
            if token != fields['expected_token']:
                raise HTTPException(409, '专题资料或历史版本已变化，请刷新变化对照后重新保存。')
            for item in items:
                if item['kind'] == 'attachment' and not self.attachment_path(owner, item['id']).is_file():
                    raise HTTPException(410, f'无法保存专题版本：附件副本“{item["title"]}”缺失，请检查本地数据目录。')
            now = time.time()
            return self.put(db, 'library_version', {
                'id': uuid.uuid4().hex, 'account': owner, 'folder_id': folder_id, 'folder_name': folder['name'],
                'number': latest['number'] + 1 if latest else 1, 'previous_id': latest['id'] if latest else None,
                'name': fields['name'], 'arrangements': fields['arrangements'], 'conclusions': fields['conclusions'],
                'items': items, 'created_at': now, 'updated_at': now})

    def get_version(self, db, account, folder_id, id):
        self.get(db, 'library_folder', folder_id, account)
        version = self.get(db, 'library_version', id, account)
        if version['folder_id'] != folder_id:
            raise HTTPException(404, '此专题中不存在该版本')
        return version

    def version(self, account, folder_id, id):
        with self.store.connection() as db:
            version = self.get_version(db, account, folder_id, id)
            previous = self.get_version(db, account, folder_id, version['previous_id']) if version['previous_id'] else None
            return {**version, 'changes': self.compare_items(previous['items'] if previous else [], version['items'])}

    def version_attachment(self, db, account, folder_id, version_id, item_id):
        version = self.get_version(db, account, folder_id, version_id)
        for item in version['items']:
            if item['id'] == item_id and item['kind'] == 'attachment':
                return item
        raise HTTPException(404, '专题版本中不存在此附件')

    def _archived(self, db, account, folder_id, source):
        self.get(db, 'library_folder', folder_id, account)
        row = db.execute(
            "SELECT id, body FROM records WHERE kind='library_item' AND account=? "
            "AND json_extract(body,'$.kind')='attachment' AND json_extract(body,'$.folder_id')=? "
            "AND json_extract(body,'$.source.username')=? AND json_extract(body,'$.source.anchor')=? COLLATE NOCASE "
            "ORDER BY updated DESC LIMIT 1", (account, folder_id, source['username'], source['anchor'])).fetchone()
        return self.decode(row, 'library_item', account) if row else None

    def archived_attachment(self, account, folder_id, source):
        with self.store.connection() as db:
            item = self._archived(db, account, folder_id, source)
        if item is None:
            return None
        path = self.attachment_path(account, item['id'])
        try:
            with path.open('rb') as fp:
                digest = hashlib.file_digest(fp, 'sha256').hexdigest()
        except OSError as exc:
            raise HTTPException(409, '已存在归档记录，但无法读取副本。请先检查资料夹。') from exc
        if digest != item['attachment']['sha256']:
            raise HTTPException(409, '已存在的归档副本与保存记录不符，请先检查资料夹。')
        return item

    def create_attachment(self, account, fields, resolved, *, once=False):
        # Copy outside the short records transaction, so large videos do not
        # block Agent writes. The caller holds an account work reservation.
        with self.store.connection() as db:
            self.get(db, 'library_folder', fields['folder_id'], account)
        id = uuid.uuid4().hex
        path = self.attachment_path(account, id)
        path.parent.mkdir(parents=True)
        try:
            source = resolved['path']
            before = source.stat() if source is not None else None
            size = before.st_size if before is not None else len(resolved['data'])
            if shutil.disk_usage(path.parent).free < size:
                raise HTTPException(507, '本地磁盘空间不足，无法保存附件副本。')
            digest, copied = hashlib.sha256(), 0
            with path.open('xb') as target:
                if source is not None:
                    with source.open('rb') as reader:
                        while chunk := reader.read(1024 * 1024):
                            target.write(chunk)
                            digest.update(chunk)
                            copied += len(chunk)
                    after = source.stat()
                    if (before.st_size, before.st_mtime_ns, before.st_ino) != (after.st_size, after.st_mtime_ns, after.st_ino) or copied != size:
                        raise HTTPException(409, '附件在复制期间发生变化，请重新保存。')
                else:
                    target.write(resolved['data'])
                    digest.update(resolved['data'])
                    copied = size
            metadata = {key: resolved[key] for key in ('name', 'kind', 'media_type', 'preservation_note')}
            if resolved['kind'] == 'image':
                metadata['image_variant'] = resolved['image_variant']
            metadata.update(size=copied, sha256=digest.hexdigest())
            with self.transaction(account) as (db, owner):
                if once:
                    # A second request can finish copying while a previous reply is still in flight.
                    db.execute('BEGIN IMMEDIATE')
                    if self._archived(db, owner, fields['folder_id'], fields['source']):
                        raise HTTPException(409, '同一消息已归档，请核对已保存的副本。')
                else:
                    self.get(db, 'library_folder', fields['folder_id'], owner)
                now = time.time()
                item = {**fields, 'id': id, 'account': owner, 'attachment': metadata,
                        'created_at': now, 'updated_at': now}
                self.put(db, 'library_item', item)
            return item
        except BaseException:
            path.unlink(missing_ok=True)
            path.parent.rmdir()
            raise

    def delete(self, kind, id, account):
        copies = []
        with self.transaction(account) as (db, account):
            record = self.get(db, kind, id, account)
            if kind == 'library_folder':
                copies = [row['id'] for row in db.execute("SELECT id FROM records WHERE kind='library_item' AND account=? "
                    "AND json_extract(body,'$.folder_id')=? AND json_extract(body,'$.kind')='attachment'", (account, id))]
                copies += [row['id'] for row in db.execute("SELECT DISTINCT json_extract(item.value,'$.id') AS id "
                    "FROM records AS version,json_each(version.body,'$.items') AS item "
                    "WHERE version.kind='library_version' AND version.account=? AND json_extract(version.body,'$.folder_id')=? "
                    "AND json_extract(item.value,'$.kind')='attachment'", (account, id))]
            elif kind == 'library_item' and record['kind'] == 'attachment':
                copies = [id]
            if kind == 'library_folder':
                db.execute("DELETE FROM records WHERE kind IN ('library_item','library_version') AND account=? AND json_extract(body,'$.folder_id')=?", (account, id))
            db.execute('DELETE FROM records WHERE kind=? AND id=? AND account=?', (kind, id, account))
            copies = [copy for copy in set(copies) if db.execute(
                "SELECT 1 FROM records WHERE kind='library_item' AND account=? AND id=? UNION ALL "
                "SELECT 1 FROM records AS version,json_each(version.body,'$.items') AS item "
                "WHERE version.kind='library_version' AND version.account=? AND json_extract(item.value,'$.id')=? LIMIT 1",
                (account, copy, account, copy)).fetchone() is None]
            if any(_attachment_downloads.get(str(self.attachment_path(account, copy).resolve()), 0) for copy in copies):
                raise HTTPException(409, '附件正在下载或预览，请结束后再删除；资料记录和副本均已保留。')
            # Commit first, but retain the lifecycle lock through cleanup: a
            # restore must not reintroduce this file before an old delete unlinks it.
            db.commit()
            try:
                for copy in copies:
                    path = self.attachment_path(account, copy)
                    path.unlink(missing_ok=True)
                    if path.parent.exists():
                        path.parent.rmdir()
            except OSError as error:
                raise HTTPException(500, {'code': 'library_cleanup_failed', 'record_deleted': True,
                    'message': f'资料记录已删除，但附件副本清理失败：{error}'}) from error
        return {'status': 'success'}
