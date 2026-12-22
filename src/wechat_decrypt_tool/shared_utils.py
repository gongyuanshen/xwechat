"""Shared pure utility helpers reused across backend modules and routers."""

from __future__ import annotations

from typing import Any, Optional


def quote_sql_ident(ident: Any) -> str:
    """Safely quote a SQLite identifier using standard double-quote escaping."""
    return '"' + str(ident or "").replace('"', '""') + '"'


def safe_int(value: Any, default: int = 0) -> int:
    """Convert value to int, returning default on None or conversion failure."""
    if value is None or value == "":
        return default
    try:
        return int(value)
    except Exception:
        return default


def decode_protobuf_varint(
    raw: bytes,
    idx: int,
    *,
    advance_to_end_on_error: bool = False,
) -> tuple[Optional[int], int]:
    """Decode an unsigned base-128 protobuf varint starting at idx.

    Returns (value, next_idx). On truncated or overlong (>10-byte) input, returns
    (None, len(raw)) if advance_to_end_on_error is True, otherwise (None, idx).
    """
    start = int(idx)
    pos = start
    n = len(raw)
    value = 0
    shift = 0
    while pos < n and shift < 70:
        byte = raw[pos]
        pos += 1
        value |= (byte & 0x7F) << shift
        if not (byte & 0x80):
            return value, pos
        shift += 7
    return None, (n if advance_to_end_on_error else start)


def pick_case_insensitive_value(item: Any, *keys: str) -> Any:
    """Pick the first non-None value matching any key (exact match first, then case-insensitive)."""
    if not isinstance(item, dict):
        return None
    for key in keys:
        if key in item and item[key] is not None:
            return item[key]
        key_lc = str(key or "").strip().lower()
        for actual_key, actual_value in item.items():
            if str(actual_key or "").strip().lower() == key_lc and actual_value is not None:
                return actual_value
    return None
