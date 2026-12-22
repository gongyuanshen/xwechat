"""Check an explicitly selected, already-saved key without altering its source."""

from __future__ import annotations

import os
from pathlib import Path
import stat

from .snapshot_refresh import SNAPSHOT_REFRESH, SnapshotRefreshError
from .snapshot_registry import SnapshotRegistryError, _check_ancestors, _reject_link
from .wechat_decrypt import (
    PAGE_SIZE, SQLITE_HEADER, _COMBINED_DATABASE_NAMES, _MESSAGE_DATABASE_PATTERNS,
    _SESSION_DATABASE_NAMES, _resolve_page1_key_material,
)


class SavedKeySourceChangedError(RuntimeError):
    """The source or credential no longer matches the checked input."""


def _first_regular_file(candidates) -> Path | None:
    for path in candidates:
        _check_ancestors(path.parent)
        try:
            observed = path.lstat()
        except FileNotFoundError:
            continue
        _reject_link(path, observed)
        if not stat.S_ISREG(observed.st_mode):
            raise SnapshotRegistryError("The database source must be a regular file")
        return path
    return None


def _role_paths(root: Path) -> dict[str, Path | None]:
    combined = _first_regular_file(root / name for name in _COMBINED_DATABASE_NAMES)

    def message_candidates():
        for directory, pattern in _MESSAGE_DATABASE_PATTERNS:
            parent = root / directory
            _check_ancestors(parent)
            try:
                entries = sorted(parent.iterdir())
            except FileNotFoundError:
                continue
            yield from (path for path in entries if path.match(pattern))

    return {
        "message": _first_regular_file(message_candidates()) or combined,
        "session": _first_regular_file(root / name for name in _SESSION_DATABASE_NAMES) or combined,
    }


def _stamp(info: os.stat_result) -> tuple[int, int, int, int]:
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def _read_header(path: Path) -> tuple[bytes, tuple[int, int, int, int]]:
    _check_ancestors(path.parent)
    before = path.lstat()
    _reject_link(path, before)
    if not stat.S_ISREG(before.st_mode) or before.st_ino == 0:
        raise SnapshotRegistryError("The database source must be a regular file with a stable identity")
    expected = _stamp(before)
    with path.open("rb", buffering=0) as stream:
        if _stamp(os.fstat(stream.fileno())) != expected:
            raise SavedKeySourceChangedError()
        _check_ancestors(path)
        if _stamp(path.lstat()) != expected:
            raise SavedKeySourceChangedError()
        header = stream.read(PAGE_SIZE)
        if _stamp(os.fstat(stream.fileno())) != expected:
            raise SavedKeySourceChangedError()
    return header, expected


def check_saved_key(account: str) -> dict:
    if account != SNAPSHOT_REFRESH._validate_account(account):
        raise SnapshotRefreshError("validation", "An exact account is required")
    context, source, key = SNAPSHOT_REFRESH._inputs(account, persist_source=False)
    source_identity = source.lstat()
    _reject_link(source, source_identity)
    if not stat.S_ISDIR(source_identity.st_mode) or source_identity.st_ino == 0:
        raise SnapshotRegistryError("The account source must be a directory with a stable identity")

    paths = _role_paths(source)
    observations = {}
    verified = []
    unsupported = False
    key_material = bytes.fromhex(key)
    for role, path in paths.items():
        if path is None:
            continue
        if path not in observations:
            header, expected = _read_header(path)
            supported = len(header) == PAGE_SIZE and not header.startswith(SQLITE_HEADER)
            authenticated = supported and _resolve_page1_key_material(key_material, header) is not None
            observations[path] = expected, supported, authenticated
        _, supported, authenticated = observations[path]
        unsupported |= not supported
        if authenticated:
            verified.append(role)

    current, current_source, current_key = SNAPSHOT_REFRESH._inputs(account, persist_source=False)
    if (current.account_dir != context.account_dir or current_source != source or current_key.casefold() != key.casefold()
            or not os.path.samestat(source_identity, source.lstat()) or _role_paths(source) != paths):
        raise SavedKeySourceChangedError()
    for path, (expected, _, _) in observations.items():
        _check_ancestors(path)
        if _stamp(path.lstat()) != expected:
            raise SavedKeySourceChangedError()

    if len(verified) == len(paths):
        status = "verified"
    elif None in paths.values():
        status = "missing_role"
    else:
        status = "unsupported" if unsupported else "mismatch"
    return {"account": account, "status": status, "verified_roles": verified}
