"""Native friend-request acceptance service (`VerifyUser`) for WeChat 4.x.

Implements Spec Sections 4.5, 6, 7.1, and 7.2:
- Shares the process-wide ExclusiveActionQueue and durable NativeIntentLedger
  with NativeSendService so Frida never attaches twice concurrently.
- Reads pending friend verifications from `general.db` (`FMessageTable`) and
  `contact.db` (`contact` + `stranger`), computing deterministic `request_id`
  and `fingerprint` shared identically with `GET /api/general/friend-verifications`.
- NEVER trusts client-supplied `ticket` or `encrypt_user_name`: credentials are
  re-read live server-side inside `before_commit_guard` immediately before
  `friendCommit`.
- Blocks duplicate concurrent/unknown accepts per `(account, request_id)` and
  `(account, username)`.
- Recovers `outcome_unknown` by querying `contact.db` (`username, local_type,
  flag, delete_flag`) instead of ever blindly retrying `VerifyUser`.
"""
from __future__ import annotations

import asyncio
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
import logging
from pathlib import Path
import re
import sqlite3
import threading
import time
from typing import Any, Callable, Optional

from ..chat_accounts import resolve_chat_account_context
from ..chat_helpers import _load_contact_rows, _pick_display_name
from ..snapshot_registry import resolve_account_database_dir, snapshot_read_scope
from ..sqlite_diagnostics import is_usable_sqlite_db
from .driver import (
    DriverFriendAcceptResult,
    DriverFriendInspectResult,
    NativeFridaDriver,
    get_native_driver,
)
from .errors import (
    ERR_FRIEND_OUTCOME_UNKNOWN,
    ERR_FRIEND_REQUEST_CHANGED,
    ERR_NATIVE_ACCOUNT_CHANGED,
    ERR_NATIVE_PROCESS_QUARANTINED,
    ERR_NATIVE_UNAVAILABLE,
    NativeAccountChangedError,
    NativeBridgeError,
    NativeFriendOutcomeUnknownError,
    NativeFriendRequestChangedError,
    NativeProcessQuarantinedError,
    NativeValidationError,
    WeChatBridgeError,
)
from .ledger import NativeIntentLedger
from .models import (
    FriendAcceptCredential,
    FriendAcceptReceipt,
    FriendLedgerEntry,
    FriendVerificationItem,
    NativeChannelStatus,
    NativeProbeReport,
    compute_friend_fingerprint,
    compute_friend_request_id,
    is_valid_identifier,
    is_valid_sha256,
    validate_friend_labels,
    validate_friend_remark,
)
from .pacing import (
    FriendPacingReservation,
    NativePacingController,
    get_pacing_controller,
)
from .service import (
    ExclusiveActionQueue,
    _await_uninterruptible,
    _error_to_probe_report,
    _probe_lightweight_process,
    get_native_send_service,
    get_shared_action_queue,
    resolve_expected_native_account_id,
)

logger = logging.getLogger(__name__)

FRIEND_EXPIRE_WINDOW_S = 259_200.0  # 3 days (72h)
DEFAULT_PENDING_LIMIT = 1000


# ---------------------------------------------------------------------------
# Shared FMessageTable + contact.db Readers (used by NativeFriendService & routers/general.py)
# ---------------------------------------------------------------------------
from ..shared_utils import (
    decode_protobuf_varint as _decode_varint,
    safe_int as _safe_int,
)

def _clean_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        try:
            out = value.decode("utf-8", "replace")
        except Exception:
            out = ""
    else:
        out = str(value)
    return out.replace("\x00", "").strip()


def _coerce_blob_bytes(value: Any) -> bytes:
    if value is None:
        return b""
    if isinstance(value, bytes):
        return value
    if isinstance(value, bytearray):
        return bytes(value)
    if isinstance(value, memoryview):
        return value.tobytes()
    text = str(value or "").strip()
    if not text:
        return b""
    compact = re.sub(r"\s+", "", text)
    if compact.lower().startswith("0x"):
        compact = compact[2:]
    if len(compact) >= 2 and len(compact) % 2 == 0 and re.fullmatch(r"[0-9a-fA-F]+", compact):
        try:
            return bytes.fromhex(compact)
        except Exception:
            return b""
    return text.encode("utf-8", "replace")


def parse_friend_detail_expired(detail_buffer: Any) -> bool | None:
    """Parse protobuf field 4 (`expired`) from FMessageTable.fmessage_detail_buf_."""
    raw = _coerce_blob_bytes(detail_buffer)
    if not raw:
        return None
    idx = 0
    while idx < len(raw):
        tag, next_idx = _decode_varint(raw, idx)
        if tag is None or tag == 0 or next_idx <= idx:
            return None
        idx = next_idx
        field_no = tag >> 3
        wire_type = tag & 0x7
        if wire_type == 0:
            value, next_idx = _decode_varint(raw, idx)
            if value is None or next_idx <= idx:
                return None
            idx = next_idx
            if field_no == 4:
                return bool(value)
            continue
        if wire_type == 1:
            if idx + 8 > len(raw):
                return None
            idx += 8
            continue
        if wire_type == 2:
            size, next_idx = _decode_varint(raw, idx)
            if size is None or next_idx <= idx:
                return None
            idx = next_idx
            end = idx + int(size)
            if end > len(raw):
                return None
            idx = end
            continue
        if wire_type == 5:
            if idx + 4 > len(raw):
                return None
            idx += 4
            continue
        return None
    return False


def evaluate_friend_verification_state(
    *,
    is_sender: bool,
    type_value: int,
    timestamp: int,
    detail_expired: bool | None,
    contact_membership_available: bool,
    contact_added: bool,
    now_ts: float,
) -> tuple[str, bool]:
    """Return `(verification_state, is_pending)` consistently across list & accept."""
    if type_value != 37 or not contact_membership_available:
        return "unknown", False
    if contact_added:
        return "accepted", False
    if detail_expired is True:
        return "expired", False
    if timestamp > 0 and now_ts - float(timestamp) > FRIEND_EXPIRE_WINDOW_S:
        return "expired", False
    if timestamp > 0:
        if is_sender:
            return "outgoing", False
        return "pending", True
    return "unknown", False


def _connect_sqlite(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.text_factory = lambda b: b.decode("utf-8", "replace")
    return conn


def check_contact_db_friend_status(contact_db_path: Path, usernames: list[str]) -> tuple[dict[str, bool], bool]:
    """Query `contact` table (`username, local_type, flag, delete_flag`) for confirmed friend status.

    Returns `(membership_map, contact_db_available)` where `membership_map[u]` is True iff
    `u` is an active non-deleted, non-blocked regular friend (`local_type == 1`).
    """
    targets = list(dict.fromkeys([_clean_text(u) for u in usernames if _clean_text(u)]))
    if not contact_db_path.exists() or not is_usable_sqlite_db(contact_db_path):
        return {}, False
    if not targets:
        return {}, True

    try:
        with closing(_connect_sqlite(contact_db_path)) as conn:
            cols = {
                str(r[1]).lower()
                for r in conn.execute("PRAGMA table_info(contact)").fetchall()
            }
            if "username" not in cols or "local_type" not in cols:
                return {}, False
            select_cols = ["username", "local_type"]
            has_flag = "flag" in cols
            has_delete = "delete_flag" in cols
            if has_flag:
                select_cols.append("flag")
            if has_delete:
                select_cols.append("delete_flag")
            placeholders = ",".join("?" for _ in targets)
            rows = conn.execute(
                f"SELECT {', '.join(select_cols)} FROM contact WHERE username IN ({placeholders})",
                targets,
            ).fetchall()
    except Exception:
        return {}, False

    out: dict[str, bool] = {}
    for row in rows:
        uname = _clean_text(row["username"])
        if not uname:
            continue
        local_type = _safe_int(row["local_type"], 0)
        flag = _safe_int(row["flag"], 0) if has_flag else 0
        delete_flag = _safe_int(row["delete_flag"], 0) if has_delete else 0
        is_confirmed = (local_type == 1) and (delete_flag == 0) and ((flag & 8) != 8)
        out[uname] = is_confirmed
    return out, True


def is_confirmed_contact(account: str, username: str) -> bool:
    """Check `contact.db` (`SELECT username, local_type, flag, delete_flag FROM contact WHERE username = ?`)."""
    uname = _clean_text(username)
    if not uname:
        return False
    with snapshot_read_scope(independent=True):
        ctx = resolve_chat_account_context(account)
        contact_db = resolve_account_database_dir(ctx.account_dir) / "contact.db"
        memberships, available = check_contact_db_friend_status(contact_db, [uname])
        if not available:
            return False
        return bool(memberships.get(uname, False))


def resolve_friend_nickname(contact_row: dict[str, Any] | None, username: str) -> str:
    """Deterministic nickname extraction shared between list_friend_verifications and NativeFriendService."""
    if isinstance(contact_row, dict):
        nick = _clean_text(contact_row.get("nick_name"))
        if nick:
            return nick
        picked = _clean_text(_pick_display_name(contact_row, username))
        if picked:
            return picked
    return username


def compute_row_friend_identity(
    *,
    account: str,
    row_id: int,
    username: str,
    encrypt_user_name: str,
    timestamp: int,
    nickname: str,
    verification: str,
    ticket: str,
    scene: int,
    remark: str,
    label_ids: str,
) -> tuple[str, str]:
    """Compute identical `(request_id, fingerprint)` across general.py and NativeFriendService."""
    request_id = compute_friend_request_id(
        account=account,
        row_id=row_id,
        username=username,
        encrypt_username=encrypt_user_name,
        timestamp=timestamp,
    )
    fingerprint = compute_friend_fingerprint(
        request_id=request_id,
        username=username,
        nickname=nickname,
        verification=verification,
        ticket=ticket,
        scene=scene,
        remark=remark,
        label_ids=label_ids,
    )
    return request_id, fingerprint


@dataclass(frozen=True)
class _LiveFriendRow:
    item: FriendVerificationItem
    credential: FriendAcceptCredential
    is_pending: bool
    is_confirmed_friend: bool


def read_live_pending_friend_rows(
    account: str,
    *,
    limit: int = DEFAULT_PENDING_LIMIT,
    now_ts: Optional[float] = None,
) -> list[_LiveFriendRow]:
    """Read live `FMessageTable` (`type_ = 37 AND is_sender_ = 0`) + `contact.db` for *account*."""
    with snapshot_read_scope(independent=True):
        ctx = resolve_chat_account_context(account)
        account_name = ctx.name
        db_dir = resolve_account_database_dir(ctx.account_dir)
        general_db = db_dir / "general.db"
        contact_db = db_dir / "contact.db"

        if not general_db.exists() or not is_usable_sqlite_db(general_db):
            raise NativeFriendRequestChangedError(
                f"无法读取账号 {account_name} 的 general.db",
                stage="friend.read_db",
            )
        if not contact_db.exists() or not is_usable_sqlite_db(contact_db):
            raise NativeFriendRequestChangedError(
                f"无法读取账号 {account_name} 的 contact.db",
                stage="friend.read_db",
            )

        with closing(_connect_sqlite(general_db)) as conn:
            rows = conn.execute(
                """
                SELECT rowid AS row_id_, user_name_, type_, timestamp_,
                       encrypt_user_name_, content_, is_sender_, ticket_,
                       scene_, hex(CAST(fmessage_detail_buf_ AS BLOB)) AS fmessage_detail_hex_,
                       remark_, label_ids_
                FROM FMessageTable
                WHERE type_ = 37 AND is_sender_ = 0
                ORDER BY timestamp_ DESC, rowid DESC
                LIMIT ?
                """,
                (max(1, int(limit)),),
            ).fetchall()

        usernames = list(dict.fromkeys([_clean_text(r["user_name_"]) for r in rows if _clean_text(r["user_name_"])]))
        memberships, membership_ok = check_contact_db_friend_status(contact_db, usernames)
        if not membership_ok:
            raise NativeFriendRequestChangedError(
                f"无法核验账号 {account_name} 的通讯录状态",
                stage="friend.read_contact",
            )
        contact_rows = _load_contact_rows(contact_db, usernames) if usernames else {}

        current_ts = float(now_ts) if now_ts is not None else datetime.now().timestamp()
        results: list[_LiveFriendRow] = []
        for r in rows:
            row_id = _safe_int(r["row_id_"], 0)
            username = _clean_text(r["user_name_"])
            if not username:
                continue
            type_val = _safe_int(r["type_"], 0)
            ts = _safe_int(r["timestamp_"], 0)
            encrypt_user = _clean_text(r["encrypt_user_name_"])
            content = _clean_text(r["content_"])
            is_sender = bool(_safe_int(r["is_sender_"], 0))
            ticket = _clean_text(r["ticket_"])
            scene = _safe_int(r["scene_"], 0)
            remark = _clean_text(r["remark_"])
            label_ids = _clean_text(r["label_ids_"])
            detail_expired = parse_friend_detail_expired(r["fmessage_detail_hex_"])
            contact_added = bool(memberships.get(username, False))

            state_str, is_pending = evaluate_friend_verification_state(
                is_sender=is_sender,
                type_value=type_val,
                timestamp=ts,
                detail_expired=detail_expired,
                contact_membership_available=True,
                contact_added=contact_added,
                now_ts=current_ts,
            )
            nickname = resolve_friend_nickname(contact_rows.get(username), username)
            request_id, fingerprint = compute_row_friend_identity(
                account=account_name,
                row_id=row_id,
                username=username,
                encrypt_user_name=encrypt_user,
                timestamp=ts,
                nickname=nickname,
                verification=content,
                ticket=ticket,
                scene=scene,
                remark=remark,
                label_ids=label_ids,
            )
            item = FriendVerificationItem(
                request_id=request_id,
                fingerprint=fingerprint,
                account=account_name,
                row_id=row_id,
                username=username,
                nickname=nickname,
                verification=content,
                scene=scene,
                received_at=ts,
                remark=remark,
                labels=label_ids,
                status=state_str,
                is_friend=contact_added,
                expired=(state_str == "expired"),
            )
            credential = FriendAcceptCredential(
                username=username,
                request_username=username,
                encrypted_username=encrypt_user,
                ticket=ticket,
                scene=scene,
                remark=remark,
                labels=label_ids,
                verification=content,
                received_at=ts,
                fingerprint=fingerprint,
            )
            results.append(
                _LiveFriendRow(
                    item=item,
                    credential=credential,
                    is_pending=is_pending,
                    is_confirmed_friend=contact_added,
                )
            )
        return results


# ---------------------------------------------------------------------------
# NativeFriendService
# ---------------------------------------------------------------------------
class NativeFriendService:
    """Native VerifyUser friend-acceptance service sharing queue & ledger with NativeSendService."""

    def __init__(
        self,
        *,
        driver: Optional[NativeFridaDriver] = None,
        ledger: Optional[NativeIntentLedger] = None,
        pacing: Optional[NativePacingController] = None,
        action_queue: Optional[ExclusiveActionQueue] = None,
        pending_reader: Optional[Callable[[str], list[_LiveFriendRow]]] = None,
        contact_checker: Optional[Callable[[str, str], bool]] = None,
        process_probe: Optional[Callable[[], Any]] = None,
    ) -> None:
        self._driver = driver
        self._explicit_ledger = ledger
        self._pacing = pacing
        self._action_queue = action_queue
        self._pending_reader = pending_reader or read_live_pending_friend_rows
        self._contact_checker = contact_checker or is_confirmed_contact
        self._process_probe = process_probe or _probe_lightweight_process

    @property
    def driver(self) -> NativeFridaDriver:
        return self._driver if self._driver is not None else get_native_driver()

    @property
    def ledger(self) -> NativeIntentLedger:
        if self._explicit_ledger is not None:
            return self._explicit_ledger
        return get_native_send_service().ledger

    @property
    def pacing(self) -> NativePacingController:
        return self._pacing if self._pacing is not None else get_pacing_controller()

    @property
    def action_queue(self) -> ExclusiveActionQueue:
        return self._action_queue if self._action_queue is not None else get_shared_action_queue()

    def list_pending(self, account: str) -> list[FriendVerificationItem]:
        """List pending incoming friend verifications (`type==37 && !isSender`) without exposing tickets."""
        acct = str(account or "").strip()
        if not is_valid_identifier(acct):
            raise NativeValidationError("账号标识无效")
        rows = self._pending_reader(acct)
        return [row.item for row in rows if row.is_pending and row.credential.ticket]

    async def probe(self, account: str | None = None) -> NativeProbeReport:
        """Read-only native friend-accept probe (`friendDry`, zero friends accepted)."""
        resolved_account = str(account or "").strip()
        if not resolved_account:
            try:
                resolved_account = resolve_chat_account_context(None).name
            except Exception as exc:
                raise NativeValidationError("请指定有效的微信账号") from exc
        if not is_valid_identifier(resolved_account):
            raise NativeValidationError("账号标识无效")

        expected_native = resolve_expected_native_account_id(resolved_account)
        async with self.action_queue.acquire():
            snap = await asyncio.to_thread(self._process_probe)
            try:
                res: DriverFriendInspectResult = await _await_uninterruptible(
                    self.driver.inspect_friend,
                    resolved_account,
                    expected_native_account_id=expected_native,
                )
            except NativeBridgeError as exc:
                return _error_to_probe_report(exc, snap)

            matched = (
                expected_native is None
                or not res.native_account_id
                or res.native_account_id == expected_native
            )
            return NativeProbeReport(
                running=True,
                pid=res.identity.process_id,
                window_found=res.identity.hwnd_int > 0,
                hwnd=res.identity.hwnd_int if res.identity.hwnd_int > 0 else snap.hwnd,
                locked=snap.locked,
                native=NativeChannelStatus(
                    ready=bool(res.ready and matched),
                    wechat_version=res.wechat_version,
                    abi_status="supported",
                    account_matched=matched,
                    quarantined=False,
                    can_quote=False,
                    can_mention_members=False,
                    can_send_group=False,
                    can_accept_friend=bool(res.ready and matched),
                    detail=(
                        f"WeChat {res.wechat_version} 原生好友通过只读自检通过（未执行通过操作）"
                        if res.ready and matched
                        else "当前微信实时登录账号与所选账号不匹配"
                    ),
                    error_code=None if matched else ERR_NATIVE_ACCOUNT_CHANGED,
                ),
                abi_recipe_id=res.abi_recipe_id,
            )

    def recover_outcome(self, account: str, operation_id: str) -> FriendAcceptReceipt:
        """Check `contact.db` to recover an `outcome_unknown` friend accept without retrying VerifyUser."""
        acct = str(account or "").strip()
        op_id = str(operation_id or "").strip()
        if not is_valid_identifier(acct) or not is_valid_identifier(op_id):
            raise NativeValidationError("无效的账号或操作编号")
        entry = self.ledger.get_friend_operation(op_id)
        if entry is None or entry.account != acct:
            raise NativeFriendRequestChangedError("未找到对应的好友通过操作记录")

        if entry.status in ("confirmed_contact", "server_accepted"):
            return FriendAcceptReceipt(
                operation_id=entry.operation_id,
                request_id=entry.request_id,
                account=entry.account,
                username=entry.username,
                state="confirmed_contact" if entry.status == "confirmed_contact" else "server_accepted",
                timestamp=entry.updated_at,
            )

        if entry.status in ("outcome_unknown", "needs_review"):
            if self._contact_checker(acct, entry.username):
                updated = self.ledger.mark_friend_confirmed_contact(
                    entry.operation_id,
                    metadata_update={"recovered_via": "contact_db"},
                )
                return FriendAcceptReceipt(
                    operation_id=updated.operation_id,
                    request_id=updated.request_id,
                    account=updated.account,
                    username=updated.username,
                    state="confirmed_contact",
                    detail="已在本地通讯录中确认成为好友",
                    timestamp=updated.updated_at,
                )
            return FriendAcceptReceipt(
                operation_id=entry.operation_id,
                request_id=entry.request_id,
                account=entry.account,
                username=entry.username,
                state="outcome_unknown",
                error_code=entry.error_code or ERR_FRIEND_OUTCOME_UNKNOWN,
                detail="好友通过结果仍待核对；本地通讯录尚未确认该联系人，禁止重复调用通过验证",
                needs_review=True,
                timestamp=entry.updated_at,
            )

        return FriendAcceptReceipt(
            operation_id=entry.operation_id,
            request_id=entry.request_id,
            account=entry.account,
            username=entry.username,
            state="not_attempted",
            error_code=entry.error_code,
            timestamp=entry.updated_at,
        )

    async def accept(
        self,
        *,
        account: str,
        request_id: str,
        fingerprint: str,
        operation_id: str | None = None,
        remark: str | None = None,
        labels: list[str] | tuple[str, ...] | None = None,
        expected_db_storage_path: str | None = None,
        expected_native_account_id: str | None = None,
    ) -> FriendAcceptReceipt:
        """Accept a pending friend request via native `VerifyUser` with server-side credential re-read.

        - NEVER accepts client-supplied `ticket` or `encrypt_user_name`.
        - Validates optional `remark` and `labels` at entry boundary and injects them after
          `before_commit_guard` re-reads `FMessageTable` and verifies `fingerprint`.
        - Logs ONLY sanitized summary metadata (`has_remark`, `remark_length`, `label_count`)
          to the durable ledger.
        - Recovers prior `outcome_unknown` via `contact.db` without ever re-invoking `VerifyUser`.
        """
        started = time.monotonic()
        acct = str(account or "").strip()
        req_id = str(request_id or "").strip()
        fp = str(fingerprint or "").strip()
        op_id_input = str(operation_id).strip() if operation_id is not None and str(operation_id).strip() else None

        if not is_valid_identifier(acct):
            raise NativeValidationError("账号标识无效")
        if not req_id.startswith("friend-") or not is_valid_identifier(req_id):
            raise NativeValidationError("好友验证 request_id 格式无效")
        if not is_valid_sha256(fp):
            raise NativeValidationError("好友验证 fingerprint 格式无效")
        if op_id_input is not None and not is_valid_identifier(op_id_input):
            raise NativeValidationError("operation_id 格式无效")

        validated_remark = validate_friend_remark(remark) if remark is not None else None
        validated_labels = validate_friend_labels(labels) if labels is not None else None

        expected_native = (
            expected_native_account_id
            if expected_native_account_id is not None
            else resolve_expected_native_account_id(acct)
        )

        async with self.action_queue.acquire():
            # 1. Check prior uncertain operation by request_id first -> recover via contact.db (NEVER retry VerifyUser!)
            prev_req = self.ledger.get_latest_friend_operation(acct, request_id=req_id)
            if prev_req is not None and (prev_req.status in ("outcome_unknown", "needs_review") or prev_req.needs_review):
                return await asyncio.to_thread(self.recover_outcome, acct, prev_req.operation_id)

            # 2. Initial live DB read before attaching Frida
            initial_row = await asyncio.to_thread(self._find_live_pending_row, acct, req_id, fp)
            username = initial_row.item.username
            received_at = initial_row.item.received_at

            # Also check prior uncertain operation for same username -> contact.db recovery without retrying VerifyUser
            prev_user = self.ledger.get_latest_friend_operation(acct, username=username)
            if prev_user is not None and (prev_user.status in ("outcome_unknown", "needs_review") or prev_user.needs_review):
                return await asyncio.to_thread(self.recover_outcome, acct, prev_user.operation_id)

            # 3. Reserve durable ledger row (blocks concurrent active or already-accepted ops; sanitized summary only)
            reserve_meta: dict[str, Any] = {}
            if validated_remark is not None:
                reserve_meta["has_remark"] = bool(validated_remark)
                reserve_meta["remark_length"] = len(validated_remark)
            if validated_labels is not None:
                reserve_meta["label_count"] = len(validated_labels)
            entry: FriendLedgerEntry = self.ledger.reserve_friend_operation(
                account=acct,
                request_id=req_id,
                username=username,
                fingerprint=fp,
                operation_id=op_id_input,
                metadata=reserve_meta or None,
            )

            # 4. Reserve friend pacing (3.0s+jitter cooldown & 10/hr rolling cap)
            pacing_res: Optional[FriendPacingReservation] = None
            try:
                pacing_res = self.pacing.reserve_friend_accept(acct, req_id)
            except WeChatBridgeError as exc:
                self._safe_mark_friend_not_attempted(entry.operation_id, exc.code)
                raise

            persisted_ref = [False]
            guard_detail_ref: list[Optional[str]] = [None]

            def _before_commit_guard() -> FriendAcceptCredential:
                """Server-side pre-commit re-read of FMessageTable + contact.db before friendCommit."""
                try:
                    live_row = self._find_live_pending_row(acct, req_id, fp)
                    if live_row.item.username != username:
                        raise NativeFriendRequestChangedError("好友验证目标用户名在提交前发生变化")
                    cred = live_row.credential
                    if not cred.ticket or not cred.encrypted_username:
                        raise NativeFriendRequestChangedError("好友验证记录缺少有效服务端凭证，已中止")
                except NativeBridgeError as exc:
                    guard_detail_ref[0] = exc.detail
                    raise
                effective_remark = validated_remark if validated_remark is not None else cred.remark
                if validated_labels is not None:
                    effective_label_list = list(validated_labels)
                else:
                    effective_label_list = [item.strip() for item in cred.labels.split(",") if item.strip()]
                effective_labels_csv = ",".join(effective_label_list)
                effective_cred = FriendAcceptCredential(
                    username=cred.username,
                    request_username=cred.request_username,
                    encrypted_username=cred.encrypted_username,
                    ticket=cred.ticket,
                    scene=cred.scene,
                    remark=effective_remark,
                    labels=effective_labels_csv,
                    verification=cred.verification,
                    received_at=cred.received_at,
                    fingerprint=cred.fingerprint,
                )
                # Persist durable attempted=True right before VerifyUser commit (sanitized metadata only)
                self.ledger.persist_friend_submission(
                    entry.operation_id,
                    metadata_update={
                        "has_remark": bool(effective_remark),
                        "remark_length": len(effective_remark),
                        "label_count": len(effective_label_list),
                    },
                )
                persisted_ref[0] = True
                return effective_cred

            try:
                result: DriverFriendAcceptResult = await _await_uninterruptible(
                    self.driver.accept_friend,
                    acct,
                    operation_id=entry.operation_id,
                    request_id=req_id,
                    username=username,
                    fingerprint=fp,
                    received_at=received_at,
                    before_commit_guard=_before_commit_guard,
                    expected_db_storage_path=expected_db_storage_path,
                    expected_native_account_id=expected_native,
                )
            except asyncio.CancelledError:
                row = self.ledger.get_friend_operation(entry.operation_id)
                if row is not None and row.status == "submitted":
                    self._safe_mark_friend_outcome_unknown(entry.operation_id, "CANCELLED_AFTER_SUBMIT")
                    self.pacing.retain_friend_outcome_unknown(pacing_res)
                elif row is not None and row.status == "queued":
                    self._safe_mark_friend_not_attempted(entry.operation_id, "CANCELLED_BEFORE_SUBMIT")
                    self.pacing.rollback_friend_not_attempted(pacing_res)
                raise
            except BaseException as exc:
                row = self.ledger.get_friend_operation(entry.operation_id)
                code = getattr(exc, "code", ERR_FRIEND_OUTCOME_UNKNOWN if persisted_ref[0] else ERR_NATIVE_UNAVAILABLE)
                if row is not None and row.status == "submitted":
                    self._safe_mark_friend_outcome_unknown(entry.operation_id, code)
                    self.pacing.retain_friend_outcome_unknown(pacing_res)
                    confirmed = await asyncio.to_thread(self._contact_checker, acct, username)
                    if confirmed:
                        self.ledger.mark_friend_confirmed_contact(
                            entry.operation_id,
                            metadata_update={"recovered_via": "contact_db"},
                        )
                        return FriendAcceptReceipt(
                            operation_id=entry.operation_id,
                            request_id=req_id,
                            account=acct,
                            username=username,
                            state="confirmed_contact",
                            detail="已在本地通讯录中确认成为好友",
                            duration_ms=round((time.monotonic() - started) * 1000.0, 2),
                            timestamp=time.time(),
                        )
                    return FriendAcceptReceipt(
                        operation_id=entry.operation_id,
                        request_id=req_id,
                        account=acct,
                        username=username,
                        state="outcome_unknown",
                        error_code=ERR_FRIEND_OUTCOME_UNKNOWN,
                        detail="好友通过请求已进入原生提交阶段但结果不确定，已禁止自动重试，请在微信核对通讯录",
                        needs_review=True,
                        duration_ms=round((time.monotonic() - started) * 1000.0, 2),
                        timestamp=time.time(),
                    )
                if row is not None and row.status == "queued":
                    self._safe_mark_friend_not_attempted(entry.operation_id, code)
                    self.pacing.rollback_friend_not_attempted(pacing_res)
                raise

            duration_ms = round((time.monotonic() - started) * 1000.0, 2)
            now_ts = time.time()

            if result.state == "server_accepted":
                succ_byte = result.native_result.success_byte if result.native_result else 1
                err_code = result.native_result.error_code if result.native_result else 0
                self.ledger.mark_friend_server_accepted(
                    entry.operation_id,
                    native_success_byte=succ_byte,
                    native_error_code=err_code,
                )
                return FriendAcceptReceipt(
                    operation_id=entry.operation_id,
                    request_id=req_id,
                    account=acct,
                    username=username,
                    state="server_accepted",
                    detail="已通过好友验证",
                    native_result=result.native_result,
                    duration_ms=duration_ms,
                    timestamp=now_ts,
                )

            if result.state == "not_attempted":
                current_row = self.ledger.get_friend_operation(entry.operation_id)
                if current_row is not None and current_row.status == "queued":
                    self._safe_mark_friend_not_attempted(entry.operation_id, result.error_code)
                    self.pacing.rollback_friend_not_attempted(pacing_res)
                    if result.error_code == ERR_FRIEND_REQUEST_CHANGED:
                        raise NativeFriendRequestChangedError(
                            guard_detail_ref[0] or "好友验证记录在提交前已变化或已处理，已中止",
                            stage=result.stage,
                        )
                    if result.error_code == ERR_NATIVE_ACCOUNT_CHANGED:
                        raise NativeAccountChangedError(stage=result.stage)
                    if result.error_code == ERR_NATIVE_PROCESS_QUARANTINED:
                        raise NativeProcessQuarantinedError(stage=result.stage)
                    return FriendAcceptReceipt(
                        operation_id=entry.operation_id,
                        request_id=req_id,
                        account=acct,
                        username=username,
                        state="not_attempted",
                        error_code=result.error_code,
                        detail=guard_detail_ref[0] or "好友通过请求未进入提交阶段",
                        duration_ms=duration_ms,
                        timestamp=now_ts,
                    )
                # Ledger already persisted `submitted`: check contact.db, otherwise stay fail-closed `outcome_unknown`
                if await asyncio.to_thread(self._contact_checker, acct, username):
                    self.ledger.mark_friend_confirmed_contact(
                        entry.operation_id,
                        metadata_update={"recovered_via": "contact_db"},
                    )
                    return FriendAcceptReceipt(
                        operation_id=entry.operation_id,
                        request_id=req_id,
                        account=acct,
                        username=username,
                        state="confirmed_contact",
                        detail="已在本地通讯录中确认成为好友",
                        duration_ms=duration_ms,
                        timestamp=now_ts,
                    )
                self._safe_mark_friend_outcome_unknown(
                    entry.operation_id,
                    result.error_code or ERR_FRIEND_OUTCOME_UNKNOWN,
                )
                self.pacing.retain_friend_outcome_unknown(pacing_res)
                if result.error_code == ERR_NATIVE_ACCOUNT_CHANGED and not result.entered:
                    raise NativeAccountChangedError(stage=result.stage)
                if result.error_code == ERR_NATIVE_PROCESS_QUARANTINED and not result.entered:
                    raise NativeProcessQuarantinedError(stage=result.stage)
                return FriendAcceptReceipt(
                    operation_id=entry.operation_id,
                    request_id=req_id,
                    account=acct,
                    username=username,
                    state="outcome_unknown",
                    error_code=ERR_FRIEND_OUTCOME_UNKNOWN,
                    detail="提交意图已持久化但原生执行未确认，已禁止自动重试，请在微信核对通讯录",
                    needs_review=True,
                    duration_ms=duration_ms,
                    timestamp=now_ts,
                )

            # outcome_unknown: persist outcome_unknown, check contact.db immediately for recovery
            succ_byte = result.native_result.success_byte if result.native_result else None
            native_err = result.native_result.error_code if result.native_result else None
            self.ledger.mark_friend_outcome_unknown(
                entry.operation_id,
                native_success_byte=succ_byte,
                native_error_code=native_err,
                error_code=result.error_code or ERR_FRIEND_OUTCOME_UNKNOWN,
            )
            self.pacing.retain_friend_outcome_unknown(pacing_res)

            if await asyncio.to_thread(self._contact_checker, acct, username):
                self.ledger.mark_friend_confirmed_contact(
                    entry.operation_id,
                    metadata_update={"recovered_via": "contact_db"},
                )
                return FriendAcceptReceipt(
                    operation_id=entry.operation_id,
                    request_id=req_id,
                    account=acct,
                    username=username,
                    state="confirmed_contact",
                    detail="已在本地通讯录中确认成为好友",
                    native_result=result.native_result,
                    duration_ms=duration_ms,
                    timestamp=now_ts,
                )

            return FriendAcceptReceipt(
                operation_id=entry.operation_id,
                request_id=req_id,
                account=acct,
                username=username,
                state="outcome_unknown",
                error_code=result.error_code or ERR_FRIEND_OUTCOME_UNKNOWN,
                detail="好友通过请求已进入原生提交阶段但结果不确定，已禁止自动重试，请在微信核对通讯录",
                needs_review=True,
                native_result=result.native_result,
                duration_ms=duration_ms,
                timestamp=now_ts,
            )

    def _find_live_pending_row(
        self,
        account: str,
        request_id: str,
        expected_fingerprint: str,
    ) -> _LiveFriendRow:
        rows = self._pending_reader(account)
        matched = next((r for r in rows if r.item.request_id == request_id), None)
        if matched is None:
            raise NativeFriendRequestChangedError(
                "未找到对应的好友验证记录，可能已被清理或不属于当前账号",
                stage="friend.lookup",
            )
        if matched.is_confirmed_friend:
            raise NativeFriendRequestChangedError(
                "该联系人已是好友，无需重复通过验证",
                stage="friend.already_friend",
            )
        if not matched.is_pending:
            raise NativeFriendRequestChangedError(
                f"该好友验证请求当前状态为 {matched.item.status}，无法执行通过操作",
                stage="friend.not_pending",
            )
        if matched.item.fingerprint != expected_fingerprint:
            raise NativeFriendRequestChangedError(
                "好友验证记录的校验指纹已发生变化，请刷新列表后重试",
                stage="friend.fingerprint_mismatch",
            )
        if not matched.credential.ticket or not matched.credential.encrypted_username:
            raise NativeFriendRequestChangedError(
                "好友验证记录缺少有效服务端凭证，无法执行通过操作",
                stage="friend.credential_missing",
            )
        return matched

    def _safe_mark_friend_not_attempted(self, operation_id: str, error_code: Optional[str]) -> None:
        try:
            row = self.ledger.get_friend_operation(operation_id)
            if row is not None and row.status == "queued":
                self.ledger.mark_friend_not_attempted(operation_id, error_code=error_code)
        except Exception:
            logger.debug("Ignoring friend ledger mark_not_attempted error", exc_info=True)

    def _safe_mark_friend_outcome_unknown(self, operation_id: str, error_code: Optional[str]) -> None:
        try:
            row = self.ledger.get_friend_operation(operation_id)
            if row is not None and row.status == "submitted":
                self.ledger.mark_friend_outcome_unknown(
                    operation_id,
                    error_code=error_code or ERR_FRIEND_OUTCOME_UNKNOWN,
                )
        except Exception:
            logger.debug("Ignoring friend ledger mark_outcome_unknown error", exc_info=True)


# ---------------------------------------------------------------------------
# Process-Wide Singleton
# ---------------------------------------------------------------------------
_DEFAULT_FRIEND_SERVICE_LOCK = threading.Lock()
_DEFAULT_FRIEND_SERVICE: Optional[NativeFriendService] = None


def get_native_friend_service() -> NativeFriendService:
    global _DEFAULT_FRIEND_SERVICE
    with _DEFAULT_FRIEND_SERVICE_LOCK:
        if _DEFAULT_FRIEND_SERVICE is None:
            _DEFAULT_FRIEND_SERVICE = NativeFriendService()
        return _DEFAULT_FRIEND_SERVICE


__all__ = [
    "NativeFriendService",
    "check_contact_db_friend_status",
    "compute_row_friend_identity",
    "evaluate_friend_verification_state",
    "get_native_friend_service",
    "is_confirmed_contact",
    "parse_friend_detail_expired",
    "read_live_pending_friend_rows",
    "resolve_friend_nickname",
]
