"""Retire only proven former publications, never unclassified generations."""
from __future__ import annotations

from contextlib import contextmanager
import errno
import json
import os
from pathlib import Path
import re
import stat
import tempfile
import threading
from typing import Callable

from .account_identity import canonical_account_name, is_internal_account_directory_name
from .app_paths import get_output_dir
from .snapshot_file_protection import remove_snapshot_tree
from .snapshot_registry import (
    SnapshotDatabaseBusy, SnapshotRegistryError, _GENERATION_NAME, _POINTER_NAME, _account_root, _check_ancestors, _read_json, _reject_link,
    _generation_account, _validate_generation, begin_account_work, get_current_snapshot, is_snapshot_generation_in_flight,
    read_snapshot_ownership, require_snapshot_generation_idle, settled_snapshot_directories, snapshot_publication_scope,
)


KEEP_GENERATIONS = 3
_DISCARD_GENERATION_NAME = re.compile(r'\.snapshot-discard-[0-9a-f]{32}\Z')
_FILES = threading.RLock()


class SnapshotReclamationError(SnapshotRegistryError):
    def __init__(
        self,
        error: Exception,
        removed: list[str],
        deferred: list[str],
        *,
        removed_bytes: int = 0,
        removed_files: int = 0,
    ):
        super().__init__(f'Snapshot retention stopped after removing {len(removed)} generation(s): {error}')
        self.removed = removed
        self.deferred = deferred
        self.removed_bytes = removed_bytes
        self.removed_files = removed_files


class SnapshotCandidateCleanupError(SnapshotRegistryError):
    stage = 'cleanup'


@contextmanager
def snapshot_file_inventory():
    """Keep a retention detach from racing a filesystem inventory."""
    with _FILES:
        yield


def _retention_root() -> Path:
    root = (get_output_dir() / '.snapshot-retention').absolute()
    _check_ancestors(root)
    return root


def _is_account(value) -> bool:
    return (isinstance(value, str) and not is_internal_account_directory_name(value)
            and value not in {'.', '..'} and not any(ch in value for ch in '/\\:\x00'))


def _load(root: Path) -> dict:
    path = root / 'ledger.json'
    try:
        path.lstat()
    except FileNotFoundError:
        if root.exists():
            for entry in root.iterdir():
                info = entry.lstat()
                _reject_link(entry, info)
                if not stat.S_ISREG(info.st_mode) or not re.fullmatch(r'\.ledger-[a-z0-9_]+\.tmp', entry.name):
                    raise SnapshotRegistryError('Snapshot retention ledger is missing from a non-empty directory')
        accounts = get_output_dir().absolute() / 'databases'
        _check_ancestors(accounts)
        if accounts.exists():
            for account in accounts.iterdir():
                if not _is_account(account.name):
                    continue
                pointer = account / _POINTER_NAME
                if pointer.exists():
                    _check_ancestors(pointer)
                    if 'retention_sequence' in _read_json(pointer):
                        raise SnapshotRegistryError('Snapshot retention ledger is missing for existing publications')
        return {'version': 1, 'sequence': 0, 'published': {}}
    data = _read_json(path)
    if (set(data) != {'version', 'sequence', 'published'} or type(data['version']) is not int
            or data['version'] != 1 or type(data['sequence']) is not int or data['sequence'] < 0
            or not isinstance(data['published'], dict)):
        raise SnapshotRegistryError('Invalid snapshot retention ledger')
    for name, row in data['published'].items():
        if (not _GENERATION_NAME.fullmatch(name) or not isinstance(row, dict)
                or set(row) != {'account', 'sequence', 'device', 'inode', 'retiring'}
                or not _is_account(row['account']) or type(row['sequence']) is not int
                or not 1 <= row['sequence'] <= data['sequence']
                or any(type(row[key]) is not int or row[key] < 0 for key in ('device', 'inode'))
                or row['inode'] == 0
                or type(row['retiring']) is not bool):
            raise SnapshotRegistryError(f'Invalid snapshot retention receipt: {name}')
    return data


def _save(root: Path, data: dict) -> None:
    root.mkdir(parents=True, exist_ok=True)
    pending = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=root,
                                         prefix='.ledger-', suffix='.tmp', delete=False) as stream:
            pending = Path(stream.name)
            json.dump(data, stream, ensure_ascii=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(pending, root / 'ledger.json')
        pending = None
    finally:
        if pending is not None:
            pending.unlink(missing_ok=True)


def reserve_publication_order(previous: dict | None) -> int:
    """Called with publication locked, before replacing the current pointer."""
    root = _retention_root()
    data = _load(root)
    if previous is not None and 'retention_sequence' in previous:
        path = get_output_dir().absolute() / previous['generation_path']
        info = path.lstat()
        if info.st_ino <= 0:
            raise SnapshotRegistryError(f'Filesystem did not provide a snapshot directory identity: {path.name}')
        order = previous['retention_sequence']
        if order > data['sequence']:
            raise SnapshotRegistryError('Current publication is ahead of the retention ledger')
        row = {'account': previous['generation_account'], 'sequence': order,
               'device': info.st_dev, 'inode': info.st_ino, 'retiring': False}
        prior = data['published'].get(path.name)
        if prior is not None:
            if any(prior[key] != row[key] for key in ('account', 'device', 'inode')):
                raise SnapshotRegistryError(f'Published generation identity changed: {path.name}')
            row['sequence'] = max(row['sequence'], prior['sequence'])
        data['published'][path.name] = row
    data['sequence'] += 1
    _save(root, data)
    return data['sequence']


def _family_roots(account: Path):
    family = canonical_account_name(account.name)
    for root in account.parent.iterdir():
        if not _is_account(root.name) or canonical_account_name(root.name) != family:
            continue
        _account_root(root)
        if not root.is_dir():
            raise SnapshotRegistryError(f'Invalid snapshot account directory: {root}')
        yield root


def _current(account: Path) -> dict[str, int]:
    result: dict[str, int] = {}
    for root in _family_roots(account):
        pointer = get_current_snapshot(root)
        if pointer is not None:
            name = Path(pointer['generation_path']).name
            result[name] = max(result.get(name, 0), pointer.get('retention_sequence', 0))
    return result


def _exists(path: Path, row: dict) -> bool:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    _reject_link(path, info)
    if not stat.S_ISDIR(info.st_mode) or (info.st_dev, info.st_ino) != (row['device'], row['inode']):
        raise SnapshotRegistryError(f'Retention directory identity changed: {path.name}')
    return True


def _measure_and_check_tree(path: Path) -> tuple[int, int]:
    def failed(exc):
        raise exc
    file_count = 0
    total_bytes = 0
    for parent, dirs, files in os.walk(path, followlinks=False, onerror=failed):
        for name in dirs + files:
            child = Path(parent) / name
            info = child.lstat()
            _reject_link(child, info)
            if name in dirs:
                if not stat.S_ISDIR(info.st_mode):
                    raise SnapshotRegistryError(f'Invalid directory in retiring snapshot: {child}')
            else:
                if not stat.S_ISREG(info.st_mode):
                    raise SnapshotRegistryError(f'Invalid file in retiring snapshot: {child}')
                file_count += 1
                total_bytes += info.st_size
    return file_count, total_bytes


def _check_tree(path: Path) -> None:
    _measure_and_check_tree(path)


def _check_not_source_path(target: Path, source_path: str) -> None:
    source = Path(source_path).resolve()
    resolved_target = target.resolve()
    if resolved_target == source or resolved_target.is_relative_to(source) or source.is_relative_to(resolved_target):
        raise SnapshotRegistryError(f'Snapshot cleanup target overlaps original source path: {target}')


def _sharing_error(error: OSError) -> bool:
    return getattr(error, 'winerror', None) in {32, 33} or error.errno == errno.EBUSY


def _has_windows_open_handle(root: Path) -> bool:
    """Confirm whether a Windows ERROR_ACCESS_DENIED (5) is caused by an open handle under root."""
    if os.name != 'nt':
        return False
    import pywintypes
    import win32con
    import win32file

    flags_file = win32file.FILE_FLAG_OPEN_REPARSE_POINT
    flags_dir = win32file.FILE_FLAG_BACKUP_SEMANTICS | win32file.FILE_FLAG_OPEN_REPARSE_POINT

    def probe(path: Path, is_dir: bool, nlink: int) -> bool:
        flags = flags_dir if is_dir else flags_file
        # DELETE access checks whether this path itself has an open handle lacking FILE_SHARE_DELETE
        # (e.g., SQLite RO, Python open), without false positives from open hardlink aliases.
        try:
            handle = win32file.CreateFile(
                str(path), win32con.DELETE, 7, None, win32con.OPEN_EXISTING, flags, None,
            )
            handle.Close()
        except pywintypes.error as exc:
            if exc.winerror in (32, 33):
                return True
        # Exclusive read on directories and private (nlink == 1) files also catches handles
        # opened with FILE_SHARE_DELETE (e.g., Explorer, AV scanners, command-line cwd).
        if is_dir or nlink == 1:
            try:
                handle = win32file.CreateFile(
                    str(path), win32con.GENERIC_READ, 0, None, win32con.OPEN_EXISTING, flags, None,
                )
                handle.Close()
            except pywintypes.error as exc:
                if exc.winerror in (32, 33):
                    return True
        return False

    try:
        if probe(root, True, 1):
            return True
        for dirpath, dirs, files in os.walk(root, followlinks=False):
            base = Path(dirpath)
            for name in dirs:
                if probe(base / name, True, 1):
                    return True
            for name in files:
                file_path = base / name
                try:
                    nlink = file_path.lstat().st_nlink
                except OSError:
                    nlink = 1
                if probe(file_path, False, nlink):
                    return True
    except OSError:
        return False
    return False


def _is_sharing_or_windows_busy(error: OSError, *paths: Path) -> bool:
    if _sharing_error(error):
        return True
    if os.name == 'nt' and getattr(error, 'winerror', None) == 5:
        return any(path.exists() and _has_windows_open_handle(path) for path in paths)
    return False


def _path_exists_lstat(path: Path) -> bool:
    try:
        path.lstat()
    except FileNotFoundError:
        return False
    return True


def is_interrupted_discard_manifest(
    detached: Path,
    manifest: dict,
    owner_account: str,
    *,
    active: set[str] | dict[str, int],
    published: set[str] | dict[str, object],
) -> bool:
    """Return True only when a discard directory retains its own unrevoked live manifest."""
    if not _DISCARD_GENERATION_NAME.fullmatch(detached.name):
        return False
    gen_name = 'generation-' + detached.name.removeprefix('.snapshot-discard-')
    live_sibling = detached.parent / gen_name
    if gen_name in active or gen_name in published or is_snapshot_generation_in_flight(live_sibling):
        return False
    if _path_exists_lstat(live_sibling):
        return False
    return (
        manifest.get('account') == owner_account
        and manifest.get('generation_path') == str(live_sibling)
        and manifest.get('status') == 'success'
    )


def _finalize_detached_discard(detached: Path) -> None:
    """Remove ownership.json and the empty discard directory without leaving an unowned directory."""
    owner_path = detached / 'ownership.json'
    owner_bytes = owner_path.read_bytes()
    owner_path.unlink()
    try:
        detached.rmdir()
    except OSError as rmdir_error:
        if detached.exists():
            try:
                owner_path.write_bytes(owner_bytes)
            except OSError as restore_error:
                raise SnapshotRegistryError(
                    f'Failed to restore ownership.json after discard rmdir error ({rmdir_error}): {restore_error}'
                ) from rmdir_error
        raise


def snapshot_retention_inventory(account_dir: Path | None = None) -> tuple[list[Path], set[str]]:
    """Read pending payloads and displaced publication names from the same ledger version."""
    root = _retention_root()
    family = canonical_account_name(account_dir.name) if account_dir is not None else None
    with snapshot_publication_scope():
        rows = _load(root)['published']
        recorded = {name for name, row in rows.items()
                    if family is None or canonical_account_name(row['account']) == family}
        pending = []
        if root.exists():
            for path in root.iterdir():
                if _GENERATION_NAME.fullmatch(path.name):
                    row = rows.get(path.name)
                    if row is None or not row['retiring']:
                        raise SnapshotRegistryError(f'Unrecognized retirement directory: {path.name}')
                    if path.name in recorded and _exists(path, row):
                        pending.append(path)
        return pending, recorded


def retired_snapshot_directories(account_dir: Path | None = None) -> list[Path]:
    return snapshot_retention_inventory(account_dir)[0]


def forget_deleted_account_history(account_dir: Path) -> None:
    """Called only after full account deletion has removed its verified trees."""
    with snapshot_publication_scope():
        root = _retention_root()
        data = _load(root)
        remaining = {name: row for name, row in data['published'].items()
                     if canonical_account_name(row['account']) != canonical_account_name(account_dir.name)}
        if remaining != data['published']:
            data['published'] = remaining
            _save(root, data)


def discard_unpublished_snapshot(account_dir: Path, generation: Path, owner: str, identity: tuple[int, int]) -> None:
    """Discard only the worker's own candidate before it attempts publication."""
    parent = (get_output_dir() / 'verified_snapshots').absolute()
    device, inode = identity
    row = {'device': device, 'inode': inode}
    detached = generation.with_name('.snapshot-discard-' + generation.name.removeprefix('generation-'))
    owner_lease = None
    try:
        with _FILES:
            with snapshot_publication_scope():
                account = _account_root(account_dir)
                _generation_account(account, owner)
                if generation.parent != parent or not _GENERATION_NAME.fullmatch(generation.name) or inode <= 0:
                    raise SnapshotRegistryError('Unrecognized candidate directory or identity')
                owner_lease = begin_account_work(account.parent / owner)
                _check_ancestors(generation)
                if not _exists(generation, row):
                    raise SnapshotRegistryError('Candidate directory is missing')
                if generation.name in _load(_retention_root())['published']:
                    return
                try:
                    roots = list(account.parent.iterdir())
                except FileNotFoundError:
                    roots = []  # A first build need not have a stable account root yet.
                for root in roots:
                    if _is_account(root.name) and owner in {root.name, canonical_account_name(root.name)}:
                        pointer = get_current_snapshot(root)
                        if pointer is not None and Path(pointer['generation_path']).name == generation.name:
                            return
                require_snapshot_generation_idle(generation)
                _check_tree(generation)
                if {entry.name for entry in generation.iterdir()} != {'databases', 'manifest.json', 'ownership.json'}:
                    raise SnapshotRegistryError(f'Unexpected entries in candidate: {generation}')
                owner_record = _read_json(generation / 'ownership.json')
                if owner_record.get('account') != owner or type(owner_record.get('version')) is not int or owner_record['version'] != 1:
                    raise SnapshotRegistryError(f'Candidate ownership changed: {generation}')
                try:
                    detached.lstat()
                except FileNotFoundError:
                    pass
                else:
                    raise SnapshotRegistryError(f'Candidate discard path is already occupied: {detached}')
                # Revoke the path-bound manifest before renaming so a failed detach or removal remains owned staging.
                (generation / 'manifest.json').unlink()
                generation.rename(detached)
                if not _exists(detached, row):
                    raise SnapshotRegistryError('Detached candidate directory is missing')
            remove_snapshot_tree(detached / 'databases')
            _finalize_detached_discard(detached)
    except (OSError, SnapshotRegistryError) as exc:
        raise SnapshotCandidateCleanupError(f'Cannot discard snapshot candidate {generation.name}: {exc}') from exc
    finally:
        if owner_lease is not None:
            owner_lease.release()


def reclaim_snapshot_history(account_dir: Path) -> dict:
    """Reclaim eligible managed generations without blocking readers for recursive I/O."""
    from .chat_search_index import remove_retired_search_index

    account = _account_root(account_dir)
    lease = begin_account_work(account)
    removed: list[str] = []
    deferred: list[str] = []
    try:
        with _FILES:
            root = _retention_root()
            parent = (get_output_dir() / 'verified_snapshots').absolute()
            _check_ancestors(parent)
            family = canonical_account_name(account.name)
            with snapshot_publication_scope():
                rows = _load(root)['published']
                names = [name for name, row in rows.items() if canonical_account_name(row['account']) == family]
            for name in names:
                live, retired = parent / name, root / name
                try:
                    with snapshot_publication_scope():
                        data = _load(root)
                        row = data['published'][name]
                        active = _current(account)
                        if any(sequence > data['sequence'] for sequence in active.values()):
                            raise SnapshotRegistryError('Current publication is ahead of the retention ledger')
                        in_live = _exists(live, row)
                        in_retired = _exists(retired, row)
                        if in_retired and (in_live or not row['retiring'] or name in active):
                            raise SnapshotRegistryError(f'Inconsistent retirement evidence: {name}')
                        if not (in_live or in_retired):
                            if not row['retiring'] or name in active:
                                raise SnapshotRegistryError(f'Published generation is missing: {name}')
                        if in_live:
                            eligible_history = {item: proof['sequence'] for item, proof in data['published'].items()
                                                if (canonical_account_name(proof['account']) == family
                                                    and not proof['retiring'])}
                            for item, order in active.items():
                                eligible_history[item] = max(eligible_history.get(item, 0), order)
                            keep = set(sorted(eligible_history, key=eligible_history.__getitem__, reverse=True)[:KEEP_GENERATIONS])
                            if not active or name in active or name in keep:
                                continue
                            try:
                                require_snapshot_generation_idle(live)
                            except SnapshotRegistryError:
                                deferred.append(name)
                                continue
                            try:
                                _validate_generation(account, live, row['account'])
                            except SnapshotDatabaseBusy:
                                deferred.append(name)
                                continue
                            owner = _read_json(live / 'ownership.json')
                            if (type(owner.get('version')) is not int or owner['version'] != 1
                                    or owner.get('account') != row['account']):
                                raise SnapshotRegistryError(f'Retention ownership disagrees with publication: {name}')
                            _check_tree(live)
                            row['retiring'] = True
                            _save(root, data)
                            os.rename(live, retired)
                    for alias in _family_roots(account):
                        remove_retired_search_index(alias, name)
                    if in_live or in_retired:
                        _check_tree(retired)
                        remove_snapshot_tree(retired)
                        removed.append(name)
                    with snapshot_publication_scope():
                        data = _load(root)
                        del data['published'][name]
                        _save(root, data)
                except OSError as error:
                    if not _sharing_error(error):
                        raise
                    deferred.append(name)
        return {'removed_generations': removed, 'deferred_generations': deferred}
    except (SnapshotRegistryError, OSError) as error:
        if removed or deferred:
            raise SnapshotReclamationError(error, removed, deferred) from error
        raise
    finally:
        lease.release()


def reclaim_untracked_snapshots(
    account_dir: Path,
    *,
    checkpoint: Callable[[], None] | None = None,
    cancel_exceptions: tuple[type[BaseException], ...] = (),
) -> dict:
    """Explicitly reclaim settled untracked snapshots for one account family.

    Never touches current pointers, ledger-tracked published generations,
    in-flight build/pending candidates, partial staging directories, or any
    generation with active readers or open Windows handles.
    """
    from .chat_search_index import remove_retired_search_index

    account = _account_root(account_dir)
    lease = begin_account_work(account)
    removed: list[str] = []
    deferred: list[str] = []
    removed_bytes = 0
    removed_files = 0
    cancelled = False
    try:
        root = _retention_root()
        parent = (get_output_dir() / 'verified_snapshots').absolute()
        _check_ancestors(parent)
        family = canonical_account_name(account.name)

        candidates: list[tuple[str, str]] = []
        with _FILES:
            with snapshot_publication_scope():
                data = _load(root)
                active = _current(account)
                if any(sequence > data['sequence'] for sequence in active.values()):
                    raise SnapshotRegistryError('Current publication is ahead of the retention ledger')
                published = data['published']
                if parent.exists():
                    parent_info = parent.lstat()
                    _reject_link(parent, parent_info)
                    if not stat.S_ISDIR(parent_info.st_mode):
                        raise SnapshotRegistryError(f'Expected snapshot directory: {parent}')
                    discard_names: list[str] = []
                    live_names: list[str] = []
                    for entry in sorted(settled_snapshot_directories(parent), key=lambda p: p.name):
                        is_discard = bool(_DISCARD_GENERATION_NAME.fullmatch(entry.name))
                        is_live = bool(_GENERATION_NAME.fullmatch(entry.name))
                        if not (is_discard or is_live):
                            continue
                        entry_info = entry.lstat()
                        _reject_link(entry, entry_info)
                        if not stat.S_ISDIR(entry_info.st_mode):
                            raise SnapshotRegistryError(f'Expected snapshot generation directory: {entry}')
                        owner_path = entry / 'ownership.json'
                        manifest_path = entry / 'manifest.json'
                        _check_ancestors(owner_path)
                        _check_ancestors(manifest_path)
                        if is_discard:
                            if not owner_path.exists():
                                continue
                            owner = read_snapshot_ownership(entry)
                            if canonical_account_name(owner['account']) == family:
                                discard_names.append(entry.name)
                            continue
                        if entry.name in active or entry.name in published or is_snapshot_generation_in_flight(entry):
                            continue
                        if not owner_path.exists() or not manifest_path.exists():
                            continue
                        owner = read_snapshot_ownership(entry)
                        if canonical_account_name(owner['account']) != family:
                            continue
                        manifest = _read_json(manifest_path)
                        if manifest.get('status') != 'success':
                            continue
                        live_names.append(entry.name)
                    candidates = [('discard', name) for name in discard_names] + [('live', name) for name in live_names]

        if not candidates and checkpoint is not None:
            try:
                checkpoint()
            except cancel_exceptions:
                return {
                    'status': 'cancelled',
                    'cancelled': True,
                    'removed_generations': removed,
                    'deferred_generations': deferred,
                    'removed_bytes': removed_bytes,
                    'removed_files': removed_files,
                }

        for kind, entry_name in candidates:
            if checkpoint is not None:
                try:
                    checkpoint()
                except cancel_exceptions:
                    cancelled = True
                    break

            with _FILES:
                if kind == 'discard':
                    detached = parent / entry_name
                    gen_name = 'generation-' + entry_name.removeprefix('.snapshot-discard-')
                    live_sibling = parent / gen_name
                    ready = False
                    manifest_files = 0
                    manifest_bytes = 0
                    try:
                        with snapshot_publication_scope():
                            data = _load(root)
                            active = _current(account)
                            if any(sequence > data['sequence'] for sequence in active.values()):
                                raise SnapshotRegistryError('Current publication is ahead of the retention ledger')
                            if (gen_name in active or gen_name in data['published']
                                    or is_snapshot_generation_in_flight(live_sibling)):
                                continue
                            _check_ancestors(detached)
                            try:
                                info = detached.lstat()
                            except FileNotFoundError:
                                continue
                            _reject_link(detached, info)
                            if not stat.S_ISDIR(info.st_mode):
                                raise SnapshotRegistryError(f'Expected detached snapshot directory: {detached}')
                            owner_path = detached / 'ownership.json'
                            manifest_path = detached / 'manifest.json'
                            _check_ancestors(owner_path)
                            _check_ancestors(manifest_path)
                            if not owner_path.exists():
                                raise SnapshotRegistryError(f'Unexpected metadata in detached snapshot directory: {detached}')
                            owner = read_snapshot_ownership(detached)
                            if canonical_account_name(owner['account']) != family:
                                continue
                            _check_not_source_path(detached, owner['source_db_storage_path'])
                            has_manifest = _path_exists_lstat(manifest_path)
                            manifest_info = None
                            if has_manifest:
                                manifest_info = manifest_path.lstat()
                                _reject_link(manifest_path, manifest_info)
                                if not stat.S_ISREG(manifest_info.st_mode):
                                    raise SnapshotRegistryError(f'Unexpected metadata in detached snapshot directory: {detached}')
                                manifest = _read_json(manifest_path)
                                if not is_interrupted_discard_manifest(
                                    detached, manifest, owner['account'],
                                    active=active, published=data['published'],
                                ):
                                    raise SnapshotRegistryError(f'Unexpected metadata in detached snapshot directory: {detached}')
                            allowed_entries = (
                                {'databases', 'ownership.json', 'manifest.json'}
                                if has_manifest
                                else {'databases', 'ownership.json'}
                            )
                            if not {child.name for child in detached.iterdir()} <= allowed_entries:
                                raise SnapshotRegistryError(f'Unexpected entries in detached snapshot directory: {detached}')
                            detached_db_root = detached / 'databases'
                            try:
                                db_root_info = detached_db_root.lstat()
                            except FileNotFoundError:
                                db_root_info = None
                            if db_root_info is not None:
                                _reject_link(detached_db_root, db_root_info)
                                if not stat.S_ISDIR(db_root_info.st_mode):
                                    raise SnapshotRegistryError(
                                        f'Invalid database directory in detached snapshot: {detached_db_root}'
                                    )
                                if not {child.name for child in detached_db_root.iterdir()} <= {owner['account']}:
                                    raise SnapshotRegistryError(
                                        f'Unexpected database directories in detached snapshot: {detached_db_root}'
                                    )
                            try:
                                require_snapshot_generation_idle(live_sibling)
                            except SnapshotRegistryError:
                                deferred.append(gen_name)
                                continue
                            if has_manifest:
                                manifest_path.unlink()
                                manifest_files = 1
                                manifest_bytes = manifest_info.st_size
                            ready = True
                        if not ready:
                            continue
                        for alias in _family_roots(account):
                            remove_retired_search_index(alias, gen_name)
                        gen_files, gen_bytes = _measure_and_check_tree(detached)
                        db_dir = detached / 'databases'
                        if db_dir.exists():
                            remove_snapshot_tree(db_dir)
                        _finalize_detached_discard(detached)
                        removed.append(gen_name)
                        removed_files += gen_files + manifest_files
                        removed_bytes += gen_bytes + manifest_bytes
                    except OSError as error:
                        busy_paths = [detached, *(alias / '_snapshot_cache' / gen_name for alias in _family_roots(account))]
                        if not _is_sharing_or_windows_busy(error, *busy_paths):
                            raise
                        deferred.append(gen_name)
                    continue

                name = entry_name
                live = parent / name
                detached = parent / ('.snapshot-discard-' + name.removeprefix('generation-'))
                detached_ok = False
                gen_files = 0
                gen_bytes = 0
                busy_classified: bool | None = None
                try:
                    with snapshot_publication_scope():
                        data = _load(root)
                        active = _current(account)
                        if any(sequence > data['sequence'] for sequence in active.values()):
                            raise SnapshotRegistryError('Current publication is ahead of the retention ledger')
                        if name in active or name in data['published'] or is_snapshot_generation_in_flight(live):
                            continue
                        _check_ancestors(live)
                        try:
                            info = live.lstat()
                        except FileNotFoundError:
                            continue
                        _reject_link(live, info)
                        if not stat.S_ISDIR(info.st_mode):
                            raise SnapshotRegistryError(f'Expected snapshot generation directory: {live}')
                        if not (live / 'ownership.json').exists() or not (live / 'manifest.json').exists():
                            continue
                        owner = read_snapshot_ownership(live)
                        if canonical_account_name(owner['account']) != family:
                            continue
                        _check_not_source_path(live, owner['source_db_storage_path'])
                        try:
                            require_snapshot_generation_idle(live)
                        except SnapshotRegistryError:
                            deferred.append(name)
                            continue
                        try:
                            validated = _validate_generation(account, live, owner['account'])
                        except SnapshotDatabaseBusy:
                            deferred.append(name)
                            continue
                        if {child.name for child in live.iterdir()} != {'databases', 'manifest.json', 'ownership.json'}:
                            raise SnapshotRegistryError(f'Unexpected entries in untracked snapshot: {live}')
                        gen_files, gen_bytes = _measure_and_check_tree(live)
                        live_db_root = live / 'databases'
                        if {child.name for child in live_db_root.iterdir()} != {owner['account']}:
                            raise SnapshotRegistryError(
                                f'Unexpected database directories in untracked snapshot: {live_db_root}'
                            )
                        live_acct_dir = live_db_root / owner['account']
                        allowed_db_files = set(validated['db_diagnostics']) | {'_source.json'}
                        if not ({child.name for child in live_acct_dir.iterdir()} <= allowed_db_files):
                            raise SnapshotRegistryError(
                                f'Unexpected files in untracked snapshot database directory: {live_acct_dir}'
                            )
                        try:
                            detached.lstat()
                        except FileNotFoundError:
                            pass
                        else:
                            raise SnapshotRegistryError(f'Snapshot discard path is already occupied: {detached}')
                        os.rename(live, detached)
                        try:
                            (detached / 'manifest.json').unlink()
                        except OSError as unlink_error:
                            busy_classified = _is_sharing_or_windows_busy(unlink_error, detached)
                            try:
                                os.rename(detached, live)
                            except OSError as rollback_error:
                                if busy_classified and _is_sharing_or_windows_busy(rollback_error, detached):
                                    deferred.append(name)
                                    continue
                                raise SnapshotRegistryError(
                                    f'Failed to roll back detached snapshot {name} after manifest unlink error ({unlink_error}): {rollback_error}'
                                ) from unlink_error
                            if busy_classified:
                                deferred.append(name)
                                continue
                            raise
                        detached_ok = True
                    if not detached_ok:
                        continue
                    for alias in _family_roots(account):
                        remove_retired_search_index(alias, name)
                    _check_tree(detached)
                    remove_snapshot_tree(detached / 'databases')
                    _finalize_detached_discard(detached)
                    removed.append(name)
                    removed_files += gen_files
                    removed_bytes += gen_bytes
                except OSError as error:
                    if busy_classified is False:
                        raise
                    busy_paths = (
                        [detached, *(alias / '_snapshot_cache' / name for alias in _family_roots(account))]
                        if detached_ok
                        else [live]
                    )
                    if not _is_sharing_or_windows_busy(error, *busy_paths):
                        raise
                    deferred.append(name)

        return {
            'status': 'cancelled' if cancelled else 'success',
            'cancelled': cancelled,
            'removed_generations': removed,
            'deferred_generations': deferred,
            'removed_bytes': removed_bytes,
            'removed_files': removed_files,
        }
    except (SnapshotRegistryError, OSError) as error:
        if removed or deferred:
            raise SnapshotReclamationError(
                error, removed, deferred, removed_bytes=removed_bytes, removed_files=removed_files
            ) from error
        raise
    finally:
        lease.release()
