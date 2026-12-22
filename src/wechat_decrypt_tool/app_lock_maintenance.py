"""One-shot subprocess protocol. No web app or business services are loaded."""

import json
import os
import sqlite3
import sys
from pathlib import Path

from .credential_vault import CredentialVaultError, CredentialVaultRuntime
from .desktop_parent_watchdog import start_desktop_parent_watchdog_from_env
from .output_profile_lock import OutputProfileInUse, hold_output_profile


_MAX_COMMAND = 4096
_CURRENT = {"current_key_b64", "current_key_id"}
_NEW = {"new_key_b64", "new_key_id"}
_MODES = {"seal": _NEW, "rekey": _CURRENT | _NEW, "unseal": _CURRENT}


def _reply(payload, code):
    sys.stdout.write(json.dumps(payload, separators=(",", ":")) + "\n")
    sys.stdout.flush()
    return code


def main() -> int:
    if len(sys.argv) != 2:
        return _reply({"ok": False, "code": "APP_LOCK_MAINTENANCE_BAD_COMMAND"}, 2)
    try:
        watchdog = start_desktop_parent_watchdog_from_env()
    except RuntimeError:
        return _reply({"ok": False, "code": "APP_LOCK_MAINTENANCE_BAD_PARENT"}, 2)
    if watchdog is None:
        return _reply({"ok": False, "code": "APP_LOCK_MAINTENANCE_NO_PARENT"}, 2)
    try:
        output = Path(os.environ["WECHAT_TOOL_OUTPUT_DIR"])
        if not output.is_absolute() or not output.is_dir():
            return _reply({"ok": False, "code": "APP_LOCK_MAINTENANCE_BAD_OUTPUT"}, 2)
    except (KeyError, OSError):
        return _reply({"ok": False, "code": "APP_LOCK_MAINTENANCE_BAD_OUTPUT"}, 2)

    try:
        raw = sys.stdin.buffer.read(_MAX_COMMAND + 1)
        if not raw or len(raw) > _MAX_COMMAND:
            raise ValueError("command size")
        command = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object)
        mode = command.get("mode") if isinstance(command, dict) else None
        if (not isinstance(mode, str) or mode not in _MODES
                or command.keys() != {"mode"} | _MODES[mode]
                or any(not isinstance(value, str) for value in command.values())):
            raise ValueError("command schema")
    except (ValueError, OSError, RecursionError):
        return _reply({"ok": False, "code": "APP_LOCK_MAINTENANCE_BAD_COMMAND"}, 2)

    try:
        with hold_output_profile(output):
            receipt = CredentialVaultRuntime().migrate_vault(output_dir=output, **command)
    except OutputProfileInUse:
        return _reply({"ok": False, "code": "APP_LOCK_PROFILE_BUSY"}, 3)
    except CredentialVaultError as error:
        return _reply({"ok": False, "code": error.code}, 4)
    except (OSError, sqlite3.Error):
        return _reply({"ok": False, "code": "APP_LOCK_MAINTENANCE_IO"}, 4)
    return _reply({"ok": True, "mode": mode, "key_id": receipt["status"]["key_id"]}, 0)


def _unique_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate command key")
    return result
