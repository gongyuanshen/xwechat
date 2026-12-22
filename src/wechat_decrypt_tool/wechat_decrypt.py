#!/usr/bin/env python3
"""
微信4.x数据库解密工具
基于SQLCipher 4.0加密机制，支持批量解密微信数据库文件

使用方法:
python wechat_decrypt.py

密钥: 请通过参数传入您的解密密钥
"""

import hashlib
import hmac
import os
import json
import sqlite3
import struct
import time
import tempfile
from contextlib import closing
from pathlib import Path
from typing import Any

from cryptography.hazmat.backends import default_backend
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from .app_paths import get_output_databases_dir
from .database_filters import should_skip_source_database
from .sqlite_diagnostics import collect_sqlite_diagnostics, sqlite_diagnostics_status
from .sqlite_wal import merge_wal_snapshot

# 注意：不再支持默认密钥，所有密钥必须通过参数传入

# SQLite文件头
SQLITE_HEADER = b"SQLite format 3\x00"
PAGE_SIZE = 4096
KEY_SIZE = 32
SALT_SIZE = 16
IV_SIZE = 16
HMAC_SIZE = 64
# WeChat 4.x SQLCipher/WCDB pages reserve IV + HMAC at the tail.
# When exporting to plain SQLite, do not keep encrypted IV/HMAC bytes in output pages.
RESERVE_SIZE = IV_SIZE + HMAC_SIZE


def _derive_mac_key(enc_key: bytes, salt: bytes) -> bytes:
    """Derive SQLCipher/WCDB page HMAC key."""
    mac_salt = bytes(b ^ 0x3A for b in salt)
    return hashlib.pbkdf2_hmac("sha512", enc_key, mac_salt, 2, dklen=KEY_SIZE)


def _derive_sqlcipher_enc_key(key_material: bytes, salt: bytes) -> bytes:
    """Derive AES enc_key from SQLCipher passphrase/base key."""
    return hashlib.pbkdf2_hmac("sha512", key_material, salt, 256000, dklen=KEY_SIZE)


def _compute_page_hmac(mac_key: bytes, page: bytes, page_num: int) -> bytes:
    offset = SALT_SIZE if page_num == 1 else 0
    data_end = PAGE_SIZE - RESERVE_SIZE + IV_SIZE
    mac = hmac.new(mac_key, digestmod=hashlib.sha512)
    mac.update(page[offset:data_end])
    mac.update(page_num.to_bytes(4, "little"))
    return mac.digest()


def _safe_file_snapshot(path: str | Path) -> dict[str, Any]:
    """采集源/输出文件与 WAL 旁路文件信息，用于定位解密时文件是否变化。"""
    p = Path(path)
    out: dict[str, Any] = {"path": str(p), "exists": False}
    try:
        st = p.stat()
        out.update(
            {
                "exists": True,
                "size": int(st.st_size),
                "inode": int(st.st_ino),
                "mtime_ns": int(getattr(st, "st_mtime_ns", int(st.st_mtime * 1_000_000_000))),
            }
        )
    except Exception as exc:
        out["stat_error"] = f"{type(exc).__name__}: {' '.join(str(exc).split())[:180]}"

    siblings: dict[str, Any] = {}
    for suffix in ("-wal", "-shm", "-journal"):
        sp = Path(str(p) + suffix)
        try:
            st = sp.stat()
            siblings[suffix] = {
                "exists": True,
                "size": int(st.st_size),
                "inode": int(st.st_ino),
                "mtime_ns": int(getattr(st, "st_mtime_ns", int(st.st_mtime * 1_000_000_000))),
            }
        except FileNotFoundError:
            siblings[suffix] = {"exists": False}
        except Exception as exc:
            siblings[suffix] = {
                "exists": False,
                "stat_error": f"{type(exc).__name__}: {' '.join(str(exc).split())[:180]}",
            }
    out["siblings"] = siblings
    return out


def _read_plain_sqlite_header_debug(path: str | Path) -> dict[str, Any]:
    """解析明文 SQLite 头部关键字段，帮助定位输出库结构问题。"""
    p = Path(path)
    out: dict[str, Any] = {"path": str(p)}
    try:
        with p.open("rb") as f:
            header = f.read(100)
        out["header_len"] = len(header)
        out["header_ok"] = header.startswith(SQLITE_HEADER)
        out["header_hex"] = header[:32].hex()
        if len(header) >= 100:
            raw_page_size = struct.unpack(">H", header[16:18])[0]
            out.update(
                {
                    "page_size_header": 65536 if raw_page_size == 1 else int(raw_page_size),
                    "write_version": int(header[18]),
                    "read_version": int(header[19]),
                    "reserved_space": int(header[20]),
                    "max_payload_fraction": int(header[21]),
                    "min_payload_fraction": int(header[22]),
                    "leaf_payload_fraction": int(header[23]),
                    "file_change_counter": int.from_bytes(header[24:28], "big"),
                    "db_size_pages_header": int.from_bytes(header[28:32], "big"),
                    "freelist_trunk_page": int.from_bytes(header[32:36], "big"),
                    "freelist_pages": int.from_bytes(header[36:40], "big"),
                    "schema_cookie": int.from_bytes(header[40:44], "big"),
                    "schema_format": int.from_bytes(header[44:48], "big"),
                    "text_encoding": int.from_bytes(header[56:60], "big"),
                }
            )
    except Exception as exc:
        out["error"] = f"{type(exc).__name__}: {' '.join(str(exc).split())[:180]}"
    return out


def _resolve_page1_key_material(key_material: bytes, page1: bytes) -> tuple[bytes, bytes, str] | None:
    """Detect whether input key is raw enc_key or SQLCipher passphrase by page-1 HMAC."""
    if len(page1) < PAGE_SIZE:
        return None

    salt = page1[:SALT_SIZE]
    stored_page1_hmac = page1[PAGE_SIZE - HMAC_SIZE: PAGE_SIZE]
    raw_mac_key = _derive_mac_key(key_material, salt)
    if hmac.compare_digest(stored_page1_hmac, _compute_page_hmac(raw_mac_key, page1, 1)):
        return key_material, raw_mac_key, "raw_enc_key"
    derived_key = _derive_sqlcipher_enc_key(key_material, salt)
    mac_key = _derive_mac_key(derived_key, salt)
    if hmac.compare_digest(stored_page1_hmac, _compute_page_hmac(mac_key, page1, 1)):
        return derived_key, mac_key, "sqlcipher_passphrase"
    return None


_COMBINED_DATABASE_NAMES = ("MicroMsg.db", "micromsg.db")
_SESSION_DATABASE_NAMES = ("session/session.db", "session.db", "Session.db")
_MESSAGE_DATABASE_PATTERNS = (("message", "message_*.db"), ("", "message_*.db"), ("", "MSG*.db"), ("", "msg*.db"))


def validate_realtime_database_key(
    db_storage_path: str | Path,
    key_hex: str,
) -> dict[str, Any]:
    """Verify one key against both database roles required by realtime chat.

    Reading and authenticating page 1 is enough to distinguish an account
    passphrase from a per-database raw encryption key without decrypting or
    mutating the user's databases.  No key or salt material is returned.
    """

    encoded = str(key_hex or "").strip()
    try:
        key_material = bytes.fromhex(encoded)
    except ValueError:
        key_material = b""
    if len(key_material) != KEY_SIZE:
        return {
            "valid": False,
            "required_roles": ["message", "session"],
            "verified_roles": [],
            "modes": {},
            "reason": "invalid_key_format",
        }

    try:
        root = Path(db_storage_path).expanduser().resolve(strict=True)
    except (OSError, RuntimeError):
        return {
            "valid": False,
            "required_roles": ["message", "session"],
            "verified_roles": [],
            "modes": {},
            "reason": "invalid_db_storage_path",
        }
    if not root.is_dir():
        return {
            "valid": False,
            "required_roles": ["message", "session"],
            "verified_roles": [],
            "modes": {},
            "reason": "invalid_db_storage_path",
        }

    def first_file(candidates: list[Path]) -> Path | None:
        for candidate in candidates:
            try:
                if candidate.is_file():
                    return candidate
            except OSError:
                continue
        return None

    combined = first_file([root / name for name in _COMBINED_DATABASE_NAMES])
    session = first_file([root / name for name in _SESSION_DATABASE_NAMES]) or combined

    message_candidates: list[Path] = []
    for directory, pattern in _MESSAGE_DATABASE_PATTERNS:
        try:
            message_candidates.extend(sorted((root / directory).glob(pattern)))
        except OSError:
            continue
    message = first_file(message_candidates) or combined

    role_paths = {"message": message, "session": session}
    verified_roles: list[str] = []
    modes_by_role: dict[str, str] = {}
    path_results: dict[Path, str] = {}
    for role, database_path in role_paths.items():
        if database_path is None:
            continue
        mode = path_results.get(database_path)
        if mode is None:
            try:
                with database_path.open("rb", buffering=0) as stream:
                    page1 = stream.read(PAGE_SIZE)
            except OSError:
                page1 = b""
            if page1.startswith(SQLITE_HEADER):
                mode = ""
            else:
                resolved = _resolve_page1_key_material(key_material, page1)
                mode = str(resolved[2]) if resolved is not None else ""
            path_results[database_path] = mode
        if mode:
            verified_roles.append(role)
            modes_by_role[role] = mode

    verified_roles.sort()
    valid = verified_roles == ["message", "session"]
    missing_roles = [role for role in ("message", "session") if role not in verified_roles]
    return {
        "valid": valid,
        "required_roles": ["message", "session"],
        "verified_roles": verified_roles,
        "modes": modes_by_role,
        "reason": "" if valid else "unverified_roles:" + ",".join(missing_roles),
    }


def _decrypt_page(enc_key: bytes, page: bytes, page_num: int) -> bytes:
    iv = page[PAGE_SIZE - RESERVE_SIZE: PAGE_SIZE - RESERVE_SIZE + IV_SIZE]
    offset = SALT_SIZE if page_num == 1 else 0
    encrypted_page = page[offset: PAGE_SIZE - RESERVE_SIZE]

    cipher = Cipher(
        algorithms.AES(enc_key),
        modes.CBC(iv),
        backend=default_backend(),
    )
    decryptor = cipher.decryptor()
    decrypted_page = decryptor.update(encrypted_page) + decryptor.finalize()

    # Plain SQLite pages do not carry SQLCipher/WCDB IV/HMAC reserve bytes.
    # Keep page size stable by zero-filling the reserve tail.
    if page_num == 1:
        return SQLITE_HEADER + decrypted_page + (b"\x00" * RESERVE_SIZE)
    return decrypted_page + (b"\x00" * RESERVE_SIZE)


def _normalize_account_name(name: str) -> str:
    value = str(name or "").strip()
    if not value:
        return "unknown_account"

    if value.startswith("wxid_"):
        parts = value.split("_")
        if len(parts) >= 3:
            trimmed = "_".join(parts[:-1]).strip()
            if trimmed:
                return trimmed

    return value


def _derive_account_name_from_path(path: Path) -> str:
    try:
        target = path.resolve()
    except Exception:
        target = path

    for part in target.parts:
        part_str = str(part or "").strip()
        if part_str.startswith("wxid_"):
            return _normalize_account_name(part_str)

    for part in reversed(target.parts):
        part_str = str(part or "").strip()
        if not part_str or part_str.lower() == "db_storage" or len(part_str) <= 3:
            continue
        return _normalize_account_name(part_str)

    return "unknown_account"


def _build_decrypt_failure_message(result: dict) -> str:
    failed_pages = int(result.get("failed_pages") or 0)
    successful_pages = int(result.get("successful_pages") or 0)
    diagnostic_status = str(result.get("diagnostic_status") or "").strip()
    diagnostics = dict(result.get("diagnostics") or {})

    detail = (
        diagnostics.get("integrity_check_error")
        or (diagnostics.get("integrity_check") if diagnostics.get("integrity_check_ok") is False else None)
        or diagnostics.get("quick_check_error")
        or diagnostics.get("connect_error")
        or diagnostics.get("table_list_error")
        or diagnostics.get("page_count_error")
        or diagnostics.get("quick_check")
        or diagnostic_status
    )
    detail_text = " ".join(str(detail or "").split()).strip()

    if failed_pages > 0 and successful_pages == 0:
        if detail_text:
            return f"数据库校验未通过，密钥可能不匹配当前账号: {detail_text}"
        return "数据库校验未通过，密钥可能不匹配当前账号"

    if diagnostic_status and diagnostic_status != "ok":
        if detail_text:
            return f"解密输出不是有效的 SQLite 数据库: {detail_text}"
        return "解密输出不是有效的 SQLite 数据库"

    if failed_pages > 0:
        return "解密输出包含页失败，结果不完整"

    return ""


def build_decrypt_summary_message(*, success_count: int, total_databases: int, diagnostic_warning_count: int) -> str:
    success_count = int(success_count or 0)
    total_databases = int(total_databases or 0)
    diagnostic_warning_count = int(diagnostic_warning_count or 0)

    if total_databases <= 0:
        return "未找到可解密的数据库"

    if success_count <= 0:
        if diagnostic_warning_count > 0:
            return "解密失败：数据库校验未通过，请查看各文件的密钥认证、WAL 或完整性诊断。"
        return "解密失败：未能成功解密任何数据库。"

    if success_count < total_databases:
        if diagnostic_warning_count > 0:
            return f"解密部分成功：成功 {success_count}/{total_databases}，其余数据库校验未通过。"
        return f"解密部分成功：成功 {success_count}/{total_databases}。"

    return f"解密完成: 成功 {success_count}/{total_databases}"


def _resolve_db_storage_roots(storage_path: Path) -> list[Path]:
    try:
        target = storage_path.resolve()
    except Exception:
        target = storage_path

    if not target.exists():
        return []

    current = target if target.is_dir() else target.parent
    probe = current
    while True:
        if probe.name.lower() == "db_storage":
            return [probe]
        parent = probe.parent
        if parent == probe:
            break
        probe = parent

    roots: list[Path] = []
    try:
        for root, dirs, _files in os.walk(current):
            root_path = Path(root)
            if root_path.name.lower() != "db_storage":
                continue
            roots.append(root_path)
            dirs[:] = []
    except Exception:
        return []

    uniq: list[Path] = []
    seen: set[str] = set()
    for root in roots:
        key = str(root)
        if key in seen:
            continue
        seen.add(key)
        uniq.append(root)
    uniq.sort(key=lambda p: str(p).lower())
    return uniq


def scan_account_databases_from_path(db_storage_path: str) -> dict:
    from .logging_config import get_logger

    logger = get_logger(__name__)
    storage_path = Path(str(db_storage_path or "").strip())
    logger.info("[decrypt.scan] start")
    if not storage_path.exists():
        logger.warning("[decrypt.scan] path_not_exists")
        return {
            "status": "error",
            "message": f"指定的数据库路径不存在: {db_storage_path}",
            "account_databases": {},
            "account_sources": {},
            "detected_accounts": [],
        }

    db_roots = _resolve_db_storage_roots(storage_path)
    logger.info("[decrypt.scan] resolved_roots count=%d", len(db_roots))
    if not db_roots:
        return {
            "status": "error",
            "message": "未找到微信数据库文件！请确保路径指向具体账号的 db_storage 目录。",
            "account_databases": {},
            "account_sources": {},
            "detected_accounts": [],
        }

    detected_accounts = [
        {
            "account": _derive_account_name_from_path(root),
            "db_storage_path": str(root),
            "wxid_dir": str(root.parent),
        }
        for root in db_roots
    ]

    if len(db_roots) > 1:
        account_names = ", ".join(
            [str(item.get("account") or item.get("db_storage_path") or "").strip() for item in detected_accounts]
        )
        return {
            "status": "error",
            "message": (
                "检测到多个账号目录，请选择具体账号的 db_storage 目录后再解密，"
                f"不要直接选择上级目录。当前检测到: {account_names}"
            ),
            "account_databases": {},
            "account_sources": {},
            "detected_accounts": detected_accounts,
        }

    db_root = db_roots[0]
    account_name = _derive_account_name_from_path(db_root)
    databases: list[dict] = []
    for root, _dirs, files in os.walk(db_root):
        for file_name in files:
            if not file_name.endswith(".db"):
                continue
            if should_skip_source_database(file_name):
                continue
            db_path = os.path.join(root, file_name)
            databases.append(
                {
                    "path": db_path,
                    "name": file_name,
                    "account": account_name,
                }
            )

    logger.info("[decrypt.scan] databases_found count=%d", len(databases))

    if not databases:
        return {
            "status": "error",
            "message": "未找到微信数据库文件！请检查 db_storage_path 是否正确",
            "account_databases": {},
            "account_sources": {},
            "detected_accounts": detected_accounts,
        }

    return {
        "status": "success",
        "message": "",
        "account_databases": {account_name: databases},
        "account_sources": {
            account_name: {
                "db_storage_path": str(db_root),
                "wxid_dir": str(db_root.parent),
            }
        },
        "detected_accounts": detected_accounts,
    }

def setup_logging():
    """设置日志配置 - 已弃用，使用统一的日志配置"""
    from .logging_config import setup_logging as unified_setup_logging

    # 使用统一的日志配置
    log_file = unified_setup_logging()
    log_dir = log_file.parent

    import logging
    logger = logging.getLogger(__name__)
    logger.info(f"解密模块日志系统初始化完成，日志文件: {log_file}")
    return log_dir



class WeChatDatabaseDecryptor:
    """微信4.x数据库解密器"""

    def __init__(self, key_hex: str):
        """初始化解密器

        参数:
            key_hex: 64位十六进制密钥
        """
        if not isinstance(key_hex, str) or len(key_hex) != 64:
            raise ValueError("密钥必须是64位十六进制字符串")
        
        try:
            self.key_bytes = bytes.fromhex(key_hex)
        except ValueError:
            raise ValueError("密钥必须是有效的十六进制字符串")
        if len(self.key_bytes) != KEY_SIZE:
            raise ValueError("密钥必须是64位十六进制字符串，不允许空白字符")
        self.last_result: dict = {}
        self.authenticated_header_tag: bytes | None = None
    
    def decrypt_database(self, db_path: str, output_path: str) -> bool:
        """解密微信4.x版本数据库

        使用SQLCipher 4.0参数:
        - PBKDF2-SHA512, 256000轮迭代
        - AES-256-CBC加密
        - HMAC-SHA512验证
        - 页面大小4096字节
        """
        from .logging_config import get_logger
        logger = get_logger(__name__)

        result = {
            "db_path": str(db_path),
            "db_name": Path(str(db_path)).name,
            "output_path": str(output_path),
            "success": False,
            "copied_as_sqlite": False,
            "input_size": 0,
            "output_size": 0,
            "total_pages": 0,
            "successful_pages": 0,
            "failed_pages": 0,
            "failed_page_samples": [],
            "failure_reasons": {},
            "hmac_warning_pages": 0,
            "hmac_warning_samples": [],
            "hmac_debug_samples": [],
            "aes_debug_samples": [],
            "source_snapshot_before": {},
            "source_snapshot_after": {},
            "source_changed_during_read": False,
            "read_ms": 0,
            "key_mode": "",
            "key_authenticated": False,
            "wal": {},
            "index_repair": {},
            "input_layout": {},
            "expected_output_size": 0,
            "output_header_debug": {},
            "diagnostics": {},
            "diagnostic_status": "not_run",
            "error": "",
        }
        self.last_result = result
        self.authenticated_header_tag = None
        working_output: Path | None = None

        def _write_output(data: bytes) -> None:
            nonlocal working_output
            with tempfile.NamedTemporaryFile(dir=Path(output_path).parent, prefix=".decrypt-", suffix=".db", delete=False) as stream:
                working_output = Path(stream.name)
                # A materialized snapshot is standalone; do not leave WAL mode
                # enabled and let readers create new sidecars beside the export.
                if data.startswith(SQLITE_HEADER) and data[18:20] == b"\x02\x02":
                    stream.write(memoryview(data)[:18])
                    stream.write(b"\x01\x01")
                    stream.write(memoryview(data)[20:])
                else:
                    stream.write(data)

        def _append_failed_page(page_num: int, reason: str, error: str = "") -> None:
            result["failure_reasons"][reason] = int(result["failure_reasons"].get(reason) or 0) + 1
            if len(result["failed_page_samples"]) >= 8:
                return
            item = {"page": int(page_num), "reason": str(reason)}
            err = " ".join(str(error or "").split()).strip()
            if err:
                item["error"] = err[:200]
            result["failed_page_samples"].append(item)

        def _finalize(success: bool, error: str = "") -> bool:
            normalized_success = bool(success)
            result["success"] = normalized_success
            if error:
                result["error"] = " ".join(str(error).split()).strip()

            output_file = working_output
            if normalized_success and output_file is not None:
                diagnostics = collect_sqlite_diagnostics(output_file, quick_check=True)
                try:
                    with closing(sqlite3.connect(output_file.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)) as conn:
                        checks = [row[0] for row in conn.execute("PRAGMA integrity_check")]
                    diagnostics["integrity_check"] = checks
                    diagnostics["integrity_check_ok"] = checks == ["ok"]
                except sqlite3.Error as exc:
                    diagnostics["integrity_check_error"] = f"{type(exc).__name__}: {exc}"
                    diagnostics["integrity_check_ok"] = False
                result["output_size"] = output_file.stat().st_size
                diagnostics["path"] = str(output_path)
                result["diagnostics"] = diagnostics
                result["diagnostic_status"] = sqlite_diagnostics_status(diagnostics)
                if not diagnostics["integrity_check_ok"]:
                    result["diagnostic_status"] = "integrity_check_failed"
                result["output_header_debug"] = _read_plain_sqlite_header_debug(output_file)
                result["output_header_debug"]["path"] = str(output_path)

            if normalized_success:
                failure_message = _build_decrypt_failure_message(result)
                if failure_message:
                    normalized_success = False
                    result["success"] = False
                    if not result["error"]:
                        result["error"] = failure_message
                    if output_file is not None and output_file.exists():
                        try:
                            output_file.unlink()
                        except Exception as exc:
                            logger.warning("删除无效解密输出失败: %s, 错误: %s", output_file, exc)

            if normalized_success and output_file is not None:
                # Never let an old output WAL override a freshly decrypted main file.
                if any(Path(str(output_path) + suffix).exists() for suffix in ("-wal", "-shm", "-journal")):
                    raise ValueError("输出数据库正在使用或遗留日志文件，请关闭读取连接后重试")
                os.replace(output_file, output_path)
            # Detailed paths, page samples and original errors belong to the local result only.
            payload = {field: result[field] for field in (
                "success", "diagnostic_status", "key_authenticated", "copied_as_sqlite",
                "input_size", "output_size", "expected_output_size", "total_pages", "successful_pages",
                "failed_pages", "hmac_warning_pages", "source_changed_during_read", "read_ms",
            )}
            log_fn = logger.info
            if (
                (not result["success"])
                or int(result["failed_pages"] or 0) > 0
                or int(result.get("hmac_warning_pages") or 0) > 0
                or str(result["diagnostic_status"] or "") != "ok"
            ):
                log_fn = logger.warning
            log_fn("[decrypt.diagnostic] %s", json.dumps(payload, ensure_ascii=False, sort_keys=True))
            self.last_result = result
            return bool(result["success"])

        logger.info("开始解密数据库")
        
        try:
            for suffix in ("", "-wal", "-shm", "-journal"):
                source_file = Path(str(db_path) + suffix)
                if source_file.resolve() == Path(output_path).resolve() or (
                    source_file.exists() and Path(output_path).exists()
                    and os.path.samefile(source_file, output_path)
                ):
                    raise ValueError("解密输出不能覆盖源数据库或其日志文件")
            source_snapshot_before = _safe_file_snapshot(db_path)
            result["source_snapshot_before"] = source_snapshot_before
            for snapshot in (source_snapshot_before, *source_snapshot_before["siblings"].values()):
                if snapshot.get("stat_error"):
                    raise OSError(f"源数据库快照状态读取失败: {snapshot['stat_error']}")
            logger.info(
                "[decrypt.pipeline] source_snapshot_before exists=%s size=%s",
                source_snapshot_before["exists"], source_snapshot_before.get("size"),
            )

            read_t0 = time.perf_counter()
            with open(db_path, 'rb') as f:
                encrypted_data = f.read()
            wal_path = Path(str(db_path) + "-wal")
            try:
                wal_data = wal_path.read_bytes()
            except FileNotFoundError:
                wal_data = b""
            journal_path = Path(str(db_path) + "-journal")
            try:
                with journal_path.open('rb') as journal:
                    if journal.read(8) == bytes.fromhex('d9d505f920a163d7'):
                        raise ValueError("源数据库存在待恢复的回滚日志，请先通过微信完成恢复")
            except FileNotFoundError:
                pass
            result["read_ms"] = round((time.perf_counter() - read_t0) * 1000.0, 1)

            source_snapshot_after = _safe_file_snapshot(db_path)
            result["source_snapshot_after"] = source_snapshot_after
            for snapshot in (source_snapshot_after, *source_snapshot_after["siblings"].values()):
                if snapshot.get("stat_error"):
                    raise OSError(f"源数据库快照状态读取失败: {snapshot['stat_error']}")
            before_size = int(source_snapshot_before.get("size") or 0)
            after_size = int(source_snapshot_after.get("size") or 0)
            before_mtime = int(source_snapshot_before.get("mtime_ns") or 0)
            after_mtime = int(source_snapshot_after.get("mtime_ns") or 0)
            source_changed = bool(
                before_size != after_size or before_mtime != after_mtime
                or source_snapshot_before.get("inode") != source_snapshot_after.get("inode")
                or any(source_snapshot_before.get("siblings", {}).get(suffix) !=
                       source_snapshot_after.get("siblings", {}).get(suffix)
                       for suffix in ("-wal", "-journal"))
            )
            result["source_changed_during_read"] = source_changed
            logger.info(
                "[decrypt.pipeline] source_snapshot_after size=%s read_ms=%s source_changed=%s",
                source_snapshot_after.get("size"), result["read_ms"], source_changed,
            )
            if source_changed:
                logger.warning(
                    "[decrypt.pipeline] source_changed_during_read db=%s before_size=%s after_size=%s before_mtime_ns=%s after_mtime_ns=%s",
                    result["db_name"],
                    before_size,
                    after_size,
                    before_mtime,
                    after_mtime,
                )

            if source_changed:
                return _finalize(False, "源数据库或 WAL 在读取期间发生变化，请退出微信后重试")
            if len(encrypted_data) != before_size or len(wal_data) != source_snapshot_before["siblings"]["-wal"].get("size", 0):
                raise OSError("源数据库或 WAL 读取不完整，请重新获取稳定的数据库副本")

            logger.info(f"读取文件大小: {len(encrypted_data)} bytes")
            result["input_size"] = int(len(encrypted_data))
            result["input_layout"] = {
                "page_size": PAGE_SIZE,
                "reserve_size": RESERVE_SIZE,
                "iv_size": IV_SIZE,
                "hmac_size": HMAC_SIZE,
                "input_size": int(len(encrypted_data)),
                "input_size_mod_page": int(len(encrypted_data) % PAGE_SIZE),
                "total_pages_floor": int(len(encrypted_data) // PAGE_SIZE),
                "total_pages_ceil": int((len(encrypted_data) + PAGE_SIZE - 1) // PAGE_SIZE),
                "starts_with_sqlite_header": bool(encrypted_data.startswith(SQLITE_HEADER)),
                "first16_hex": encrypted_data[:16].hex(),
            }
            logger.info(
                "[decrypt.pipeline] input_layout %s",
                json.dumps(
                    {
                        "db_name": result["db_name"],
                        "input_layout": result["input_layout"],
                    },
                    ensure_ascii=False,
                    sort_keys=True,
                ),
            )

            # 检查是否已经是解密的数据库
            if encrypted_data.startswith(SQLITE_HEADER):
                logger.info("文件已是SQLite格式，直接复制")
                plain_page_size = int.from_bytes(encrypted_data[16:18], 'big')
                if plain_page_size == 1:
                    plain_page_size = 65536
                if plain_page_size < 512 or plain_page_size > 65536 or plain_page_size & (plain_page_size - 1):
                    raise ValueError("SQLite 页大小无效")
                encrypted_data, result["wal"] = merge_wal_snapshot(encrypted_data, wal_data, plain_page_size)
                if result["wal"]["committed_frames"]:
                    merged = bytearray(encrypted_data)
                    merged[28:32] = result["wal"]["database_pages"].to_bytes(4, "big")
                    encrypted_data = bytes(merged)
                _write_output(encrypted_data)
                result["copied_as_sqlite"] = True
                return _finalize(True)

            if len(encrypted_data) < PAGE_SIZE or len(encrypted_data) % PAGE_SIZE:
                raise ValueError("加密数据库页不完整，文件大小必须是 4096 字节的整数倍")
            
            page1 = encrypted_data[:PAGE_SIZE]
            resolved_key_material = _resolve_page1_key_material(self.key_bytes, page1)
            if resolved_key_material is None:
                _append_failed_page(1, "hmac")
                result["total_pages"] = int(len(encrypted_data) // PAGE_SIZE)
                result["failed_pages"] = 1
                logger.warning("Page 1 HMAC verification failed; key does not match database")
                return _finalize(False, "key_mismatch")

            enc_key, mac_key, key_mode = resolved_key_material
            result["key_mode"] = key_mode
            result["key_authenticated"] = True
            logger.info("[decrypt.pipeline] key_material_resolved verification=passed mode=%s", key_mode)

            # Authenticate every source page before applying WAL frames; no damaged
            # source page is silently hidden by a later WAL replacement.
            result["total_pages"] = len(encrypted_data) // PAGE_SIZE
            for page_num in range(1, result["total_pages"] + 1):
                page = encrypted_data[(page_num - 1) * PAGE_SIZE:page_num * PAGE_SIZE]
                if not hmac.compare_digest(page[-HMAC_SIZE:], _compute_page_hmac(mac_key, page, page_num)):
                    result["failed_pages"] = 1
                    _append_failed_page(page_num, "hmac")
                    raise ValueError(f"数据库第 {page_num} 页 HMAC 校验失败")

            encrypted_data, result["wal"] = merge_wal_snapshot(
                encrypted_data, wal_data, PAGE_SIZE,
                verify_page=lambda page, pgno: hmac.compare_digest(
                    page[-HMAC_SIZE:], _compute_page_hmac(mac_key, page, pgno)),
            )
            decrypted_data = bytearray()
            total_pages = len(encrypted_data) // PAGE_SIZE
            result["total_pages"] = total_pages
            result["expected_output_size"] = len(encrypted_data)
            for page_num in range(1, total_pages + 1):
                page = encrypted_data[(page_num - 1) * PAGE_SIZE:page_num * PAGE_SIZE]
                try:
                    decrypted_data.extend(_decrypt_page(enc_key, page, page_num))
                except Exception as exc:
                    result["failed_pages"] = 1
                    _append_failed_page(page_num, "aes", str(exc))
                    raise ValueError(f"数据库第 {page_num} 页 AES 解密失败: {exc}") from exc
                result["successful_pages"] += 1
                if total_pages >= 100000 and page_num % 50000 == 0:
                    logger.info("[decrypt.pipeline] page_loop_progress db=%s page=%s/%s",
                                result["db_name"], page_num, total_pages)

            # WAL commit size is authoritative even if page 1 was not in the WAL.
            if result["wal"]["committed_frames"]:
                decrypted_data[28:32] = result["wal"]["database_pages"].to_bytes(4, "big")
            # 写入待校验的临时文件，验证成功后原子替换输出。
            _write_output(decrypted_data)

            logger.info(f"解密文件大小: {len(decrypted_data)} bytes")
            if len(decrypted_data) != result["expected_output_size"]:
                raise ValueError("解密输出大小与完整数据库页数不匹配")
            # Bind the worker's receipt to the authenticated base page, not a WAL replacement or a later read.
            tag = hmac.digest(self.key_bytes, page1, "sha256")
            if not _finalize(True):
                return False
            self.authenticated_header_tag = tag
            return True

        except Exception as e:
            logger.exception("解密失败: %s, 错误: %s", db_path, e)
            return _finalize(False, str(e))
        finally:
            if working_output is not None:
                for suffix in ("", "-wal", "-shm", "-journal"):
                    try:
                        Path(str(working_output) + suffix).unlink(missing_ok=True)
                    except OSError as exc:
                        logger.warning("清理解密临时文件失败: %s", exc)

def decrypt_wechat_databases(db_storage_path: str = None, key: str = None) -> dict:
    """
    微信数据库解密API函数

    参数:
        db_storage_path: 数据库存储路径，如 ......\\{微信id}\\db_storage
                        如果为None，将自动搜索数据库文件
        key: 解密密钥（必需参数），64位十六进制字符串

    返回值:
        dict: 解密结果统计信息
        {
            "status": "success" | "error",
            "message": "描述信息",
            "total_databases": 总数据库数量,
            "successful_count": 成功解密数量,
            "failed_count": 失败数量,
            "output_directory": "输出目录路径",
            "processed_files": ["解密成功的文件列表"],
            "failed_files": ["解密失败的文件列表"]
        }
    """
    from .logging_config import get_logger

    # 获取日志器
    logger = get_logger(__name__)

    # 验证密钥是否提供
    if not key:
        return {
            "status": "error",
            "message": "解密密钥是必需的参数",
            "total_databases": 0,
            "successful_count": 0,
            "failed_count": 0,
            "output_directory": "",
            "processed_files": [],
            "failed_files": []
        }

    decrypt_key = key

    logger.info("=" * 60)
    logger.info("微信4.x数据库解密工具 - API模式")
    logger.info("=" * 60)

    # 创建基础输出目录
    base_output_dir = get_output_databases_dir()
    base_output_dir.mkdir(parents=True, exist_ok=True)
    logger.info(f"基础输出目录: {base_output_dir.absolute()}")

    # 查找数据库文件并按账号组织
    account_databases = {}  # {account_name: [db_info, ...]}
    account_sources = {}
    detected_accounts = []

    if db_storage_path:
        scan_result = scan_account_databases_from_path(db_storage_path)
        detected_accounts = scan_result.get("detected_accounts", [])
        if scan_result["status"] == "error":
            return {
                "status": "error",
                "message": scan_result["message"],
                "total_databases": 0,
                "successful_count": 0,
                "failed_count": 0,
                "output_directory": str(base_output_dir.absolute()),
                "processed_files": [],
                "failed_files": [],
                "detected_accounts": scan_result.get("detected_accounts", []),
            }
        account_databases = scan_result.get("account_databases", {})
        account_sources = scan_result.get("account_sources", {})
        for account_name, databases in account_databases.items():
            logger.info(f"在指定路径找到账号 {account_name} 的 {len(databases)} 个数据库文件")
    else:
        # 不再支持自动检测，要求用户提供具体的db_storage_path
        return {
            "status": "error",
            "message": "请提供具体的db_storage_path参数。由于一个密钥只能对应一个账户，不支持自动检测多账户。",
            "total_databases": 0,
            "successful_count": 0,
            "failed_count": 0,
            "output_directory": str(base_output_dir.absolute()),
            "processed_files": [],
            "failed_files": []
        }

    if not account_databases:
        return {
            "status": "error",
            "message": "未找到微信数据库文件！请确保微信已安装并有数据，或提供正确的db_storage路径",
            "total_databases": 0,
            "successful_count": 0,
            "failed_count": 0,
            "output_directory": str(base_output_dir.absolute()),
            "processed_files": [],
            "failed_files": []
        }

    # 计算总数据库数量
    total_databases = sum(len(dbs) for dbs in account_databases.values())

    # 创建解密器
    try:
        decryptor = WeChatDatabaseDecryptor(decrypt_key)
        logger.info("解密器初始化成功")
    except ValueError as e:
        return {
            "status": "error",
            "message": f"密钥错误: {e}",
            "total_databases": total_databases,
            "successful_count": 0,
            "failed_count": 0,
            "output_directory": str(base_output_dir.absolute()),
            "processed_files": [],
            "failed_files": []
        }

    # 按账号批量解密
    success_count = 0
    processed_files = []
    failed_files = []
    account_results = {}
    diagnostic_warning_count = 0

    for account_name, databases in account_databases.items():
        logger.info(f"开始解密账号 {account_name} 的 {len(databases)} 个数据库")

        # 为每个账号创建专门的输出目录
        account_output_dir = base_output_dir / account_name
        from .snapshot_registry import legacy_database_write
        with legacy_database_write(account_output_dir):
            account_output_dir.mkdir(parents=True, exist_ok=True)
            logger.info(f"账号 {account_name} 输出目录: {account_output_dir}")

            try:
                source_info = account_sources.get(account_name, {})
                source_db_storage_path = str(source_info.get("db_storage_path") or db_storage_path or "")
                wxid_dir = str(source_info.get("wxid_dir") or "")
                (account_output_dir / "_source.json").write_text(
                    json.dumps(
                        {
                            "db_storage_path": source_db_storage_path,
                            "wxid_dir": wxid_dir,
                        },
                        ensure_ascii=False,
                        indent=2,
                    ),
                    encoding="utf-8",
                )
            except OSError as exc:
                logger.warning("Failed to write _source.json for account=%s: %s", account_name, exc)

            account_success = 0
            account_processed = []
            account_failed = []
            account_db_diagnostics = {}
            account_diagnostic_warning_count = 0

            for db_info in databases:
                db_path = db_info['path']
                db_name = db_info['name']

                # 生成输出文件名（保持原始文件名，不添加前缀）
                output_path = account_output_dir / db_name

                # 解密数据库
                logger.info(f"解密 {account_name}/{db_name}")
                ok = decryptor.decrypt_database(db_path, str(output_path))
                db_diagnostic = dict(getattr(decryptor, "last_result", {}) or {})
                if not db_diagnostic:
                    db_diagnostic = {
                        "db_path": str(db_path),
                        "db_name": str(db_name),
                        "output_path": str(output_path),
                        "success": bool(ok),
                    }
                db_diagnostic["account"] = str(account_name)
                account_db_diagnostics[db_name] = db_diagnostic

                if (
                    (not bool(db_diagnostic.get("success", ok)))
                    or int(db_diagnostic.get("failed_pages") or 0) > 0
                    or int(db_diagnostic.get("hmac_warning_pages") or 0) > 0
                    or str(db_diagnostic.get("diagnostic_status") or "") != "ok"
                ):
                    account_diagnostic_warning_count += 1

                if ok:
                    account_success += 1
                    success_count += 1
                    account_processed.append(str(output_path))
                    processed_files.append(str(output_path))
                    logger.info(f"解密成功: {account_name}/{db_name}")
                else:
                    account_failed.append(db_path)
                    failed_files.append(db_path)
                    logger.error(f"解密失败: {account_name}/{db_name}")

            # 记录账号解密结果
            account_results[account_name] = {
                "total": len(databases),
                "success": account_success,
                "failed": len(databases) - account_success,
                "output_dir": str(account_output_dir),
                "source_db_storage_path": str(source_db_storage_path),
                "source_wxid_dir": str(wxid_dir),
                "processed_files": account_processed,
                "failed_files": account_failed,
                "db_diagnostics": account_db_diagnostics,
                "diagnostic_warning_count": int(account_diagnostic_warning_count),
            }
            diagnostic_warning_count += int(account_diagnostic_warning_count)

            # 构建“会话最后一条消息”缓存表：把耗时挪到解密阶段，后续会话列表直接查表
            if os.environ.get("WECHAT_TOOL_BUILD_SESSION_LAST_MESSAGE", "1") != "0":
                try:
                    from .session_last_message import build_session_last_message_table

                    account_results[account_name]["session_last_message"] = build_session_last_message_table(
                        account_output_dir,
                        rebuild=True,
                        include_hidden=True,
                        include_official=True,
                    )
                except Exception as e:
                    logger.warning(f"构建会话最后一条消息缓存表失败: {account_name}: {e}")
                    account_results[account_name]["session_last_message"] = {
                        "status": "error",
                        "message": str(e),
                    }

            logger.info(f"账号 {account_name} 解密完成: 成功 {account_success}/{len(databases)}")

    # 返回结果
    result = {
        "status": "success" if success_count > 0 else "error",
        "message": build_decrypt_summary_message(
            success_count=success_count,
            total_databases=total_databases,
            diagnostic_warning_count=diagnostic_warning_count,
        ),
        "total_databases": total_databases,
        "successful_count": success_count,
        "failed_count": total_databases - success_count,
        "output_directory": str(base_output_dir.absolute()),
        "processed_files": processed_files,
        "failed_files": failed_files,
        "account_results": account_results,  # 新增：按账号的详细结果
        "detected_accounts": detected_accounts,
        "diagnostic_warning_count": int(diagnostic_warning_count),
    }

    logger.info("=" * 60)
    logger.info("解密任务完成!")
    logger.info(f"成功: {success_count}/{total_databases}")
    logger.info(f"失败: {total_databases - success_count}/{total_databases}")
    logger.info(f"输出目录: {base_output_dir.absolute()}")
    logger.info("=" * 60)

    return result


def main():
    """主函数 - 保持向后兼容"""
    result = decrypt_wechat_databases()
    if result["status"] == "error":
        print(f"错误: {result['message']}")
    else:
        print(f"解密完成: {result['message']}")
        print(f"输出目录: {result['output_directory']}")

if __name__ == "__main__":
    main()
