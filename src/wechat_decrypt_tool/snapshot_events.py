"""Account-scoped wakeups and lightweight new-message events for published snapshots.

Snapshot change notifications carry no message payloads — consumers reread the
current published state and multiple publications may coalesce into one refresh.
New-message events carry strictly account-scoped, bounded incoming-message
summaries emitted only for verified incremental snapshot refreshes.
"""
from __future__ import annotations

import asyncio
from collections import deque
from copy import deepcopy
import threading
from typing import Any
from uuid import uuid4

_MAX_ACCOUNT_EVENTS = 128

_condition = threading.Condition()
_versions: dict[str, int] = {}
_message_seqs: dict[str, int] = {}
_stream_ids: dict[str, str] = {}
_account_events: dict[str, deque[dict[str, Any]]] = {}


def _require_account(account: str) -> str:
    if not isinstance(account, str) or not account.strip():
        raise ValueError("A non-empty account identifier is required")
    return account.strip()


def snapshot_event_version(account: str) -> int:
    with _condition:
        return _versions.get(account, 0)


def notify_snapshot_change(account: str) -> None:
    with _condition:
        _versions[account] = _versions.get(account, 0) + 1
        _condition.notify_all()


def wait_snapshot_change(account: str, version: int, *, timeout: float = 10) -> int:
    with _condition:
        _condition.wait_for(lambda: _versions.get(account, 0) != version, timeout=timeout)
        return _versions.get(account, 0)


def message_stream_position(account: str) -> tuple[str, int]:
    with _condition:
        if account not in _stream_ids:
            _stream_ids[account] = uuid4().hex
        return _stream_ids[account], _message_seqs.get(account, 0)


def publish_new_messages(account: str, payload: dict[str, Any]) -> dict[str, Any]:
    """Publish one account-scoped `new_messages` summary batch."""
    canonical = _require_account(account)
    if not isinstance(payload, dict) or payload.get("account") != canonical:
        raise ValueError("new_messages payload account must match the target account")
    messages = payload.get("messages")
    if not isinstance(messages, list):
        raise ValueError("new_messages payload must include a messages list")
    for item in messages:
        if not isinstance(item, dict) or item.get("account") != canonical:
            raise ValueError("Every message in new_messages must belong to the target account")

    with _condition:
        seq = _message_seqs.get(canonical, 0) + 1
        _message_seqs[canonical] = seq
        data = deepcopy(payload)
        data["sequence"] = seq
        queue = _account_events.setdefault(canonical, deque(maxlen=_MAX_ACCOUNT_EVENTS))
        queue.append({"event": "new_messages", "sequence": seq, "data": data})
        _condition.notify_all()
        return deepcopy(data)


def publish_new_messages_error(account: str, payload: dict[str, Any]) -> dict[str, Any]:
    """Publish one account-scoped `new_messages_error` event so errors surface explicitly."""
    canonical = _require_account(account)
    if not isinstance(payload, dict) or payload.get("account") != canonical:
        raise ValueError("new_messages_error payload account must match the target account")

    with _condition:
        seq = _message_seqs.get(canonical, 0) + 1
        _message_seqs[canonical] = seq
        data = deepcopy(payload)
        data["sequence"] = seq
        queue = _account_events.setdefault(canonical, deque(maxlen=_MAX_ACCOUNT_EVENTS))
        queue.append({"event": "new_messages_error", "sequence": seq, "data": data})
        _condition.notify_all()
        return deepcopy(data)


async def wait_account_events(
    account: str,
    snapshot_version: int,
    message_seq: int | None,
    *,
    stream_id: str | None,
    timeout: float = 10,
) -> tuple[int, list[dict[str, Any]]]:
    """Wait until either snapshot version or account-scoped message event sequence advances."""
    cancelled = False

    def changed():
        return cancelled or _versions.get(account, 0) != snapshot_version or (
            message_seq is not None and (
                _message_seqs.get(account, 0) != message_seq or _stream_ids.get(account) != stream_id
            )
        )

    def wait():
        with _condition:
            _condition.wait_for(changed, timeout=timeout)
            if cancelled:
                raise asyncio.CancelledError
            observed_version = _versions.get(account, 0)
            if message_seq is None:
                return observed_version, []
            current_stream, latest = message_stream_position(account)
            queue = _account_events.get(account)
            oldest_cursor = queue[0]["sequence"] - 1 if queue else latest
            cursor = message_seq
            events = []
            if stream_id != current_stream or cursor > latest or cursor < oldest_cursor:
                # Sequence numbers are process-local; the retained replay window is bounded.
                reason = "reset" if stream_id != current_stream or cursor > latest else "expired"
                cursor = oldest_cursor
                data = {"account": account, "sequence": cursor, "stream_id": current_stream, "reason": reason}
                events.append({"event": "message_cursor", "sequence": cursor, "data": data})
            if queue:
                events.extend(deepcopy(item) for item in queue if item["sequence"] > cursor)
            return observed_version, events

    try:
        return await asyncio.to_thread(wait)
    except asyncio.CancelledError:
        # Cancelling the await alone leaves the worker blocked until the heartbeat.
        with _condition:
            cancelled = True
            _condition.notify_all()
        raise


def clear_account_events(account: str | None = None) -> None:
    """Clear event state for one account (on deletion) or all accounts (in tests)."""
    with _condition:
        if account is None:
            _versions.clear()
            _message_seqs.clear()
            _stream_ids.clear()
            _account_events.clear()
        else:
            _versions.pop(account, None)
            _message_seqs.pop(account, None)
            _stream_ids.pop(account, None)
            _account_events.pop(account, None)
        _condition.notify_all()
