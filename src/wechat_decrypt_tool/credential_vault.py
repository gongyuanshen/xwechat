"""At-rest credential sealing vault and atomic migration for Phase B6 App Lock.

Architecture
------------
- Electron (`desktop/src/app-lock.cjs`) owns the user password KDF (PBKDF2-HMAC-SHA256,
  >= 600,000 iterations), wraps a random 256-bit Data Encryption Key (DEK), manages rate
  limiting, idle timers and lock hotkeys. Only the app password unlocks the vault.
- Once unlocked, Electron passes the raw 32-byte DEK over the strictly loopback-only
  `POST /api/app-lock/session/unlock` endpoint. This module keeps the DEK **only in
  process memory** (zeroed on lock / rotation / exit) and never persists or logs it.
- Sensitive persisted credentials sealed at rest with AES-256-GCM + field-bound AAD:
  1. `output/account_keys.json`: `db_key`, `image_xor_key`, `image_aes_key` (+ legacy `xor_key`, `aes_key`)
  2. `output/databases/<account>/_media_keys.json`: `xor`, `aes`, `image_xor_key`, `image_aes_key`, `xor_key`, `aes_key`
  3. `output/runtime_settings.json`: `mcp_token` (non-sensitive startup fields remain readable while locked)
  4. `output/ai/ai.sqlite3`: `records` rows where `kind = 'profile'`, JSON field `api_key`
  5. Contact memory databases and their rollback points are always sealed. Never migrate them to plaintext.
- Enabling, changing password (DEK rotation), and disabling all run an atomic backup +
  verify + commit + rollback migration so originals are never wiped on error.
"""

from __future__ import annotations

import base64
import binascii
import copy
from contextlib import closing
import datetime
import hashlib
import json
import os
import re
import secrets
import shutil
import sqlite3
import stat
import tempfile
import threading
from pathlib import Path
from typing import Any, Callable

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .app_paths import get_output_dir
from .runtime_caches import clear_runtime_caches

SEALED_MARKER_KEY = "__xwechat_sealed__"
SEALED_ENVELOPE_VERSION = 1
SEALED_ALGORITHM = "aes-256-gcm"
VAULT_STATE_FILENAME = ".app_lock_vault_state.json"
MIGRATION_JOURNAL_FILENAME = ".app_lock_migration.journal.json"
BACKUP_ROOT_DIRNAME = ".app_lock_backups"
_AI_DB_FILES = ("ai/ai.sqlite3", "ai/before-deepagents-v3.sqlite3")
_MIGRATION_PHASES = ("staging", "applying", "committed", "rolled_back")
CANARY_PLAINTEXT = "xwechat-vault-canary-v1"
CANARY_SCOPE = "vault_state"
CANARY_FIELD = "canary"

KEY_BYTES_LEN = 32
NONCE_BYTES_LEN = 12
TAG_BYTES_LEN = 16
_KEY_ID_RE = re.compile(r"^[A-Za-z0-9_-]{8,64}$")

ACCOUNT_KEY_SENSITIVE_FIELDS = (
    "db_key",
    "image_xor_key",
    "image_aes_key",
    "xor_key",
    "aes_key",
)
MEDIA_KEY_SENSITIVE_FIELDS = (
    "xor",
    "aes",
    "image_xor_key",
    "image_aes_key",
    "xor_key",
    "aes_key",
)
RUNTIME_SETTINGS_SENSITIVE_FIELDS = ("mcp_token",)
AI_PROFILE_SENSITIVE_FIELDS = ("api_key",)
CONTACT_MEMORY = "contact_memory"
CONTACT_DRAFT = "contact_memory_draft"


class CredentialVaultError(RuntimeError):
    """Base error raised for app-lock credential vault failures."""

    code: str = "APP_LOCK_VAULT_ERROR"
    status_code: int = 500

    def __init__(self, message: str, *, code: str | None = None, status_code: int | None = None) -> None:
        super().__init__(message)
        if code is not None:
            self.code = code
        if status_code is not None:
            self.status_code = status_code


class CredentialVaultLockedError(CredentialVaultError):
    """Raised when sealed credentials are accessed while the app lock is locked."""

    code = "APP_LOCK_LOCKED"
    status_code = 423


class CredentialVaultInvalidKeyError(CredentialVaultError):
    """Raised when an unlock or migration key does not match the vault."""

    code = "APP_LOCK_INVALID_KEY"
    status_code = 403


class CredentialVaultCorruptError(CredentialVaultError):
    """Raised when vault metadata or any sealed credential store is tampered or corrupt."""

    code = "APP_LOCK_VAULT_CORRUPT"
    status_code = 409


class CredentialVaultMigrationError(CredentialVaultError):
    """Raised when atomic credential migration fails (after attempting rollback)."""

    code = "APP_LOCK_MIGRATION_FAILED"
    status_code = 500


def _now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def _zero_bytearray(buf: bytearray | None) -> None:
    if buf is None:
        return
    for i in range(len(buf)):
        buf[i] = 0


def _resolve_output_dir(output_dir: Path | None = None) -> Path:
    base = Path(output_dir) if output_dir is not None else get_output_dir()
    return base.expanduser().resolve()


def get_vault_state_path(output_dir: Path | None = None) -> Path:
    return _resolve_output_dir(output_dir) / VAULT_STATE_FILENAME


def get_migration_journal_path(output_dir: Path | None = None) -> Path:
    return _resolve_output_dir(output_dir) / MIGRATION_JOURNAL_FILENAME


def _validate_key_id(key_id: Any) -> str:
    value = str(key_id or "").strip()
    if not _KEY_ID_RE.fullmatch(value):
        raise CredentialVaultError(
            "无效的密钥标识（key_id 格式不合法）",
            code="APP_LOCK_INVALID_KEY",
            status_code=400,
        )
    return value


def decode_key_b64(key_b64: Any) -> bytes:
    if not isinstance(key_b64, str) or not key_b64.strip():
        raise CredentialVaultError(
            "缺少有效的 Base64 密钥数据",
            code="APP_LOCK_INVALID_KEY",
            status_code=400,
        )
    try:
        raw = base64.b64decode(key_b64.strip().encode("ascii"), validate=True)
    except (ValueError, UnicodeEncodeError, binascii.Error) as exc:
        raise CredentialVaultError(
            "密钥 Base64 编码无效",
            code="APP_LOCK_INVALID_KEY",
            status_code=400,
        ) from exc
    if len(raw) != KEY_BYTES_LEN:
        raise CredentialVaultError(
            f"密钥长度无效：需要 {KEY_BYTES_LEN} 字节，实际 {len(raw)} 字节",
            code="APP_LOCK_INVALID_KEY",
            status_code=400,
        )
    return raw


def _build_aad(scope: str, field: str) -> bytes:
    return f"xwechat-vault:v1|{scope}|{field}".encode("utf-8")


def is_sealed_envelope(value: Any) -> bool:
    return isinstance(value, dict) and SEALED_MARKER_KEY in value


def _is_non_empty_credential(field: str, value: Any) -> bool:
    if value is None:
        return False
    if field == "xor":
        if isinstance(value, bool):
            return False
        if isinstance(value, int):
            return True
        return bool(str(value).strip())
    if isinstance(value, str):
        return bool(value.strip())
    return True


def seal_envelope(
    value: Any,
    *,
    key: bytes,
    key_id: str,
    scope: str,
    field: str,
) -> dict[str, Any]:
    if len(key) != KEY_BYTES_LEN:
        raise CredentialVaultError("加密密钥长度必须为 32 字节", code="APP_LOCK_INVALID_KEY", status_code=400)
    safe_key_id = _validate_key_id(key_id)
    plaintext = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    nonce = os.urandom(NONCE_BYTES_LEN)
    aad = _build_aad(scope, field)
    combined = AESGCM(key).encrypt(nonce, plaintext, aad)
    ct, tag = combined[:-TAG_BYTES_LEN], combined[-TAG_BYTES_LEN:]
    return {
        SEALED_MARKER_KEY: SEALED_ENVELOPE_VERSION,
        "alg": SEALED_ALGORITHM,
        "kid": safe_key_id,
        "iv": base64.b64encode(nonce).decode("ascii"),
        "tag": base64.b64encode(tag).decode("ascii"),
        "ct": base64.b64encode(ct).decode("ascii"),
    }


def unseal_envelope(
    envelope: Any,
    *,
    key: bytes,
    expected_key_id: str | None,
    scope: str,
    field: str,
    invalid_tag_error_cls: type[CredentialVaultError] = CredentialVaultCorruptError,
) -> Any:
    if not isinstance(envelope, dict):
        raise CredentialVaultCorruptError(f"加密凭据格式损坏（{scope}.{field}）：不是对象")
    if envelope.get(SEALED_MARKER_KEY) != SEALED_ENVELOPE_VERSION:
        raise CredentialVaultCorruptError(f"加密凭据版本不受支持或已损坏（{scope}.{field}）")
    if envelope.get("alg") != SEALED_ALGORITHM:
        raise CredentialVaultCorruptError(f"加密凭据算法不受支持（{scope}.{field}）")

    kid = str(envelope.get("kid") or "").strip()
    if not _KEY_ID_RE.fullmatch(kid):
        raise CredentialVaultCorruptError(f"加密凭据缺少有效密钥标识（{scope}.{field}）")
    if expected_key_id and kid != expected_key_id:
        raise invalid_tag_error_cls(
            f"加密凭据密钥标识不匹配（{scope}.{field}）：期望 {expected_key_id}，实际 {kid}"
        )

    try:
        iv = base64.b64decode(str(envelope.get("iv") or "").encode("ascii"), validate=True)
        tag = base64.b64decode(str(envelope.get("tag") or "").encode("ascii"), validate=True)
        ct = base64.b64decode(str(envelope.get("ct") or "").encode("ascii"), validate=True)
    except (ValueError, UnicodeEncodeError, binascii.Error) as exc:
        raise CredentialVaultCorruptError(f"加密凭据编码损坏（{scope}.{field}）") from exc

    if len(iv) != NONCE_BYTES_LEN or len(tag) != TAG_BYTES_LEN:
        raise CredentialVaultCorruptError(f"加密凭据 IV 或认证标签长度无效（{scope}.{field}）")

    aad = _build_aad(scope, field)
    try:
        plaintext = AESGCM(key).decrypt(iv, ct + tag, aad)
    except InvalidTag as exc:
        raise invalid_tag_error_cls(
            f"加密凭据校验失败（{scope}.{field}）：密钥错误或数据已被篡改"
        ) from exc

    try:
        return json.loads(plaintext.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise CredentialVaultCorruptError(f"加密凭据解密内容损坏（{scope}.{field}）") from exc


def _write_text_atomic(path: Path, content: str, *, temp_dir: Path | None = None,
                       protect: Callable[[Path], None] | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="\n",
            dir=temp_dir or path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            tmp_path = Path(handle.name)
            if protect is not None:
                protect(tmp_path)
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
        tmp_path = None
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass


def _write_json_atomic(path: Path, payload: Any, *, temp_dir: Path | None = None) -> None:
    _write_text_atomic(path, json.dumps(payload, ensure_ascii=False, indent=2), temp_dir=temp_dir)


def _read_json_dict_strict(path: Path, *, description: str) -> dict[str, Any]:
    try:
        raw = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise CredentialVaultCorruptError(f"读取 {description} 失败（{path.name}）：{exc}") from exc
    if raw.startswith("\ufeff"):
        raw = raw[1:]
    if not raw.strip():
        raise CredentialVaultCorruptError(f"{description} 为空文件（{path.name}），拒绝视为默认空配置")
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise CredentialVaultCorruptError(f"{description} JSON 格式损坏（{path.name}）：{exc}") from exc
    if not isinstance(data, dict):
        raise CredentialVaultCorruptError(f"{description} 根节点必须为 JSON 对象（{path.name}）")
    return data


def _checkpoint_sqlite(conn: sqlite3.Connection) -> None:
    if conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0] != 0:
        raise CredentialVaultMigrationError("SQLite WAL 尚有读写连接，无法完成凭据迁移")


def _copy_sqlite(source: Path, target: Path, *, backup: bool) -> None:
    def check_progress(status, _remaining, _pages):
        if status in {sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED}:
            raise CredentialVaultMigrationError("SQLite 凭据库正在使用，无法完成备份或恢复")

    target.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True, timeout=5)) as src, \
            closing(sqlite3.connect(target, timeout=5)) as dst:
        src.backup(dst, pages=256, progress=check_progress)
        _checkpoint_sqlite(dst)
        if backup and dst.execute("PRAGMA journal_mode=DELETE").fetchone()[0] != "delete":
            raise CredentialVaultMigrationError("无法生成独立的 SQLite 回滚副本")


def _file_digest(path: Path, *, sync: bool = False) -> str:
    with path.open("rb+" if sync else "rb") as handle:
        if sync:
            os.fsync(handle.fileno())
        return hashlib.file_digest(handle, "sha256").hexdigest()


def _migration_incomplete(message: str) -> CredentialVaultCorruptError:
    return CredentialVaultCorruptError(message, code="APP_LOCK_MIGRATION_INCOMPLETE")


def _migration_path(base: Path, relative: str) -> Path:
    path = base / relative
    if path.resolve() != path:
        raise _migration_incomplete("凭据迁移路径包含链接或重解析目录")
    return path


def _backup_directory(base: Path, name: str) -> Path:
    root = _migration_path(base, BACKUP_ROOT_DIRNAME)
    if root.exists():
        if not root.is_dir() or any(child.name != name for child in root.iterdir()):
            raise _migration_incomplete("发现未归属的凭据迁移备份，已保留原文件")
    target = _migration_path(base, f"{BACKUP_ROOT_DIRNAME}/{name}")
    if target.exists() and not target.is_dir():
        raise _migration_incomplete("凭据迁移备份路径不是目录")
    return target


def _migration_record_allowed(relative: Any) -> bool:
    if not isinstance(relative, str):
        return False
    if relative in {VAULT_STATE_FILENAME, "account_keys.json", "runtime_settings.json", *_AI_DB_FILES}:
        return True
    parts = relative.split("/")
    return (len(parts) == 3 and parts[0] == "databases" and parts[2] == "_media_keys.json"
            and parts[1] not in {".", ".."} and re.fullmatch(r"[\w .@-]{1,200}", parts[1]) is not None
            and not parts[1].endswith((".", " ")))


def _read_migration_journal(path: Path) -> dict[str, Any]:
    if not stat.S_ISREG(path.lstat().st_mode):
        raise _migration_incomplete("凭据迁移日志不是常规文件")
    journal = _read_json_dict_strict(path, description="凭据迁移日志")
    if (type(journal.get("version")) is not int or journal["version"] != 2
            or journal.get("mode") not in ("seal", "rekey", "unseal")
            or journal.get("phase") not in _MIGRATION_PHASES
            or not isinstance(journal.get("backup"), str)
            or not re.fullmatch(r"migration-[a-f0-9]{32}", journal["backup"])):
        raise _migration_incomplete("无法识别凭据迁移日志的版本或阶段，已保留原文件")
    previous, pending = journal.get("previous_key_id"), journal.get("next_key_id")
    if (not isinstance(previous, str) or not isinstance(pending, str) or previous == pending
            or (previous != "" if journal["mode"] == "seal" else not _KEY_ID_RE.fullmatch(previous))
            or (pending != "" if journal["mode"] == "unseal" else not _KEY_ID_RE.fullmatch(pending))):
        raise _migration_incomplete("凭据迁移日志的前后密钥标识无效")
    records = journal.get("records")
    if not isinstance(records, list):
        raise _migration_incomplete("凭据迁移日志缺少回滚文件清单")
    seen = set()
    for record in records:
        if not isinstance(record, dict) or not _migration_record_allowed(record.get("path")):
            raise _migration_incomplete("凭据迁移日志包含无效的回滚路径")
        relative = record["path"].casefold()
        digest = record.get("sha256")
        if relative in seen or not (digest is None or isinstance(digest, str) and re.fullmatch(r"[0-9a-f]{64}", digest)):
            raise _migration_incomplete("凭据迁移日志包含重复路径或无效校验值")
        if "sha256" not in record or (digest is None and relative != VAULT_STATE_FILENAME):
            raise _migration_incomplete("凭据迁移日志的回滚文件校验不完整")
        seen.add(relative)
    if journal["phase"] == "staging" and records or journal["phase"] != "staging" and VAULT_STATE_FILENAME not in seen:
        raise _migration_incomplete("凭据迁移日志的文件清单与阶段不一致")
    return journal


def _recover_migration_files(base: Path, journal_path: Path, *, fault_hook=None) -> str:
    journal = _read_migration_journal(journal_path)
    backup_dir = _backup_directory(base, journal["backup"])
    phase = journal["phase"]
    if phase == "applying":
        verified = []
        for record in journal["records"]:
            relative = record["path"]
            live = _migration_path(base, relative)
            saved = _migration_path(backup_dir, relative)
            digest = record["sha256"]
            if digest is not None and (not saved.is_file() or digest != _file_digest(saved)):
                raise _migration_incomplete("凭据回滚副本缺失或校验失败，未写入任何原文件")
            if live.exists() and not live.is_file():
                raise _migration_incomplete("凭据回滚目标不是常规文件")
            verified.append((relative, live, saved, digest))
        for relative, live, saved, digest in reversed(verified):
            if digest is None:
                live.unlink(missing_ok=True)
            elif relative in _AI_DB_FILES:
                _copy_sqlite(saved, live, backup=False)
            else:
                with tempfile.NamedTemporaryFile(dir=backup_dir, suffix=".restore", delete=False) as handle:
                    temp = Path(handle.name)
                shutil.copy2(saved, temp)
                if _file_digest(temp, sync=True) != digest:
                    raise _migration_incomplete("回滚文件写入校验失败")
                os.replace(temp, live)
        phase = journal["phase"] = "rolled_back"
        _write_json_atomic(journal_path, journal)
        if fault_hook:
            fault_hook("journal_rolled_back")
    expected = journal["next_key_id"] if phase == "committed" else journal["previous_key_id"]
    state = _read_vault_metadata(base / VAULT_STATE_FILENAME)
    actual = state["key_id"].strip() if state and state["enabled"] else ""
    if actual != expected:
        raise _migration_incomplete("迁移日志与当前凭据库标识不一致，已保留备份")
    if backup_dir.exists():
        shutil.rmtree(backup_dir)
    if fault_hook:
        fault_hook("backups_removed")
    if backup_dir.parent.exists():
        backup_dir.parent.rmdir()
    journal_path.unlink()
    return "committed" if phase == "committed" else "rolled_back"


def _list_media_key_paths(output_dir: Path) -> list[Path]:
    db_root = output_dir / "databases"
    if not db_root.is_dir():
        return []
    paths: list[Path] = []
    for child in sorted(db_root.iterdir(), key=lambda p: p.name):
        if not child.is_dir():
            continue
        candidate = child / "_media_keys.json"
        if candidate.exists():
            paths.append(candidate)
    return paths


def _check_incomplete_migration(output_dir: Path) -> None:
    journal_path = get_migration_journal_path(output_dir)
    try:
        try:
            journal_path.lstat()
        except FileNotFoundError:
            backup_root = _migration_path(output_dir, BACKUP_ROOT_DIRNAME)
            if not backup_root.exists() or backup_root.is_dir() and not any(backup_root.iterdir()):
                return
    except OSError as exc:
        raise CredentialVaultCorruptError("无法检查应用锁迁移状态") from exc
    raise _migration_incomplete("检测到未完成的应用锁凭据迁移，已阻止读取。请保留迁移日志及备份。")


def read_vault_state(output_dir: Path | None = None) -> dict[str, Any] | None:
    """Read `.app_lock_vault_state.json`. Returns None only when the file does not exist."""
    base = _resolve_output_dir(output_dir)
    _check_incomplete_migration(base)
    return _read_vault_metadata(base / VAULT_STATE_FILENAME)


def _read_vault_metadata(state_path: Path) -> dict[str, Any] | None:
    try:
        state_mode = state_path.lstat().st_mode
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise CredentialVaultCorruptError("无法检查应用锁状态文件") from exc
    if not stat.S_ISREG(state_mode):
        raise CredentialVaultCorruptError("应用锁状态路径不是常规文件")

    data = _read_json_dict_strict(state_path, description="应用锁状态文件")
    if data.get("version") != 1:
        raise CredentialVaultCorruptError("应用锁状态文件版本不受支持或已损坏")
    enabled = data.get("enabled")
    if not isinstance(enabled, bool):
        raise CredentialVaultCorruptError("应用锁状态文件缺少合法的 enabled 字段")
    if enabled:
        key_id = data.get("key_id")
        if not isinstance(key_id, str) or not _KEY_ID_RE.fullmatch(key_id):
            raise CredentialVaultCorruptError("应用锁状态文件缺少合法的 key_id")
        canary = data.get("canary")
        if not is_sealed_envelope(canary):
            raise CredentialVaultCorruptError("应用锁状态文件缺少合法的校验金丝雀（canary）")
    return data


def _transform_account_keys_dict(
    data: dict[str, Any],
    *,
    mode: str,
    current_key: bytes | None,
    current_key_id: str | None,
    new_key: bytes | None,
    new_key_id: str | None,
) -> tuple[dict[str, Any], int]:
    result = copy.deepcopy(data)
    count = 0
    for account_name, item in list(result.items()):
        if not isinstance(item, dict):
            raise CredentialVaultCorruptError(f"account_keys.json 中账号 '{account_name}' 记录格式损坏")
        scope = f"account_keys:{account_name}"
        for field in ACCOUNT_KEY_SENSITIVE_FIELDS:
            if field not in item:
                continue
            raw_val = item[field]
            if mode == "seal":
                if is_sealed_envelope(raw_val):
                    raise CredentialVaultCorruptError(
                        f"启用加密前检测到已加密字段 {scope}.{field}，已中止迁移"
                    )
                if _is_non_empty_credential(field, raw_val):
                    assert new_key is not None and new_key_id is not None
                    sealed = seal_envelope(raw_val, key=new_key, key_id=new_key_id, scope=scope, field=field)
                    # Verify round-trip before accepting
                    check = unseal_envelope(sealed, key=new_key, expected_key_id=new_key_id, scope=scope, field=field)
                    if check != raw_val:
                        raise CredentialVaultMigrationError(f"字段 {scope}.{field} 加密回读校验失败")
                    item[field] = sealed
                    count += 1
            elif mode == "rekey":
                if is_sealed_envelope(raw_val):
                    assert current_key is not None and new_key is not None and new_key_id is not None
                    plain = unseal_envelope(
                        raw_val,
                        key=current_key,
                        expected_key_id=current_key_id,
                        scope=scope,
                        field=field,
                    )
                    sealed = seal_envelope(plain, key=new_key, key_id=new_key_id, scope=scope, field=field)
                    check = unseal_envelope(sealed, key=new_key, expected_key_id=new_key_id, scope=scope, field=field)
                    if check != plain:
                        raise CredentialVaultMigrationError(f"字段 {scope}.{field} 重加密回读校验失败")
                    item[field] = sealed
                    count += 1
                elif _is_non_empty_credential(field, raw_val):
                    # Also seal any legacy unsealed non-empty sensitive field during rekey
                    assert new_key is not None and new_key_id is not None
                    sealed = seal_envelope(raw_val, key=new_key, key_id=new_key_id, scope=scope, field=field)
                    item[field] = sealed
                    count += 1
            elif mode == "unseal":
                if is_sealed_envelope(raw_val):
                    assert current_key is not None
                    plain = unseal_envelope(
                        raw_val,
                        key=current_key,
                        expected_key_id=current_key_id,
                        scope=scope,
                        field=field,
                    )
                    item[field] = plain
                    count += 1
    return result, count


def _transform_media_keys_dict(
    account_name: str,
    data: dict[str, Any],
    *,
    mode: str,
    current_key: bytes | None,
    current_key_id: str | None,
    new_key: bytes | None,
    new_key_id: str | None,
) -> tuple[dict[str, Any], int]:
    result = copy.deepcopy(data)
    scope = f"media_keys:{account_name}"
    count = 0
    for field in MEDIA_KEY_SENSITIVE_FIELDS:
        if field not in result:
            continue
        raw_val = result[field]
        if mode == "seal":
            if is_sealed_envelope(raw_val):
                raise CredentialVaultCorruptError(f"启用加密前检测到已加密字段 {scope}.{field}，已中止迁移")
            if _is_non_empty_credential(field, raw_val):
                assert new_key is not None and new_key_id is not None
                sealed = seal_envelope(raw_val, key=new_key, key_id=new_key_id, scope=scope, field=field)
                check = unseal_envelope(sealed, key=new_key, expected_key_id=new_key_id, scope=scope, field=field)
                if check != raw_val:
                    raise CredentialVaultMigrationError(f"字段 {scope}.{field} 加密回读校验失败")
                result[field] = sealed
                count += 1
        elif mode == "rekey":
            if is_sealed_envelope(raw_val):
                assert current_key is not None and new_key is not None and new_key_id is not None
                plain = unseal_envelope(
                    raw_val,
                    key=current_key,
                    expected_key_id=current_key_id,
                    scope=scope,
                    field=field,
                )
                sealed = seal_envelope(plain, key=new_key, key_id=new_key_id, scope=scope, field=field)
                check = unseal_envelope(sealed, key=new_key, expected_key_id=new_key_id, scope=scope, field=field)
                if check != plain:
                    raise CredentialVaultMigrationError(f"字段 {scope}.{field} 重加密回读校验失败")
                result[field] = sealed
                count += 1
            elif _is_non_empty_credential(field, raw_val):
                assert new_key is not None and new_key_id is not None
                result[field] = seal_envelope(raw_val, key=new_key, key_id=new_key_id, scope=scope, field=field)
                count += 1
        elif mode == "unseal":
            if is_sealed_envelope(raw_val):
                assert current_key is not None
                result[field] = unseal_envelope(
                    raw_val,
                    key=current_key,
                    expected_key_id=current_key_id,
                    scope=scope,
                    field=field,
                )
                count += 1
    return result, count


def _transform_runtime_settings_dict(
    data: dict[str, Any],
    *,
    mode: str,
    current_key: bytes | None,
    current_key_id: str | None,
    new_key: bytes | None,
    new_key_id: str | None,
) -> tuple[dict[str, Any], int]:
    result = copy.deepcopy(data)
    scope = "runtime_settings"
    count = 0
    for field in RUNTIME_SETTINGS_SENSITIVE_FIELDS:
        if field not in result:
            continue
        raw_val = result[field]
        if mode == "seal":
            if is_sealed_envelope(raw_val):
                raise CredentialVaultCorruptError(f"启用加密前检测到已加密字段 {scope}.{field}，已中止迁移")
            if _is_non_empty_credential(field, raw_val):
                assert new_key is not None and new_key_id is not None
                sealed = seal_envelope(raw_val, key=new_key, key_id=new_key_id, scope=scope, field=field)
                check = unseal_envelope(sealed, key=new_key, expected_key_id=new_key_id, scope=scope, field=field)
                if check != raw_val:
                    raise CredentialVaultMigrationError(f"字段 {scope}.{field} 加密回读校验失败")
                result[field] = sealed
                count += 1
        elif mode == "rekey":
            if is_sealed_envelope(raw_val):
                assert current_key is not None and new_key is not None and new_key_id is not None
                plain = unseal_envelope(
                    raw_val,
                    key=current_key,
                    expected_key_id=current_key_id,
                    scope=scope,
                    field=field,
                )
                sealed = seal_envelope(plain, key=new_key, key_id=new_key_id, scope=scope, field=field)
                check = unseal_envelope(sealed, key=new_key, expected_key_id=new_key_id, scope=scope, field=field)
                if check != plain:
                    raise CredentialVaultMigrationError(f"字段 {scope}.{field} 重加密回读校验失败")
                result[field] = sealed
                count += 1
            elif _is_non_empty_credential(field, raw_val):
                assert new_key is not None and new_key_id is not None
                result[field] = seal_envelope(raw_val, key=new_key, key_id=new_key_id, scope=scope, field=field)
                count += 1
        elif mode == "unseal":
            if is_sealed_envelope(raw_val):
                assert current_key is not None
                result[field] = unseal_envelope(
                    raw_val,
                    key=current_key,
                    expected_key_id=current_key_id,
                    scope=scope,
                    field=field,
                )
                count += 1
    return result, count


def has_contact_memory(output_dir: Path | None = None) -> bool:
    """Preflight for the desktop before shutdown. Offline unseal checks again."""
    base = _resolve_output_dir(output_dir)
    for relative in _AI_DB_FILES:
        path = _migration_path(base, relative)
        if not path.exists():
            continue
        try:
            with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=3)) as db:
                if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='records'").fetchone():
                    continue
                if db.execute("SELECT 1 FROM records WHERE kind IN (?, ?) LIMIT 1",
                              (CONTACT_MEMORY, CONTACT_DRAFT)).fetchone():
                    return True
        except sqlite3.Error as exc:
            raise CredentialVaultCorruptError(f"检查加密联系人记忆失败（{path.name}）：{exc}") from exc
    return False


def _read_and_transform_ai_records(
    ai_db_path: Path,
    *,
    mode: str,
    current_key: bytes | None,
    current_key_id: str | None,
    new_key: bytes | None,
    new_key_id: str | None,
) -> tuple[list[tuple[str, str, str]], int]:
    """Return (new body, kind, id) updates. Verification never stages plaintext."""
    try:
        conn = sqlite3.connect(str(ai_db_path), timeout=30)
    except sqlite3.Error as exc:
        raise CredentialVaultCorruptError(f"无法打开 AI 配置数据库（{ai_db_path.name}）：{exc}") from exc

    try:
        table = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='records'"
        ).fetchone()
        if not table:
            return [], 0
        rows = conn.execute("SELECT kind, id, body FROM records WHERE kind IN ('profile', ?, ?)",
                            (CONTACT_MEMORY, CONTACT_DRAFT)).fetchall()
    except sqlite3.Error as exc:
        raise CredentialVaultCorruptError(f"读取 AI 配置数据库失败：{exc}") from exc
    finally:
        conn.close()

    updates: list[tuple[str, str, str]] = []
    count = 0
    for kind, row_id, raw_body in rows:
        try:
            body = json.loads(raw_body)
        except json.JSONDecodeError as exc:
            raise CredentialVaultCorruptError(f"AI 配置记录 '{row_id}' JSON 损坏：{exc}") from exc
        if not isinstance(body, dict):
            raise CredentialVaultCorruptError(f"AI 配置记录 '{row_id}' 格式必须为对象")

        if kind in {CONTACT_MEMORY, CONTACT_DRAFT}:
            if mode == "unseal":
                raise CredentialVaultMigrationError(
                    "仍有加密联系人记忆，请先导出并清空记忆后再关闭应用锁",
                    code="APP_LOCK_MEMORY_RETAINED", status_code=409)
            if set(body) != {"payload"} or not is_sealed_envelope(body["payload"]):
                raise CredentialVaultCorruptError("联系人记忆必须是加密记录")
            scope, fields = f"{kind}:{row_id}", ("payload",)
        else:
            scope, fields = f"ai_profile:{row_id}", AI_PROFILE_SENSITIVE_FIELDS
        changed = False
        for field in fields:
            if field not in body:
                continue
            raw_val = body[field]
            if mode == "seal":
                if is_sealed_envelope(raw_val):
                    raise CredentialVaultCorruptError(f"启用加密前检测到已加密字段 {scope}.{field}，已中止迁移")
                if _is_non_empty_credential(field, raw_val):
                    assert new_key is not None and new_key_id is not None
                    sealed = seal_envelope(raw_val, key=new_key, key_id=new_key_id, scope=scope, field=field)
                    check = unseal_envelope(sealed, key=new_key, expected_key_id=new_key_id, scope=scope, field=field)
                    if check != raw_val:
                        raise CredentialVaultMigrationError(f"字段 {scope}.{field} 加密回读校验失败")
                    body[field] = sealed
                    changed = True
                    count += 1
            elif mode == "rekey":
                if is_sealed_envelope(raw_val):
                    assert current_key is not None and new_key is not None and new_key_id is not None
                    plain = unseal_envelope(
                        raw_val,
                        key=current_key,
                        expected_key_id=current_key_id,
                        scope=scope,
                        field=field,
                    )
                    sealed = seal_envelope(plain, key=new_key, key_id=new_key_id, scope=scope, field=field)
                    check = unseal_envelope(sealed, key=new_key, expected_key_id=new_key_id, scope=scope, field=field)
                    if check != plain:
                        raise CredentialVaultMigrationError(f"字段 {scope}.{field} 重加密回读校验失败")
                    body[field] = sealed
                    changed = True
                    count += 1
                elif _is_non_empty_credential(field, raw_val):
                    assert new_key is not None and new_key_id is not None
                    body[field] = seal_envelope(raw_val, key=new_key, key_id=new_key_id, scope=scope, field=field)
                    changed = True
                    count += 1
            elif mode in {"unseal", "verify"}:
                if is_sealed_envelope(raw_val):
                    assert current_key is not None
                    body[field] = unseal_envelope(
                        raw_val,
                        key=current_key,
                        expected_key_id=current_key_id,
                        scope=scope,
                        field=field,
                    )
                    changed = mode == "unseal"
                    count += 1
        if changed:
            updates.append((json.dumps(body, ensure_ascii=False), kind, str(row_id)))
    return updates, count


def _verify_all_stores_readable(output_dir: Path, *, key: bytes, key_id: str) -> list[str]:
    """Verify every existing credential store can be unsealed with `(key, key_id)`."""
    verified_stores: list[str] = []

    account_keys_path = output_dir / "account_keys.json"
    if account_keys_path.exists():
        data = _read_json_dict_strict(account_keys_path, description="账号密钥文件")
        _transform_account_keys_dict(
            data,
            mode="unseal",
            current_key=key,
            current_key_id=key_id,
            new_key=None,
            new_key_id=None,
        )
        verified_stores.append("account_keys")

    media_paths = _list_media_key_paths(output_dir)
    for mp in media_paths:
        data = _read_json_dict_strict(mp, description=f"媒体密钥文件({mp.parent.name})")
        _transform_media_keys_dict(
            mp.parent.name,
            data,
            mode="unseal",
            current_key=key,
            current_key_id=key_id,
            new_key=None,
            new_key_id=None,
        )
    if media_paths:
        verified_stores.append("media_keys")

    runtime_path = output_dir / "runtime_settings.json"
    if runtime_path.exists():
        data = _read_json_dict_strict(runtime_path, description="运行时配置文件")
        _transform_runtime_settings_dict(
            data,
            mode="unseal",
            current_key=key,
            current_key_id=key_id,
            new_key=None,
            new_key_id=None,
        )
        verified_stores.append("runtime_settings")

    for relative in _AI_DB_FILES:
        ai_db_path = output_dir / relative
        if not ai_db_path.exists():
            continue
        _read_and_transform_ai_records(
            ai_db_path,
            mode="verify",
            current_key=key,
            current_key_id=key_id,
            new_key=None,
            new_key_id=None,
        )
        if "ai_profiles" not in verified_stores:
            verified_stores.append("ai_profiles")

    return verified_stores


class CredentialVaultRuntime:
    """Process-local in-memory session key holder and atomic migration coordinator."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._request_epoch = 0
        self._active_key: bytearray | None = None
        self._active_key_id: str | None = None
        self._active_output_dir: Path | None = None

    def _clear_key_locked(self) -> None:
        self._request_epoch += 1
        _zero_bytearray(self._active_key)
        self._active_key = None
        self._active_key_id = None
        self._active_output_dir = None
        clear_runtime_caches(reason="app_lock")

    def _set_key_locked(self, output_dir: Path, key: bytes, key_id: str) -> None:
        self._clear_key_locked()
        self._active_key = bytearray(key)
        self._active_key_id = key_id
        self._active_output_dir = output_dir

    def _get_session_key_locked(self, output_dir: Path) -> tuple[bytes, str] | None:
        if (
            self._active_key is None
            or self._active_key_id is None
            or self._active_output_dir != output_dir
        ):
            return None
        return bytes(self._active_key), self._active_key_id

    def get_status(self, output_dir: Path | None = None) -> dict[str, Any]:
        base = _resolve_output_dir(output_dir)
        with self._lock:
            try:
                state = read_vault_state(base)
            except CredentialVaultError as exc:
                return {
                    "enabled": True,
                    "locked": True,
                    "corrupt": True,
                    "corrupt_error": str(exc),
                    "code": exc.code,
                    "key_id": "",
                    "sealed_stores": [],
                    "migration_incomplete": exc.code == "APP_LOCK_MIGRATION_INCOMPLETE",
                }

            if not state or not state.get("enabled"):
                return {
                    "enabled": False,
                    "locked": False,
                    "corrupt": False,
                    "corrupt_error": "",
                    "code": "",
                    "key_id": "",
                    "sealed_stores": [],
                    "migration_incomplete": False,
                }

            key_id = str(state.get("key_id") or "")
            unlocked = self._active_key is not None and self._active_output_dir == base and self._active_key_id == key_id
            sealed_stores = state.get("sealed_stores")
            return {
                "enabled": True,
                "locked": not unlocked,
                "corrupt": False,
                "corrupt_error": "",
                "code": "",
                "key_id": key_id,
                "sealed_stores": list(sealed_stores) if isinstance(sealed_stores, list) else [],
                "migration_incomplete": False,
            }

    def authorize_request(self) -> tuple[int, str | None]:
        with self._lock:
            status = self.get_status()
            code = (status['code'] or 'APP_LOCK_LOCKED') if status['locked'] else None
            return self._request_epoch, code

    def request_epoch_is_current(self, epoch: int) -> bool:
        return epoch == self._request_epoch

    def run_if_request_epoch_current(self, epoch: int, operation: Callable[[], None]) -> bool:
        with self._lock:
            if not self.request_epoch_is_current(epoch):
                return False
            operation()
            return True

    def unlock_session(
        self,
        key_b64: str,
        key_id: str,
        *,
        output_dir: Path | None = None,
    ) -> dict[str, Any]:
        status, _ = self.unlock_session_with_epoch(key_b64, key_id, output_dir=output_dir)
        return status

    def unlock_session_with_epoch(
        self,
        key_b64: str,
        key_id: str,
        *,
        output_dir: Path | None = None,
    ) -> tuple[dict[str, Any], int]:
        base = _resolve_output_dir(output_dir)
        key = decode_key_b64(key_b64)
        safe_key_id = _validate_key_id(key_id)

        with self._lock:
            state = read_vault_state(base)
            if not state or not state.get("enabled"):
                raise CredentialVaultError(
                    "后端凭据库当前未启用应用锁",
                    code="APP_LOCK_NOT_ENABLED",
                    status_code=400,
                )

            expected_kid = str(state.get("key_id") or "")
            if expected_kid != safe_key_id:
                raise CredentialVaultInvalidKeyError("解锁密钥标识与当前凭据库不匹配")

            canary_plain = unseal_envelope(
                state.get("canary"),
                key=key,
                expected_key_id=expected_kid,
                scope=CANARY_SCOPE,
                field=CANARY_FIELD,
                invalid_tag_error_cls=CredentialVaultInvalidKeyError,
            )
            if canary_plain != CANARY_PLAINTEXT:
                raise CredentialVaultCorruptError("应用锁校验金丝雀内容异常，凭据库可能已损坏")

            # Verify every persisted store decrypts cleanly before exposing unlocked state.
            _verify_all_stores_readable(base, key=key, key_id=expected_kid)
            self._set_key_locked(base, key, expected_kid)
            return self.get_status(base), self._request_epoch

    def revoke_session_if_current(self, epoch: int) -> None:
        with self._lock:
            if self._request_epoch == epoch:
                self._clear_key_locked()

    def lock_session(self, *, output_dir: Path | None = None) -> dict[str, Any]:
        base = _resolve_output_dir(output_dir)
        with self._lock:
            self._clear_key_locked()
            return self.get_status(base)

    def _require_unlocked_or_disabled(self, output_dir: Path | None = None) -> tuple[bool, bytes | None, str | None]:
        base = _resolve_output_dir(output_dir)
        with self._lock:
            state = read_vault_state(base)
            if not state or not state.get("enabled"):
                return False, None, None
            expected_kid = str(state.get("key_id") or "")
            session = self._get_session_key_locked(base)
            if session is None or session[1] != expected_kid:
                raise CredentialVaultLockedError("应用已锁定，请先解锁后再访问受保护凭据")
            return True, session[0], session[1]

    def seal_value(self, value: Any, *, scope: str, field: str, output_dir: Path | None = None) -> Any:
        enabled, key, key_id = self._require_unlocked_or_disabled(output_dir)
        if not enabled:
            if is_sealed_envelope(value):
                raise CredentialVaultCorruptError(f"应用锁未启用但检测到已加密字段 {scope}.{field}")
            return value
        if not _is_non_empty_credential(field, value):
            return value
        if is_sealed_envelope(value):
            return value
        assert key is not None and key_id is not None
        return seal_envelope(value, key=key, key_id=key_id, scope=scope, field=field)

    def unseal_value(self, value: Any, *, scope: str, field: str, output_dir: Path | None = None) -> Any:
        enabled, key, key_id = self._require_unlocked_or_disabled(output_dir)
        if not enabled:
            if is_sealed_envelope(value):
                raise CredentialVaultCorruptError(
                    f"检测到已加密凭据（{scope}.{field}），但应用锁状态文件缺失或未启用"
                )
            return value
        if not is_sealed_envelope(value):
            return value
        assert key is not None and key_id is not None
        return unseal_envelope(value, key=key, expected_key_id=key_id, scope=scope, field=field)

    def recover_migration(self, output_dir: Path | None = None) -> dict[str, Any]:
        base = _resolve_output_dir(output_dir)
        journal_path = get_migration_journal_path(base)
        with self._lock:
            if not journal_path.exists() and not journal_path.is_symlink():
                _check_incomplete_migration(base)
                return {"ok": True, "recovery": "none", "status": self.get_status(base)}
            self._clear_key_locked()
            try:
                recovery = _recover_migration_files(base, journal_path)
            except (OSError, sqlite3.Error) as exc:
                raise _migration_incomplete("无法完成凭据迁移恢复，已保留迁移日志") from exc
            return {"ok": True, "recovery": recovery, "status": self.get_status(base)}

    def migrate_vault(
        self,
        *,
        mode: str,
        current_key_b64: str | None = None,
        current_key_id: str | None = None,
        new_key_b64: str | None = None,
        new_key_id: str | None = None,
        output_dir: Path | None = None,
        _fault_hook: Callable[[str], None] | None = None,
    ) -> dict[str, Any]:
        """Atomically migrate all credential stores (`seal` | `rekey` | `unseal`) with backup + rollback."""
        if mode not in {"seal", "rekey", "unseal"}:
            raise CredentialVaultError(f"不支持的迁移模式：{mode!r}", code="APP_LOCK_INVALID_MODE", status_code=400)

        base = _resolve_output_dir(output_dir)
        base.mkdir(parents=True, exist_ok=True)

        current_key: bytes | None = None
        safe_current_kid: str | None = None
        new_key: bytes | None = None
        safe_new_kid: str | None = None

        if mode in {"rekey", "unseal"}:
            current_key = decode_key_b64(current_key_b64)
            safe_current_kid = _validate_key_id(current_key_id)
        if mode in {"seal", "rekey"}:
            new_key = decode_key_b64(new_key_b64)
            safe_new_kid = _validate_key_id(new_key_id)
        if mode == "rekey" and safe_current_kid == safe_new_kid:
            raise CredentialVaultInvalidKeyError("修改密码必须使用新的密钥标识")

        with self._lock:
            state = read_vault_state(base)
            currently_enabled = bool(state and state.get("enabled"))

            if mode == "seal" and currently_enabled:
                raise CredentialVaultError("应用锁已启用，请使用修改密码（rekey）迁移", code="APP_LOCK_ALREADY_ENABLED", status_code=409)
            if mode in {"rekey", "unseal"} and not currently_enabled:
                raise CredentialVaultError("应用锁尚未启用，无法执行迁移", code="APP_LOCK_NOT_ENABLED", status_code=400)

            if mode in {"rekey", "unseal"}:
                assert state is not None and current_key is not None and safe_current_kid is not None
                expected_kid = str(state.get("key_id") or "")
                if expected_kid != safe_current_kid:
                    raise CredentialVaultInvalidKeyError("当前密钥标识不匹配，拒绝迁移")
                canary_plain = unseal_envelope(
                    state.get("canary"),
                    key=current_key,
                    expected_key_id=expected_kid,
                    scope=CANARY_SCOPE,
                    field=CANARY_FIELD,
                    invalid_tag_error_cls=CredentialVaultInvalidKeyError,
                )
                if canary_plain != CANARY_PLAINTEXT:
                    raise CredentialVaultCorruptError("应用锁校验金丝雀异常，拒绝迁移")

            # Phase 1: Read, strictly validate, and compute all transformed payloads in memory BEFORE writing anything.
            account_keys_path = _migration_path(base, "account_keys.json")
            runtime_path = _migration_path(base, "runtime_settings.json")
            media_paths = [_migration_path(base, path.relative_to(base).as_posix()) for path in _list_media_key_paths(base)]
            state_path = get_vault_state_path(base)

            transformed_account_keys: dict[str, Any] | None = None
            transformed_media_keys: list[tuple[Path, dict[str, Any]]] = []
            transformed_runtime: dict[str, Any] | None = None
            ai_databases: list[tuple[Path, list[tuple[str, str, str]]]] = []
            migrated_stores: list[str] = []
            migrated_field_count = 0

            if account_keys_path.exists():
                raw_acc = _read_json_dict_strict(account_keys_path, description="账号密钥文件")
                transformed_account_keys, n = _transform_account_keys_dict(
                    raw_acc,
                    mode=mode,
                    current_key=current_key,
                    current_key_id=safe_current_kid,
                    new_key=new_key,
                    new_key_id=safe_new_kid,
                )
                migrated_stores.append("account_keys")
                migrated_field_count += n

            for mp in media_paths:
                raw_media = _read_json_dict_strict(mp, description=f"媒体密钥文件({mp.parent.name})")
                t_media, n = _transform_media_keys_dict(
                    mp.parent.name,
                    raw_media,
                    mode=mode,
                    current_key=current_key,
                    current_key_id=safe_current_kid,
                    new_key=new_key,
                    new_key_id=safe_new_kid,
                )
                transformed_media_keys.append((mp, t_media))
                migrated_field_count += n
            if media_paths:
                migrated_stores.append("media_keys")

            if runtime_path.exists():
                raw_rt = _read_json_dict_strict(runtime_path, description="运行时配置文件")
                transformed_runtime, n = _transform_runtime_settings_dict(
                    raw_rt,
                    mode=mode,
                    current_key=current_key,
                    current_key_id=safe_current_kid,
                    new_key=new_key,
                    new_key_id=safe_new_kid,
                )
                migrated_stores.append("runtime_settings")
                migrated_field_count += n

            for relative in _AI_DB_FILES:
                ai_db_path = _migration_path(base, relative)
                if not ai_db_path.exists():
                    continue
                updates, n = _read_and_transform_ai_records(
                    ai_db_path,
                    mode=mode,
                    current_key=current_key,
                    current_key_id=safe_current_kid,
                    new_key=new_key,
                    new_key_id=safe_new_kid,
                )
                if updates or mode != "unseal":
                    ai_databases.append((ai_db_path, updates))
                if "ai_profiles" not in migrated_stores:
                    migrated_stores.append("ai_profiles")
                migrated_field_count += n

            next_vault_state: dict[str, Any] | None = None
            if mode in {"seal", "rekey"}:
                assert new_key is not None and safe_new_kid is not None
                next_vault_state = {
                    "version": 1,
                    "enabled": True,
                    "key_id": safe_new_kid,
                    "canary": seal_envelope(
                        CANARY_PLAINTEXT,
                        key=new_key,
                        key_id=safe_new_kid,
                        scope=CANARY_SCOPE,
                        field=CANARY_FIELD,
                    ),
                    "sealed_stores": list(migrated_stores),
                    "updated_at": _now_iso(),
                }

            backup_name = f"migration-{secrets.token_hex(16)}"
            backup_dir = _backup_directory(base, backup_name)
            journal_path = get_migration_journal_path(base)
            json_updates = transformed_media_keys.copy()
            if transformed_account_keys is not None:
                json_updates.insert(0, (account_keys_path, transformed_account_keys))
            if transformed_runtime is not None:
                json_updates.append((runtime_path, transformed_runtime))

            journal = {
                "version": 2, "mode": mode, "phase": "staging", "backup": backup_name,
                "previous_key_id": safe_current_kid or "", "next_key_id": safe_new_kid or "", "records": [],
            }
            _write_json_atomic(journal_path, journal)
            self._clear_key_locked()
            try:
                if _fault_hook:
                    _fault_hook("journal_staging")
                backup_dir.mkdir(parents=True, mode=0o700)
                records = []
                for path in [*(path for path, _ in json_updates + ai_databases), state_path]:
                    relative = path.relative_to(base).as_posix()
                    if not _migration_record_allowed(relative):
                        raise CredentialVaultMigrationError("待迁移文件不在允许路径内")
                    _migration_path(base, relative)
                    digest = None
                    if path.exists():
                        if not path.is_file():
                            raise CredentialVaultMigrationError("待迁移路径不是常规文件")
                        saved = backup_dir / relative
                        if relative in _AI_DB_FILES:
                            _copy_sqlite(path, saved, backup=True)
                        else:
                            saved.parent.mkdir(parents=True, exist_ok=True)
                            shutil.copy2(path, saved)
                        digest = _file_digest(saved, sync=True)
                    elif path != state_path:
                        raise CredentialVaultMigrationError("待迁移文件已被移除")
                    records.append({"path": relative, "sha256": digest})
                    if _fault_hook:
                        _fault_hook("backup_record")
                journal.update(phase="applying", records=records)
                _write_json_atomic(journal_path, journal)
                if _fault_hook:
                    _fault_hook("journal_applying")
                for path, payload in json_updates:
                    _write_json_atomic(path, payload, temp_dir=backup_dir)
                    if _read_json_dict_strict(path, description="已迁移凭据文件") != payload:
                        raise CredentialVaultMigrationError("已迁移凭据文件回读不一致")
                    if _fault_hook:
                        _fault_hook({"account_keys.json": "account_keys", "runtime_settings.json": "runtime_settings"}.get(path.name, "media_keys"))

                for ai_db_path, updates in ai_databases:
                    with closing(sqlite3.connect(ai_db_path, timeout=5)) as conn:
                        conn.execute("PRAGMA secure_delete=ON")
                        with conn:
                            updated = conn.executemany(
                                "UPDATE records SET body=? WHERE kind=? AND id=?", updates,
                            )
                            if updated.rowcount != len(updates):
                                raise CredentialVaultMigrationError("AI 配置已变更，未能更新全部凭据")
                        if mode != "unseal":
                            conn.execute("VACUUM")
                        _checkpoint_sqlite(conn)
                    if _fault_hook:
                        _fault_hook("ai_profiles")

                if next_vault_state is not None:
                    _write_json_atomic(state_path, next_vault_state, temp_dir=backup_dir)
                elif state_path.exists():
                    state_path.unlink()

                if _fault_hook:
                    _fault_hook("vault_state")

                # Post-commit verification before discarding backup.
                if mode in {"seal", "rekey"}:
                    assert new_key is not None and safe_new_kid is not None
                    _verify_all_stores_readable(base, key=new_key, key_id=safe_new_kid)
                journal["phase"] = "committed"
                _write_json_atomic(journal_path, journal)
            except Exception as commit_exc:
                try:
                    _recover_migration_files(base, journal_path, fault_hook=_fault_hook)
                except Exception as recovery_exc:
                    raise CredentialVaultMigrationError(
                        f"凭据迁移失败（{commit_exc}），恢复未完成（{recovery_exc}），已保留迁移日志"
                    ) from recovery_exc
                raise CredentialVaultMigrationError(f"凭据迁移失败并已回滚：{commit_exc}") from commit_exc

            try:
                if _fault_hook:
                    _fault_hook("journal_committed")
                _recover_migration_files(base, journal_path, fault_hook=_fault_hook)
            except Exception as exc:
                raise _migration_incomplete("凭据迁移已提交但备份尚未清理，已保留恢复日志") from exc
            if mode in {"seal", "rekey"}:
                assert new_key is not None and safe_new_kid is not None
                self._set_key_locked(base, new_key, safe_new_kid)

            return {
                "ok": True,
                "mode": mode,
                "migrated_stores": migrated_stores,
                "migrated_field_count": migrated_field_count,
                "status": self.get_status(base),
            }


_VAULT_RUNTIME = CredentialVaultRuntime()


def get_credential_vault() -> CredentialVaultRuntime:
    return _VAULT_RUNTIME


# ---------------------------------------------------------------------------
# High-level store hooks (no-op when app lock is disabled; explicit error when
# locked or tampered). Used by key_store.py, media_helpers.py, chat_accounts.py,
# runtime_settings.py, and ai/storage.py.
# ---------------------------------------------------------------------------

def seal_account_keys_dict(store: dict[str, Any], *, output_dir: Path | None = None) -> dict[str, Any]:
    vault = get_credential_vault()
    enabled, key, key_id = vault._require_unlocked_or_disabled(output_dir)
    if not enabled:
        for account_name, item in store.items():
            if isinstance(item, dict):
                for field in ACCOUNT_KEY_SENSITIVE_FIELDS:
                    if is_sealed_envelope(item.get(field)):
                        raise CredentialVaultCorruptError(
                            f"应用锁未启用但检测到已加密账号密钥（{account_name}.{field}）"
                        )
        return store

    assert key is not None and key_id is not None
    out = copy.deepcopy(store)
    for account_name, item in out.items():
        if not isinstance(item, dict):
            continue
        scope = f"account_keys:{account_name}"
        for field in ACCOUNT_KEY_SENSITIVE_FIELDS:
            if field in item and _is_non_empty_credential(field, item[field]) and not is_sealed_envelope(item[field]):
                item[field] = seal_envelope(item[field], key=key, key_id=key_id, scope=scope, field=field)
    return out


def unseal_account_keys_dict(store: dict[str, Any], *, output_dir: Path | None = None) -> dict[str, Any]:
    vault = get_credential_vault()
    enabled, key, key_id = vault._require_unlocked_or_disabled(output_dir)
    if not enabled:
        for account_name, item in store.items():
            if isinstance(item, dict):
                for field in ACCOUNT_KEY_SENSITIVE_FIELDS:
                    if is_sealed_envelope(item.get(field)):
                        raise CredentialVaultCorruptError(
                            f"检测到已加密账号密钥（{account_name}.{field}），但应用锁状态文件缺失或未启用"
                        )
        return store

    assert key is not None and key_id is not None
    out = copy.deepcopy(store)
    for account_name, item in out.items():
        if not isinstance(item, dict):
            continue
        scope = f"account_keys:{account_name}"
        for field in ACCOUNT_KEY_SENSITIVE_FIELDS:
            if field in item and is_sealed_envelope(item[field]):
                item[field] = unseal_envelope(
                    item[field],
                    key=key,
                    expected_key_id=key_id,
                    scope=scope,
                    field=field,
                )
    return out


def seal_media_keys_dict(account_name: str, data: dict[str, Any], *, output_dir: Path | None = None) -> dict[str, Any]:
    vault = get_credential_vault()
    enabled, key, key_id = vault._require_unlocked_or_disabled(output_dir)
    scope = f"media_keys:{account_name}"
    if not enabled:
        for field in MEDIA_KEY_SENSITIVE_FIELDS:
            if is_sealed_envelope(data.get(field)):
                raise CredentialVaultCorruptError(f"应用锁未启用但检测到已加密媒体密钥（{scope}.{field}）")
        return data

    assert key is not None and key_id is not None
    out = copy.deepcopy(data)
    for field in MEDIA_KEY_SENSITIVE_FIELDS:
        if field in out and _is_non_empty_credential(field, out[field]) and not is_sealed_envelope(out[field]):
            out[field] = seal_envelope(out[field], key=key, key_id=key_id, scope=scope, field=field)
    return out


def unseal_media_keys_dict(account_name: str, data: dict[str, Any], *, output_dir: Path | None = None) -> dict[str, Any]:
    vault = get_credential_vault()
    enabled, key, key_id = vault._require_unlocked_or_disabled(output_dir)
    scope = f"media_keys:{account_name}"
    if not enabled:
        for field in MEDIA_KEY_SENSITIVE_FIELDS:
            if is_sealed_envelope(data.get(field)):
                raise CredentialVaultCorruptError(
                    f"检测到已加密媒体密钥（{scope}.{field}），但应用锁状态文件缺失或未启用"
                )
        return data

    assert key is not None and key_id is not None
    out = copy.deepcopy(data)
    for field in MEDIA_KEY_SENSITIVE_FIELDS:
        if field in out and is_sealed_envelope(out[field]):
            out[field] = unseal_envelope(out[field], key=key, expected_key_id=key_id, scope=scope, field=field)
    return out


def seal_mcp_token_value(token: str | None, *, output_dir: Path | None = None) -> Any:
    if token is None:
        return None
    return get_credential_vault().seal_value(
        token,
        scope="runtime_settings",
        field="mcp_token",
        output_dir=output_dir,
    )


def unseal_mcp_token_value(raw_value: Any, *, output_dir: Path | None = None) -> Any:
    if raw_value is None:
        return None
    return get_credential_vault().unseal_value(
        raw_value,
        scope="runtime_settings",
        field="mcp_token",
        output_dir=output_dir,
    )


def seal_ai_profile_record(record: dict[str, Any], *, output_dir: Path | None = None) -> dict[str, Any]:
    if not isinstance(record, dict):
        return record
    rec_id = str(record.get("id") or "")
    if "api_key" not in record:
        return record
    out = dict(record)
    out["api_key"] = get_credential_vault().seal_value(
        out["api_key"],
        scope=f"ai_profile:{rec_id}",
        field="api_key",
        output_dir=output_dir,
    )
    return out


def unseal_ai_profile_record(record: dict[str, Any], *, output_dir: Path | None = None) -> dict[str, Any]:
    if not isinstance(record, dict):
        return record
    rec_id = str(record.get("id") or "")
    if "api_key" not in record:
        return record
    out = dict(record)
    out["api_key"] = get_credential_vault().unseal_value(
        out["api_key"],
        scope=f"ai_profile:{rec_id}",
        field="api_key",
        output_dir=output_dir,
    )
    return out
