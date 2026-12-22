"""Measure managed files and clean eligible snapshot history or rebuildable caches/indexes."""
from __future__ import annotations

from contextlib import closing, contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import sys
import threading
from typing import Any, Callable

from fastapi import HTTPException

from .account_identity import canonical_account_name
from .app_paths import get_output_dir
from .chat_accounts import _safe_account_name
from .chat_search_index import CHAT_SEARCH_INDEX_FILES
from .key_store import load_account_keys_store
from .logging_config import get_logger
from .snapshot_registry import (
    SnapshotRegistryError, _check_ancestors, _read_json, _reject_link,
    account_deletion_scope, begin_account_work, get_current_snapshot, parse_snapshot_observed_at,
    require_account_available, require_account_idle, settled_snapshot_directories, snapshot_publication_scope,
    snapshot_read_scope,
)
from .snapshot_retention import (
    KEEP_GENERATIONS, SnapshotReclamationError, is_interrupted_discard_manifest, reclaim_snapshot_history,
    reclaim_untracked_snapshots, snapshot_file_inventory, snapshot_retention_inventory,
)


_MEDIA_INDEX_NAMES = {'media_path_index.db' + suffix for suffix in ('', '-wal', '-shm', '-journal')}
_VOICE_CACHE_FILENAMES = tuple('voice_transcripts.sqlite3' + suffix for suffix in ('', '-wal', '-shm', '-journal'))
_GENERATION = re.compile(r'generation-[0-9a-f]{32}\Z')
_DISCARD_GENERATION = re.compile(r'\.snapshot-discard-[0-9a-f]{32}\Z')
_EXPORT_JOB_DIR_RE = re.compile(r'[0-9a-f]{12}\Z')
_OPERATION_ID_RE = re.compile(r'[A-Za-z0-9._:-]{1,128}\Z')
_EXPORT_TEMP_DIR_PREFIXES = ('.chat-folder-', '.sns-folder-')
_EXPORT_TEMP_DIR_NAMES = frozenset({'_tmp', '.tmp'})
_EXPORT_ACTIVE_STATUSES = frozenset({'queued', 'running', 'pausing', 'cancelling', 'finalizing'})
_EXPORT_TERMINAL_STATUSES = frozenset({'done', 'error', 'cancelled'})
_SQLITE_CHUNK_SIZE = 500
_AI_OCR_FALLBACK_LOCK = threading.RLock()
_ACTIVE_CLEANUPS_LOCK = threading.Lock()
_ACTIVE_CLEANUPS: dict[tuple[str, str], threading.Event] = {}
logger = get_logger(__name__)

ALLOWED_CLEANUP_CATEGORIES = frozenset({
    'search_index',
    'snapshot_history',
    'untracked_snapshots',
    'ocr_cache',
    'voice_transcript_cache',
    'wrapped_cache',
    'export_temp_cache',
})

_CATEGORIES = (
    ('databases', '数据库', '账号数据库和防撤回原文留存，保留。'),
    ('media', '媒体与附件', '本应用保存的媒体和附件，保留；不扫描微信原始目录。'),
    ('indexes', '搜索及媒体索引', '仅聊天全文搜索索引可清理；下次搜索时重新构建。语义和媒体路径索引保留。'),
    ('snapshots', '保留快照', '含当前快照、仍保留的历史代次和待清理文件。'),
    ('library', '资料夹副本', '主动保存到资料夹的附件副本，保留。文字与报告存于共享 AI 数据库。'),
    ('other', '其他账号文件', '账号配置、导出成品、可重建缓存和其他文件。'),
)


class StorageCleanupCancelled(RuntimeError):
    """Raised internally when a storage cleanup operation is cooperatively cancelled."""


def _directory(path: Path) -> bool:
    _check_ancestors(path)
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    if not stat.S_ISDIR(info.st_mode):
        raise SnapshotRegistryError(f'Expected an account storage directory: {path}')
    return True


def _files(root: Path, *, exclude: set[str] | None = None):
    if not _directory(root):
        return
    def failed(error):
        raise error
    for directory, directories, files in os.walk(root, followlinks=False, onerror=failed):
        if Path(directory) == root and exclude:
            directories[:] = [name for name in directories if name not in exclude]
        directories.sort()
        for name in directories + sorted(files):
            path = Path(directory) / name
            info = path.lstat()
            _reject_link(path, info)
            if name in directories:
                if not stat.S_ISDIR(info.st_mode):
                    raise SnapshotRegistryError(f'Storage directory changed during scan: {path}')
            elif stat.S_ISREG(info.st_mode):
                yield path, info
            else:
                raise SnapshotRegistryError(f'Unsupported storage file type: {path}')


def resolve_snapshot_account_root(account: str) -> Path:
    """Resolve an exact managed account directory for server-side snapshot operations."""
    selected = _safe_account_name(account)
    if not selected:
        raise HTTPException(422, '账号名称无效，不能包含路径。')
    parent = get_output_dir().absolute() / 'databases'
    if not _directory(parent):
        raise HTTPException(404, '账号目录不存在。')
    root = parent / selected
    if not _directory(root):
        raise HTTPException(404, '账号目录不存在。')
    return root


def _account_roots(account: str) -> tuple[Path, list[Path]]:
    selected = _safe_account_name(account)
    if not selected:
        raise HTTPException(422, '账号名称无效，不能包含路径。')
    family = canonical_account_name(selected)
    parent = get_output_dir().absolute() / 'databases'
    if not _directory(parent):
        raise HTTPException(404, '账号目录不存在。')
    roots = sorted((path for path in parent.iterdir()
                    if _safe_account_name(path.name) and canonical_account_name(path.name) == family),
                   key=lambda path: path.name)
    for root in roots:
        _directory(root)
    choices = {root.name: root for root in roots}
    root = choices.get(selected) or choices.get(family)
    if root is None:
        raise HTTPException(404, '账号目录不存在。')
    return root, roots


def _sources(pointers: dict[Path, dict | None]) -> list[Path]:
    sources = []
    def remember(value):
        if not isinstance(value, str) or not Path(value).is_absolute():
            raise SnapshotRegistryError('账号来源元数据必须包含绝对路径。')
        sources.append(Path(value).resolve())
    for root, pointer in pointers.items():
        metadata = [root / '_source.json']
        if pointer is not None:
            metadata.append(get_output_dir().absolute() / pointer['generation_path'] /
                            'databases' / pointer['generation_account'] / '_source.json')
        for path in metadata:
            _check_ancestors(path)
            if path.exists():
                data = _read_json(path)
                for key in ('db_storage_path', 'wxid_dir'):
                    if data.get(key):
                        remember(data[key])
    # Source aliases in the key store can supersede an older _source.json.
    # Validate the whole store rather than turn damaged metadata into no source.
    _check_ancestors(get_output_dir().absolute() / 'account_keys.json')
    for entry in load_account_keys_store(strict=True).values():
        if not isinstance(entry, dict):
            raise SnapshotRegistryError('账号密钥存储中的来源元数据损坏。')
        for key in ('db_key_source_db_storage_path', 'db_key_source_wxid_dir'):
            if entry.get(key):
                remember(entry[key])
    return sources


def _is_search_index(path: Path, root: Path) -> bool:
    return path.name in CHAT_SEARCH_INDEX_FILES and (path.parent == root or (
        path.parent.parent == root / '_snapshot_cache' and _GENERATION.fullmatch(path.parent.name)))


def _search_index_files(roots: list[Path]):
    """Cleanup inspects the allowlist, without rescanning retained media/models."""
    for root in roots:
        directories = [root]
        cache = root / '_snapshot_cache'
        if _directory(cache):
            directories.extend(path for path in sorted(cache.iterdir()) if _GENERATION.fullmatch(path.name))
        for directory in directories:
            if not _directory(directory):
                raise SnapshotRegistryError(f'索引目录在检查期间消失：{directory}')
            for name in sorted(CHAT_SEARCH_INDEX_FILES):
                path = directory / name
                try:
                    info = path.lstat()
                except FileNotFoundError:
                    continue
                _reject_link(path, info)
                if not stat.S_ISREG(info.st_mode):
                    raise SnapshotRegistryError(f'索引清理目标不是普通文件：{path}')
                yield path, info


def _inventory(root: Path, roots: list[Path]):
    output = get_output_dir().absolute()
    snapshots = output / 'verified_snapshots'
    # Freeze the names, heads and publication receipts together. Measure files outside the publication lock.
    with snapshot_publication_scope():
        pointers = {path: get_current_snapshot(path) for path in roots}
        snapshot_paths = settled_snapshot_directories(snapshots) if _directory(snapshots) else []
        pending_retirements, recorded = snapshot_retention_inventory(root)
    _sources(pointers)
    active_generations = {Path(pointer['generation_path']).name for pointer in pointers.values() if pointer is not None}
    categories = {id: dict(id=id, label=label, description=description, bytes=0, files=0, cleanup_bytes=0, locations=[])
                  for id, label, description in _CATEGORIES}
    locations = {id: {} for id, _, _ in _CATEGORIES}
    targets = []
    snapshot_history = []
    untracked_stats = dict(
        cleanable_count=0,
        cleanable_bytes=0,
        pending_count=0,
        pending_bytes=0,
        unowned_count=0,
        unowned_bytes=0,
        locations=[],
    )
    def add(category, info, location):
        categories[category]['bytes'] += info.st_size
        categories[category]['files'] += 1
        locations[category][location] = dict(path=str(location), kind='directory')
    for account_root in roots:
        for path, info in _files(account_root):
            relative = path.relative_to(account_root)
            location = account_root / relative.parts[0] if len(relative.parts) > 1 else account_root
            if _is_search_index(path, account_root):
                category = 'indexes'
                targets.append((path, info))
                categories[category]['cleanup_bytes'] += info.st_size
            elif path.parent == account_root and path.name in _MEDIA_INDEX_NAMES:
                category = 'indexes'
            elif relative.parts[0] == 'resource':
                category = 'media'
            elif path.parent == account_root and re.search(r'\.(?:db|sqlite3?)(?:-(?:wal|shm|journal))?$', path.name):
                category = 'databases'
            else:
                category = 'other'
            add(category, info, location)
    family = canonical_account_name(root.name)
    # These sibling directories have the same account-family ownership as the
    # existing account deletion flow, but storage management only measures them.
    for folder, category in (('exports', 'other'), ('avatar_cache', 'media'), ('account_backups', 'snapshots')):
        parent = output / folder
        if _directory(parent):
            for candidate in parent.iterdir():
                if canonical_account_name(candidate.name) == family:
                    for path, info in _files(candidate):
                        add(category, info, parent)
    for candidate in root.parent.iterdir():
        if candidate not in roots and canonical_account_name(candidate.name) == family:
            for path, info in _files(candidate):
                add('snapshots', info, root.parent)
    for retired in pending_retirements:
        for path, info in _files(retired):
            add('snapshots', info, retired.parent)
    for snapshot in sorted(snapshot_paths):
        if not _directory(snapshot) or not (_GENERATION.fullmatch(snapshot.name) or snapshot.name.startswith('.snapshot-')):
            raise SnapshotRegistryError(f'Unknown snapshot entry: {snapshot}')
        owner_path, manifest_path = snapshot / 'ownership.json', snapshot / 'manifest.json'
        _check_ancestors(owner_path)
        _check_ancestors(manifest_path)
        has_owner = owner_path.exists()
        owner = _read_json(owner_path) if has_owner else _read_json(manifest_path)
        owner_name = owner.get('account')
        if not isinstance(owner_name, str) or not _safe_account_name(owner_name):
            raise SnapshotRegistryError(f'Snapshot account ownership is invalid: {snapshot}')
        if has_owner:
            source = owner.get('source_db_storage_path')
            if type(owner.get('version')) is not int or owner['version'] != 1 or not isinstance(source, str) or not Path(source).is_absolute():
                raise SnapshotRegistryError(f'Snapshot ownership metadata is invalid: {snapshot}')
        if canonical_account_name(owner_name) != family:
            continue
        if not untracked_stats['locations']:
            untracked_stats['locations'] = [dict(path=str(snapshots), kind='directory')]
        history = None
        is_untracked_cleanable = False
        is_untracked_pending = False
        is_untracked_unowned = False
        if manifest_path.exists():
            manifest = _read_json(manifest_path)
            if has_owner and is_interrupted_discard_manifest(
                snapshot, manifest, owner_name,
                active=active_generations, published=recorded,
            ):
                is_untracked_pending = True
                untracked_stats['pending_count'] += 1
            else:
                if manifest.get('account') != owner_name or manifest.get('generation_path') != str(snapshot):
                    raise SnapshotRegistryError(f'Snapshot ownership and manifest disagree: {snapshot}')
                if _GENERATION.fullmatch(snapshot.name) and manifest.get('status') == 'success':
                    observed_at = parse_snapshot_observed_at(manifest, snapshot)
                    active = snapshot.name in active_generations
                    untracked = not active and snapshot.name not in recorded
                    unowned = not has_owner
                    history = dict(id=snapshot.name, active=active, untracked=untracked, unowned=unowned,
                                   bytes=0, files=0, observed_at=observed_at)
                    snapshot_history.append(history)
                    if untracked:
                        if has_owner:
                            is_untracked_cleanable = True
                            untracked_stats['cleanable_count'] += 1
                        else:
                            is_untracked_unowned = True
                            untracked_stats['unowned_count'] += 1
        elif has_owner and _DISCARD_GENERATION.fullmatch(snapshot.name):
            is_untracked_pending = True
            untracked_stats['pending_count'] += 1
        for path, info in _files(snapshot):
            add('snapshots', info, snapshots)
            if history is not None:
                history['bytes'] += info.st_size
                history['files'] += 1
                if is_untracked_cleanable:
                    untracked_stats['cleanable_bytes'] += info.st_size
                elif is_untracked_unowned:
                    untracked_stats['unowned_bytes'] += info.st_size
            elif is_untracked_pending:
                untracked_stats['pending_bytes'] += info.st_size
    ai_root = output / 'ai'
    account_hashes = {hashlib.sha256(account.encode()).hexdigest() for account in {family, *(path.name for path in roots)}}
    for account_hash in account_hashes:
        library = ai_root / 'library' / account_hash
        for path, info in _files(library):
            add('library', info, ai_root / 'library')
    semantic_names = {account_hash + '.sqlite3' + suffix for account_hash in account_hashes
                      for suffix in ('', '-wal', '-shm', '-journal')}
    for path, info in _files(output / 'local_search' / 'indexes'):
        if path.name in semantic_names:
            add('indexes', info, output / 'local_search' / 'indexes')
    for id, paths in locations.items():
        categories[id]['locations'] = [paths[path] for path in sorted(paths)]
    shared = dict(bytes=0, files=0, locations=[], description='共享 AI 数据库、本地检索状态和检查点；不能按账号拆分物理文件，保留且不计入账号合计。不含独立安装的模型。')
    shared_locations = {}
    for parent, exclude in ((ai_root, {'library'}), (output / 'local_search', {'indexes'})):
        for path, info in _files(parent, exclude=exclude):
            shared['bytes'] += info.st_size
            shared['files'] += 1
            shared_locations[parent] = dict(path=str(parent), kind='directory')
    shared['locations'] = [shared_locations[path] for path in sorted(shared_locations)]
    snapshot_history.sort(key=lambda row: (row['active'], row['observed_at'] is not None, row['observed_at']),
                          reverse=True)
    return list(categories.values()), targets, shared, snapshot_history, len(pending_retirements), untracked_stats


def _account_family_names(root: Path, roots: list[Path]) -> list[str]:
    family = canonical_account_name(root.name)
    return sorted({root.name, family, *(path.name for path in roots)})


def _validate_operation_id(operation_id: str | None) -> str | None:
    if operation_id is None:
        return None
    if not isinstance(operation_id, str) or not _OPERATION_ID_RE.fullmatch(operation_id):
        raise HTTPException(422, {'code': 'invalid_operation_id', 'message': '清理任务标识无效。'})
    return operation_id


def _cleanup_registry_key(root: Path, operation_id: str) -> tuple[str, str]:
    family_key = os.path.normcase(str(root.parent.absolute() / canonical_account_name(root.name)))
    return family_key, operation_id


@contextmanager
def _cleanup_cancellation_scope(
    root: Path,
    operation_id: str | None = None,
    cancel_event: threading.Event | None = None,
):
    op_id = _validate_operation_id(operation_id)
    event = cancel_event or threading.Event()
    key = _cleanup_registry_key(root, op_id) if op_id else None
    if key is not None:
        with _ACTIVE_CLEANUPS_LOCK:
            if key in _ACTIVE_CLEANUPS:
                raise HTTPException(409, {'code': 'storage_cleanup_duplicate', 'message': '相同的清理任务标识已在执行中。'})
            _ACTIVE_CLEANUPS[key] = event
    try:
        yield event
    finally:
        if key is not None:
            with _ACTIVE_CLEANUPS_LOCK:
                if _ACTIVE_CLEANUPS.get(key) is event:
                    del _ACTIVE_CLEANUPS[key]


def cancel_storage_cleanup(account: str, operation_id: str) -> dict:
    root, _ = _account_roots(account)
    op_id = _validate_operation_id(operation_id)
    assert op_id is not None
    key = _cleanup_registry_key(root, op_id)
    with _ACTIVE_CLEANUPS_LOCK:
        event = _ACTIVE_CLEANUPS.get(key)
        if event is not None:
            event.set()
            cancelled = True
        else:
            cancelled = False
    return {
        'status': 'success',
        'account': root.name,
        'operation_id': op_id,
        'cancelled': cancelled,
    }


def _make_cleanup_checkpoint(
    cancel_event: threading.Event | None,
    *,
    request_epoch: int | None = None,
    extra_checkpoint: Callable[[], None] | None = None,
) -> Callable[[], None]:
    def check() -> None:
        if request_epoch is not None:
            from .credential_vault import get_credential_vault
            if not get_credential_vault().request_epoch_is_current(request_epoch):
                raise HTTPException(423, {'code': 'APP_LOCK_LOCKED', 'detail': '应用已锁定，已中止清理操作。'})
        if cancel_event is not None and cancel_event.is_set():
            raise StorageCleanupCancelled('清理操作已取消。')
        if extra_checkpoint is not None:
            extra_checkpoint()
            if cancel_event is not None and cancel_event.is_set():
                raise StorageCleanupCancelled('清理操作已取消。')
    return check


def _sqlite_bundle_bytes(db_path: Path) -> int:
    total = 0
    for suffix in ('', '-wal', '-shm', '-journal'):
        candidate = db_path.with_name(db_path.name + suffix)
        _check_ancestors(candidate)
        try:
            info = candidate.lstat()
        except FileNotFoundError:
            continue
        _reject_link(candidate, info)
        if not stat.S_ISREG(info.st_mode):
            raise SnapshotRegistryError(f'SQLite 存储文件不是普通文件：{candidate}')
        total += info.st_size
    return total


def _ai_store_lock_for_path(ai_db_path: Path):
    ai_service_mod = sys.modules.get('wechat_decrypt_tool.ai.service')
    svc = getattr(ai_service_mod, '_service', None) if ai_service_mod is not None else None
    store = getattr(svc, 'store', None) if svc is not None else None
    if store is not None:
        try:
            if os.path.normcase(str(Path(store.path).resolve(strict=False))) == os.path.normcase(
                str(ai_db_path.resolve(strict=False))
            ):
                return store.lock
        except OSError as error:
            logger.warning('Failed to compare AIStore path with %s: %s', ai_db_path, error)
    return _AI_OCR_FALLBACK_LOCK


def _ocr_cache_inventory(root: Path, roots: list[Path], *, busy: str) -> dict[str, Any]:
    from .sqlite_diagnostics import open_sqlite_readonly

    ai_db_path = get_output_dir().absolute() / 'ai' / 'ai.sqlite3'
    _check_ancestors(ai_db_path)
    exists = False
    try:
        info = ai_db_path.lstat()
        _reject_link(ai_db_path, info)
        if not stat.S_ISREG(info.st_mode):
            raise SnapshotRegistryError(f'AI 数据库路径不是普通文件：{ai_db_path}')
        exists = True
    except FileNotFoundError:
        exists = False

    record_count = 0
    estimated_bytes = 0
    database_bytes = 0
    if exists:
        database_bytes = _sqlite_bundle_bytes(ai_db_path)
        account_names = _account_family_names(root, roots)
        placeholders = ','.join('?' for _ in account_names)
        try:
            with closing(open_sqlite_readonly(ai_db_path)) as db:
                tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                if 'records' in tables:
                    row = db.execute(
                        f"SELECT COUNT(*), COALESCE(SUM("
                        f"LENGTH(CAST(kind AS BLOB)) + LENGTH(CAST(id AS BLOB)) + "
                        f"LENGTH(CAST(account AS BLOB)) + LENGTH(CAST(body AS BLOB)) + 8"
                        f"), 0) FROM records WHERE kind = 'local_media_text' AND account IN ({placeholders})",
                        account_names,
                    ).fetchone()
                    record_count = int(row[0] or 0)
                    estimated_bytes = int(row[1] or 0)
                if 'records_fts_map' in tables and 'records_fts' in tables:
                    fts_row = db.execute(
                        f"SELECT COALESCE(SUM(LENGTH(CAST(f.text AS BLOB))), 0) "
                        f"FROM records_fts f JOIN records_fts_map m ON m.fts_rowid = f.rowid "
                        f"WHERE m.kind = 'local_media_text' AND m.account IN ({placeholders})",
                        account_names,
                    ).fetchone()
                    estimated_bytes += int(fts_row[0] or 0)
        except sqlite3.Error as exc:
            raise ValueError(f'无法读取 AI 数据库中的 OCR/文档缓存统计（{ai_db_path}）：{exc}') from exc

    return {
        'id': 'ocr_cache',
        'label': 'OCR 与文档抽取缓存',
        'description': 'ai.sqlite3 内本账号的 local_media_text 文本抽取/OCR 缓存及其全文索引估算体积（位于共享 AI 数据库内，不计入上方账号文件合计）。',
        'scope': 'account_in_shared_db',
        'bytes': estimated_bytes,
        'files': 1 if record_count > 0 else 0,
        'records': record_count,
        'database_bytes': database_bytes,
        'estimated': True,
        'cleanable': True,
        'available': record_count > 0 and not busy,
        'reason': busy or ('' if record_count > 0 else '没有可清理的 OCR/文档缓存。'),
        'locations': [{'path': str(ai_db_path), 'kind': 'file'}] if exists else [],
        'action_label': '清理 OCR/文档缓存',
        'safety_note': '可自动重建，仅清理本账号的 OCR/文档正文缓存及对应搜索索引，不影响聊天、资料夹、事项、记忆与配置。',
    }


def _voice_batch_busy_reason(roots: list[Path]) -> str:
    vt_mod = sys.modules.get('wechat_decrypt_tool.voice_transcription')
    manager = getattr(vt_mod, 'VOICE_TRANSCRIPTION_BATCH_MANAGER', None) if vt_mod is not None else None
    if manager is None:
        return ''
    account_names = {path.name for path in roots}
    with manager._lock:
        for job in manager._jobs.values():
            if str(job.get('account') or '') in account_names and job.get('status') in {'queued', 'running'}:
                return '该账号正在批量语音转写，请等待完成或先取消后再清理。'
    return ''


def _voice_transcript_cache_targets(roots: list[Path]) -> tuple[list[tuple[Path, os.stat_result]], int, list[dict[str, str]]]:
    from .sqlite_diagnostics import open_sqlite_readonly

    targets: list[tuple[Path, os.stat_result]] = []
    locations: dict[Path, dict[str, str]] = {}
    record_count = 0
    for account_root in roots:
        cache_dir = account_root / '_cache'
        if not _directory(cache_dir):
            continue
        db_path = cache_dir / 'voice_transcripts.sqlite3'
        db_exists = False
        for filename in _VOICE_CACHE_FILENAMES:
            path = cache_dir / filename
            _check_ancestors(path)
            try:
                info = path.lstat()
            except FileNotFoundError:
                continue
            _reject_link(path, info)
            if not stat.S_ISREG(info.st_mode):
                raise SnapshotRegistryError(f'语音转写缓存目标不是普通文件：{path}')
            targets.append((path, info))
            locations[cache_dir] = {'path': str(cache_dir), 'kind': 'directory'}
            if filename == 'voice_transcripts.sqlite3':
                db_exists = True
        if db_exists:
            try:
                with closing(open_sqlite_readonly(db_path)) as conn:
                    has_table = conn.execute(
                        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'transcript' LIMIT 1"
                    ).fetchone()
                    if has_table:
                        row = conn.execute('SELECT COUNT(*) FROM transcript').fetchone()
                        record_count += int(row[0] or 0) if row else 0
            except sqlite3.Error as exc:
                raise ValueError(f'无法读取语音转写缓存统计（{db_path}）：{exc}') from exc
    return targets, record_count, [locations[path] for path in sorted(locations)]


def _voice_transcript_cache_inventory(roots: list[Path], *, busy: str) -> dict[str, Any]:
    targets, record_count, locations = _voice_transcript_cache_targets(roots)
    voice_busy = busy or _voice_batch_busy_reason(roots)
    total_bytes = sum(info.st_size for _, info in targets)
    return {
        'id': 'voice_transcript_cache',
        'label': '本地语音转写缓存',
        'description': '本账号由本地模型生成的语音转写文本缓存（_cache/voice_transcripts.sqlite3），不含已下载的 ASR 语音模型。',
        'scope': 'account',
        'bytes': total_bytes,
        'files': len(targets),
        'records': record_count,
        'estimated': False,
        'cleanable': True,
        'available': bool(targets) and not voice_busy,
        'reason': voice_busy or ('' if targets else '没有可清理的语音转写缓存。'),
        'locations': locations,
        'action_label': '清理语音转写缓存',
        'safety_note': '可自动重建，仅清理本应用生成的语音转写文本缓存，不删除微信原始语音或已下载的 ASR 模型，不影响聊天、资料夹、事项与配置。',
    }


def _asr_models_inventory() -> dict[str, Any]:
    from .voice_transcription import get_legacy_voice_model_storage_root, get_voice_model_storage_root

    candidate_roots = [get_voice_model_storage_root().absolute(), get_legacy_voice_model_storage_root().absolute()]
    seen_roots: set[str] = set()
    total_bytes = 0
    total_files = 0
    installed_models: list[str] = []
    locations: list[dict[str, str]] = []

    for model_root in candidate_roots:
        if not _directory(model_root):
            continue
        identity = os.path.normcase(str(model_root.resolve()))
        if identity in seen_roots:
            continue
        seen_roots.add(identity)
        locations.append({'path': str(model_root), 'kind': 'directory'})
        for entry in sorted(model_root.iterdir(), key=lambda p: p.name):
            info = entry.lstat()
            _reject_link(entry, info)
            if stat.S_ISDIR(info.st_mode) and not entry.name.startswith('.'):
                if entry.name not in installed_models:
                    installed_models.append(entry.name)
        for _, info in _files(model_root):
            total_bytes += info.st_size
            total_files += 1

    return {
        'id': 'asr_models',
        'label': 'ASR 语音识别模型（共享·保留）',
        'description': '已下载的本地语音识别（ASR）模型目录（跨账号共享，不计入上方账号文件合计），不随缓存清理删除；如需移除单个模型请前往语音转文字设置管理。',
        'scope': 'shared',
        'bytes': total_bytes,
        'files': total_files,
        'installed_models': installed_models,
        'cleanable': False,
        'locations': locations,
    }


def _wrapped_cache_roots(roots: list[Path]) -> list[Path]:
    cache_roots: list[Path] = []
    seen: set[str] = set()
    for account_root in roots:
        candidates = [account_root / '_wrapped' / 'cache']
        snapshot_cache = account_root / '_snapshot_cache'
        if _directory(snapshot_cache):
            for gen_dir in sorted(snapshot_cache.iterdir(), key=lambda p: p.name):
                if _GENERATION.fullmatch(gen_dir.name) and _directory(gen_dir):
                    candidates.append(gen_dir / '_wrapped' / 'cache')
        for cache_root in candidates:
            if not _directory(cache_root):
                continue
            identity = os.path.normcase(str(cache_root.resolve()))
            if identity in seen:
                continue
            seen.add(identity)
            cache_roots.append(cache_root)
    return cache_roots


def _wrapped_cache_targets(roots: list[Path]) -> tuple[list[tuple[Path, os.stat_result]], list[Path], list[dict[str, str]]]:
    cache_roots = _wrapped_cache_roots(roots)
    targets: list[tuple[Path, os.stat_result]] = []
    locations: list[dict[str, str]] = []
    for cache_root in cache_roots:
        has_any = False
        for path, info in _files(cache_root):
            targets.append((path, info))
            has_any = True
        if has_any:
            locations.append({'path': str(cache_root), 'kind': 'directory'})
    return targets, cache_roots, locations


def _wrapped_cache_inventory(roots: list[Path], *, busy: str) -> dict[str, Any]:
    targets, _, locations = _wrapped_cache_targets(roots)
    total_bytes = sum(info.st_size for _, info in targets)
    return {
        'id': 'wrapped_cache',
        'label': '年报渲染缓存',
        'description': '年度报告统计与卡片缓存（_wrapped/cache），保留私聊排除设置（private-chats.json）与已导出年度总结成品。',
        'scope': 'account',
        'bytes': total_bytes,
        'files': len(targets),
        'records': 0,
        'estimated': False,
        'cleanable': True,
        'available': bool(targets) and not busy,
        'reason': busy or ('' if targets else '没有可清理的年报渲染缓存。'),
        'locations': locations,
        'action_label': '清理年报渲染缓存',
        'safety_note': '可自动重建，仅清理年报渲染缓存，保留私聊排除设置与已导出成品，不影响聊天、资料夹、事项与配置。',
    }


def _export_runtime_state(family: str) -> tuple[str, set[str]]:
    busy_reason = ''
    protected_dirs: set[str] = set()

    def record_staging(path_value: Any) -> None:
        if not path_value:
            return
        try:
            protected_dirs.add(os.path.normcase(str(Path(path_value).resolve())))
        except OSError:
            protected_dirs.add(os.path.normcase(str(Path(path_value).absolute())))

    for mod_name, attr_name in (
        ('wechat_decrypt_tool.chat_export_service', 'CHAT_EXPORT_MANAGER'),
        ('wechat_decrypt_tool.sns_export_service', 'SNS_EXPORT_MANAGER'),
    ):
        mod = sys.modules.get(mod_name)
        manager = getattr(mod, attr_name, None) if mod is not None else None
        if manager is None:
            continue
        with manager._lock:
            for job in manager._jobs.values():
                job_account = str(getattr(job, 'account', '') or '')
                if not job_account or canonical_account_name(job_account) != family:
                    continue
                status = str(getattr(job, 'status', '') or '')
                if status in _EXPORT_ACTIVE_STATUSES:
                    busy_reason = '当前账号有导出任务正在执行，请等待完成或取消后再清理导出临时缓存。'
                    record_staging(getattr(job, 'staging_dir', None))
                elif status == 'awaiting_save':
                    record_staging(getattr(job, 'staging_dir', None))

    archive_mod = sys.modules.get('wechat_decrypt_tool.routers.account_archive_export')
    if archive_mod is not None:
        jobs_lock = getattr(archive_mod, '_JOBS_LOCK', None)
        jobs = getattr(archive_mod, '_JOBS', None)
        if jobs_lock is not None and isinstance(jobs, dict):
            with jobs_lock:
                for job in jobs.values():
                    job_account = str(getattr(job, 'account', '') or '')
                    if job_account and canonical_account_name(job_account) == family and getattr(job, 'status', '') in {'queued', 'running'}:
                        busy_reason = '当前账号有归档导出任务正在执行，请等待完成或取消后再清理导出临时缓存。'
                        break

    return busy_reason, protected_dirs


def _export_temp_cache_targets(
    family: str,
    *,
    protected_dirs: set[str],
) -> tuple[list[tuple[Path, os.stat_result]], list[Path], list[dict[str, str]]]:
    exports_parent = get_output_dir().absolute() / 'exports'
    if not _directory(exports_parent):
        return [], [], []

    targets: list[tuple[Path, os.stat_result]] = []
    removable_dirs: list[Path] = []
    locations: dict[Path, dict[str, str]] = {}

    def is_protected(path: Path) -> bool:
        try:
            key = os.path.normcase(str(path.resolve()))
        except OSError:
            key = os.path.normcase(str(path.absolute()))
        return key in protected_dirs

    def collect_temp_tree(tree_root: Path, location_root: Path) -> None:
        if not _directory(tree_root) or is_protected(tree_root):
            return
        removable_dirs.append(tree_root)
        has_files = False
        for file_path, file_info in _files(tree_root):
            targets.append((file_path, file_info))
            has_files = True
        if has_files:
            locations[location_root] = {'path': str(location_root), 'kind': 'directory'}

    for candidate in sorted(exports_parent.iterdir(), key=lambda p: p.name):
        info = candidate.lstat()
        _reject_link(candidate, info)
        if not stat.S_ISDIR(info.st_mode):
            continue
        if not _safe_account_name(candidate.name) or canonical_account_name(candidate.name) != family:
            continue
        for entry in sorted(candidate.iterdir(), key=lambda p: p.name):
            entry_info = entry.lstat()
            _reject_link(entry, entry_info)
            if stat.S_ISREG(entry_info.st_mode):
                if entry.name.endswith(('.part', '.tmp')):
                    targets.append((entry, entry_info))
                    locations[candidate] = {'path': str(candidate), 'kind': 'directory'}
            elif stat.S_ISDIR(entry_info.st_mode):
                if entry.name in _EXPORT_TEMP_DIR_NAMES or entry.name.startswith(_EXPORT_TEMP_DIR_PREFIXES):
                    collect_temp_tree(entry, candidate)
                elif entry.name == '.chat-export-jobs':
                    for job_dir in sorted(entry.iterdir(), key=lambda p: p.name):
                        job_info = job_dir.lstat()
                        _reject_link(job_dir, job_info)
                        if not stat.S_ISDIR(job_info.st_mode) or not _EXPORT_JOB_DIR_RE.fullmatch(job_dir.name):
                            continue
                        job_json = job_dir / 'job.json'
                        _check_ancestors(job_json)
                        job_status: str | None = None
                        if job_json.exists():
                            job_data = _read_json(job_json)
                            raw_status = job_data.get('status') if isinstance(job_data, dict) else None
                            job_status = str(raw_status) if isinstance(raw_status, str) else ''
                        part_file = job_dir / 'result.part'
                        _check_ancestors(part_file)
                        if job_status not in _EXPORT_ACTIVE_STATUSES:
                            try:
                                part_info = part_file.lstat()
                            except FileNotFoundError:
                                part_info = None
                            if part_info is not None:
                                _reject_link(part_file, part_info)
                                if not stat.S_ISREG(part_info.st_mode):
                                    raise SnapshotRegistryError(f'导出临时文件不是普通文件：{part_file}')
                                targets.append((part_file, part_info))
                                locations[entry] = {'path': str(entry), 'kind': 'directory'}
                        staged_dir = job_dir / 'staged'
                        result_zip = job_dir / 'result.zip'
                        is_terminal_stage = job_status in _EXPORT_TERMINAL_STATUSES or (
                            job_status is None and not result_zip.exists()
                        )
                        if is_terminal_stage:
                            collect_temp_tree(staged_dir, entry)

    return targets, removable_dirs, [locations[path] for path in sorted(locations)]


def _export_temp_cache_inventory(root: Path, *, busy: str) -> dict[str, Any]:
    family = canonical_account_name(root.name)
    export_busy, protected_dirs = _export_runtime_state(family)
    effective_busy = busy or export_busy
    targets, _, locations = _export_temp_cache_targets(family, protected_dirs=protected_dirs)
    total_bytes = sum(info.st_size for _, info in targets)
    return {
        'id': 'export_temp_cache',
        'label': '导出临时缓存',
        'description': '导出中断残留的分片文件（.part/.tmp）与已结束任务的暂存目录；绝不包含用户已导出的成品文件与资料夹。',
        'scope': 'account',
        'bytes': total_bytes,
        'files': len(targets),
        'records': 0,
        'estimated': False,
        'cleanable': True,
        'available': bool(targets) and not effective_busy,
        'reason': effective_busy or ('' if targets else '没有可清理的导出临时缓存。'),
        'locations': locations,
        'action_label': '清理导出临时缓存',
        'safety_note': '可自动重建，仅清理导出中断残留的临时缓存与过期暂存目录，绝不删除用户主动导出的成品、资料夹、事项与配置。',
    }


def _prune_empty_directories(roots: list[Path], *, remove_roots: bool) -> None:
    for base in roots:
        if not base.exists() or not _directory(base):
            continue
        subdirs: list[Path] = []
        for directory, directories, _ in os.walk(base, followlinks=False):
            current = Path(directory)
            for name in directories:
                child = current / name
                info = child.lstat()
                _reject_link(child, info)
                subdirs.append(child)
        subdirs.sort(key=lambda p: len(p.parts), reverse=True)
        for subdir in subdirs:
            try:
                if not any(subdir.iterdir()):
                    subdir.rmdir()
            except FileNotFoundError:
                continue
        if remove_roots:
            try:
                if not any(base.iterdir()):
                    base.rmdir()
            except FileNotFoundError:
                continue


def _unlink_allowlisted_targets(
    targets: list[tuple[Path, os.stat_result]],
    *,
    sources: list[Path],
    check_cancel: Callable[[], None],
    label: str,
) -> tuple[int, int, bool]:
    output_root = get_output_dir().absolute()
    identities = {
        parent: parent.lstat()
        for path, _ in targets
        for parent in path.parents
        if parent == output_root or parent.is_relative_to(output_root)
    }
    for path, _ in targets:
        if any(path == source or path.is_relative_to(source) for source in sources):
            raise SnapshotRegistryError(f'{label}路径属于原始来源目录，不能清理：{path}')

    removed_bytes = 0
    removed_files = 0
    if not targets:
        try:
            check_cancel()
        except StorageCleanupCancelled:
            return 0, 0, True
        return 0, 0, False
    for path, expected in targets:
        try:
            check_cancel()
        except StorageCleanupCancelled:
            return removed_files, removed_bytes, True
        try:
            _check_ancestors(path)
            for parent in path.parents:
                if parent in identities and not os.path.samestat(identities[parent], parent.lstat()):
                    raise SnapshotRegistryError(f'清理目录在检查后被替换：{parent}')
            current = path.lstat()
            _reject_link(path, current)
            if not os.path.samestat(expected, current) or (expected.st_size, expected.st_mtime_ns) != (
                current.st_size, current.st_mtime_ns
            ):
                raise SnapshotRegistryError(f'缓存文件在检查后发生变化：{path}')
            path.unlink()
            removed_bytes += expected.st_size
            removed_files += 1
        except (OSError, SnapshotRegistryError) as error:
            failure = {'path': str(path), 'reason': str(error)}
            raise HTTPException(
                500,
                {
                    'code': 'storage_cleanup_failed',
                    'message': f'清理{label}失败（{path.name}）：{error}',
                    'removed_bytes': removed_bytes,
                    'removed_files': removed_files,
                    'failures': [failure],
                },
            ) from error
    return removed_files, removed_bytes, False


def storage_summary(account: str) -> dict:
    from .snapshot_refresh import SNAPSHOT_REFRESH

    root, roots = _account_roots(account)
    require_account_available(root)
    busy = ''
    try:
        require_account_idle(root)
    except SnapshotRegistryError:
        busy = '账号正在同步、读取或运行任务；请结束任务后再清理。'
    lease = begin_account_work(root)
    try:
        with snapshot_file_inventory():
            categories, targets, shared, snapshot_history, pending, untracked_stats = _inventory(root, roots)
            caches = [
                _ocr_cache_inventory(root, roots, busy=busy),
                _voice_transcript_cache_inventory(roots, busy=busy),
                _wrapped_cache_inventory(roots, busy=busy),
                _export_temp_cache_inventory(root, busy=busy),
            ]
            models = [_asr_models_inventory()]
        # Status resolves account DBs; release its read pins within this summary,
        # rather than retaining them in the surrounding HTTP request scope.
        with snapshot_read_scope(independent=True):
            refresh = SNAPSHOT_REFRESH.status(root.name)
        sync = {key: refresh[key] for key in (
            'enabled', 'running', 'user_paused', 'refresh_available', 'unavailable_reason', 'phase',
        )}
        clean_bytes = sum(info.st_size for _, info in targets)
        untracked_live_bytes = untracked_stats['cleanable_bytes']
        untracked_pending_bytes = untracked_stats['pending_bytes']
        return dict(
            account=root.name,
            total_bytes=sum(row['bytes'] for row in categories),
            categories=categories,
            caches=caches,
            caches_total_bytes=sum(item['bytes'] for item in caches),
            models=models,
            cleanup=dict(category='search_index', bytes=clean_bytes, files=len(targets),
                         available=bool(targets) and not busy, reason=busy or ('' if targets else '没有可清理的聊天搜索索引。')),
            sync=sync,
            shared=shared,
            snapshot_history=snapshot_history,
            snapshot_retention=dict(
                keep=KEEP_GENERATIONS,
                pending=pending,
                untracked_count=untracked_stats['cleanable_count'],
                untracked_bytes=untracked_live_bytes + untracked_pending_bytes,
                untracked_live_bytes=untracked_live_bytes,
                untracked_pending=untracked_stats['pending_count'],
                untracked_pending_bytes=untracked_pending_bytes,
                untracked_unowned_count=untracked_stats['unowned_count'],
                untracked_unowned_bytes=untracked_stats['unowned_bytes'],
                locations=untracked_stats['locations'],
            ),
            scope_note='仅统计本应用管理目录中的文件大小，不含微信原始目录和正在构建的快照；文件大小不等同于磁盘实际可释放空间。存放位置按主要文件夹展示，统计仍按账号和分类区分。',
        )
    finally:
        lease.release()


def cleanup_snapshot_history(account: str) -> dict:
    root, _ = _account_roots(account)
    try:
        return dict(account=root.name, **reclaim_snapshot_history(root))
    except SnapshotReclamationError as error:
        raise HTTPException(500, dict(code='snapshot_cleanup_failed', message=str(error),
            removed_generations=error.removed, deferred_generations=error.deferred)) from error


def cleanup_untracked_snapshots(
    account: str,
    *,
    operation_id: str | None = None,
    cancel_event: threading.Event | None = None,
    request_epoch: int | None = None,
    checkpoint: Callable[[], None] | None = None,
) -> dict:
    root, _ = _account_roots(account)
    with _cleanup_cancellation_scope(root, operation_id, cancel_event) as active_event:
        check_cancel = _make_cleanup_checkpoint(active_event, request_epoch=request_epoch, extra_checkpoint=checkpoint)
        try:
            result = reclaim_untracked_snapshots(
                root,
                checkpoint=check_cancel,
                cancel_exceptions=(StorageCleanupCancelled,),
            )
        except SnapshotReclamationError as error:
            raise HTTPException(
                500,
                dict(
                    code='snapshot_cleanup_failed',
                    message=str(error),
                    removed_generations=error.removed,
                    deferred_generations=error.deferred,
                    removed_bytes=error.removed_bytes,
                    removed_files=error.removed_files,
                ),
            ) from error
    return dict(account=root.name, category='untracked_snapshots', **result)


def cleanup_search_indexes(
    account: str,
    *,
    operation_id: str | None = None,
    cancel_event: threading.Event | None = None,
    request_epoch: int | None = None,
    checkpoint: Callable[[], None] | None = None,
) -> dict:
    from .chat_search_index import forget_account_search_index
    root, roots = _account_roots(account)
    removed_bytes = removed_files = 0
    cancelled = False
    with _cleanup_cancellation_scope(root, operation_id, cancel_event) as active_event:
        check_cancel = _make_cleanup_checkpoint(active_event, request_epoch=request_epoch, extra_checkpoint=checkpoint)
        with account_deletion_scope(root):
            try:
                require_account_idle(root)
            except SnapshotRegistryError as error:
                raise HTTPException(409, dict(code='storage_busy', message='账号正在同步、读取或运行任务；请结束任务后再清理。',
                    reason=str(error), removed_bytes=0, removed_files=0)) from error
            with snapshot_publication_scope():
                pointers = {path: get_current_snapshot(path) for path in roots}
            sources = _sources(pointers)
            targets = list(_search_index_files(roots))
            try:
                removed_files, removed_bytes, cancelled = _unlink_allowlisted_targets(
                    targets, sources=sources, check_cancel=check_cancel, label='聊天搜索索引',
                )
            finally:
                if removed_files:
                    for account_root in roots:
                        forget_account_search_index(account_root)
    if cancelled:
        return dict(
            status='cancelled',
            cancelled=True,
            account=root.name,
            category='search_index',
            removed_bytes=removed_bytes,
            removed_files=removed_files,
            note='已取消清理聊天搜索索引。',
        )
    return dict(
        status='success',
        cancelled=False,
        account=root.name,
        category='search_index',
        removed_bytes=removed_bytes,
        removed_files=removed_files,
        note='已移除可重建的聊天搜索索引，下次搜索时重新构建；移除文件大小不等同于磁盘实际释放空间。',
    )


def cleanup_ocr_cache(
    account: str,
    *,
    operation_id: str | None = None,
    cancel_event: threading.Event | None = None,
    request_epoch: int | None = None,
    checkpoint: Callable[[], None] | None = None,
) -> dict:
    from .ai.storage import MAINTENANCE_MAX_DATABASE_BYTES
    from .unified_search import clear_unified_search_caches

    root, roots = _account_roots(account)
    account_names = _account_family_names(root, roots)
    ai_db_path = get_output_dir().absolute() / 'ai' / 'ai.sqlite3'

    with _cleanup_cancellation_scope(root, operation_id, cancel_event) as active_event:
        check_cancel = _make_cleanup_checkpoint(active_event, request_epoch=request_epoch, extra_checkpoint=checkpoint)
        with account_deletion_scope(root):
            try:
                require_account_idle(root)
            except SnapshotRegistryError as error:
                raise HTTPException(409, dict(code='storage_busy', message='账号正在同步、读取或运行任务；请结束任务后再清理。',
                    reason=str(error), removed_bytes=0, removed_files=0, removed_records=0)) from error

            try:
                check_cancel()
            except StorageCleanupCancelled:
                return dict(
                    status='cancelled', cancelled=True, account=root.name, category='ocr_cache',
                    removed_files=0, removed_records=0, removed_bytes=0,
                    before_bytes=0, after_bytes=0, freed_bytes=0, vacuumed=False,
                    note='已取消清理 OCR/文档缓存。',
                )

            _check_ancestors(ai_db_path)
            try:
                info = ai_db_path.lstat()
            except FileNotFoundError:
                return dict(
                    status='success', cancelled=False, account=root.name, category='ocr_cache',
                    removed_files=0, removed_records=0, removed_bytes=0,
                    before_bytes=0, after_bytes=0, freed_bytes=0, vacuumed=False,
                    note='没有可清理的 OCR/文档缓存。',
                )
            _reject_link(ai_db_path, info)
            if not stat.S_ISREG(info.st_mode):
                raise SnapshotRegistryError(f'AI 数据库路径不是普通文件：{ai_db_path}')

            store_lock = _ai_store_lock_for_path(ai_db_path)
            removed_records = 0
            estimated_removed_bytes = 0
            before_bytes = 0
            after_bytes = 0
            vacuumed = False
            committed = False

            with store_lock:
                before_bytes = _sqlite_bundle_bytes(ai_db_path)
                after_bytes = before_bytes
                placeholders = ','.join('?' for _ in account_names)

                try:
                    check_cancel()
                except StorageCleanupCancelled:
                    return dict(
                        status='cancelled', cancelled=True, account=root.name, category='ocr_cache',
                        removed_files=0, removed_records=0, removed_bytes=0,
                        before_bytes=before_bytes, after_bytes=before_bytes, freed_bytes=0, vacuumed=False,
                        note='已取消清理 OCR/文档缓存。',
                    )

                conn: sqlite3.Connection | None = None
                try:
                    conn = sqlite3.connect(ai_db_path, timeout=30, isolation_level=None)
                    conn.row_factory = sqlite3.Row
                    conn.execute('BEGIN IMMEDIATE')
                    tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                    deleted_ids: list[str] = []
                    fts_rowids: list[int] = []
                    if 'records' in tables:
                        rows = conn.execute(
                            f"SELECT id, "
                            f"LENGTH(CAST(kind AS BLOB)) + LENGTH(CAST(id AS BLOB)) + "
                            f"LENGTH(CAST(account AS BLOB)) + LENGTH(CAST(body AS BLOB)) + 8 AS row_bytes "
                            f"FROM records WHERE kind = 'local_media_text' AND account IN ({placeholders})",
                            account_names,
                        ).fetchall()
                        deleted_ids = [str(row['id']) for row in rows]
                        removed_records = len(deleted_ids)
                        estimated_removed_bytes = sum(int(row['row_bytes'] or 0) for row in rows)
                    if 'records_fts_map' in tables:
                        map_rows = conn.execute(
                            f"SELECT id, fts_rowid FROM records_fts_map "
                            f"WHERE kind = 'local_media_text' AND account IN ({placeholders})",
                            account_names,
                        ).fetchall()
                        for mrow in map_rows:
                            rec_id = str(mrow['id'])
                            if rec_id not in deleted_ids:
                                deleted_ids.append(rec_id)
                            if mrow['fts_rowid'] is not None:
                                fts_rowids.append(int(mrow['fts_rowid']))
                        if 'records_fts' in tables and fts_rowids:
                            fts_bytes = conn.execute(
                                f"SELECT COALESCE(SUM(LENGTH(CAST(f.text AS BLOB))), 0) "
                                f"FROM records_fts f JOIN records_fts_map m ON m.fts_rowid = f.rowid "
                                f"WHERE m.kind = 'local_media_text' AND m.account IN ({placeholders})",
                                account_names,
                            ).fetchone()[0]
                            estimated_removed_bytes += int(fts_bytes or 0)

                    check_cancel()

                    if removed_records == 0 and not fts_rowids and not deleted_ids:
                        conn.execute('ROLLBACK')
                        return dict(
                            status='success', cancelled=False, account=root.name, category='ocr_cache',
                            removed_files=0, removed_records=0, removed_bytes=0,
                            before_bytes=before_bytes, after_bytes=before_bytes, freed_bytes=0, vacuumed=False,
                            note='没有可清理的 OCR/文档缓存。',
                        )

                    if 'records' in tables and removed_records:
                        conn.execute(
                            f"DELETE FROM records WHERE kind = 'local_media_text' AND account IN ({placeholders})",
                            account_names,
                        )
                    if 'records_fts_map' in tables:
                        if 'records_fts' in tables and fts_rowids:
                            for idx in range(0, len(fts_rowids), _SQLITE_CHUNK_SIZE):
                                chunk = fts_rowids[idx:idx + _SQLITE_CHUNK_SIZE]
                                marks = ','.join('?' for _ in chunk)
                                conn.execute(f'DELETE FROM records_fts WHERE rowid IN ({marks})', chunk)
                        conn.execute(
                            f"DELETE FROM records_fts_map WHERE kind = 'local_media_text' AND account IN ({placeholders})",
                            account_names,
                        )
                    if 'records_fts_dirty' in tables and deleted_ids:
                        for idx in range(0, len(deleted_ids), _SQLITE_CHUNK_SIZE):
                            chunk = deleted_ids[idx:idx + _SQLITE_CHUNK_SIZE]
                            marks = ','.join('?' for _ in chunk)
                            conn.execute(
                                f"DELETE FROM records_fts_dirty WHERE kind = 'local_media_text' AND id IN ({marks})",
                                chunk,
                            )
                    if 'records_fts_state' in tables:
                        rev_row = conn.execute("SELECT value FROM records_fts_state WHERE key='sync_rev'").fetchone()
                        next_rev = (int(rev_row[0]) + 1) if rev_row and str(rev_row[0]).isdigit() else 2
                        conn.execute(
                            "INSERT OR REPLACE INTO records_fts_state(key, value) VALUES ('sync_rev', ?)",
                            (str(next_rev),),
                        )

                    check_cancel()
                    conn.execute('COMMIT')
                    committed = True
                except StorageCleanupCancelled:
                    if conn is not None and conn.in_transaction:
                        try:
                            conn.execute('ROLLBACK')
                        except sqlite3.Error as rollback_error:
                            logger.warning('Failed to roll back cancelled OCR cache cleanup (%s): %s', ai_db_path, rollback_error)
                    return dict(
                        status='cancelled', cancelled=True, account=root.name, category='ocr_cache',
                        removed_files=0, removed_records=0, removed_bytes=0,
                        before_bytes=before_bytes, after_bytes=before_bytes, freed_bytes=0, vacuumed=False,
                        note='已取消清理 OCR/文档缓存，未改动数据库。',
                    )
                except (OSError, sqlite3.Error) as error:
                    if conn is not None and conn.in_transaction:
                        try:
                            conn.execute('ROLLBACK')
                        except sqlite3.Error as rollback_error:
                            logger.warning('Failed to roll back errored OCR cache cleanup (%s): %s', ai_db_path, rollback_error)
                    raise HTTPException(
                        500,
                        {
                            'code': 'storage_cleanup_failed',
                            'message': f'清理 OCR/文档缓存失败（{ai_db_path.name}）：{error}',
                            'removed_bytes': 0,
                            'removed_files': 0,
                            'removed_records': 0,
                            'failures': [{'path': str(ai_db_path), 'reason': str(error)}],
                        },
                    ) from error
                finally:
                    if conn is not None:
                        conn.close()
                    if committed:
                        clear_unified_search_caches()

                if committed and before_bytes <= MAINTENANCE_MAX_DATABASE_BYTES:
                    vacuum_conn: sqlite3.Connection | None = None
                    try:
                        vacuum_conn = sqlite3.connect(ai_db_path, timeout=30, isolation_level=None)
                        vacuum_conn.execute('PRAGMA journal_mode=WAL')
                        vacuum_conn.execute('PRAGMA wal_checkpoint(TRUNCATE)')
                        vacuum_conn.execute('VACUUM')
                        vacuum_conn.execute('PRAGMA wal_checkpoint(TRUNCATE)')
                        vacuumed = True
                    except (OSError, sqlite3.Error) as error:
                        raise HTTPException(
                            500,
                            {
                                'code': 'storage_cleanup_failed',
                                'message': f'OCR/文档缓存记录已删除，但压缩回收空间失败（{ai_db_path.name}）：{error}',
                                'removed_bytes': estimated_removed_bytes,
                                'removed_files': 0,
                                'removed_records': removed_records,
                                'failures': [{'path': str(ai_db_path), 'reason': str(error)}],
                            },
                        ) from error
                    finally:
                        if vacuum_conn is not None:
                            vacuum_conn.close()

                after_bytes = _sqlite_bundle_bytes(ai_db_path)

    freed_bytes = max(0, before_bytes - after_bytes)
    note = (
        f'已清理 {removed_records} 条本账号 OCR/文档缓存并同步搜索索引，实际回收 {freed_bytes} 字节；'
        '聊天记录、资料夹、事项、记忆与配置不受影响。'
        if vacuumed
        else f'已清理 {removed_records} 条本账号 OCR/文档缓存并同步搜索索引（数据库超过压缩阈值，未执行原地 VACUUM）；'
             '聊天记录、资料夹、事项、记忆与配置不受影响。'
    )
    return dict(
        status='success',
        cancelled=False,
        account=root.name,
        category='ocr_cache',
        removed_files=0,
        removed_records=removed_records,
        removed_bytes=estimated_removed_bytes,
        before_bytes=before_bytes,
        after_bytes=after_bytes,
        freed_bytes=freed_bytes,
        vacuumed=vacuumed,
        note=note,
    )


def cleanup_voice_transcript_cache(
    account: str,
    *,
    operation_id: str | None = None,
    cancel_event: threading.Event | None = None,
    request_epoch: int | None = None,
    checkpoint: Callable[[], None] | None = None,
) -> dict:
    from . import voice_transcription as vt

    root, roots = _account_roots(account)
    removed_bytes = 0
    removed_files = 0
    removed_records = 0
    before_bytes = 0
    cancelled = False

    with _cleanup_cancellation_scope(root, operation_id, cancel_event) as active_event:
        check_cancel = _make_cleanup_checkpoint(active_event, request_epoch=request_epoch, extra_checkpoint=checkpoint)
        with account_deletion_scope(root):
            try:
                require_account_idle(root)
            except SnapshotRegistryError as error:
                raise HTTPException(409, dict(code='storage_busy', message='账号正在同步、读取或运行任务；请结束任务后再清理。',
                    reason=str(error), removed_bytes=0, removed_files=0, removed_records=0)) from error

            with snapshot_publication_scope():
                pointers = {path: get_current_snapshot(path) for path in roots}
            sources = _sources(pointers)

            with vt.VOICE_TRANSCRIPTION_BATCH_MANAGER._lock:
                for account_root in roots:
                    try:
                        vt.VOICE_TRANSCRIPTION_BATCH_MANAGER._raise_if_account_active_unlocked(account_root.name)
                    except vt.VoiceTranscriptionError as error:
                        raise HTTPException(
                            409,
                            dict(code='storage_busy', message=error.user_message, reason=error.code,
                                 removed_bytes=0, removed_files=0, removed_records=0),
                        ) from error

                initial_targets, _, _ = _voice_transcript_cache_targets(roots)
                before_bytes = sum(info.st_size for _, info in initial_targets)
                for path, _ in initial_targets:
                    if any(path == source or path.is_relative_to(source) for source in sources):
                        raise SnapshotRegistryError(f'语音转写缓存路径属于原始来源目录，不能清理：{path}')

                for account_root in roots:
                    try:
                        check_cancel()
                    except StorageCleanupCancelled:
                        cancelled = True
                        break
                    root_targets, _, _ = _voice_transcript_cache_targets([account_root])
                    if not root_targets:
                        continue
                    try:
                        deleted = vt.VOICE_TRANSCRIPTION_BATCH_MANAGER.delete_cache_if_idle(
                            account=account_root.name,
                            account_dir=account_root,
                        )
                    except vt.VoiceTranscriptionError as error:
                        status_code = 409 if error.code == 'batch_busy' else 500
                        code = 'storage_busy' if error.code == 'batch_busy' else 'storage_cleanup_failed'
                        cause = f'（{error.__cause__}）' if error.__cause__ else ''
                        reason = f'{error.user_message}{cause}'
                        raise HTTPException(
                            status_code,
                            {
                                'code': code,
                                'message': reason,
                                'removed_bytes': removed_bytes,
                                'removed_files': removed_files,
                                'removed_records': removed_records,
                                'failures': [{'path': str(account_root / '_cache' / 'voice_transcripts.sqlite3'),
                                              'reason': reason}],
                            },
                        ) from error
                    removed_records += int(deleted.get('deletedRows') or 0)

                    with vt._VOICE_TRANSCRIPT_CACHE_LOCK:
                        account_key = vt._voice_transcript_cache_account_key(account_root)
                        vt._VOICE_TRANSCRIPT_CACHE_EPOCHS[account_key] = int(
                            vt._VOICE_TRANSCRIPT_CACHE_EPOCHS.get(account_key, 0)
                        ) + 1
                        cache_dir = account_root / '_cache'
                        for filename in _VOICE_CACHE_FILENAMES:
                            path = cache_dir / filename
                            try:
                                check_cancel()
                            except StorageCleanupCancelled:
                                cancelled = True
                                break
                            try:
                                _check_ancestors(path)
                                info = path.lstat()
                            except FileNotFoundError:
                                continue
                            except (OSError, SnapshotRegistryError) as error:
                                raise HTTPException(
                                    500,
                                    {
                                        'code': 'storage_cleanup_failed',
                                        'message': f'清理语音转写缓存失败（{path.name}）：{error}',
                                        'removed_bytes': removed_bytes,
                                        'removed_files': removed_files,
                                        'removed_records': removed_records,
                                        'failures': [{'path': str(path), 'reason': str(error)}],
                                    },
                                ) from error
                            _reject_link(path, info)
                            if not stat.S_ISREG(info.st_mode):
                                raise SnapshotRegistryError(f'语音转写缓存目标不是普通文件：{path}')
                            try:
                                path.unlink()
                                removed_bytes += info.st_size
                                removed_files += 1
                            except OSError as error:
                                raise HTTPException(
                                    500,
                                    {
                                        'code': 'storage_cleanup_failed',
                                        'message': f'清理语音转写缓存失败（{path.name}）：{error}',
                                        'removed_bytes': removed_bytes,
                                        'removed_files': removed_files,
                                        'removed_records': removed_records,
                                        'failures': [{'path': str(path), 'reason': str(error)}],
                                    },
                                ) from error
                    if cancelled:
                        break

                remaining_targets, _, _ = _voice_transcript_cache_targets(roots)
                after_bytes = sum(info.st_size for _, info in remaining_targets)

    freed_bytes = max(0, before_bytes - after_bytes)
    if cancelled:
        return dict(
            status='cancelled',
            cancelled=True,
            account=root.name,
            category='voice_transcript_cache',
            removed_files=removed_files,
            removed_records=removed_records,
            removed_bytes=removed_bytes,
            before_bytes=before_bytes,
            after_bytes=after_bytes,
            freed_bytes=freed_bytes,
            note='已取消清理语音转写缓存。',
        )
    return dict(
        status='success',
        cancelled=False,
        account=root.name,
        category='voice_transcript_cache',
        removed_files=removed_files,
        removed_records=removed_records,
        removed_bytes=removed_bytes,
        before_bytes=before_bytes,
        after_bytes=after_bytes,
        freed_bytes=freed_bytes,
        note='已清理本账号可重建的语音转写缓存，已下载的 ASR 模型与微信原始语音保持完整。',
    )


def cleanup_wrapped_cache(
    account: str,
    *,
    operation_id: str | None = None,
    cancel_event: threading.Event | None = None,
    request_epoch: int | None = None,
    checkpoint: Callable[[], None] | None = None,
) -> dict:
    from .wrapped import exclusions as wrapped_exclusions

    root, roots = _account_roots(account)
    with _cleanup_cancellation_scope(root, operation_id, cancel_event) as active_event:
        check_cancel = _make_cleanup_checkpoint(active_event, request_epoch=request_epoch, extra_checkpoint=checkpoint)
        with account_deletion_scope(root):
            try:
                require_account_idle(root)
            except SnapshotRegistryError as error:
                raise HTTPException(409, dict(code='storage_busy', message='账号正在同步、读取或运行任务；请结束任务后再清理。',
                    reason=str(error), removed_bytes=0, removed_files=0)) from error
            with snapshot_publication_scope():
                pointers = {path: get_current_snapshot(path) for path in roots}
            sources = _sources(pointers)
            with wrapped_exclusions._lock:
                targets, cache_roots, _ = _wrapped_cache_targets(roots)
                before_bytes = sum(info.st_size for _, info in targets)
                removed_files, removed_bytes, cancelled = _unlink_allowlisted_targets(
                    targets, sources=sources, check_cancel=check_cancel, label='年报渲染缓存',
                )
                _prune_empty_directories(cache_roots, remove_roots=False)
                remaining_targets, _, _ = _wrapped_cache_targets(roots)
                after_bytes = sum(info.st_size for _, info in remaining_targets)

    freed_bytes = max(0, before_bytes - after_bytes)
    if cancelled:
        return dict(
            status='cancelled',
            cancelled=True,
            account=root.name,
            category='wrapped_cache',
            removed_files=removed_files,
            removed_bytes=removed_bytes,
            before_bytes=before_bytes,
            after_bytes=after_bytes,
            freed_bytes=freed_bytes,
            note='已取消清理年报渲染缓存。',
        )
    return dict(
        status='success',
        cancelled=False,
        account=root.name,
        category='wrapped_cache',
        removed_files=removed_files,
        removed_bytes=removed_bytes,
        before_bytes=before_bytes,
        after_bytes=after_bytes,
        freed_bytes=freed_bytes,
        note='已清理年报渲染缓存，私聊排除设置（private-chats.json）与已导出成品保持完整。',
    )


def cleanup_export_temp_cache(
    account: str,
    *,
    operation_id: str | None = None,
    cancel_event: threading.Event | None = None,
    request_epoch: int | None = None,
    checkpoint: Callable[[], None] | None = None,
) -> dict:
    root, roots = _account_roots(account)
    family = canonical_account_name(root.name)
    with _cleanup_cancellation_scope(root, operation_id, cancel_event) as active_event:
        check_cancel = _make_cleanup_checkpoint(active_event, request_epoch=request_epoch, extra_checkpoint=checkpoint)
        with account_deletion_scope(root):
            try:
                require_account_idle(root)
            except SnapshotRegistryError as error:
                raise HTTPException(409, dict(code='storage_busy', message='账号正在同步、读取或运行任务；请结束任务后再清理。',
                    reason=str(error), removed_bytes=0, removed_files=0)) from error
            export_busy, protected_dirs = _export_runtime_state(family)
            if export_busy:
                raise HTTPException(
                    409,
                    dict(code='storage_busy', message=export_busy, reason='export_active',
                         removed_bytes=0, removed_files=0),
                )
            with snapshot_publication_scope():
                pointers = {path: get_current_snapshot(path) for path in roots}
            sources = _sources(pointers)
            targets, removable_dirs, _ = _export_temp_cache_targets(family, protected_dirs=protected_dirs)
            before_bytes = sum(info.st_size for _, info in targets)
            removed_files, removed_bytes, cancelled = _unlink_allowlisted_targets(
                targets, sources=sources, check_cancel=check_cancel, label='导出临时缓存',
            )
            _prune_empty_directories(removable_dirs, remove_roots=True)
            remaining_targets, _, _ = _export_temp_cache_targets(family, protected_dirs=protected_dirs)
            after_bytes = sum(info.st_size for _, info in remaining_targets)

    freed_bytes = max(0, before_bytes - after_bytes)
    if cancelled:
        return dict(
            status='cancelled',
            cancelled=True,
            account=root.name,
            category='export_temp_cache',
            removed_files=removed_files,
            removed_bytes=removed_bytes,
            before_bytes=before_bytes,
            after_bytes=after_bytes,
            freed_bytes=freed_bytes,
            note='已取消清理导出临时缓存。',
        )
    return dict(
        status='success',
        cancelled=False,
        account=root.name,
        category='export_temp_cache',
        removed_files=removed_files,
        removed_bytes=removed_bytes,
        before_bytes=before_bytes,
        after_bytes=after_bytes,
        freed_bytes=freed_bytes,
        note='已清理导出临时缓存，用户已导出的成品文件与资料夹保持完整。',
    )


def cleanup_storage_category(
    account: str,
    category: str,
    *,
    operation_id: str | None = None,
    cancel_event: threading.Event | None = None,
    request_epoch: int | None = None,
    checkpoint: Callable[[], None] | None = None,
) -> dict:
    if not isinstance(category, str) or category not in ALLOWED_CLEANUP_CATEGORIES:
        raise HTTPException(422, {'code': 'invalid_cleanup_category', 'message': f'不支持清理该存储分类：{category}'})
    if category == 'snapshot_history':
        return cleanup_snapshot_history(account)
    if category == 'untracked_snapshots':
        return cleanup_untracked_snapshots(
            account,
            operation_id=operation_id,
            cancel_event=cancel_event,
            request_epoch=request_epoch,
            checkpoint=checkpoint,
        )
    if category == 'search_index':
        return cleanup_search_indexes(
            account,
            operation_id=operation_id,
            cancel_event=cancel_event,
            request_epoch=request_epoch,
            checkpoint=checkpoint,
        )
    if category == 'ocr_cache':
        return cleanup_ocr_cache(
            account,
            operation_id=operation_id,
            cancel_event=cancel_event,
            request_epoch=request_epoch,
            checkpoint=checkpoint,
        )
    if category == 'voice_transcript_cache':
        return cleanup_voice_transcript_cache(
            account,
            operation_id=operation_id,
            cancel_event=cancel_event,
            request_epoch=request_epoch,
            checkpoint=checkpoint,
        )
    if category == 'wrapped_cache':
        return cleanup_wrapped_cache(
            account,
            operation_id=operation_id,
            cancel_event=cancel_event,
            request_epoch=request_epoch,
            checkpoint=checkpoint,
        )
    return cleanup_export_temp_cache(
        account,
        operation_id=operation_id,
        cancel_event=cancel_event,
        request_epoch=request_epoch,
        checkpoint=checkpoint,
    )
