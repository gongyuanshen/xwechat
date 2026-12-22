"""Private-chat exclusions are scoped to one stable account, never to a sender."""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from functools import wraps
import hashlib
import json
import logging
from pathlib import Path
import re
import shutil
import sqlite3
from threading import RLock
from uuid import uuid4

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict

from ..account_identity import account_identity_candidates
from ..chat_helpers import _load_contact_rows, _pick_display_name, _resolve_account_dir
from ..chat_search_index import _load_session_table_targets
from ..runtime_settings import RuntimeSettingsError, _write_text_atomic
from ..snapshot_registry import (
    SnapshotRegistryError,
    _check_ancestors,
    resolve_account_database_dir,
    snapshot_cache_dir,
)
from ..sqlite_diagnostics import open_sqlite_readonly

_logger = logging.getLogger(__name__)
_EXCLUSION_VERSION_DIR_RE = re.compile(r"^[0-9a-f]{64}$")


class ExclusionChange(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    version: str
    usernames: list[str]


@dataclass(frozen=True)
class Exclusions:
    account: Path
    version: str
    usernames: frozenset[str]

    def identity(self):
        return {"exclusionVersion": self.version, "excludedCount": len(self.usernames)}


_active: ContextVar[Exclusions | None] = ContextVar("wrapped_exclusions", default=None)
_lock = RLock()


def _settings_path(account: Path) -> Path:
    return account / "_wrapped" / "settings" / "private-chats.json"


def _version(account: str, nonce: str, names: list[str]) -> str:
    payload = json.dumps([account, nonce, names], ensure_ascii=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("ascii")).hexdigest()


def read_exclusions(account: Path) -> Exclusions:
    path = _settings_path(account)
    with _lock:
        try:
            _check_ancestors(path)
            try:
                path.parent.stat()
            except FileNotFoundError:
                return Exclusions(account, _version(account.name, "", []), frozenset())
            # After first save the directory exists. A missing file is data loss, not a reset.
            data = json.loads(path.read_text("utf-8"))
            if (not isinstance(data, dict) or set(data) != {"account", "nonce", "version", "usernames"}
                    or data["account"] != account.name or not isinstance(data["nonce"], str) or not data["nonce"]
                    or not isinstance(data["usernames"], list)
                    or any(not isinstance(u, str) or not u or u.strip() != u for u in data["usernames"])
                    or data["usernames"] != sorted(set(data["usernames"]))
                    or _version(account.name, data["nonce"], data["usernames"]) != data["version"]):
                raise ValueError("invalid wrapped exclusion settings")
            return Exclusions(account, data["version"], frozenset(data["usernames"]))
        except (ValueError, OSError, SnapshotRegistryError) as exc:
            raise HTTPException(500, "年度报告排除设置缺失、损坏或不可读，已停止生成。请检查该账号的 private-chats.json。") from exc


def _private_sessions(account: Path) -> set[str]:
    path = resolve_account_database_dir(account) / "session.db"
    if not path.is_file():
        raise HTTPException(404, "缺少 session.db，无法核对年度报告私聊名单。")
    owners = set(account_identity_candidates(account))
    try:
        sessions = _load_session_table_targets(account, required=True)
    except (ValueError, sqlite3.DatabaseError) as exc:
        raise HTTPException(500, "session.db 的会话表不可读，无法核对年度报告私聊名单。") from exc
    return {name for name, row in sessions.items()
            if not row["is_hidden"] and not row["is_official"] and not name.endswith("@chatroom")
            and name not in owners and name != "filehelper"}


def exclusion_settings(account: Path, *, choices: bool = False) -> dict:
    settings = read_exclusions(account)
    result = {"account": account.name, **settings.identity()}
    if choices:
        available = _private_sessions(account)
        usernames = sorted(available | settings.usernames)
        contacts = _load_contact_rows(resolve_account_database_dir(account) / "contact.db", usernames)
        result["items"] = [
            {"username": u, "displayName": _pick_display_name(contacts.get(u), u),
             "selected": u in settings.usernames, "available": u in available}
            for u in usernames
        ]
    return result


def _check_version(settings: Exclusions, expected: str) -> None:
    if settings.version != expected:
        raise HTTPException(409, "年度报告排除名单已变更，请重新读取后再操作。")


def _cleanup_obsolete_exclusion_caches(account: Path, active_version: str) -> int:
    """Remove superseded exclusion-version cache directories strictly within this account."""
    if not _EXCLUSION_VERSION_DIR_RE.fullmatch(active_version):
        return 0
    try:
        account_root = account.resolve()
    except OSError as exc:
        _logger.warning("Skipping wrapped exclusion cache cleanup for %s: %s", account, exc)
        return 0

    candidates: list[Path] = [account / "_wrapped" / "cache"]
    try:
        candidates.append(snapshot_cache_dir(account) / "_wrapped" / "cache")
    except (OSError, SnapshotRegistryError):
        pass
    snapshot_cache_root = account / "_snapshot_cache"
    if snapshot_cache_root.exists() and not snapshot_cache_root.is_symlink() and snapshot_cache_root.is_dir():
        try:
            for gen_dir in snapshot_cache_root.iterdir():
                if gen_dir.is_dir() and not gen_dir.is_symlink():
                    candidates.append(gen_dir / "_wrapped" / "cache")
        except OSError as exc:
            _logger.warning("Failed scanning snapshot cache root %s: %s", snapshot_cache_root, exc)

    removed = 0
    seen_parents: set[Path] = set()
    for cache_parent in candidates:
        try:
            if not cache_parent.exists() or cache_parent.is_symlink() or not cache_parent.is_dir():
                continue
            _check_ancestors(cache_parent)
            parent_resolved = cache_parent.resolve()
            if not parent_resolved.is_relative_to(account_root) or parent_resolved in seen_parents:
                continue
            seen_parents.add(parent_resolved)
            for entry in list(cache_parent.iterdir()):
                if entry.name == active_version or not _EXCLUSION_VERSION_DIR_RE.fullmatch(entry.name):
                    continue
                if entry.is_symlink() or not entry.is_dir():
                    continue
                entry_resolved = entry.resolve()
                if not entry_resolved.is_relative_to(parent_resolved):
                    continue
                try:
                    shutil.rmtree(entry)
                    removed += 1
                except FileNotFoundError:
                    continue
                except OSError as exc:
                    _logger.warning("Failed removing superseded wrapped exclusion cache %s: %s", entry, exc)
        except (OSError, SnapshotRegistryError) as exc:
            _logger.warning("Skipped wrapped exclusion cache parent %s: %s", cache_parent, exc)
    return removed


def save_exclusions(account: Path, change: ExclusionChange) -> dict:
    names = sorted(set(change.usernames))
    if len(names) != len(change.usernames):
        raise HTTPException(422, "年度报告排除名单包含重复会话。")
    with _lock:
        current = read_exclusions(account)
        _check_version(current, change.version)
        # An older selection may no longer be visible in the current snapshot.
        # Preserve it until explicitly removed; never add an unverified ID.
        if set(names) - current.usernames - _private_sessions(account):
            raise HTTPException(422, "只能新增该账号当前可见的私聊。")
        nonce = uuid4().hex
        version = _version(account.name, nonce, names)
        data = {"account": account.name, "version": version, "nonce": nonce, "usernames": names}
        try:
            _write_text_atomic(_settings_path(account), json.dumps(data), description="annual report exclusions")
        except RuntimeSettingsError as exc:
            raise HTTPException(500, "年度报告排除名单写入失败。") from exc
        _cleanup_obsolete_exclusion_caches(account, version)
        return {"account": account.name, "exclusionVersion": version, "excludedCount": len(names)}


@contextmanager
def report_scope(directory: Path, expected: str | None = None):
    """Keep all queries and cache reads on one immutable selection, including nested card requests."""
    parent = _active.get()
    if parent is not None and parent.account != directory:
        raise RuntimeError("Annual report switched accounts during calculation")
    settings = parent or read_exclusions(directory)
    if expected is not None:
        _check_version(settings, expected)
    token = _active.set(settings)
    try:
        yield settings
        if parent is None:
            _check_version(read_exclusions(directory), settings.version)
    finally:
        _active.reset(token)


def scoped_report(build):
    @wraps(build)
    def run(*, account, exclusion_version=None, **options):
        directory = _resolve_account_dir(account)
        with report_scope(directory, exclusion_version) as settings:
            result = build(account=directory.name, **options)
            return {**result, **settings.identity()}
    return run


def report_version(account: Path) -> str:
    current = _active.get()
    if current is not None and current.account != account:
        raise RuntimeError("Annual report cache account mismatch")
    return (current or read_exclusions(account)).version


def excluded_sessions() -> frozenset[str]:
    settings = _active.get()
    if settings is None:
        raise RuntimeError("Reading annual messages requires a bound account and exclusions")
    return settings.usernames


def open_report_index(path: Path) -> sqlite3.Connection:
    """Constrain both sides of evidence joins; ordinary search retains the original read-only index."""
    from .scope import active_target_username

    db = open_sqlite_readonly(path)
    names = excluded_sessions()
    target = active_target_username()
    if not names and not target:
        return db
    try:
        db.execute("PRAGMA temp_store=MEMORY")
        clauses: list[str] = []
        if names:
            db.execute("CREATE TEMP TABLE excluded_chats(username TEXT PRIMARY KEY) WITHOUT ROWID")
            db.executemany("INSERT INTO excluded_chats VALUES (?)", ((u,) for u in names))
            clauses.append("username NOT IN (SELECT username FROM excluded_chats)")
        if target:
            db.execute("CREATE TEMP TABLE scoped_chats(username TEXT PRIMARY KEY) WITHOUT ROWID")
            db.execute("INSERT INTO scoped_chats VALUES (?)", (target,))
            clauses.append("username IN (SELECT username FROM scoped_chats)")
        predicate = " AND ".join(clauses)
        for table, columns in (("message_fts", "rowid AS rowid, *"), ("message_meta", "*")):
            db.execute(f"CREATE TEMP VIEW {table} AS SELECT {columns} FROM main.{table} WHERE {predicate}")
        return db
    except BaseException:
        db.close()
        raise
