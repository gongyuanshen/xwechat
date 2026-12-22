from __future__ import annotations
from .cards._shared import _list_message_tables

import hashlib
import json
import sqlite3
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from ..chat_helpers import _iter_message_db_paths, _quote_ident, _resolve_account_dir
from ..chat_search_index import get_chat_search_index_db_path, get_chat_search_index_status
from ..logging_config import get_logger
from . import WRAPPED_CONTRACT_VERSION, resolve_wrapped_self_username
from .scope import (
    WrappedScope,
    bind_query_scope,
    bind_target_username,
    build_wrapped_scope,
    parse_custom_date_range,
    validate_scope_username,
)
from .storage import wrapped_cache_dir, wrapped_cache_path, wrapped_scoped_cache_dir, wrapped_snapshot_version
from .exclusions import open_report_index, report_version, scoped_report
from .detail import prepare_wrapped_index
from .cards.card_00_global_overview import build_card_00_global_overview
from .cards.card_01_cyber_schedule import WeekdayHourHeatmap, build_card_01_cyber_schedule, compute_weekday_hour_heatmap
from .cards.card_02_message_chars import build_card_02_message_chars
from .cards.card_05_keywords_wordcloud import build_card_05_keywords_wordcloud
from .cards.card_03_reply_speed import build_card_03_reply_speed
from .cards.card_04_monthly_best_friends_wall import build_card_04_monthly_best_friends_wall
from .cards.card_04_emoji_universe import build_card_04_emoji_universe
from .cards.card_07_bento_summary import build_card_07_bento_summary_from_sources

logger = get_logger(__name__)


# We use this number to version the cache filename so adding more cards won't accidentally serve
# an older partial cache.
_IMPLEMENTED_UPTO_ID = 7
# Bump this when we change card payloads/ordering while keeping the same implemented_upto.
_CACHE_VERSION = 42


# "Manifest" is used by the frontend to render the deck quickly, then lazily fetch each card.
# Keep this list in display order (same as the old monolithic `/api/wrapped/annual` response).
_WRAPPED_CARD_MANIFEST: tuple[dict[str, Any], ...] = (
    {
        "id": 0,
        "title": "这一年，你的微信都经历了什么？",
        "scope": "global",
        "category": "A",
        "kind": "global/overview",
    },
    {
        "id": 1,
        "title": "你是「早八人」还是「夜猫子」？",
        "scope": "global",
        "category": "A",
        "kind": "time/weekday_hour_heatmap",
    },
    {
        "id": 2,
        "title": "你今年打了多少字？够写一本书吗？",
        "scope": "global",
        "category": "C",
        "kind": "text/message_chars",
    },
    {
        "id": 6,
        "title": "这一年，你把哪些词说了一遍又一遍？",
        "scope": "global",
        "category": "C",
        "kind": "text/keywords_wordcloud",
    },
    {
        "id": 3,
        "title": "谁是你「秒回」的置顶关心？",
        "scope": "global",
        "category": "B",
        "kind": "chat/reply_speed",
    },
    {
        "id": 4,
        "title": "这一年，每个月谁最懂你？",
        "scope": "global",
        "category": "B",
        "kind": "chat/monthly_best_friends_wall",
    },
    {
        "id": 5,
        "title": "这一年，你的表情包里藏了多少心情？",
        "scope": "global",
        "category": "B",
        "kind": "emoji/annual_universe",
    },
    {
        "id": 7,
        "title": "便当总览：一屏看完这一年",
        "scope": "global",
        "category": "A",
        "kind": "global/bento_summary",
    },
)
_WRAPPED_CARD_ID_SET = {int(c["id"]) for c in _WRAPPED_CARD_MANIFEST}


# Prevent duplicated heavy computations when multiple card endpoints are hit concurrently.
_LOCKS: dict[str, threading.Lock] = {}
_LOCKS_GUARD = threading.Lock()


def _get_lock(key: str) -> threading.Lock:
    with _LOCKS_GUARD:
        lock = _LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _LOCKS[key] = lock
        return lock


def _prepare_wrapped_derived_data(account_dir: Path) -> None:
    """Drop annual-report artifacts that predate their decrypted/index inputs."""

    lock = _get_lock(f"wrapped-derived:{account_dir.resolve()}")
    with lock:
        status = get_chat_search_index_status(account_dir, source="auto")
        index = dict(status.get("index") or {})
        dependency_mtime_ns = int(index.get("sourceLatestMtimeNs") or 0)
        if bool(index.get("ready")):
            dependency_mtime_ns = max(
                dependency_mtime_ns,
                int(index.get("indexMtimeNs") or 0),
            )

        cache_dir = wrapped_cache_dir(account_dir)
        removed = 0
        for cache_path in cache_dir.rglob("*.json"):
            try:
                cache_is_old = cache_path.stat().st_mtime_ns < dependency_mtime_ns
                if cache_is_old:
                    cache_path.unlink()
                    removed += 1
            except (FileNotFoundError, OSError):
                continue

        scoped_root = cache_dir / "scoped"
        if scoped_root.is_dir():
            for child in list(scoped_root.iterdir()):
                if child.is_dir() and not child.is_symlink():
                    try:
                        if not any(child.iterdir()):
                            child.rmdir()
                    except OSError:
                        continue

        if removed:
            logger.info(
                "Invalidated Wrapped derived data: account=%s cache_files=%s",
                account_dir.name,
                removed,
            )


def _default_year() -> int:
    return datetime.now().year


def list_wrapped_available_years(*, account_dir: Path, username: Optional[str] = None) -> list[int]:
    """List years that have *any* chat messages for the account (or scoped single chat).

    Prefer using `chat_search_index.db` (fast). If not available, fall back to scanning message
    shard databases (slower, but works without the index).
    """

    _prepare_wrapped_derived_data(account_dir)

    index_status = get_chat_search_index_status(account_dir, source="auto")
    index_info = dict(index_status.get("index") or {})
    # An older index is still usable elsewhere, but available-year discovery
    # must include newly synced historical shards.
    index_ready = bool(index_info.get("ready") and index_info.get("upToDate"))

    target_username = str(username or "").strip() or None
    # Keep single-chat available_years isolated so it never overwrites the global annual cache.
    if target_username:
        years_key = hashlib.sha256(
            f"available_years:{account_dir.name}:{target_username}:{wrapped_snapshot_version(account_dir)}".encode("utf-8")
        ).hexdigest()[:32]
        cache_path = wrapped_scoped_cache_dir(account_dir, years_key) / "available_years.json"
    else:
        cache_path = wrapped_cache_dir(account_dir) / "available_years.json"
    max_mtime = 0
    try:
        index_path = get_chat_search_index_db_path(account_dir)
        if index_ready and index_path.exists():
            max_mtime = max(max_mtime, int(index_path.stat().st_mtime))
    except OSError as exc:
        logger.debug("Failed to stat search index for wrapped years cache (%s): %s", account_dir.name, exc)
    try:
        for p in _iter_message_db_paths(account_dir):
            try:
                if p.name.lower().startswith("biz_message"):
                    continue
                if p.exists():
                    max_mtime = max(max_mtime, int(p.stat().st_mtime))
            except OSError:
                continue
    except OSError as exc:
        logger.debug("Failed to scan message DB mtimes for wrapped years cache (%s): %s", account_dir.name, exc)

    if cache_path.exists():
        try:
            cached = json.loads(cache_path.read_text(encoding="utf-8"))
            if isinstance(cached, dict):
                sig = int(cached.get("max_mtime") or 0)
                years = cached.get("years")
                if sig == max_mtime and isinstance(years, list):
                    out: list[int] = []
                    for x in years:
                        try:
                            y = int(x)
                        except Exception:
                            continue
                        if y > 0:
                            out.append(y)
                    out.sort(reverse=True)
                    return out
        except (OSError, ValueError, TypeError) as exc:
            logger.warning("Failed to read wrapped available-years cache %s: %s", cache_path, exc)

    # Convert millisecond timestamps defensively (some datasets store ms).
    # The expression yields epoch seconds as INTEGER.
    ts_expr = (
        "CASE "
        "WHEN CAST(create_time AS INTEGER) > 1000000000000 "
        "THEN CAST(CAST(create_time AS INTEGER)/1000 AS INTEGER) "
        "ELSE CAST(create_time AS INTEGER) "
        "END"
    )

    with bind_target_username(target_username):
        # Fast path: use our unified search index when available.
        index_path = get_chat_search_index_db_path(account_dir)
        if index_ready and index_path.exists():
            conn = open_report_index(index_path)
            try:
                has_fts = (
                    conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='message_fts' LIMIT 1").fetchone()
                    is not None
                )
                if has_fts:
                    sql = (
                        "SELECT "
                        "CAST(strftime('%Y', datetime(ts, 'unixepoch', 'localtime')) AS INTEGER) AS y, "
                        "COUNT(1) AS cnt "
                        "FROM ("
                        f"  SELECT {ts_expr} AS ts"
                        "  FROM message_fts"
                        f"  WHERE {ts_expr} > 0"
                        "    AND db_stem NOT LIKE 'biz_message%'"
                        ") sub "
                        "GROUP BY y "
                        "HAVING cnt > 0 "
                        "ORDER BY y DESC"
                    )
                    rows = conn.execute(sql).fetchall()
                    years: list[int] = []
                    for r in rows:
                        if not r:
                            continue
                        try:
                            y = int(r[0])
                            cnt = int(r[1] or 0)
                        except Exception:
                            continue
                        if y > 0 and cnt > 0:
                            years.append(y)
                    years.sort(reverse=True)
                    try:
                        cache_path.write_text(
                            json.dumps({"max_mtime": max_mtime, "years": years}, ensure_ascii=False, indent=2),
                            encoding="utf-8",
                        )
                    except OSError as exc:
                        logger.warning("Failed to write wrapped available-years cache %s: %s", cache_path, exc)
                    return years
            finally:
                try:
                    conn.close()
                except Exception:
                    pass

        # Fallback: scan message shard DBs (may be slow on very large datasets, but only runs
        # when the index does not exist).
        year_counts: dict[int, int] = {}
        db_paths = _iter_message_db_paths(account_dir)
        db_paths = [p for p in db_paths if not p.name.lower().startswith("biz_message")]
        for db_path in db_paths:
            if not db_path.exists():
                continue
            conn = sqlite3.connect(str(db_path))
            try:
                tables = _list_message_tables(conn)
                if not tables:
                    continue
                for table_name in tables:
                    qt = _quote_ident(table_name)
                    sql = (
                        "SELECT "
                        "CAST(strftime('%Y', datetime(ts, 'unixepoch', 'localtime')) AS INTEGER) AS y, "
                        "COUNT(1) AS cnt "
                        "FROM ("
                        f"  SELECT {ts_expr} AS ts"
                        f"  FROM {qt}"
                        f"  WHERE {ts_expr} > 0"
                        ") sub "
                        "GROUP BY y"
                    )
                    try:
                        rows = conn.execute(sql).fetchall()
                    except sqlite3.OperationalError:
                        continue
                    for r in rows:
                        if not r:
                            continue
                        try:
                            y = int(r[0])
                            cnt = int(r[1] or 0)
                        except Exception:
                            continue
                        if y > 0 and cnt > 0:
                            year_counts[y] = int(year_counts.get(y, 0)) + cnt
            finally:
                try:
                    conn.close()
                except Exception:
                    pass

    years = [y for y, cnt in year_counts.items() if int(cnt) > 0]
    years.sort(reverse=True)
    try:
        cache_path.write_text(
            json.dumps({"max_mtime": max_mtime, "years": years}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except OSError as exc:
        logger.warning("Failed to write wrapped available-years cache %s: %s", cache_path, exc)
    return years


def _resolve_report_scope(
    *,
    account_dir: Path,
    year: Optional[int],
    start_date: Optional[str],
    end_date: Optional[str],
    username: Optional[str],
) -> tuple[WrappedScope, list[int], str | None]:
    parsed_range = parse_custom_date_range(start_date, end_date)
    validated_chat = validate_scope_username(account_dir, username)
    target_username = validated_chat[0] if validated_chat is not None else None
    available_years = list_wrapped_available_years(account_dir=account_dir, username=target_username)

    if parsed_range is not None:
        # Custom date range keeps the user's explicit window without snapping away.
        y = int(parsed_range[1][:4])
    else:
        y = int(year or _default_year())
        if available_years and y not in available_years:
            y = int(available_years[0])

    report_scope_obj = build_wrapped_scope(
        account_dir=account_dir,
        year=y,
        parsed_range=parsed_range,
        validated_chat=validated_chat,
    )
    if report_scope_obj.is_default_annual:
        scope_key: str | None = None
    else:
        scope_key = report_scope_obj.cache_key(
            exclusion_version=report_version(account_dir),
            snapshot_version=wrapped_snapshot_version(account_dir),
        )
    return report_scope_obj, available_years, scope_key


@scoped_report
def build_wrapped_annual_response(
    *,
    account: Optional[str],
    year: Optional[int],
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    username: Optional[str] = None,
    refresh: bool = False,
) -> dict[str, Any]:
    """Build annual / custom-range / single-chat wrapped response for the given account.

    For now we implement cards up to id=7 (plus a meta overview card id=0).
    """

    account_dir = _resolve_account_dir(account)
    report_scope_obj, available_years, scope_key = _resolve_report_scope(
        account_dir=account_dir,
        year=year,
        start_date=start_date,
        end_date=end_date,
        username=username,
    )
    y = report_scope_obj.year
    scope = report_scope_obj.scope_type

    pending_index = prepare_wrapped_index(account_dir, refresh=refresh)
    if pending_index is not None:
        return {
            "account": account_dir.name, "year": y, "contractVersion": WRAPPED_CONTRACT_VERSION,
            "status": "building", "availableYears": available_years,
            **report_scope_obj.identity_fields(),
            "index": pending_index, "cards": [],
        }

    cache_path = wrapped_cache_path(
        account_dir=account_dir,
        scope=scope,
        year=y,
        implemented_upto=_IMPLEMENTED_UPTO_ID,
        options_tag=f"v{_CACHE_VERSION}",
        scope_key=scope_key,
    )

    with bind_query_scope(report_scope_obj):
        if (not refresh) and cache_path.exists():
            try:
                cached_obj = json.loads(cache_path.read_text(encoding="utf-8"))
                cache_matches = (
                    isinstance(cached_obj, dict)
                    and isinstance(cached_obj.get("cards"), list)
                    and (
                        scope_key is None
                        or (
                            cached_obj.get("scopeKey") == scope_key
                            and cached_obj.get("startDate") == report_scope_obj.start_date
                            and cached_obj.get("endDate") == report_scope_obj.end_date
                            and cached_obj.get("username") == report_scope_obj.username
                        )
                    )
                )
                if cache_matches:
                    # Card#6（关键词词云）要求每次请求返回随机消息批次，不复用旧卡片内容。
                    for idx, c in enumerate(cached_obj.get("cards") or []):
                        try:
                            if int((c or {}).get("id") or -1) != 6:
                                continue
                        except Exception:
                            continue
                        cached_obj["cards"][idx] = _with_identity(
                            build_card_05_keywords_wordcloud(account_dir=account_dir, year=y),
                            account_dir=account_dir,
                            year=y,
                            report_scope=report_scope_obj,
                        )
                        break
                    cached_obj["cached"] = True
                    cached_obj["availableYears"] = available_years
                    cached_obj["contractVersion"] = WRAPPED_CONTRACT_VERSION
                    cached_obj.update(report_scope_obj.identity_fields())
                    cached_obj["cards"] = [
                        _with_identity(card, account_dir=account_dir, year=y, report_scope=report_scope_obj)
                        for card in cached_obj["cards"]
                    ]
                    return cached_obj
            except (OSError, ValueError, TypeError, KeyError) as exc:
                logger.warning("Failed to read wrapped annual cache %s: %s", cache_path, exc)

        cards: list[dict[str, Any]] = []
        # Wrapped cards default to "messages sent by me" (outgoing), to avoid mixing directions
        # in first-person narratives like "你最常...".
        heatmap_sent = _get_or_compute_heatmap_sent(
            account_dir=account_dir,
            scope=scope,
            year=y,
            refresh=refresh,
            scope_key=scope_key,
        )
        # Page 2: global overview (page 1 is the frontend cover slide).
        card_overview = build_card_00_global_overview(account_dir=account_dir, year=y, heatmap=heatmap_sent)
        cards.append(card_overview)
        # Page 3: cyber schedule heatmap.
        card_heatmap = build_card_01_cyber_schedule(account_dir=account_dir, year=y, heatmap=heatmap_sent)
        cards.append(card_heatmap)
        # Page 4: message char counts (sent vs received).
        card_message_chars = build_card_02_message_chars(account_dir=account_dir, year=y)
        cards.append(card_message_chars)
        # Page 5: annual keywords (bubble storm -> word cloud).
        card_keywords = build_card_05_keywords_wordcloud(account_dir=account_dir, year=y)
        cards.append(card_keywords)
        # Page 6: reply speed / best chat buddy.
        card_reply_speed = build_card_03_reply_speed(account_dir=account_dir, year=y)
        cards.append(card_reply_speed)
        # Page 7: monthly best friends wall (photo wall).
        card_monthly = build_card_04_monthly_best_friends_wall(account_dir=account_dir, year=y)
        cards.append(card_monthly)
        # Page 8: annual emoji universe / meme almanac.
        card_emoji = build_card_04_emoji_universe(account_dir=account_dir, year=y)
        cards.append(card_emoji)
        # Page 9: bento summary (prototype). Build from prior cards for consistency.
        cards.append(
            build_card_07_bento_summary_from_sources(
                year=y,
                overview=card_overview,
                heatmap=card_heatmap,
                message_chars=card_message_chars,
                reply_speed=card_reply_speed,
                monthly=card_monthly,
                emoji=card_emoji,
                keywords=card_keywords,
            )
        )

        obj: dict[str, Any] = {
            "account": account_dir.name,
            "year": y,
            "contractVersion": WRAPPED_CONTRACT_VERSION,
            "status": "ok",
            **report_scope_obj.identity_fields(),
            "generated_at": int(time.time()),
            "cached": False,
            "availableYears": available_years,
            "cards": [
                _with_identity(card, account_dir=account_dir, year=y, report_scope=report_scope_obj)
                for card in cards
            ],
        }
        if scope_key is not None:
            obj["scopeKey"] = scope_key

        try:
            cache_path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            logger.exception("Failed to write wrapped cache: %s", cache_path)

        return obj


@scoped_report
def build_wrapped_annual_meta(
    *,
    account: Optional[str],
    year: Optional[int],
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    username: Optional[str] = None,
    refresh: bool = False,
) -> dict[str, Any]:
    """Return a light-weight manifest for the Wrapped annual / scoped deck.

    This is meant to be fast so the frontend can render the deck first, then
    request each page (card) lazily to avoid freezing on initial load.
    """

    account_dir = _resolve_account_dir(account)
    report_scope_obj, available_years, _ = _resolve_report_scope(
        account_dir=account_dir,
        year=year,
        start_date=start_date,
        end_date=end_date,
        username=username,
    )

    return {
        "account": account_dir.name,
        "year": report_scope_obj.year,
        "contractVersion": WRAPPED_CONTRACT_VERSION,
        "status": "ok",
        **report_scope_obj.identity_fields(),
        "availableYears": available_years,
        # Shallow copy so callers can't mutate our module-level tuple.
        "cards": [{**c, "scope": report_scope_obj.scope_type} for c in _WRAPPED_CARD_MANIFEST],
    }


def _wrapped_cache_suffix() -> str:
    return f"_v{_CACHE_VERSION}"


def _wrapped_card_cache_path(
    *,
    account_dir: Path,
    scope: str,
    year: int,
    card_id: int,
    scope_key: str | None = None,
) -> Path:
    if scope_key:
        return wrapped_scoped_cache_dir(account_dir, scope_key) / f"card_{card_id}{_wrapped_cache_suffix()}.json"
    # Keep stable names; per-account directory already namespaces the files.
    return wrapped_cache_dir(account_dir) / f"{scope}_{year}_card_{card_id}{_wrapped_cache_suffix()}.json"


def _wrapped_heatmap_sent_cache_path(
    *,
    account_dir: Path,
    scope: str,
    year: int,
    scope_key: str | None = None,
) -> Path:
    if scope_key:
        return wrapped_scoped_cache_dir(account_dir, scope_key) / f"heatmap_sent{_wrapped_cache_suffix()}.json"
    return wrapped_cache_dir(account_dir) / f"{scope}_{year}_heatmap_sent{_wrapped_cache_suffix()}.json"


def _load_cached_heatmap_sent(path: Path) -> WeekdayHourHeatmap | None:
    if not path.exists():
        return None
    try:
        obj = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None

    if not isinstance(obj, dict):
        return None

    weekday_labels = obj.get("weekdayLabels")
    hour_labels = obj.get("hourLabels")
    matrix = obj.get("matrix")
    total = obj.get("totalMessages")

    if not isinstance(weekday_labels, list) or not isinstance(hour_labels, list) or not isinstance(matrix, list):
        return None

    try:
        total_i = int(total or 0)
    except Exception:
        total_i = 0

    # Best-effort sanitize matrix to ints; keep shape if possible.
    out_matrix: list[list[int]] = []
    for row in matrix:
        if not isinstance(row, list):
            return None
        out_row: list[int] = []
        for v in row:
            try:
                out_row.append(int(v or 0))
            except Exception:
                out_row.append(0)
        out_matrix.append(out_row)

    return WeekdayHourHeatmap(
        weekday_labels=[str(x) for x in weekday_labels],
        hour_labels=[str(x) for x in hour_labels],
        matrix=out_matrix,
        total_messages=total_i,
    )


def _get_or_compute_heatmap_sent(
    *,
    account_dir: Path,
    scope: str,
    year: int,
    refresh: bool,
    scope_key: str | None = None,
) -> WeekdayHourHeatmap:
    path = _wrapped_heatmap_sent_cache_path(account_dir=account_dir, scope=scope, year=year, scope_key=scope_key)
    lock = _get_lock(str(path))
    with lock:
        if not refresh:
            cached = _load_cached_heatmap_sent(path)
            if cached is not None:
                return cached

        heatmap = compute_weekday_hour_heatmap(
            account_dir=account_dir,
            year=year,
            sender_username=resolve_wrapped_self_username(account_dir),
        )
        try:
            path.write_text(
                json.dumps(
                    {
                        "weekdayLabels": heatmap.weekday_labels,
                        "hourLabels": heatmap.hour_labels,
                        "matrix": heatmap.matrix,
                        "totalMessages": heatmap.total_messages,
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )
        except Exception:
            logger.exception("Failed to write wrapped heatmap cache: %s", path)
        return heatmap


def _with_identity(
    card: dict[str, Any],
    *,
    account_dir: Path,
    year: int,
    report_scope: WrappedScope | None = None,
) -> dict[str, Any]:
    out = {
        **card,
        "account": account_dir.name,
        "year": year,
        "contractVersion": WRAPPED_CONTRACT_VERSION,
        "exclusionVersion": report_version(account_dir),
    }
    if report_scope is not None:
        out.update(report_scope.identity_fields())
    return out


@scoped_report
def build_wrapped_annual_card(
    *,
    account: Optional[str],
    year: Optional[int],
    card_id: int,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    username: Optional[str] = None,
    refresh: bool = False,
) -> dict[str, Any]:
    """Build one Wrapped card (page) on-demand.

    The result is cached per account/scope/year/card_id to avoid recomputing when users
    flip back and forth between pages.
    """

    cid = int(card_id)
    if cid not in _WRAPPED_CARD_ID_SET:
        raise ValueError(f"Unknown Wrapped card id: {cid}")

    account_dir = _resolve_account_dir(account)
    report_scope_obj, _, scope_key = _resolve_report_scope(
        account_dir=account_dir,
        year=year,
        start_date=start_date,
        end_date=end_date,
        username=username,
    )
    y = report_scope_obj.year
    scope = report_scope_obj.scope_type

    if cid != 6:
        pending_index = prepare_wrapped_index(account_dir, refresh=refresh)
        if pending_index is not None:
            manifest = next(card for card in _WRAPPED_CARD_MANIFEST if card["id"] == cid)
            return _with_identity({
                **manifest, "status": "building", "data": None, "index": pending_index,
                "narrative": "正在构建年度消息索引，请完成后手动重试。",
            }, account_dir=account_dir, year=y, report_scope=report_scope_obj)

    cache_path = _wrapped_card_cache_path(
        account_dir=account_dir,
        scope=scope,
        year=y,
        card_id=cid,
        scope_key=scope_key,
    )
    # Card#6 需要每次随机抽样，不使用按卡片缓存。
    cacheable = cid != 6

    lock = _get_lock(str(cache_path))
    with lock, bind_query_scope(report_scope_obj):
        if cacheable and (not refresh) and cache_path.exists():
            try:
                cached_obj = json.loads(cache_path.read_text(encoding="utf-8"))
                cache_matches = (
                    isinstance(cached_obj, dict)
                    and int(cached_obj.get("id", -1)) == cid
                    and (
                        scope_key is None
                        or (
                            cached_obj.get("scopeKey") == scope_key
                            and cached_obj.get("startDate") == report_scope_obj.start_date
                            and cached_obj.get("endDate") == report_scope_obj.end_date
                            and cached_obj.get("username") == report_scope_obj.username
                        )
                    )
                )
                if cache_matches:
                    return _with_identity(cached_obj, account_dir=account_dir, year=y, report_scope=report_scope_obj)
            except (OSError, ValueError, TypeError, KeyError) as exc:
                logger.warning("Failed to read wrapped card cache %s: %s", cache_path, exc)

        heatmap_sent: WeekdayHourHeatmap | None = None
        if cid in (0, 1):
            heatmap_sent = _get_or_compute_heatmap_sent(
                account_dir=account_dir,
                scope=scope,
                year=y,
                refresh=refresh,
                scope_key=scope_key,
            )

        if cid == 0:
            card = build_card_00_global_overview(account_dir=account_dir, year=y, heatmap=heatmap_sent)
        elif cid == 1:
            card = build_card_01_cyber_schedule(account_dir=account_dir, year=y, heatmap=heatmap_sent)
        elif cid == 2:
            card = build_card_02_message_chars(account_dir=account_dir, year=y)
        elif cid == 6:
            card = build_card_05_keywords_wordcloud(account_dir=account_dir, year=y)
        elif cid == 3:
            card = build_card_03_reply_speed(account_dir=account_dir, year=y)
        elif cid == 4:
            card = build_card_04_monthly_best_friends_wall(account_dir=account_dir, year=y)
        elif cid == 5:
            card = build_card_04_emoji_universe(account_dir=account_dir, year=y)
        elif cid == 7:
            # Build from already-implemented cards so we can reuse their caches if available.
            sources = {}
            for name, source_id in (("overview", 0), ("heatmap", 1), ("message_chars", 2), ("reply_speed", 3), ("monthly", 4), ("emoji", 5), ("keywords", 6)):
                source = build_wrapped_annual_card(
                    account=account_dir.name,
                    year=y,
                    card_id=source_id,
                    start_date=start_date,
                    end_date=end_date,
                    username=username,
                    refresh=refresh,
                )
                if source["status"] != "ok":
                    manifest = next(item for item in _WRAPPED_CARD_MANIFEST if item["id"] == cid)
                    return _with_identity(
                        {**source, **manifest, "data": None},
                        account_dir=account_dir,
                        year=y,
                        report_scope=report_scope_obj,
                    )
                sources[name] = source
            card = build_card_07_bento_summary_from_sources(year=y, **sources)
        else:
            # Should be unreachable due to _WRAPPED_CARD_ID_SET check.
            raise ValueError(f"Unknown Wrapped card id: {cid}")

        card = _with_identity(card, account_dir=account_dir, year=y, report_scope=report_scope_obj)
        if scope_key is not None:
            card["scopeKey"] = scope_key
        if cacheable:
            try:
                cache_path.write_text(json.dumps(card, ensure_ascii=False, indent=2), encoding="utf-8")
            except Exception:
                logger.exception("Failed to write wrapped card cache: %s", cache_path)

        return card
