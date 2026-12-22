"""Behavioral pacing, duplicate fence, and bounded rolling rate caps for native_send.

Implements Spec Section 6:
- 3.0s duplicate content fence retained on outcome_unknown, rolled back only on proven not_attempted
- 1.5s + CSPRNG 0.2-0.8s per-session cooldown
- Simulated typing delay clamp(chars * 45ms, 600ms, 3500ms) +/- 25% CSPRNG jitter
- Rolling 15/min and 120/hr global caps (bounded configurable, cannot be set unlimited)
- Friend-accept 3.0s + CSPRNG 0.5-1.5s cooldown & rolling 10/hr cap
- Hard-blocked notify@all and proactive sending guardrails
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import math
import secrets
import threading
import time
from typing import Any, Callable, Optional
import uuid

from .errors import NativeValidationError, WeChatRateLimitExceededError
from .models import (
    NativeSendAction,
    compute_native_content_sha256,
    is_chatroom,
    validate_native_send_payload,
)

# Hard upper/lower bounds so callers can never configure unlimited caps.
MIN_DUPLICATE_WINDOW_S = 1.0
MAX_DUPLICATE_WINDOW_S = 60.0
MIN_SESSION_COOLDOWN_S = 0.5
MAX_SESSION_COOLDOWN_S = 30.0
MAX_SESSION_JITTER_S = 10.0

MIN_TYPING_MS_PER_CHAR = 10.0
MAX_TYPING_MS_PER_CHAR = 200.0
MIN_TYPING_FLOOR_MS = 100.0
MAX_TYPING_CEIL_MS = 30_000.0
MAX_TYPING_JITTER_RATIO = 0.5

MIN_MSGS_PER_MINUTE = 1
MAX_MSGS_PER_MINUTE = 30
MIN_MSGS_PER_HOUR = 1
MAX_MSGS_PER_HOUR = 300

MIN_FRIEND_COOLDOWN_S = 1.0
MAX_FRIEND_COOLDOWN_S = 60.0
MAX_FRIEND_JITTER_S = 10.0
MIN_FRIEND_ACCEPTS_PER_HOUR = 1
MAX_FRIEND_ACCEPTS_PER_HOUR = 30

PROACTIVE_MIN_PER_DAY = 1
PROACTIVE_MAX_PER_DAY = 5
PROACTIVE_MIN_QUIET_HOURS = 6.0


def _require_finite_float(name: str, value: Any, low: float, high: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise NativeValidationError(f"流控配置 {name} 必须为有限数值")
    fval = float(value)
    if not math.isfinite(fval) or fval < low or fval > high:
        raise NativeValidationError(f"流控配置 {name} 超出允许范围 [{low}, {high}]")
    return fval


def _require_bounded_int(name: str, value: Any, low: int, high: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise NativeValidationError(f"流控配置 {name} 必须为有界整数（禁止无限制）")
    if value < low or value > high:
        raise NativeValidationError(f"流控配置 {name} 超出允许范围 [{low}, {high}]")
    return value


@dataclass(frozen=True)
class PacingPolicy:
    """Bounded behavioral pacing policy (Spec Section 6)."""

    duplicate_window_s: float = 3.0
    session_cooldown_base_s: float = 1.5
    session_cooldown_jitter_min_s: float = 0.2
    session_cooldown_jitter_max_s: float = 0.8
    typing_ms_per_char: float = 45.0
    typing_min_ms: float = 600.0
    typing_max_ms: float = 3500.0
    typing_jitter_ratio: float = 0.25
    max_msgs_per_minute: int = 15
    max_msgs_per_hour: int = 120
    friend_accept_cooldown_base_s: float = 3.0
    friend_accept_jitter_min_s: float = 0.5
    friend_accept_jitter_max_s: float = 1.5
    max_friend_accepts_per_hour: int = 10
    proactive_enabled: bool = False
    proactive_max_per_day: int = 3
    proactive_quiet_hours: float = 6.0
    proactive_start_hour: int = 9
    proactive_end_hour: int = 22

    def __post_init__(self) -> None:
        _require_finite_float("duplicate_window_s", self.duplicate_window_s, MIN_DUPLICATE_WINDOW_S, MAX_DUPLICATE_WINDOW_S)
        _require_finite_float("session_cooldown_base_s", self.session_cooldown_base_s, MIN_SESSION_COOLDOWN_S, MAX_SESSION_COOLDOWN_S)
        jmin = _require_finite_float("session_cooldown_jitter_min_s", self.session_cooldown_jitter_min_s, 0.0, MAX_SESSION_JITTER_S)
        jmax = _require_finite_float("session_cooldown_jitter_max_s", self.session_cooldown_jitter_max_s, jmin, MAX_SESSION_JITTER_S)
        _require_finite_float("typing_ms_per_char", self.typing_ms_per_char, MIN_TYPING_MS_PER_CHAR, MAX_TYPING_MS_PER_CHAR)
        tmin = _require_finite_float("typing_min_ms", self.typing_min_ms, MIN_TYPING_FLOOR_MS, MAX_TYPING_CEIL_MS)
        _require_finite_float("typing_max_ms", self.typing_max_ms, tmin, MAX_TYPING_CEIL_MS)
        _require_finite_float("typing_jitter_ratio", self.typing_jitter_ratio, 0.0, MAX_TYPING_JITTER_RATIO)
        per_min = _require_bounded_int("max_msgs_per_minute", self.max_msgs_per_minute, MIN_MSGS_PER_MINUTE, MAX_MSGS_PER_MINUTE)
        per_hr = _require_bounded_int("max_msgs_per_hour", self.max_msgs_per_hour, MIN_MSGS_PER_HOUR, MAX_MSGS_PER_HOUR)
        if per_hr < per_min:
            raise NativeValidationError("每小时消息上限不能低于每分钟消息上限")
        _require_finite_float("friend_accept_cooldown_base_s", self.friend_accept_cooldown_base_s, MIN_FRIEND_COOLDOWN_S, MAX_FRIEND_COOLDOWN_S)
        fjmin = _require_finite_float("friend_accept_jitter_min_s", self.friend_accept_jitter_min_s, 0.0, MAX_FRIEND_JITTER_S)
        _require_finite_float("friend_accept_jitter_max_s", self.friend_accept_jitter_max_s, fjmin, MAX_FRIEND_JITTER_S)
        _require_bounded_int("max_friend_accepts_per_hour", self.max_friend_accepts_per_hour, MIN_FRIEND_ACCEPTS_PER_HOUR, MAX_FRIEND_ACCEPTS_PER_HOUR)
        if not isinstance(self.proactive_enabled, bool):
            raise NativeValidationError("proactive_enabled 必须为布尔值")
        _require_bounded_int("proactive_max_per_day", self.proactive_max_per_day, PROACTIVE_MIN_PER_DAY, PROACTIVE_MAX_PER_DAY)
        _require_finite_float("proactive_quiet_hours", self.proactive_quiet_hours, PROACTIVE_MIN_QUIET_HOURS, 168.0)
        start_h = _require_bounded_int("proactive_start_hour", self.proactive_start_hour, 0, 23)
        end_h = _require_bounded_int("proactive_end_hour", self.proactive_end_hour, 1, 24)
        if end_h <= start_h:
            raise NativeValidationError("主动消息时间窗口结束时间必须晚于开始时间")
        # Keep unused local check reference clean
        _ = jmax


@dataclass(frozen=True)
class MessagePacingReservation:
    token_id: str
    account: str
    session: str
    content_sha256: str
    reserved_at: float
    cooldown_s: float
    next_allowed_at: float
    previous_next_allowed_at: Optional[float] = None


@dataclass(frozen=True)
class FriendPacingReservation:
    token_id: str
    account: str
    request_id: str
    reserved_at: float
    cooldown_s: float
    next_allowed_at: float
    previous_next_allowed_at: Optional[float] = None


class NativePacingController:
    """Thread-safe behavioral pacing and rolling rate limiter using CSPRNG jitter."""

    def __init__(
        self,
        policy: PacingPolicy | None = None,
        *,
        clock: Callable[[], float] = time.monotonic,
        wall_clock: Callable[[], float] = time.time,
        rng: Any = None,
    ) -> None:
        self.policy = policy or PacingPolicy()
        self._clock = clock
        self._wall_clock = wall_clock
        self._rng = rng if rng is not None else secrets.SystemRandom()
        self._lock = threading.Lock()
        self._dup_cache: dict[tuple[str, str, str], float] = {}
        self._session_next_allowed: dict[tuple[str, str], float] = {}
        self._msg_minute_slots: list[tuple[str, float]] = []
        self._msg_hour_slots: list[tuple[str, float]] = []
        self._friend_next_allowed: dict[str, float] = {}
        self._friend_hour_slots: list[tuple[str, float]] = []

    def _uniform(self, low: float, high: float) -> float:
        if high <= low:
            return low
        return float(self._rng.uniform(low, high))

    def compute_typing_delay_s(self, text: str) -> float:
        """Compute simulated typing delay in seconds: clamp(chars*45ms, 600ms, 3500ms) +/-25% CSPRNG jitter."""
        if not isinstance(text, str):
            raise NativeValidationError("计算打字延迟需要字符串正文")
        p = self.policy
        base_ms = max(p.typing_min_ms, min(p.typing_max_ms, len(text) * p.typing_ms_per_char))
        factor = self._uniform(1.0 - p.typing_jitter_ratio, 1.0 + p.typing_jitter_ratio)
        return (base_ms * factor) / 1000.0

    def compute_session_cooldown_s(self) -> float:
        p = self.policy
        return p.session_cooldown_base_s + self._uniform(
            p.session_cooldown_jitter_min_s, p.session_cooldown_jitter_max_s
        )

    def compute_friend_cooldown_s(self) -> float:
        p = self.policy
        return p.friend_accept_cooldown_base_s + self._uniform(
            p.friend_accept_jitter_min_s, p.friend_accept_jitter_max_s
        )

    def _prune_locked(self, now: float) -> None:
        dup_cutoff = now - self.policy.duplicate_window_s
        self._dup_cache = {k: ts for k, ts in self._dup_cache.items() if ts > dup_cutoff}
        self._session_next_allowed = {
            k: ts for k, ts in self._session_next_allowed.items() if ts > now
        }
        minute_cutoff = now - 60.0
        hour_cutoff = now - 3600.0
        self._msg_minute_slots = [(tid, ts) for tid, ts in self._msg_minute_slots if ts > minute_cutoff]
        self._msg_hour_slots = [(tid, ts) for tid, ts in self._msg_hour_slots if ts > hour_cutoff]
        self._friend_next_allowed = {
            k: ts for k, ts in self._friend_next_allowed.items() if ts > now
        }
        self._friend_hour_slots = [(tid, ts) for tid, ts in self._friend_hour_slots if ts > hour_cutoff]

    def reserve_message(
        self,
        account: str,
        session: str,
        content: str,
        *,
        action: NativeSendAction | None = None,
        content_sha256: str | None = None,
    ) -> MessagePacingReservation:
        """Validate action policy (incl. forbidding notify@all) and reserve pacing slots atomically."""
        validate_native_send_payload(session, content, action)
        digest = content_sha256 or compute_native_content_sha256(content, action)
        dup_key = (account, session, digest)
        session_key = (account, session)

        with self._lock:
            now = float(self._clock())
            self._prune_locked(now)

            # 1. Duplicate content fence (3.0s)
            last_dup = self._dup_cache.get(dup_key)
            if last_dup is not None and (now - last_dup) < self.policy.duplicate_window_s:
                rem = self.policy.duplicate_window_s - (now - last_dup)
                raise WeChatRateLimitExceededError(
                    f"3秒内禁止重复发送相同内容（防重保护生效中，还需等待 {rem:.1f} 秒）"
                )

            # 2. Per-session cooldown (1.5s + CSPRNG 0.2-0.8s)
            next_allowed = self._session_next_allowed.get(session_key)
            if next_allowed is not None and now < next_allowed:
                rem = next_allowed - now
                raise WeChatRateLimitExceededError(
                    f"当前会话发送过于频繁，请等待 {rem:.1f} 秒冷却后再试"
                )

            # 3. Rolling 1-minute global cap (default 15/min)
            if len(self._msg_minute_slots) >= self.policy.max_msgs_per_minute:
                raise WeChatRateLimitExceededError(
                    f"已触发每分钟全局发送上限（{self.policy.max_msgs_per_minute} 条/分钟），请稍后重试"
                )

            # 4. Rolling 1-hour global cap (default 120/hr)
            if len(self._msg_hour_slots) >= self.policy.max_msgs_per_hour:
                raise WeChatRateLimitExceededError(
                    f"已触发每小时全局发送上限（{self.policy.max_msgs_per_hour} 条/小时），请稍后重试"
                )

            cooldown = self.compute_session_cooldown_s()
            token_id = uuid.uuid4().hex
            new_next_allowed = now + cooldown
            self._dup_cache[dup_key] = now
            self._session_next_allowed[session_key] = new_next_allowed
            self._msg_minute_slots.append((token_id, now))
            self._msg_hour_slots.append((token_id, now))

            return MessagePacingReservation(
                token_id=token_id,
                account=account,
                session=session,
                content_sha256=digest,
                reserved_at=now,
                cooldown_s=cooldown,
                next_allowed_at=new_next_allowed,
                previous_next_allowed_at=next_allowed,
            )

    def rollback_not_attempted(
        self,
        reservation: MessagePacingReservation,
        *,
        rollback_session: bool = True,
    ) -> None:
        """Roll back pacing reservation ONLY when submission is proven not_attempted."""
        dup_key = (reservation.account, reservation.session, reservation.content_sha256)
        session_key = (reservation.account, reservation.session)
        with self._lock:
            if self._dup_cache.get(dup_key) == reservation.reserved_at:
                self._dup_cache.pop(dup_key, None)
            if rollback_session and self._session_next_allowed.get(session_key) == reservation.next_allowed_at:
                if reservation.previous_next_allowed_at is not None:
                    self._session_next_allowed[session_key] = reservation.previous_next_allowed_at
                else:
                    self._session_next_allowed.pop(session_key, None)
            self._msg_minute_slots = [
                item for item in self._msg_minute_slots if item[0] != reservation.token_id
            ]
            self._msg_hour_slots = [
                item for item in self._msg_hour_slots if item[0] != reservation.token_id
            ]

    def retain_outcome_unknown(self, reservation: MessagePacingReservation) -> None:
        """Retain duplicate fence and rolling slots on outcome_unknown (starts window at now)."""
        dup_key = (reservation.account, reservation.session, reservation.content_sha256)
        session_key = (reservation.account, reservation.session)
        with self._lock:
            now = float(self._clock())
            self._dup_cache[dup_key] = now
            refreshed = now + self.compute_session_cooldown_s()
            current = self._session_next_allowed.get(session_key, 0.0)
            self._session_next_allowed[session_key] = max(current, refreshed)

    def reserve_friend_accept(
        self,
        account: str,
        request_id: str,
    ) -> FriendPacingReservation:
        """Enforce friend-accept cooldown (3.0s + 0.5-1.5s jitter) and 10/hr rolling cap."""
        with self._lock:
            now = float(self._clock())
            self._prune_locked(now)

            prev_next = self._friend_next_allowed.get(account)
            if prev_next is not None and now < prev_next:
                rem = prev_next - now
                raise WeChatRateLimitExceededError(
                    f"好友通过操作过于频繁，请等待 {rem:.1f} 秒后再试"
                )

            if len(self._friend_hour_slots) >= self.policy.max_friend_accepts_per_hour:
                raise WeChatRateLimitExceededError(
                    f"已触发每小时好友通过上限（{self.policy.max_friend_accepts_per_hour} 次/小时），请稍后重试"
                )

            cooldown = self.compute_friend_cooldown_s()
            token_id = uuid.uuid4().hex
            new_next = now + cooldown
            self._friend_next_allowed[account] = new_next
            self._friend_hour_slots.append((token_id, now))
            return FriendPacingReservation(
                token_id=token_id,
                account=account,
                request_id=request_id,
                reserved_at=now,
                cooldown_s=cooldown,
                next_allowed_at=new_next,
                previous_next_allowed_at=prev_next,
            )

    def rollback_friend_not_attempted(self, reservation: FriendPacingReservation) -> None:
        """Roll back friend pacing reservation ONLY on proven not_attempted."""
        with self._lock:
            if self._friend_next_allowed.get(reservation.account) == reservation.next_allowed_at:
                if reservation.previous_next_allowed_at is not None:
                    self._friend_next_allowed[reservation.account] = reservation.previous_next_allowed_at
                else:
                    self._friend_next_allowed.pop(reservation.account, None)
            self._friend_hour_slots = [
                item for item in self._friend_hour_slots if item[0] != reservation.token_id
            ]

    def retain_friend_outcome_unknown(self, reservation: FriendPacingReservation) -> None:
        """Retain cooldown & hourly slot on friend accept outcome_unknown."""
        with self._lock:
            now = float(self._clock())
            refreshed = now + self.compute_friend_cooldown_s()
            current = self._friend_next_allowed.get(reservation.account, 0.0)
            self._friend_next_allowed[reservation.account] = max(current, refreshed)

    def check_proactive_allowed(
        self,
        recipient: str,
        *,
        sent_today: int,
        last_activity_ts: float | None,
        now_dt: datetime | None = None,
    ) -> None:
        """Enforce proactive sending guardrails (off by default, private-only, 1-5/day, 6h quiet, 09:00-22:00)."""
        p = self.policy
        if not p.proactive_enabled:
            raise NativeValidationError("主动消息发送默认关闭，未授权主动发送")
        if is_chatroom(recipient):
            raise NativeValidationError("主动消息仅允许发送给私聊联系人，禁止群聊主动发送")
        current_dt = now_dt or datetime.fromtimestamp(self._wall_clock())
        if not (p.proactive_start_hour <= current_dt.hour < p.proactive_end_hour):
            raise WeChatRateLimitExceededError(
                f"当前不在主动消息允许时段（{p.proactive_start_hour:02d}:00-{p.proactive_end_hour:02d}:00）"
            )
        if sent_today >= p.proactive_max_per_day:
            raise WeChatRateLimitExceededError(
                f"已达到每日主动消息上限（{p.proactive_max_per_day} 条/天）"
            )
        if last_activity_ts is not None:
            quiet_s = current_dt.timestamp() - float(last_activity_ts)
            if quiet_s < p.proactive_quiet_hours * 3600.0:
                raise WeChatRateLimitExceededError(
                    f"会话静默时长未达到 {p.proactive_quiet_hours:.0f} 小时，禁止主动打扰"
                )

    def snapshot_stats(self) -> dict[str, int]:
        """Return diagnostic-safe numeric counters only (no message bodies or IDs)."""
        with self._lock:
            now = float(self._clock())
            self._prune_locked(now)
            return {
                "msgs_last_minute": len(self._msg_minute_slots),
                "max_msgs_per_minute": self.policy.max_msgs_per_minute,
                "msgs_last_hour": len(self._msg_hour_slots),
                "max_msgs_per_hour": self.policy.max_msgs_per_hour,
                "friend_accepts_last_hour": len(self._friend_hour_slots),
                "max_friend_accepts_per_hour": self.policy.max_friend_accepts_per_hour,
                "active_duplicate_fences": len(self._dup_cache),
                "active_session_cooldowns": len(self._session_next_allowed),
            }

    def reset(self) -> None:
        with self._lock:
            self._dup_cache.clear()
            self._session_next_allowed.clear()
            self._msg_minute_slots.clear()
            self._msg_hour_slots.clear()
            self._friend_next_allowed.clear()
            self._friend_hour_slots.clear()


_DEFAULT_PACING_LOCK = threading.Lock()
_DEFAULT_PACING: Optional[NativePacingController] = None


def get_pacing_controller() -> NativePacingController:
    global _DEFAULT_PACING
    with _DEFAULT_PACING_LOCK:
        if _DEFAULT_PACING is None:
            _DEFAULT_PACING = NativePacingController()
        return _DEFAULT_PACING


__all__ = [
    "FriendPacingReservation",
    "MessagePacingReservation",
    "NativePacingController",
    "PacingPolicy",
    "get_pacing_controller",
]
