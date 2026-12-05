"""Minimized-silent text sending for Windows Weixin 4.1.15.13 (Qt client).

Scope (probe-verified, see docs/silent-send-design.md):
- text only; images and files are rejected by the bridge in this mode;
- the WeChat window must already be minimized, otherwise the send is rejected;
- the target chat must already be open (no chat switching, no search box);
- WS_EX_NOACTIVATE is applied only for the duration of one send and always removed;
- the Send button is clicked with posted mouse messages at a cached client point.
No clipboard, no keystrokes, no SetForegroundWindow, no real mouse input.
Every failure raises; nothing falls back to the standard path.
"""
from __future__ import annotations

import logging
import sys
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Callable

from .wechat_qt_ui import WeChatQtUI, _text
from .wechat_ui_bridge import WeChatBridgeError, WeChatInputBoxNotFoundError

logger = logging.getLogger(__name__)

SUPPORTED_VERSION = "4.1.15.13"
SEND_MODE_STANDARD = "standard"
SEND_MODE_SILENT = "minimized_silent"
SEND_MODES = (SEND_MODE_STANDARD, SEND_MODE_SILENT)

if sys.platform == "win32":
    import win32api
    import win32con
    import win32gui
else:  # pragma: no cover - this module is Windows only
    win32api = win32con = win32gui = None

WS_EX_NOACTIVATE = 0x08000000
GWL_EXSTYLE = -20


def silent_error(detail: str, code: str, status_code: int = 409) -> WeChatBridgeError:
    return WeChatBridgeError(detail, code=code, status_code=status_code)


def validate_send_mode(value) -> str:
    if value not in SEND_MODES:
        raise WeChatBridgeError("发送模式无效，仅支持 standard 或 minimized_silent",
                                code="WECHAT_SEND_MODE_INVALID", status_code=422)
    return value


# --------------------------------------------------------------------------
# Version check
# --------------------------------------------------------------------------
def wechat_file_version(pid: int, *, psutil_module=None, api=None) -> str:
    import psutil
    psutil_module = psutil_module or psutil
    api = api or win32api
    exe = psutil_module.Process(pid).exe()
    info = api.GetFileVersionInfo(exe, "\\")
    return (f"{info['FileVersionMS'] >> 16}.{info['FileVersionMS'] & 0xFFFF}."
            f"{info['FileVersionLS'] >> 16}.{info['FileVersionLS'] & 0xFFFF}")


def require_supported_version(pid: int, *, version_reader: Callable[[int], str] = wechat_file_version) -> None:
    try:
        version = version_reader(pid)
    except Exception as exc:
        raise silent_error("无法读取微信版本，最小化静默发送已拒绝", "WECHAT_SILENT_VERSION_UNSUPPORTED", 409) from exc
    if version != SUPPORTED_VERSION:
        raise silent_error(f"最小化静默发送仅验证过微信 {SUPPORTED_VERSION}，当前为 {version}",
                           "WECHAT_SILENT_VERSION_UNSUPPORTED", 409)


# --------------------------------------------------------------------------
# Send button geometry cache (captured while the window is visible)
# --------------------------------------------------------------------------
@dataclass(frozen=True)
class ButtonGeometry:
    client_point: tuple[int, int]
    restored_size: tuple[int, int]


_geometry: dict[int, ButtonGeometry] = {}
_geometry_lock = threading.Lock()


def _restored_size(hwnd: int, api=None) -> tuple[int, int]:
    api = api or win32gui
    left, top, right, bottom = api.GetWindowPlacement(hwnd)[4]
    return right - left, bottom - top


def capture_geometry(hwnd: int, *, automation=None, api=None) -> bool:
    """Cache the Send button client point. Only possible while not minimized.

    Returns False (never raises) when the window is minimized or the button is
    not present; the silent send then rejects with WECHAT_SILENT_BUTTON_CACHE_INVALID.
    """
    api = api or win32gui
    if api.IsIconic(hwnd):
        return False
    if automation is None:
        import uiautomation as automation
    try:
        with automation.UIAutomationInitializerInThread():
            panel = automation.ControlFromHandle(hwnd).GroupControl(AutomationId="chat_message_page")
            button = panel.ButtonControl(Name="发送")
            if not panel.Exists(0) or not button.Exists(0):
                return False
            rect = button.BoundingRectangle
            ox, oy = api.ClientToScreen(hwnd, (0, 0))
            point = ((rect.left + rect.right) // 2 - ox, (rect.top + rect.bottom) // 2 - oy)
    except Exception:
        logger.warning("Silent-send geometry capture failed: hwnd=%s", hwnd, exc_info=True)
        return False
    with _geometry_lock:
        _geometry[hwnd] = ButtonGeometry(point, _restored_size(hwnd, api))
    return True


def cached_button_point(hwnd: int, *, api=None) -> tuple[int, int]:
    with _geometry_lock:
        cached = _geometry.get(hwnd)
    hint = "请先把微信窗口还原一次（打开目标会话）再最小化"
    if cached is None:
        raise silent_error(f"尚未记录发送按钮位置，{hint}", "WECHAT_SILENT_BUTTON_CACHE_INVALID")
    if _restored_size(hwnd, api) != cached.restored_size:
        with _geometry_lock:
            _geometry.pop(hwnd, None)
        raise silent_error(f"微信窗口大小已变化，发送按钮位置失效，{hint}", "WECHAT_SILENT_BUTTON_CACHE_INVALID")
    return cached.client_point


def clear_geometry() -> None:
    with _geometry_lock:
        _geometry.clear()


# --------------------------------------------------------------------------
# WS_EX_NOACTIVATE management
# --------------------------------------------------------------------------
def clear_residual_style(hwnd: int, *, api=None) -> bool:
    """Startup/idempotent cleanup of a style left behind by a crashed send."""
    api = api or win32gui
    ex = api.GetWindowLong(hwnd, GWL_EXSTYLE)
    if not ex & WS_EX_NOACTIVATE:
        return False
    api.SetWindowLong(hwnd, GWL_EXSTYLE, ex & ~WS_EX_NOACTIVATE)
    logger.warning("Removed residual WS_EX_NOACTIVATE from WeChat window hwnd=%s", hwnd)
    return True


@contextmanager
def no_activate_style(hwnd: int, *, api=None):
    api = api or win32gui
    ex = api.GetWindowLong(hwnd, GWL_EXSTYLE)
    added = not ex & WS_EX_NOACTIVATE
    if added:
        api.SetWindowLong(hwnd, GWL_EXSTYLE, ex | WS_EX_NOACTIVATE)
        if not api.GetWindowLong(hwnd, GWL_EXSTYLE) & WS_EX_NOACTIVATE:
            raise silent_error("无法给微信窗口设置免激活样式，静默发送已拒绝", "WECHAT_SILENT_STYLE_FAILED", 502)
    try:
        yield
    finally:
        if added:
            current = api.GetWindowLong(hwnd, GWL_EXSTYLE)
            api.SetWindowLong(hwnd, GWL_EXSTYLE, current & ~WS_EX_NOACTIVATE)
            if api.GetWindowLong(hwnd, GWL_EXSTYLE) & WS_EX_NOACTIVATE:
                logger.error("Failed to restore WeChat window style: hwnd=%s", hwnd)
                raise silent_error("微信窗口样式还原失败，请重启本程序以清理", "WECHAT_SILENT_STYLE_RESTORE_FAILED", 502)


def post_click(hwnd: int, point: tuple[int, int], *, api=None, con=None) -> None:
    api = api or win32gui
    con = con or win32con
    lparam = win32api.MAKELONG(point[0] & 0xFFFF, point[1] & 0xFFFF)
    api.PostMessage(hwnd, con.WM_MOUSEMOVE, 0, lparam)
    api.PostMessage(hwnd, con.WM_LBUTTONDOWN, con.MK_LBUTTON, lparam)
    api.PostMessage(hwnd, con.WM_LBUTTONUP, 0, lparam)


# --------------------------------------------------------------------------
# Silent UI sender
# --------------------------------------------------------------------------
class SilentQtUI(WeChatQtUI):
    """Text-only sender for the already-open chat of a minimized window."""

    def __init__(self, hwnd: int, automation, timeout_s: float, *, api=None, click=post_click) -> None:
        super().__init__(hwnd, automation, timeout_s)
        self.api = api or win32gui
        self.click = click

    def send_text_silent(self, session: str, content: str, *,
                         verify_before_submit: Callable[[], None] | None = None,
                         persist_submission: Callable[[], None] | None = None) -> dict:
        if self.submission_intended or self.submission_attempted:
            raise WeChatBridgeError("本次提交已进入发送阶段，请先核对微信，不能重复提交",
                                    code="WECHAT_SEND_ALREADY_ATTEMPTED", status_code=409)
        self.stage = "silent_precheck"
        if not self.api.IsIconic(self.hwnd):
            raise silent_error("最小化静默发送要求微信窗口处于最小化状态，请先最小化微信，或在设置中切换发送模式",
                               "WECHAT_SILENT_NOT_MINIMIZED")
        edit = self.locate_input(session)
        if edit is None:
            raise silent_error(f"微信当前打开的会话不是「{session}」，请先在微信中打开该会话再最小化",
                               "WECHAT_SILENT_SESSION_MISMATCH")
        point = cached_button_point(self.hwnd, api=self.api)
        existing_value, existing_text, children = self._attachment_draft(edit, "text")
        expected_draft = (_text(content), _text(content), 0)
        if ("￼" in existing_value or "￼" in existing_text
                or (_text(existing_value), _text(existing_text), children) not in (("", "", 0), expected_draft)):
            raise WeChatBridgeError("微信输入框已有其他文字或附件草稿，请先处理后重试",
                                    code="WECHAT_DRAFT_CONFLICT", status_code=409)
        with no_activate_style(self.hwnd, api=self.api):
            self.stage = "write"
            self._write(edit, content)  # UIA value only: no focus, no keys, no clipboard

            def checked_controls():
                current = self.locate_input(session)
                panel = self.root.GroupControl(AutomationId="chat_message_page")
                if (current is None or not self.api.IsWindow(self.hwnd) or not self.api.IsIconic(self.hwnd)
                        or not panel.Exists(0) or not panel.IsEnabled):
                    raise WeChatBridgeError("发送前微信窗口、会话或控件状态发生变化，已中止",
                                            code="WECHAT_SEND_STATE_CHANGED", status_code=409)
                button = panel.ButtonControl(Name="发送")
                if not button.Exists(0) or not button.IsEnabled:
                    raise WeChatBridgeError("发送前微信发送按钮状态发生变化，已中止",
                                            code="WECHAT_SEND_STATE_CHANGED", status_code=409)
                value, text, embedded = self._attachment_draft(current, "text")
                if (_text(value), _text(text), embedded) != expected_draft:
                    raise WeChatBridgeError("发送前微信草稿发生变化，已中止",
                                            code="WECHAT_SEND_STATE_CHANGED", status_code=409)
                if not self.root.ListControl(AutomationId="chat_message_list").Exists(0):
                    raise WeChatBridgeError("微信消息列表不可用，无法核实发送结果",
                                            code="WECHAT_MESSAGE_LIST_NOT_FOUND", status_code=502)
                if time.monotonic() >= self.deadline:
                    raise WeChatBridgeError("文字发送准备已超时，未点击发送；请核对微信草稿",
                                            code="WECHAT_SEND_TIMEOUT", status_code=504)

            self._wait(lambda: self.root.GroupControl(AutomationId="chat_message_page")
                       .ButtonControl(Name="发送").IsEnabled,
                       WeChatBridgeError("微信发送按钮不可用", code="WECHAT_SEND_BUTTON_NOT_FOUND", status_code=502))
            checked_controls()
            if verify_before_submit is not None:
                verify_before_submit()
                checked_controls()
            if persist_submission is not None:
                self.stage = "submit_intent"
                persist_submission()
                self.submission_intended = True
                if verify_before_submit is not None:
                    verify_before_submit()
            messages = self.root.ListControl(AutomationId="chat_message_list")
            before = {tuple(item.GetRuntimeId()) for item in messages.GetChildren()}
            checked_controls()
            if verify_before_submit is not None:
                verify_before_submit()

            self.stage = "confirm"
            self.submission_attempted = True
            # Ambiguous from here on; never retried automatically.
            self.click(self.hwnd, point)

            def confirmed():
                current = self.locate_input(session)
                current_messages = self.root.ListControl(AutomationId="chat_message_list")
                if (current is None or self._attachment_draft(current, "text") != ("", "", 0)
                        or not current_messages.Exists(0)):
                    return None
                new_ids = self._message_ids(current_messages, content) - before
                if len(new_ids) == 1:
                    return {"input_cleared": True, "new_message_runtime_ids": [list(next(iter(new_ids)))],
                            "mode": SEND_MODE_SILENT}
                return None

            return self._wait(confirmed, WeChatBridgeError(
                "未确认微信输入框清空及恰好一个新同文消息；请先核对客户端，避免重复发送",
                code="WECHAT_SEND_UNCONFIRMED", status_code=504))
