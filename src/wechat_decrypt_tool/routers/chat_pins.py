"""Current group pins from the verified contact snapshot, never from operation history."""

from contextlib import closing
from hashlib import md5
from pathlib import Path
import re
import sqlite3
from typing import Iterator

from fastapi import APIRouter, HTTPException

from ..chat_accounts import resolve_chat_account_context
from ..chat_helpers import _format_session_time, _infer_last_message_brief, _iter_message_db_paths, _quote_ident
from ..snapshot_registry import get_current_snapshot, resolve_account_database_dir, snapshot_generation
from ..sqlite_diagnostics import open_sqlite_readonly
from .chat_contacts import _decode_varint


router = APIRouter()


class _UnsupportedPins(Exception):
    """The snapshot does not declare the verified current-list format."""


def _varint(data: bytes, offset: int) -> tuple[int, int]:
    value, end = _decode_varint(data, offset)
    if value is None or value.bit_length() > 64:
        raise HTTPException(422, "群置顶数据中的整数无效。")
    return value, end


def _fields(data: bytes, expected: dict[int, int]) -> Iterator[tuple[int, int | bytes]]:
    """Read only the observed protobuf layouts; never recursively guess at arbitrary blobs."""
    offset = 0
    while offset < len(data):
        key, offset = _varint(data, offset)
        number, wire = key >> 3, key & 7
        if not 0 < number < (1 << 29) or wire > 5:
            raise HTTPException(422, "群置顶数据中的字段无效。")
        if expected.get(number) != wire:
            raise _UnsupportedPins("当前快照的群置顶字段格式暂不支持。")
        value, offset = _varint(data, offset)
        if wire == 0:
            yield number, value
        else:
            end = offset + value
            if end > len(data):
                raise HTTPException(422, "群置顶数据不完整。")
            yield number, data[offset:end]
            offset = end


def _parse_pin_ids(data: bytes) -> list[str]:
    # Only an explicit empty field 1 proves that no pins remain after unpinning.
    lists = [value for key, value in _fields(data, {1: 2, 3: 0, 4: 0, 6: 0}) if key == 1]
    if not lists:
        raise _UnsupportedPins("当前快照没有可识别的群置顶列表。")
    if len(lists) != 1:
        raise HTTPException(422, "群置顶列表字段重复。")

    ids: dict[str, None] = {}
    for _, entry in _fields(lists[0], {1: 2}):
        # Field 1.1.3 is the original message's uint64 server ID, not a local row ID.
        fields = _fields(entry, {1: 0, 2: 2, 3: 0, 4: 0, 5: 2, 6: 2, 7: 2})
        matches = [value for key, value in fields if key == 3]
        if len(matches) != 1 or not matches[0]:
            raise HTTPException(422, "群置顶原消息标识无效。")
        server_id = str(matches[0])
        if server_id in ids:
            raise HTTPException(422, "群置顶原消息标识重复。")
        ids[server_id] = None
    return list(ids)


def _read_pin_ids(account_dir: Path, username: str) -> list[str]:
    path = resolve_account_database_dir(account_dir) / "contact.db"
    if not path.is_file():
        raise _UnsupportedPins("当前快照缺少群资料库。")
    with closing(open_sqlite_readonly(path)) as db:
        columns = {row[1] for row in db.execute("PRAGMA table_info(chat_room_info_detail)")}
        if not {"username_", "ext_buffer_"} <= columns:
            raise _UnsupportedPins("当前快照不支持读取群置顶列表。")
        rows = db.execute(
            "SELECT ext_buffer_ FROM chat_room_info_detail WHERE username_ COLLATE BINARY = ? LIMIT 2",
            (username,),
        ).fetchall()
    if len(rows) > 1:
        raise HTTPException(422, "当前快照中同一群的资料不唯一。")
    if not rows or rows[0][0] is None:
        raise _UnsupportedPins("当前快照中没有这个群的置顶资料。")
    data = rows[0][0]
    if not isinstance(data, bytes):
        raise HTTPException(422, "群置顶数据类型无效。")
    return _parse_pin_ids(data)


def group_table_names(username: str) -> tuple[str, str]:
    digest = md5(username.encode("utf-8")).hexdigest()
    return f"msg_{digest}", f"chat_{digest}"


def _resolve_items(account_dir: Path, username: str, ids: list[str]) -> list[dict]:
    if not ids:
        return []
    items = {
        sid: dict(serverIdStr=sid, anchorId=None, preview="", status="missing", reason="当前快照中没有这条原消息。")
        for sid in ids
    }
    tables = group_table_names(username)
    for path in _iter_message_db_paths(account_dir):
        with closing(open_sqlite_readonly(path)) as db:
            names = db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name COLLATE NOCASE IN (?,?)", tables
            ).fetchall()
            for (name,) in names:
                # One batched lookup per exact group table. Never read message bodies, sender IDs or the announcement.
                query = (
                    f"SELECT server_id, local_id, local_type, create_time FROM {_quote_ident(name)} "
                    f"WHERE server_id IN ({','.join('?' for _ in ids)})"
                )
                for server_id, local_id, kind, timestamp in db.execute(query, ids):
                    sid = str(server_id)
                    if sid not in items or not isinstance(local_id, int) or local_id <= 0:
                        raise HTTPException(422, "群置顶原消息定位信息无效。")
                    item = items[sid]
                    if item["status"] != "missing":
                        item.update(anchorId=None, preview="", status="ambiguous", reason="当前群内有多条消息匹配，无法唯一定位。")
                        continue
                    if not isinstance(kind, int) or not isinstance(timestamp, int):
                        raise HTTPException(422, "群置顶原消息类型或时间无效。")
                    brief = _infer_last_message_brief(kind & 0xFFFFFFFF, kind >> 32)
                    preview = f"{brief} {_format_session_time(timestamp)}".strip()
                    item.update(anchorId=f"{path.stem}:{name}:{local_id}", preview=preview, status="available", reason="")
    return list(items.values())


def resolve_group(account: str | None, username: str) -> Path:
    if not account or not account.strip() or not re.fullmatch(r"[^@\s/\\:\x00]+@chatroom", username):
        raise HTTPException(400, "请指定当前账号和群聊。")
    directory = resolve_chat_account_context(account, persist_source=False).account_dir
    if directory.name != account:
        raise HTTPException(400, "群置顶账号不匹配。")
    return directory


def _ensure_current(account_dir: Path, generation: str) -> None:
    # A request holds a lease on its original generation even if a newer snapshot is published.
    current = get_current_snapshot(account_dir)
    latest = Path(current["generation_path"]).name if current else "legacy"
    if latest != generation:
        raise HTTPException(409, "快照已切换，请刷新群置顶列表。")


def _read_pins(account_dir: Path, username: str) -> dict:
    generation = snapshot_generation(account_dir)
    try:
        ids = _read_pin_ids(account_dir, username)
        items = _resolve_items(account_dir, username, ids)
    except _UnsupportedPins as exc:
        status, reason, items = "unsupported", str(exc), []
    except (sqlite3.Error, OSError) as exc:
        raise HTTPException(500, "读取群置顶或原消息数据库失败。") from exc
    else:
        status, reason = "success", ""
    _ensure_current(account_dir, generation)
    return {
        "account": account_dir.name, "username": username, "snapshotGeneration": generation,
        "status": status, "reason": reason, "items": items,
    }


@router.get("/api/chat/group-pins", summary="查看当前快照中的群置顶消息")
def get_group_pins(account: str, username: str):
    return _read_pins(resolve_group(account, username), username)


def validate_jump(account_dir: Path, username: str, anchor_id: str, server_id: str | None, generation: str | None) -> None:
    if not generation or not server_id or not re.fullmatch(r"[1-9][0-9]{0,19}", server_id):
        raise HTTPException(400, "群置顶跳转参数无效。")
    if snapshot_generation(account_dir) != generation:
        raise HTTPException(409, "快照已切换，请刷新群置顶列表。")
    current = _read_pins(account_dir, username)
    for item in current["items"]:
        if item["serverIdStr"] == server_id:
            if item["status"] != "available" or item["anchorId"] != anchor_id:
                raise HTTPException(409, item["reason"] or "群置顶原消息位置已变化。")
            return
    raise HTTPException(409, current["reason"] or "这条消息已不在群置顶列表中。")


def check_jump_result(
    account_dir: Path, username: str, generation: str, server_id: str, anchor_id: str, message: dict,
) -> None:
    if message["id"] != anchor_id or str(message["serverId"]) != server_id:
        raise HTTPException(409, "群置顶原消息已变化，请刷新。")
    # A legacy import can be modified in place while the surrounding context is assembled.
    if generation == "legacy":
        validate_jump(account_dir, username, anchor_id, server_id, generation)
    else:
        _ensure_current(account_dir, generation)
