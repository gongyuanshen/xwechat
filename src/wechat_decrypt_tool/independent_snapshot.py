"""Build verified generations using explicit live-WAL or static capture rules.

Windows databases with an active SHM owner use one committed WAL prefix.
Inactive SHM is locked against reinitialization during ``stable_observation``.
Other sources retain the same strict checks. Neither method is a
transaction across multiple databases. Live capture failures never fall back.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from contextlib import AbstractContextManager, ExitStack, closing, contextmanager, nullcontext
import hashlib
import hmac
import json
import os
from pathlib import Path
import shutil
import stat
from typing import Any, Callable

from .snapshot_file_protection import (
    open_snapshot_file, readonly_snapshot_file, remove_snapshot_tree, seal_snapshot_file,
    separate_copy_reason, snapshot_link_unavailable,
)
from .snapshot_registry import OUTPUT_FINGERPRINT_VERSION, snapshot_build_directory
from .wechat_decrypt import (
    PAGE_SIZE, SQLITE_HEADER, WeChatDatabaseDecryptor, _resolve_page1_key_material,
    scan_account_databases_from_path,
)
from .windows_wal_capture import open_source_file, pin_wal_files


_SOURCE_SIDECARS = ('-wal', '-journal')
_PARALLEL_VERIFY_MIN_BYTES = 8 * 1024 * 1024
_PARALLEL_BUILD_MAX_BYTES = 32 * 1024 * 1024
_PREFIX_MIN_BYTES = 128 * 1024 * 1024
_HASH_RANGE = 32 * 1024 * 1024


class SnapshotBuildError(RuntimeError):
    def __init__(self, stage: str, message: str, *, diagnostics: dict | None = None):
        super().__init__(f"[{stage}] {message}")
        self.stage = stage
        self.diagnostics = diagnostics if diagnostics is not None else {}


class SnapshotVerification:
    """One continuous worker's read proofs. Never stored in a manifest or shared between accounts."""

    def __init__(self) -> None:
        self.prefixes = {}
        self._authenticated: dict[Path, bytes] = {}

    def keep_sources(self, paths: set[Path]) -> None:
        for path in self._authenticated.keys() - paths:
            del self._authenticated[path]
        for path in self.prefixes.keys() - paths - {Path(path.name) for path in paths}:
            del self.prefixes[path]

    def authenticate(self, path: Path, key: bytes, header: bytes | None) -> None:
        if header is None or len(header) != PAGE_SIZE:
            raise SnapshotBuildError('source_changed', f'Database {path.name}: incomplete header during verification')
        # A tag binds both exact inputs to a successful check, without retaining either key or page.
        tag = hmac.digest(key, header, 'sha256')
        if path in self._authenticated and hmac.compare_digest(self._authenticated[path], tag):
            return
        if header.startswith(SQLITE_HEADER) or _resolve_page1_key_material(key, header) is None:
            raise SnapshotBuildError('decrypt', f'Database {path.name}: saved key did not authenticate the observed source')
        self._authenticated[path] = tag


def _reject_link(path: Path, info: os.stat_result) -> None:
    if stat.S_ISLNK(info.st_mode) or (
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    ):
        raise SnapshotBuildError("validation", f"Linked paths are not accepted: {path}")


def _check_ancestors(path: Path) -> None:
    for part in (*reversed(path.parents), path):
        try:
            info = part.lstat()
        except FileNotFoundError:
            continue
        _reject_link(part, info)


def _source_inventory(root: Path) -> list[str]:
    names = []
    directories = [root]
    while directories:
        directory = directories.pop()
        _reject_link(directory, directory.lstat())
        with os.scandir(directory) as entries:
            for entry in entries:
                path = Path(entry.path)
                tracked = entry.name.lower().endswith((".db", ".db-wal", ".db-journal"))
                # Windows directory entries carry attributes even if a transient ReplaceFile
                # scratch file vanishes. Recheck tracked files and every directory by name.
                info = path.lstat() if tracked else entry.stat(follow_symlinks=False)
                _reject_link(path, info)
                if stat.S_ISDIR(info.st_mode):
                    directories.append(path)
                elif tracked:
                    if not stat.S_ISREG(info.st_mode):
                        raise SnapshotBuildError("validation", f"Source is not a regular file: {path}")
                    names.append(path.relative_to(root).as_posix())
    # Windows path keys ignore case even on an NTFS directory that allows both names.
    if len({name.casefold() for name in names}) != len(names):
        raise SnapshotBuildError('validation', 'Source files have colliding case-insensitive paths')
    return sorted(names)


def _read_chunks(stream, *, limit: int | None = None, checkpoint: Callable[[], None] | None = None):
    """Consume each view before the next read reuses its storage."""
    buffer = memoryview(bytearray(256 * 1024))
    while limit is None or limit > 0:
        if checkpoint is not None:
            checkpoint()
        count = stream.readinto(buffer[:limit])
        if checkpoint is not None:
            checkpoint()
        if count == 0:
            if limit is not None:
                raise SnapshotBuildError('source_changed', f'Pinned source was truncated: {stream.name}')
            return
        if limit is not None:
            limit -= count
        yield buffer[:count]


def _observe_header(headers: dict[Path, bytes], path: Path, chunk: memoryview) -> None:
    header = headers.get(path, b'')
    if len(header) < PAGE_SIZE:
        headers[path] = header + chunk[:PAGE_SIZE - len(header)]


def _stream_digest(path, stream, size, *, prefixes, limit=None, checkpoint=None, headers=None, output=None):
    """Every range is read and hashed. Previous SHA-256 states only predict where to start."""
    if prefixes is None or size < _PREFIX_MIN_BYTES or path.suffix.lower() != '.db' or output is not None:
        digest = hashlib.sha256()
        consumed = 0
        for chunk in _read_chunks(stream, limit=limit, checkpoint=checkpoint):
            if headers is not None:
                _observe_header(headers, path, chunk)
            if output is not None:
                output.write(chunk)
            digest.update(chunk)
            consumed += len(chunk)
        return consumed, digest.hexdigest()

    def extend(reader, index, prefix):
        offset = index * _HASH_RANGE
        reader.seek(offset)
        digest = prefix.copy()
        for chunk in _read_chunks(reader, limit=min(size - offset, _HASH_RANGE), checkpoint=checkpoint):
            if index == 0 and headers is not None:
                _observe_header(headers, path, chunk)
            digest.update(chunk)
        return digest

    def verify(index):
        # Independent cursors must still refer to the exact file held by the capture.
        with open(stream.name, 'rb') as reader:
            if not os.path.samestat(identity, os.fstat(reader.fileno())):
                raise SnapshotBuildError('source_changed', f'File identity changed during verification: {path}')
            return extend(reader, index, previous[index])

    count = (size + _HASH_RANGE - 1) // _HASH_RANGE
    states = [hashlib.sha256()]
    previous = prefixes.get(path)
    if previous is not None and len(previous) == count + 1:
        identity = os.fstat(stream.fileno())
        with ThreadPoolExecutor(max_workers=4, thread_name_prefix='snapshot-hash') as pool:
            observed = list(pool.map(verify, range(count)))
        for index, digest in enumerate(observed, 1):
            states.append(digest)
            if digest.digest() != previous[index].digest():
                # This new prefix is correct, but all later predictions depend on the old one.
                break
    for index in range(len(states) - 1, count):
        states.append(extend(stream, index, states[-1]))
    stream.seek(size)
    if limit is None and stream.read(1):
        raise SnapshotBuildError('source_changed', f'File grew during verification: {path}')
    prefixes[path] = states
    return size, states[-1].hexdigest()


def _file_fingerprint(path: Path, *, reader=open_snapshot_file, checkpoint: Callable[[], None] | None = None,
                      headers: dict[Path, bytes] | None = None, prefixes: dict | None = None) -> dict[str, Any]:
    if checkpoint is not None:
        checkpoint()
    before = path.stat()
    with reader(path) as stream:
        consumed, digest = _stream_digest(path, stream, before.st_size, checkpoint=checkpoint,
                                          headers=headers, prefixes=prefixes)
    if checkpoint is not None:
        checkpoint()
    after = path.stat()
    fields = ("st_dev", "st_ino", "st_size", "st_mtime_ns")
    if consumed != before.st_size or any(getattr(before, field) != getattr(after, field) for field in fields):
        raise SnapshotBuildError("source_changed", f"File changed while hashing: {path}")
    return {
        "device": before.st_dev,
        "inode": before.st_ino,
        "size": before.st_size,
        "mtime_ns": before.st_mtime_ns,
        "sha256": digest,
    }


def _shm_identities(root: Path, names: list[str]) -> dict[str, tuple[int, int] | None]:
    identities = {}
    for name in names:
        if not name.lower().endswith('.db'):
            continue
        path = root / (name + '-shm')
        try:
            info = path.lstat()
        except FileNotFoundError:
            identities[name] = None
        else:
            _reject_link(path, info)
            identities[name] = (info.st_dev, info.st_ino)
    return identities


@contextmanager
def _capture_scope(root: Path, names: list[str]):
    """Select by SHM ownership before capture; never recover from a live error."""
    identities = _shm_identities(root, names)
    with ExitStack() as stack:
        files, headers = {}, {}
        if os.name == 'nt':
            for name, identity in identities.items():
                if identity is not None:
                    pinned, header = stack.enter_context(pin_wal_files(root / name))
                    files.update(pinned)
                    if header is not None:
                        headers[name] = header
        yield files, headers
        if identities != _shm_identities(root, names):
            raise SnapshotBuildError('source_changed', 'SHM presence or identity changed during capture')


def _stream_fingerprint(path: Path, stream, size: int, *, checkpoint: Callable[[], None] | None = None,
                        headers: dict[Path, bytes] | None = None, prefixes: dict | None = None) -> dict[str, Any]:
    if checkpoint is not None:
        checkpoint()
    before = os.fstat(stream.fileno())
    stream.seek(0)
    _, digest = _stream_digest(path, stream, size, limit=size, checkpoint=checkpoint, headers=headers, prefixes=prefixes)
    if checkpoint is not None:
        checkpoint()
    after = os.fstat(stream.fileno())
    is_wal = path.name.lower().endswith('-wal')
    fields = ('st_dev', 'st_ino') if is_wal else ('st_dev', 'st_ino', 'st_size', 'st_mtime_ns')
    if (before.st_size < size or after.st_size < size
            or any(getattr(before, field) != getattr(after, field) for field in fields)):
        raise SnapshotBuildError('source_changed', f'Pinned source changed while hashing: {path}')
    result = {'device': before.st_dev, 'inode': before.st_ino, 'size': size,
              'sha256': digest}
    if is_wal:
        result['scope'] = 'committed_prefix'
    else:
        result['mtime_ns'] = before.st_mtime_ns
    return result


def _two_large_files(sizes) -> bool:
    return sum(size >= _PARALLEL_VERIFY_MIN_BYTES for size in sizes) >= 2


def _ordered_verify(items, verify, *, parallel: bool):
    if not parallel:
        yield from map(verify, items)
        return
    # Workers must finish before the caller releases capture handles or discards staging.
    with ThreadPoolExecutor(max_workers=2, thread_name_prefix='snapshot-verify') as pool:
        yield from pool.map(verify, items)


def _source_manifest_locked(root: Path, names: list[str], files: dict, *, checkpoint: Callable[[], None] | None = None,
                            headers: dict[Path, bytes] | None = None, parallel: bool = False,
                            prefixes: dict | None = None) -> dict:
    def fingerprint(name):
        path = root / name
        header_output = {} if headers is not None and name.lower().endswith('.db') else None
        if path in files:
            result = _stream_fingerprint(path, *files[path], checkpoint=checkpoint, headers=header_output, prefixes=prefixes)
        else:
            result = _file_fingerprint(path, reader=open_source_file, checkpoint=checkpoint, headers=header_output,
                                       prefixes=prefixes)
        return name, result, header_output

    manifest = {}
    for name, result, header_output in _ordered_verify(names, fingerprint, parallel=parallel):
        manifest[name] = result
        if header_output is not None:
            headers.update(header_output)
    if names != _source_inventory(root):
        raise SnapshotBuildError('source_changed', 'Source file inventory changed while hashing')
    if checkpoint is not None:
        checkpoint()
    return manifest


def _source_manifest(root: Path, *, checkpoint: Callable[[], None] | None = None) -> dict[str, dict[str, Any]]:
    try:
        if checkpoint is not None:
            checkpoint()
        names = _source_inventory(root)
        if checkpoint is not None:
            checkpoint()
        with _capture_scope(root, names) as (files, _):
            return _source_manifest_locked(root, names, files, checkpoint=checkpoint)
    except FileNotFoundError as exc:
        raise SnapshotBuildError("source_changed", f"Source file disappeared: {exc}") from exc


def _copy_pinned_file(stream, size: int, destination: Path) -> None:
    stream.seek(0)
    with destination.open('wb') as output:
        for chunk in _read_chunks(stream, limit=size):
            output.write(chunk)


def _remove_owned_directory(path: Path, parent: Path) -> None:
    if path.parent != parent or not path.resolve().is_relative_to(parent):
        raise SnapshotBuildError("cleanup", f"Refusing cleanup outside output parent: {path}")
    _reject_link(path, path.lstat())
    remove_snapshot_tree(path)


def _database_files(manifest: dict, names_by_case: dict[str, str], relative: str) -> dict:
    if relative not in manifest:
        return {}
    members = [relative]
    members.extend(names_by_case[(relative + suffix).casefold()] for suffix in _SOURCE_SIDECARS
                   if (relative + suffix).casefold() in names_by_case)
    return {name: manifest[name] for name in members}


def _verify_previous_database(previous: Path, expected: dict, destination: Path | None = None,
                              *, try_link: bool = False, prefixes: dict | None = None) -> str | None:
    _check_ancestors(previous)
    previous_info = previous.lstat()
    if not stat.S_ISREG(previous_info.st_mode):
        raise SnapshotBuildError('reuse', f'Previous output is not a regular database: {previous.name}')
    for suffix in (*_SOURCE_SIDECARS, '-shm'):
        try:
            Path(str(previous) + suffix).lstat()
        except FileNotFoundError:
            continue
        raise SnapshotBuildError('reuse', f'Previous output is not standalone: {previous.name}{suffix}')
    with ExitStack() as stack:
        source = stack.enter_context(previous.open('rb'))
        info = os.fstat(source.fileno())
        # Windows can return directory-entry metadata with no file ID under sharing.
        if not stat.S_ISREG(info.st_mode) or (previous_info.st_ino and not os.path.samestat(info, previous_info)):
            raise SnapshotBuildError('reuse', f'Previous output identity changed: {previous.name}')
        protected = readonly_snapshot_file(info)
        if info.st_nlink > 1 and not protected:
            raise SnapshotBuildError('reuse', f'Previous output is shared without read-only protection: {previous.name}')
        if try_link:
            if not protected:
                return 'Previous database was not sealed read-only'
            try:
                os.link(previous, destination)
            except OSError as exc:
                if reason := separate_copy_reason(exc):
                    return reason
                raise
            with destination.open('rb') as alias:
                alias_info = os.fstat(alias.fileno())
            if not (os.path.samestat(info, alias_info) and readonly_snapshot_file(alias_info)):
                raise SnapshotBuildError('reuse', f'New alias does not match the protected database: {previous.name}')
        output = None
        if destination is not None and not try_link:
            if expected['size'] > shutil.disk_usage(destination.parent).free:
                raise SnapshotBuildError('capacity', f'Insufficient disk space for an independent copy of {previous.name}')
            output = stack.enter_context(destination.open('xb'))
        # Basenames are unique across outputs and cannot collide with absolute source paths.
        size, digest = _stream_digest(Path(previous.name), source, info.st_size, prefixes=prefixes, output=output)
    if {'size': size, 'sha256': digest} != expected:
        raise SnapshotBuildError('reuse', f'Previous output failed content verification: {previous.name}')
    return None


def _unmeasured_stage(_stage: str) -> AbstractContextManager:
    return nullcontext()


def build_verified_snapshot(
    db_storage_path: str | Path, key: str, output_parent: str | Path, *,
    previous: dict[str, Any] | None = None,
    verification: SnapshotVerification | None = None,
    stopped: Callable[[], bool] | None = None,
    measure: Callable[[str], AbstractContextManager] = _unmeasured_stage,
    on_candidate_ready: Callable[[Path, str, tuple[int, int]], None] | None = None,
) -> dict[str, Any] | None:
    """Capture once, authenticate every business DB, then retain a new generation.

    Only key-authenticated encrypted source databases are accepted. No source
    writes, key-store writes, active-account replacement or retry occurs.
    All DB/WAL/journal files enter the manifest, including derived DBs that the
    existing scanner excludes from decryption. Only selected DBs and their
    sidecars are copied. Refresh can supply the verified published manifest;
    None then means the source is verified unchanged or the worker stopped.
    Only the refresh worker takes an in-memory receipt for the directory it built.
    """
    stage = "validation"
    staging: Path | None = None
    generation: Path | None = None
    building = ExitStack()
    diagnostics: dict[str, dict] = {}
    try:
        source = Path(db_storage_path)
        parent = Path(output_parent)
        if not source.is_absolute() or source.name.lower() != "db_storage":
            raise SnapshotBuildError("validation", "An absolute single-account db_storage path is required")
        if not parent.is_absolute():
            raise SnapshotBuildError("validation", "output_parent must be absolute")
        _check_ancestors(source)
        _check_ancestors(parent)
        source = source.resolve(strict=True)
        parent = parent.resolve()
        if not source.is_dir():
            raise SnapshotBuildError("validation", f"Source is not a directory: {source}")
        if parent.is_relative_to(source):
            raise SnapshotBuildError("validation", "Output must be outside the source db_storage directory")
        try:
            decryptor = WeChatDatabaseDecryptor(key)
        except (TypeError, ValueError) as exc:
            raise SnapshotBuildError("validation", f"Invalid database key: {exc}") from exc

        stage = "source_read"
        observation_started_at = datetime.now(timezone.utc).isoformat()
        source_names = _source_inventory(source)
        prefixes = verification.prefixes if verification is not None else None
        if verification is None:
            verification = SnapshotVerification()
        else:
            verification.keep_sources({source / name for name in source_names if name.lower().endswith('.db')})
        parallel_source = previous is not None and _two_large_files(
            row['size'] for row in previous['manifest'].values())
        pending_links = {}
        link_results = {}
        capture_stopped = False

        def link_previous(name):
            return _verify_previous_database(
                Path(previous['account_path']) / name, reusable[name]['output_fingerprint'], candidate / name,
                try_link=True, prefixes=prefixes,
            )

        def cancel_pending_links():
            for check in pending_links.values():
                check.cancel()

        def rebuild(database):
            if parallel_build and stopped is not None and stopped():
                return None
            name = database['name']
            relative = Path(database['path']).relative_to(source)
            worker = WeChatDatabaseDecryptor(key) if parallel_build else decryptor
            with measure('decrypt'):
                ok = worker.decrypt_database(str(captured / relative), str(candidate / name))
                diagnostic = dict(worker.last_result)
                diagnostic["source_db_path"] = str(source / relative)
                if not ok:
                    raise SnapshotBuildError("decrypt", f"Database {name}: {diagnostic['error']}", diagnostics={name: diagnostic})
                if diagnostic["key_authenticated"] is not True or worker.authenticated_header_tag is None:
                    raise SnapshotBuildError(
                        "decrypt",
                        f"Database {name}: expected encrypted source database; plaintext import use existing importer",
                        diagnostics={name: diagnostic},
                    )
                try:
                    fingerprint = _file_fingerprint(candidate / name)
                    diagnostic['output_fingerprint'] = {field: fingerprint[field] for field in ('size', 'sha256')}
                    if link_unavailable is None:
                        seal_snapshot_file(candidate / name)
                except SnapshotBuildError as exc:
                    exc.diagnostics[name] = diagnostic
                    raise
                except OSError as exc:
                    raise SnapshotBuildError('decrypt', str(exc), diagnostics={name: diagnostic}) from exc
                return diagnostic, worker.authenticated_header_tag

        staged_results = None
        with ExitStack() as reuse_work:
            with _capture_scope(source, source_names) as (pinned_files, capture_boundaries):
                headers = {} if previous is not None else None
                with measure('source_read'):
                    manifest = _source_manifest_locked(source, source_names, pinned_files, headers=headers,
                                                       parallel=parallel_source, prefixes=prefixes)
                if stopped is not None and stopped():
                    return None
                scan = scan_account_databases_from_path(str(source))
                if scan["status"] != "success" or len(scan["account_databases"]) != 1:
                    raise SnapshotBuildError("validation", str(scan["message"]))
                account, databases = next(iter(scan["account_databases"].items()))
                names = [database["name"].casefold() for database in databases]
                if len(names) != len(set(names)):
                    raise SnapshotBuildError("validation", "Source databases have colliding output filenames")
                databases = sorted(databases, key=lambda item: item["name"].casefold())
                source_names_by_case = {name.casefold(): name for name in source_names}
                previous_diagnostics = previous['db_diagnostics'] if previous is not None and previous['account'] == account else {}
                previous_manifest = previous['manifest'] if previous_diagnostics else {}
                previous_names_by_case = {name.casefold(): name for name in previous_manifest}
                # Old manifests remain readable but need one full build to establish output hashes.
                may_copy = bool(previous_diagnostics and previous.get('output_fingerprint_version') == OUTPUT_FINGERPRINT_VERSION)
                unchanged_generation = (may_copy and previous_manifest == manifest
                                        and set(previous_diagnostics) == {db['name'] for db in databases})
                selected = set()
                reusable = {}
                for database in databases:
                    db_path = Path(database['path'])
                    relative = db_path.relative_to(source).as_posix()
                    members = _database_files(manifest, source_names_by_case, relative)
                    if not members:
                        raise SnapshotBuildError("source_changed", f"Database appeared after inventory: {relative}")
                    old = previous_diagnostics.get(database['name'])
                    same_source = (bool(old) and old.get('source_db_path') == str(db_path)
                                   and members == _database_files(previous_manifest, previous_names_by_case, relative))
                    unchanged_generation = unchanged_generation and same_source
                    if same_source and may_copy:
                        # The authenticated header came from the same read as the manifest hash.
                        verification.authenticate(db_path, decryptor.key_bytes, headers.get(db_path))
                        reusable[database['name']] = old
                    else:
                        selected.update(members)
                if not unchanged_generation:
                    stage = 'capacity'
                    with measure(stage):
                        parent.mkdir(parents=True, exist_ok=True)
                        staging = building.enter_context(snapshot_build_directory(parent, staging=True))
                        ownership = {"version": 1, "account": account, "source_db_storage_path": str(source)}
                        (staging / "ownership.json").write_text(json.dumps(ownership), encoding="utf-8")
                        link_unavailable = snapshot_link_unavailable(staging)
                        captured_bytes = sum(manifest[name]['size'] for name in selected)
                        estimated = 2 * captured_bytes
                        if link_unavailable is not None:
                            estimated += sum(row['output_fingerprint']['size'] for row in reusable.values())
                        free = shutil.disk_usage(parent).free
                        if estimated > free:
                            raise SnapshotBuildError('capacity', f'Insufficient disk space: estimated_build={estimated}, free={free}')

                    stage = "copy"
                    captured = staging / "source"
                    candidate = staging / "databases" / account
                    candidate.mkdir(parents=True)
                    with measure(stage):
                        for relative in sorted(selected):
                            destination = captured / relative
                            destination.parent.mkdir(parents=True, exist_ok=True)
                            try:
                                if source / relative in pinned_files:
                                    _copy_pinned_file(*pinned_files[source / relative], destination)
                                else:
                                    shutil.copyfile(source / relative, destination)
                            except FileNotFoundError as exc:
                                raise SnapshotBuildError("source_changed", f"Source file disappeared during copy: {relative}") from exc
                            fingerprint = _file_fingerprint(destination)
                            if any(fingerprint[field] != manifest[relative][field] for field in ("size", "sha256")):
                                raise SnapshotBuildError("source_changed", f"Captured bytes differ from source observation: {relative}")

                    changed = [db for db in databases if db['name'] not in reusable]
                    # Each rebuild holds full input and output buffers. Bound the batch including sidecars.
                    parallel_build = (prefixes is not None and may_copy and len(changed) > 1
                                      and captured_bytes <= _PARALLEL_BUILD_MAX_BYTES)
                    if parallel_source and parallel_build:
                        # Only verified private copies are read. Release live pins before joining;
                        # no result is consumed unless the second source observation also matches.
                        outputs = reuse_work.enter_context(ThreadPoolExecutor(max_workers=2, thread_name_prefix='snapshot-stage'))
                        staged_results = outputs.map(rebuild, changed)
                    if link_unavailable is None and _two_large_files(row['output_fingerprint']['size'] for row in reusable.values()):
                        # These readers open sealed predecessor files, never the live capture handles.
                        reuse_work.enter_context(measure('reuse'))
                        pool = reuse_work.enter_context(ThreadPoolExecutor(max_workers=2, thread_name_prefix='snapshot-reuse'))
                        reuse_work.callback(cancel_pending_links)
                        for name in reusable:
                            pending_links[name] = pool.submit(link_previous, name)
                    stage = "source_read"
                    with measure(stage):
                        if manifest != _source_manifest_locked(source, source_names, pinned_files,
                                                               parallel=parallel_source, prefixes=prefixes):
                            raise SnapshotBuildError("source_changed", "Source inventory, metadata or content changed during capture")
                    capture_stopped = stopped is not None and stopped()
                    observation_completed_at = datetime.now(timezone.utc).isoformat()
            # Release the source locks before waiting for any slower predecessor verification.
            if pending_links and not capture_stopped:
                stage = 'reuse'
                for name, check in pending_links.items():
                    if stopped is not None and stopped():
                        capture_stopped = True
                        break
                    link_results[name] = check.result()
        if capture_stopped:
            _remove_owned_directory(staging, parent)
            staging = None
            return None
        if unchanged_generation:
            stage = 'reuse'
            if stopped is not None and stopped():
                return None

            def verify_old(name):
                _verify_previous_database(Path(previous['account_path']) / name, reusable[name]['output_fingerprint'],
                                          prefixes=prefixes)

            parallel_reuse = _two_large_files(row['output_fingerprint']['size'] for row in reusable.values())
            with measure(stage), closing(_ordered_verify(reusable, verify_old, parallel=parallel_reuse)) as checked:
                for _ in checked:
                    if stopped is not None and stopped():
                        return None
            return None
        database_count = sum(name.lower().endswith(".db") for name in source_names)
        guarantee = ("per_database_committed_prefix" if len(capture_boundaries) == database_count
                     else "mixed_per_database_capture") if capture_boundaries else "stable_observation"

        if staged_results is None:
            staged_results = _ordered_verify(changed, rebuild, parallel=parallel_build)
        with closing(staged_results) as rebuilt:
            for database in databases:
                if stopped is not None and stopped():
                    capture_stopped = True
                    break
                name = database['name']
                if name not in reusable:
                    stage = 'decrypt'
                    row = next(rebuilt)
                    if row is None:
                        capture_stopped = True
                        break
                    diagnostics[name], verification._authenticated[Path(database['path'])] = row
                    continue
                stage = 'reuse'
                old = reusable[name]
                if name in link_results:
                    copy_reason = link_results[name]
                elif link_unavailable is None:
                    with measure(stage):
                        copy_reason = link_previous(name)
                else:
                    copy_reason = link_unavailable
                if copy_reason is not None:
                    with measure(stage):
                        _verify_previous_database(Path(previous['account_path']) / name, old['output_fingerprint'],
                                                  candidate / name, prefixes=prefixes)
                        if link_unavailable is None:
                            seal_snapshot_file(candidate / name)
                diagnostics[name] = {
                    **old, 'diagnostics': dict(old['diagnostics']), 'output_header_debug': dict(old['output_header_debug']),
                    'reused_from_generation': Path(previous['generation_path']).name,
                    'reuse_method': 'hard_link' if copy_reason is None else 'independent_copy',
                    'reuse_reason': copy_reason,
                }

        if capture_stopped or (stopped is not None and stopped()):
            _remove_owned_directory(staging, parent)
            staging = None
            return None

        stage = "persist"
        source_info = {
            "db_storage_path": str(source),
            "wxid_dir": str(source.parent),
            "snapshot_guarantee": guarantee,
            "observation_completed_at": observation_completed_at,
        }
        (candidate / "_source.json").write_text(json.dumps(source_info, ensure_ascii=False, indent=2), encoding="utf-8")
        generation = building.enter_context(snapshot_build_directory(parent, staging=False))
        if on_candidate_ready is not None:
            created = generation.lstat()
            identity = created.st_dev, created.st_ino
        (generation / "ownership.json").write_text(json.dumps(ownership), encoding="utf-8")
        (generation / "databases").mkdir()
        account_path = generation / "databases" / account
        for name, diagnostic in diagnostics.items():
            diagnostic["output_path"] = str(account_path / name)
            diagnostic["diagnostics"]["path"] = str(account_path / name)
            diagnostic["output_header_debug"]["path"] = str(account_path / name)
        result = {
            "status": "success",
            "account": account,
            "generation_path": str(generation),
            "account_path": str(account_path),
            "guarantee": guarantee,
            "source_unchanged": None if capture_boundaries else True,
            "captured_prefix_unchanged": True,
            "capture_boundaries": capture_boundaries,
            "observation_started_at": observation_started_at,
            "observation_completed_at": observation_completed_at,
            "total_databases": len(databases),
            "output_fingerprint_version": OUTPUT_FINGERPRINT_VERSION,
            "manifest": manifest,
            "db_diagnostics": diagnostics,
        }
        (staging / "manifest.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        candidate.rename(account_path)
        (staging / "manifest.json").rename(generation / "manifest.json")
        stage = "cleanup"
        _remove_owned_directory(staging, parent)
        staging = None
        if on_candidate_ready is not None:
            on_candidate_ready(generation, account, identity)
        return result
    except Exception as exc:
        error = exc if isinstance(exc, SnapshotBuildError) else SnapshotBuildError(getattr(exc, "stage", stage), str(exc), diagnostics=diagnostics)
        error.diagnostics = {**diagnostics, **error.diagnostics}
        try:
            for owned in (staging, generation):
                if owned is not None and owned.exists():
                    _remove_owned_directory(owned, parent)
        except Exception as cleanup_exc:
            raise SnapshotBuildError("cleanup", f"{error}; cleanup failed: {cleanup_exc}", diagnostics=error.diagnostics) from exc
        if error is exc:
            raise
        raise error from exc
    finally:
        building.close()
