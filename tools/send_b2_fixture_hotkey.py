"""Send one of the two B2 acceptance shortcuts from its disposable witness."""

import argparse
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path


TITLE = 'xwechat B2 shortcut witness'
KEYS = {'F7': 0x76, 'F8': 0x77}


class KeyboardInput(ctypes.Structure):
    _fields_ = [('vk', wintypes.WORD), ('scan', wintypes.WORD), ('flags', wintypes.DWORD),
                ('time', wintypes.DWORD), ('extra_info', ctypes.c_size_t)]


class MouseInput(ctypes.Structure):
    # The INPUT union is sized by MOUSEINPUT even for keyboard-only events.
    _fields_ = [('dx', wintypes.LONG), ('dy', wintypes.LONG), ('data', wintypes.DWORD),
                ('flags', wintypes.DWORD), ('time', wintypes.DWORD), ('extra_info', ctypes.c_size_t)]


class InputData(ctypes.Union):
    _fields_ = [('keyboard', KeyboardInput), ('mouse', MouseInput)]


class Input(ctypes.Structure):
    _fields_ = [('type', wintypes.DWORD), ('data', InputData)]


def positive_decimal(value):
    if not value.isascii() or not value.isdecimal() or int(value) < 1:
        raise argparse.ArgumentTypeError('expected a positive decimal integer')
    return int(value)


def verify_fixture(manifest):
    if (not manifest.is_absolute() or manifest.name != 'desktop-fixture.json'
            or not manifest.parent.name.startswith('xwechat-c1-chat-')
            or manifest.resolve(strict=True) != manifest or not manifest.is_file()):
        raise ValueError('expected a canonical absolute desktop-fixture.json in a disposable xwechat-c1-chat-* directory')
    fixture = json.loads(manifest.read_text(encoding='utf-8'))
    if (not isinstance(fixture, dict)
            or (fixture.get('account'), fixture.get('peer')) != ('wxid_c1bench', 'wxid_c1bench_peer')):
        raise ValueError('the manifest does not identify the synthetic B2 account and peer')


def send_fixture_key(pid, hwnd, key):
    user = ctypes.WinDLL('user32', use_last_error=True)
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)

    def bind(dll, name, result, *args):
        function = getattr(dll, name)
        function.restype = result
        function.argtypes = args
        return function

    open_desktop = bind(user, 'OpenInputDesktop', wintypes.HANDLE, wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    get_object = bind(user, 'GetUserObjectInformationW', wintypes.BOOL, wintypes.HANDLE, ctypes.c_int,
                      ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD))
    close_desktop = bind(user, 'CloseDesktop', wintypes.BOOL, wintypes.HANDLE)
    get_foreground = bind(user, 'GetForegroundWindow', wintypes.HWND)
    get_window_pid = bind(user, 'GetWindowThreadProcessId', wintypes.DWORD, wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
    get_title = bind(user, 'GetWindowTextW', ctypes.c_int, wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
    key_state = bind(user, 'GetAsyncKeyState', ctypes.c_short, ctypes.c_int)
    send_input = bind(user, 'SendInput', wintypes.UINT, wintypes.UINT, ctypes.POINTER(Input), ctypes.c_int)
    get_session = bind(kernel, 'ProcessIdToSessionId', wintypes.BOOL, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD))

    target = KEYS[key]
    down = (0x11, 0x12, 0x10, target)  # Control, Alt, Shift, F7/F8.
    events = (Input * 8)()
    for event, vk, flags in zip(events, down + down[::-1], (0,) * 4 + (2,) * 4):
        event.type = 1  # INPUT_KEYBOARD
        event.data.keyboard = KeyboardInput(vk, 0, flags, 0, 0)

    own_session, witness_session = wintypes.DWORD(), wintypes.DWORD()
    if not get_session(os.getpid(), ctypes.byref(own_session)):
        raise ctypes.WinError(ctypes.get_last_error())
    if not get_session(pid, ctypes.byref(witness_session)):
        raise ctypes.WinError(ctypes.get_last_error())
    if not own_session.value or own_session.value != witness_session.value:
        raise ValueError('the B2 witness is not in the same interactive Windows session')

    desktop = open_desktop(0, False, 1)  # DESKTOP_READOBJECTS
    if not desktop:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        desktop_name = ctypes.create_unicode_buffer(64)
        if not get_object(desktop, 2, desktop_name, ctypes.sizeof(desktop_name), None):  # UOI_NAME
            raise ctypes.WinError(ctypes.get_last_error())
        if desktop_name.value != 'Default':
            raise ValueError(f'expected the Default input desktop, found {desktop_name.value!r}')
    finally:
        if not close_desktop(desktop):
            raise ctypes.WinError(ctypes.get_last_error())

    observed_hwnd = get_foreground()
    if observed_hwnd != hwnd:
        raise ValueError('foreground HWND does not match the disposable B2 witness; no input sent')
    observed_pid = wintypes.DWORD()
    if not get_window_pid(observed_hwnd, ctypes.byref(observed_pid)) or observed_pid.value != pid:
        raise ValueError('foreground PID does not match the disposable B2 witness; no input sent')
    title = ctypes.create_unicode_buffer(128)
    if not get_title(observed_hwnd, title, len(title)) or title.value != TITLE:
        raise ValueError('foreground title does not match the disposable B2 witness; no input sent')
    if any(key_state(vk) & 0x8000 for vk in (*down, 0x5B, 0x5C)):  # Include both Windows keys.
        raise ValueError('a modifier or target key is already pressed; no input sent')
    if get_foreground() != observed_hwnd:
        raise ValueError('foreground changed during the B2 witness check; no input sent')
    ctypes.set_last_error(0)
    sent = send_input(len(events), events, ctypes.sizeof(Input))
    if sent != len(events):
        raise RuntimeError(f'SendInput inserted {sent}/{len(events)} events (Win32 error {ctypes.get_last_error()})')
    return dict(events_sent=sent, pid=observed_pid.value, hwnd=observed_hwnd, title=title.value, key=key,
                accelerator=f'Control+Alt+Shift+{key}', session_id=witness_session.value, desktop=desktop_name.value)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('manifest', type=Path)
    parser.add_argument('pid', type=positive_decimal)
    parser.add_argument('hwnd', type=positive_decimal)
    parser.add_argument('key', choices=KEYS)
    args = parser.parse_args()
    if os.name != 'nt':
        parser.error('Windows is required for the B2 fixture shortcut')
    if args.pid >= 1 << 32 or args.hwnd >= 1 << (8 * ctypes.sizeof(wintypes.HWND)):
        parser.error('PID or HWND is outside the Windows range')
    try:
        verify_fixture(args.manifest)
        receipt = send_fixture_key(args.pid, args.hwnd, args.key)
    except (ValueError, OSError, RuntimeError) as error:
        parser.error(str(error))
    print(json.dumps(receipt))


if __name__ == '__main__':
    main()
