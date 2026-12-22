from __future__ import annotations

from pathlib import Path
from ..chat_search_index import get_chat_search_index_status
from ..snapshot_registry import resolve_account_database_dir, snapshot_cache_dir
from .exclusions import report_version


def wrapped_snapshot_version(account_dir: Path) -> str:
    """Return a stable snapshot + source/index mtime version string for cache isolation."""
    root = Path(account_dir)
    database_dir = resolve_account_database_dir(root)
    gen = "direct" if database_dir == root else database_dir.parents[1].name
    status = get_chat_search_index_status(root, source="auto")
    index = dict(status.get("index") or {})
    dep_mtime_ns = int(index.get("sourceLatestMtimeNs") or 0)
    if bool(index.get("ready")):
        dep_mtime_ns = max(dep_mtime_ns, int(index.get("indexMtimeNs") or 0))
    return f"{gen}:{dep_mtime_ns}"


def wrapped_cache_root(account_dir: Path) -> Path:
    return snapshot_cache_dir(account_dir) / "_wrapped" / "cache" / report_version(account_dir)


def wrapped_cache_dir(account_dir: Path) -> Path:
    d = wrapped_cache_root(account_dir)
    d.mkdir(parents=True, exist_ok=True)
    return d


def wrapped_scoped_cache_dir(account_dir: Path, scope_key: str) -> Path:
    d = wrapped_cache_dir(account_dir) / "scoped" / str(scope_key)
    d.mkdir(parents=True, exist_ok=True)
    return d


def wrapped_cache_path(
    *,
    account_dir: Path,
    scope: str,
    year: int,
    implemented_upto: int,
    options_tag: str | None = None,
    scope_key: str | None = None,
) -> Path:
    # NOTE: Keep the standard annual filename stable and versioned by "implemented_upto" so when we
    # add more cards later we don't accidentally serve a partial cache, and keep custom/single-chat
    # scopes strictly isolated in `scoped/<scope_key>/` so they never pollute global annual caches.
    suffix = f"_{options_tag}" if options_tag else ""
    if scope_key:
        return wrapped_scoped_cache_dir(account_dir, scope_key) / f"report_upto_{implemented_upto}{suffix}.json"
    return wrapped_cache_dir(account_dir) / f"{scope}_{year}_upto_{implemented_upto}{suffix}.json"
