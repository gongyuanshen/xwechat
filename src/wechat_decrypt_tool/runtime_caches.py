"""Centralized in-process cache cleanup for app-lock (HTTP 423) and account switching.

Process-level `@lru_cache` tables hold private account metadata (media paths,
message/resource MD5s, contact pinyin keys, SNS cache lookups). Clearing them
whenever the application locks or switches accounts prevents stale or private
entries from lingering in memory across lock boundaries or accounts.

Modules that are lazily imported (such as `routers.sns`) are cleared only when
already present in `sys.modules` so cache cleanup never triggers eager imports.
"""

from __future__ import annotations

import sys
import threading
from typing import Any, Callable, Optional

_LOCK = threading.RLock()
_REGISTERED_CLEARERS: dict[str, Callable[[], None]] = {}
_ACTIVE_ACCOUNT: Optional[str] = None

_SNS_MODULE_NAME = "wechat_decrypt_tool.routers.sns"
_SNS_REQUIRED_LRU_CACHES = ("_resolve_sns_cached_image_path",)
_SNS_OPTIONAL_LRU_CACHES = (
    "_build_biz_to_official_index",
    "_sns_video_roots",
    "_sns_img_roots",
    "_sns_img_time_index",
    "_load_sns_users_cached",
)


def register_runtime_cache_clearer(name: str, clearer: Callable[[], None]) -> Callable[[], None]:
    key = str(name or "").strip()
    if not key:
        raise ValueError("Cache clearer name must not be empty.")
    if not callable(clearer):
        raise TypeError(f"Cache clearer for {key!r} must be callable.")
    with _LOCK:
        _REGISTERED_CLEARERS[key] = clearer
    return clearer


def register_lru_cache(name: str, cached_func: Any) -> Any:
    clearer = getattr(cached_func, "cache_clear", None)
    if not callable(clearer):
        raise TypeError(f"Object registered as {name!r} does not expose cache_clear().")
    register_runtime_cache_clearer(name, clearer)
    return cached_func


def _collect_loaded_sns_clearers() -> list[tuple[str, Callable[[], None]]]:
    sns_mod = sys.modules.get(_SNS_MODULE_NAME)
    if sns_mod is None:
        return []

    clearers: list[tuple[str, Callable[[], None]]] = []
    for attr in _SNS_REQUIRED_LRU_CACHES:
        target = getattr(sns_mod, attr, None)
        clearer = getattr(target, "cache_clear", None)
        if not callable(clearer):
            raise RuntimeError(
                f"Expected @lru_cache symbol {attr!r} with cache_clear() on loaded module {_SNS_MODULE_NAME!r}."
            )
        clearers.append((f"sns.{attr}", clearer))

    for attr in _SNS_OPTIONAL_LRU_CACHES:
        target = getattr(sns_mod, attr, None)
        clearer = getattr(target, "cache_clear", None)
        if callable(clearer):
            clearers.append((f"sns.{attr}", clearer))

    calendar_clear = getattr(sns_mod, "clear_sns_calendar_cache", None)
    if callable(calendar_clear):
        clearers.append(("sns.clear_sns_calendar_cache", calendar_clear))
    else:
        calendar_lru = getattr(sns_mod, "_sns_calendar_daily_counts_cached", None)
        calendar_lru_clear = getattr(calendar_lru, "cache_clear", None)
        if callable(calendar_lru_clear):
            clearers.append(("sns._sns_calendar_daily_counts_cached", calendar_lru_clear))

    return clearers


def clear_runtime_caches(*, reason: str = "") -> list[str]:
    """Clear all registered and loaded sensitive in-process caches.

    Runs every clearer even if one raises, then re-raises clearly so errors are
    never silently swallowed.
    """
    normalized_reason = str(reason or "").strip()
    with _LOCK:
        if normalized_reason.startswith("app_lock") or normalized_reason in {"lock", "reset"}:
            global _ACTIVE_ACCOUNT
            _ACTIVE_ACCOUNT = None
        items = list(_REGISTERED_CLEARERS.items())

    errors: list[tuple[str, Exception]] = []
    cleared: list[str] = []

    try:
        items.extend(_collect_loaded_sns_clearers())
    except Exception as exc:
        errors.append(("sns", exc))

    for name, clearer in items:
        try:
            clearer()
            cleared.append(name)
        except Exception as exc:
            errors.append((name, exc))

    if errors:
        summary = "; ".join(f"{name}: {exc}" for name, exc in errors)
        raise RuntimeError(f"Runtime cache cleanup failed ({normalized_reason or 'manual'}): {summary}") from errors[0][1]

    return cleared


def notify_active_account(account: Optional[str]) -> bool:
    """Record the resolved account and clear global caches when switching accounts."""
    global _ACTIVE_ACCOUNT
    normalized = str(account or "").strip()
    if not normalized:
        return False

    switched = False
    with _LOCK:
        if _ACTIVE_ACCOUNT is None:
            _ACTIVE_ACCOUNT = normalized
        elif _ACTIVE_ACCOUNT != normalized:
            _ACTIVE_ACCOUNT = normalized
            switched = True

    if switched:
        clear_runtime_caches(reason="account_switch")
    return switched


def reset_active_account_tracking() -> None:
    global _ACTIVE_ACCOUNT
    with _LOCK:
        _ACTIVE_ACCOUNT = None


def get_tracked_active_account() -> Optional[str]:
    with _LOCK:
        return _ACTIVE_ACCOUNT
