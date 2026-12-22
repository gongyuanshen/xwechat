#!/usr/bin/env python3
"""Offline PE structural ABI check and read-only live dry-probe CLI.

Usage:
    # Offline disk-only PE structural ABI verification (ZERO process injection):
    python tools/native_abi_probe.py --dll D:\\Weixin\\4.1.15.13\\Weixin.dll --offline

    # Read-only live probe against running WeChat (ZERO messages sent / ZERO friends accepted):
    python tools/native_abi_probe.py --account <account> --dry-probe
"""
from __future__ import annotations

import argparse
import ctypes
import json
import os
from pathlib import Path
import sys
import time
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[1]
_SRC_DIR = _REPO_ROOT / "src"
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

from wechat_decrypt_tool.native_send.abi_catalog import (  # noqa: E402
    AGENT_LOAD_ORDER,
    NativeAbiCatalog,
    build_runtime_inputs,
    derive_capabilities,
    get_abi_catalog,
    render_template,
)
from wechat_decrypt_tool.native_send.abi_resolver import (  # noqa: E402
    extract_receipt_context_layout,
    parse_pe_image,
    read_verified_pe_image,
    resolve_abi,
)
from wechat_decrypt_tool.native_send.errors import WeChatBridgeError  # noqa: E402
from wechat_decrypt_tool.native_send.models import is_valid_wechat4_version  # noqa: E402


class _VsFixedFileInfo(ctypes.Structure):
    _fields_ = [
        ("dwSignature", ctypes.c_uint32),
        ("dwStrucVersion", ctypes.c_uint32),
        ("dwFileVersionMS", ctypes.c_uint32),
        ("dwFileVersionLS", ctypes.c_uint32),
    ]


def read_pe_file_version(dll_path: str) -> str | None:
    """Read Windows VS_FIXEDFILEINFO FileVersion from an on-disk PE binary."""
    if os.name != "nt":
        return None
    try:
        version_dll = ctypes.WinDLL("version", use_last_error=True)
        size = int(version_dll.GetFileVersionInfoSizeW(dll_path, None))
        if size <= 0:
            return None
        buf = ctypes.create_string_buffer(size)
        if not version_dll.GetFileVersionInfoW(dll_path, 0, size, buf):
            return None
        ptr = ctypes.c_void_p()
        length = ctypes.c_uint(0)
        if not version_dll.VerQueryValueW(buf, "\\", ctypes.byref(ptr), ctypes.byref(length)):
            return None
        if not ptr.value or length.value < ctypes.sizeof(_VsFixedFileInfo):
            return None
        info = _VsFixedFileInfo.from_address(ptr.value)
        if info.dwSignature != 0xFEEF04BD:
            return None
        return (
            f"{(info.dwFileVersionMS >> 16) & 0xFFFF}."
            f"{info.dwFileVersionMS & 0xFFFF}."
            f"{(info.dwFileVersionLS >> 16) & 0xFFFF}."
            f"{info.dwFileVersionLS & 0xFFFF}"
        )
    except Exception:
        return None


def run_offline_probe(
    dll_path: str,
    *,
    version_override: str | None = None,
    catalog: NativeAbiCatalog | None = None,
) -> tuple[int, dict[str, Any]]:
    """Run disk-only PE structural ABI verification and template compilation check.

    Never imports `frida`, never opens a process handle, and never installs hooks.
    """
    started = time.perf_counter()
    resolved_path = os.path.abspath(dll_path)
    abi_catalog = get_abi_catalog() if catalog is None else catalog

    manifest_verified = False
    try:
        catalog_doc, _, compiled_agents = abi_catalog.load_verified_assets()
        manifest_verified = True
    except WeChatBridgeError as exc:
        return 1, {
            "mode": "offline",
            "ok": False,
            "nativeExecuted": False,
            "manifestVerified": manifest_verified,
            "error": exc.to_dict(),
            "elapsedMs": round((time.perf_counter() - started) * 1000.0, 2),
        }

    require_weixin_name = os.path.basename(resolved_path).lower() == "weixin.dll"
    try:
        pe_bytes, sha256_hex = read_verified_pe_image(
            resolved_path,
            require_weixin_name=require_weixin_name,
        )
        image = parse_pe_image(pe_bytes, precomputed_sha256=sha256_hex)
        resolution = resolve_abi(image, catalog_doc["catalog"])
    except WeChatBridgeError as exc:
        return 1, {
            "mode": "offline",
            "ok": False,
            "nativeExecuted": False,
            "manifestVerified": True,
            "error": exc.to_dict(),
            "elapsedMs": round((time.perf_counter() - started) * 1000.0, 2),
        }

    detected_version = version_override or read_pe_file_version(resolved_path)
    identity_dict = {
        "sha256": image.identity.sha256,
        "size": image.identity.size,
        "timestamp": image.identity.timestamp,
        "sizeOfImage": image.identity.size_of_image,
        "arch": image.identity.arch,
    }

    if not resolution.ok:
        return 1, {
            "mode": "offline",
            "ok": False,
            "reason": resolution.reason,
            "nativeExecuted": False,
            "manifestVerified": True,
            "version": detected_version,
            "identity": identity_dict,
            "elapsedMs": round((time.perf_counter() - started) * 1000.0, 2),
        }

    receipt_ctx = extract_receipt_context_layout(resolution.layout)
    payload: dict[str, Any] = {
        "mode": "offline",
        "ok": True,
        "nativeExecuted": False,
        "manifestVerified": True,
        "version": detected_version,
        "identity": identity_dict,
        "recipeId": resolution.recipe_id,
        "anchorCount": len(resolution.anchors),
        "anchors": dict(resolution.anchors),
        "receiptContext": {
            "handlerJobPairFrameOffset": receipt_ctx.handler_job_pair_frame_offset,
            "outputKind": receipt_ctx.output_kind,
            "outputRegister": receipt_ctx.output_register,
            "outputOffset": receipt_ctx.output_offset,
        },
        "templatesRendered": False,
        "renderedAgentCount": 0,
    }

    render_version = detected_version if is_valid_wechat4_version(detected_version) else None
    if render_version is not None:
        try:
            inputs = build_runtime_inputs(
                image,
                catalog_doc["catalog"],
                resolution,
                render_version,
                catalog_doc["reference"],
            )
            rendered_count = 0
            for name in AGENT_LOAD_ORDER:
                render_template(compiled_agents[name], inputs)
                rendered_count += 1
            capabilities = derive_capabilities(resolution.anchors, inputs.message_layout)
            payload["templatesRendered"] = True
            payload["renderedAgentCount"] = rendered_count
            payload["agentLoadOrder"] = list(AGENT_LOAD_ORDER)
            payload["messageLayout"] = dict(inputs.message_layout)
            payload["capabilities"] = capabilities.to_dict()
        except WeChatBridgeError as exc:
            payload["ok"] = False
            payload["error"] = exc.to_dict()
            payload["elapsedMs"] = round((time.perf_counter() - started) * 1000.0, 2)
            return 1, payload

    payload["elapsedMs"] = round((time.perf_counter() - started) * 1000.0, 2)
    return 0, payload


def run_dry_probe(
    account: str,
    *,
    db_storage_path: str | None = None,
    include_friend: bool = True,
    driver: Any | None = None,
) -> tuple[int, dict[str, Any]]:
    """Run read-only live `dryProbe` + optional `friendDry` against running WeChat.

    Strictly read-only: ZERO messages sent, ZERO friends accepted, and strictly
    sanitized output (no raw wxids, file paths, pointers, or stack traces).
    """
    started = time.perf_counter()
    resolved_db_storage = (db_storage_path or "").strip()
    resolved_account = account.strip()

    if not resolved_db_storage:
        from wechat_decrypt_tool.chat_accounts import resolve_chat_account_context

        try:
            ctx = resolve_chat_account_context(resolved_account)
        except Exception as exc:
            return 1, {
                "mode": "dry-probe",
                "ok": False,
                "sent": False,
                "friendAccepted": False,
                "error": {
                    "code": "WECHAT_NATIVE_IDENTITY_FAILED",
                    "detail": getattr(exc, "detail", "无法解析所选账号的本地数据目录配置"),
                },
                "elapsedMs": round((time.perf_counter() - started) * 1000.0, 2),
            }
        resolved_account = ctx.name
        resolved_db_storage = ctx.db_storage_path
        if not resolved_db_storage:
            return 1, {
                "mode": "dry-probe",
                "ok": False,
                "sent": False,
                "friendAccepted": False,
                "error": {
                    "code": "WECHAT_NATIVE_IDENTITY_FAILED",
                    "detail": "账号缺少已绑定的 db_storage_path 配置，无法执行句柄身份验证",
                },
                "elapsedMs": round((time.perf_counter() - started) * 1000.0, 2),
            }

    from wechat_decrypt_tool.account_identity import canonical_account_name

    expected_native_account = canonical_account_name(resolved_account) or resolved_account

    if driver is None:
        from wechat_decrypt_tool.native_send.driver import get_native_driver

        driver = get_native_driver()

    try:
        inspect_result = driver.inspect(
            account_id=resolved_account,
            expected_db_storage_path=resolved_db_storage,
            expected_native_account_id=expected_native_account,
            include_friend=include_friend,
        )
        binding = inspect_result.binding
        account_matched = bool(
            binding.native_account_id
            and binding.native_account_id == expected_native_account
        )
        payload: dict[str, Any] = {
            "mode": "dry-probe",
            "ok": account_matched,
            "sent": False,
            "friendAccepted": False,
            "pid": binding.pid,
            "windowClass": binding.identity.window_class,
            "wechatVersion": binding.wechat_version,
            "moduleSha256": binding.module_sha256,
            "abiRecipeId": inspect_result.abi_recipe_id,
            "accountMatched": account_matched,
            "capabilities": binding.capabilities.to_dict(),
            "friendReady": bool(inspect_result.friend_ready),
            "friendDetail": inspect_result.friend_detail,
            "driverDurationMs": round(float(inspect_result.duration_ms), 2),
            "elapsedMs": round((time.perf_counter() - started) * 1000.0, 2),
        }
        return (0 if account_matched else 1), payload
    except WeChatBridgeError as exc:
        return 1, {
            "mode": "dry-probe",
            "ok": False,
            "sent": False,
            "friendAccepted": False,
            "error": exc.to_dict(),
            "elapsedMs": round((time.perf_counter() - started) * 1000.0, 2),
        }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="xwechat Weixin.dll structural ABI offline verifier and read-only live dry-probe",
    )
    mode_group = parser.add_mutually_exclusive_group(required=True)
    mode_group.add_argument(
        "--offline",
        action="store_true",
        help="Disk-only PE structural ABI verification against --dll (zero process attachment)",
    )
    mode_group.add_argument(
        "--dry-probe",
        action="store_true",
        help="Read-only live dryProbe + friendDry verification against running WeChat (zero sends)",
    )
    parser.add_argument(
        "--dll",
        type=str,
        default=None,
        help="Absolute path to Weixin.dll (required with --offline)",
    )
    parser.add_argument(
        "--version",
        type=str,
        default=None,
        help="Optional 4.x.y.z version override for offline template rendering verification",
    )
    parser.add_argument(
        "--account",
        type=str,
        default=None,
        help="Configured xwechat account ID (required with --dry-probe)",
    )
    parser.add_argument(
        "--db-storage",
        type=str,
        default=None,
        help="Optional explicit db_storage directory path for --dry-probe",
    )
    parser.add_argument(
        "--skip-friend",
        action="store_true",
        help="Skip read-only friendDry check during --dry-probe",
    )
    parser.add_argument(
        "--compact",
        action="store_true",
        help="Emit single-line compact JSON output",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.offline:
        if not args.dll:
            parser.error("--offline requires --dll <path>")
        exit_code, result = run_offline_probe(
            args.dll,
            version_override=args.version,
        )
    else:
        if not args.account:
            parser.error("--dry-probe requires --account <account>")
        exit_code, result = run_dry_probe(
            args.account,
            db_storage_path=args.db_storage,
            include_friend=not args.skip_friend,
        )

    indent = None if args.compact else 2
    print(json.dumps(result, ensure_ascii=False, indent=indent))
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
