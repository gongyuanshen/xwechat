"""ABI catalog loader, manifest SHA-256 verifier, and Frida JS template compiler.

Enforces fail-closed SHA-256 manifest verification before loading `wechat4_catalog.json`
or any of the 8 in-process Frida JS agent scripts. Compiles reference-literal JS
templates into relocation tokens (`number`, `string`, `message-layout`,
`receipt-frame`, `receipt-output`) with exact parity to WeFlow's `abi-bridge.cjs`,
and caches compiled driver bundles in a bounded LRU cache (max 16 entries keyed
by `(version, file_sha256)`).
"""
from __future__ import annotations

from collections import OrderedDict
import copy
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import threading
from typing import Any

from .abi_resolver import (
    ParsedPeImage,
    extract_receipt_context_layout,
    parse_pe_image,
    read_verified_pe_image,
    resolve_abi_strict,
)
from .errors import (
    NativeAbiUnverifiedError,
    NativeManifestError,
)
from .models import (
    AbiResolutionResult,
    CompiledAgentBundle,
    NativeCapabilities,
    ReceiptContextLayout,
    is_valid_sha256,
    is_valid_wechat4_version,
)

MANIFEST_SCHEMA = "xwechat-native-send-manifest-v1"
CATALOG_SCHEMA = "wechat4-abi-catalog-v1"
CATALOG_REL_PATH = "profiles/wechat4_catalog.json"
MANIFEST_REL_PATH = "profiles/manifest.json"
MAX_RENDERED_SOURCE_BYTES = 2 * 1024 * 1024
DEFAULT_MAX_CACHE_ENTRIES = 16
MAX_U32 = 0xFFFF_FFFF
_FILE_ATTRIBUTE_REPARSE_POINT = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)

AGENT_LOAD_ORDER: tuple[str, ...] = (
    "runtime_agent.js",
    "native_account.js",
    "native_receipt.js",
    "native_message.js",
    "native_dispatch.js",
    "native_runtime.js",
    "native_friend.js",
    "native_friend_runtime.js",
)

AGENT_REL_PATHS: tuple[str, ...] = tuple(f"agents/{name}" for name in AGENT_LOAD_ORDER)

DEFAULT_MESSAGE_LAYOUT: dict[str, int] = {
    "messageControlSize": 1960,
    "quoteModelOffset": 584,
    "quotePresentOffset": 1672,
    "partialStartOffset": 1680,
    "partialEndOffset": 1712,
    "partialRangeOffset": 1744,
    "partialDigestOffset": 1752,
    "textOffset": 1880,
    "mentionsOffset": 1912,
    "quoteModelCoreOffset": 704,
    "quoteModelControlOffset": 712,
    "quoteCoreSize": 744,
    "quoteCoreControlSize": 760,
    "quoteCoreLocalIdOffset": 324,
    "quoteCoreServerIdOffset": 328,
    "quoteCoreCreateTimeOffset": 356,
    "quoteCoreLocalStateOffset": 360,
    "quoteCoreTextOffset": 384,
    "quoteCoreKeyOffset": 712,
}

DEFAULT_REQUIRED_TOKENS_BY_AGENT: dict[str, tuple[str, ...]] = {
    "runtime_agent.js": ("string", "number", "receipt-frame"),
    "native_receipt.js": ("string", "number", "receipt-frame", "message-layout", "receipt-output"),
    "native_message.js": ("string", "number", "message-layout"),
    "native_friend.js": ("string", "number"),
}

_SAFE_REL_PATH_RE = re.compile(r"^[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*$")


def _is_int_in_range(value: Any, minimum: int, maximum: int) -> bool:
    return type(value) is int and minimum <= value <= maximum


def _is_reparse_point(st: os.stat_result) -> bool:
    attrs = getattr(st, "st_file_attributes", 0)
    return bool(attrs & _FILE_ATTRIBUTE_REPARSE_POINT)


def _default_base_dir() -> Path:
    return Path(__file__).resolve().parent


def _validate_rel_path(rel_path: Any) -> str:
    if not isinstance(rel_path, str) or not _SAFE_REL_PATH_RE.fullmatch(rel_path):
        raise NativeManifestError(
            "清单文件路径格式非法",
            stage="abi.manifest",
            native_code="MANIFEST_PATH_INVALID",
        )
    parts = rel_path.split("/")
    if any(part in {".", ".."} for part in parts):
        raise NativeManifestError(
            "清单文件包含不允许的相对路径段",
            stage="abi.manifest",
            native_code="MANIFEST_PATH_INVALID",
        )
    return rel_path


def _read_regular_file_inside(base_dir: Path, rel_path: str) -> bytes:
    """Read a regular non-symlink file strictly contained inside `base_dir`."""
    safe_rel = _validate_rel_path(rel_path)
    base_real = Path(os.path.realpath(str(base_dir)))
    target = base_dir.joinpath(*safe_rel.split("/"))
    try:
        st = os.lstat(str(target))
    except OSError as exc:
        raise NativeManifestError(
            "清单引用的原生资源文件不存在或无法读取",
            stage="abi.manifest",
            native_code="MANIFEST_FILE_MISSING",
        ) from exc

    if not stat.S_ISREG(st.st_mode) or stat.S_ISLNK(st.st_mode) or _is_reparse_point(st):
        raise NativeManifestError(
            "清单引用的资源不是普通文件（拒绝符号链接）",
            stage="abi.manifest",
            native_code="MANIFEST_FILE_INVALID",
        )

    target_real = Path(os.path.realpath(str(target)))
    try:
        target_real.relative_to(base_real)
    except ValueError as exc:
        raise NativeManifestError(
            "清单文件路径越出包目录边界",
            stage="abi.manifest",
            native_code="MANIFEST_PATH_ESCAPE",
        ) from exc

    try:
        return target.read_bytes()
    except OSError as exc:
        raise NativeManifestError(
            "读取原生资源文件失败",
            stage="abi.manifest",
            native_code="MANIFEST_READ_FAILED",
        ) from exc


# ---------------------------------------------------------------------------
# Manifest Sealing & SHA-256 Verification
# ---------------------------------------------------------------------------
def seal_manifest(base_dir: Path | None = None) -> dict[str, Any]:
    """Compute SHA-256 digests of `wechat4_catalog.json` and all 8 JS agents and write `manifest.json`."""
    root = _default_base_dir() if base_dir is None else Path(base_dir)
    required_paths = [CATALOG_REL_PATH, *AGENT_REL_PATHS]
    entries: list[dict[str, Any]] = []
    for rel_path in required_paths:
        raw = _read_regular_file_inside(root, rel_path)
        entries.append(
            {
                "path": rel_path,
                "size": len(raw),
                "sha256": hashlib.sha256(raw).hexdigest(),
            }
        )

    manifest: dict[str, Any] = {
        "schema": MANIFEST_SCHEMA,
        "catalog": CATALOG_REL_PATH,
        "agents": list(AGENT_REL_PATHS),
        "files": entries,
    }
    manifest_path = root / "profiles" / "manifest.json"
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    encoded = json.dumps(manifest, ensure_ascii=False, indent=2) + "\n"
    manifest_path.write_text(encoded, encoding="utf-8", newline="\n")
    return manifest


def verify_manifest(base_dir: Path | None = None) -> tuple[dict[str, Any], dict[str, bytes]]:
    """Verify `profiles/manifest.json` and SHA-256 of catalog + all 8 agent scripts.

    Returns `(manifest_dict, verified_file_bytes)` where every byte buffer in
    `verified_file_bytes` has already passed size + SHA-256 verification.
    """
    root = _default_base_dir() if base_dir is None else Path(base_dir)
    manifest_raw = _read_regular_file_inside(root, MANIFEST_REL_PATH)
    try:
        manifest = json.loads(manifest_raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise NativeManifestError(
            "profiles/manifest.json 解析失败",
            stage="abi.manifest",
            native_code="MANIFEST_CORRUPT",
        ) from exc

    if (
        not isinstance(manifest, dict)
        or manifest.get("schema") != MANIFEST_SCHEMA
        or manifest.get("catalog") != CATALOG_REL_PATH
        or manifest.get("agents") != list(AGENT_REL_PATHS)
        or not isinstance(manifest.get("files"), list)
    ):
        raise NativeManifestError(
            "profiles/manifest.json 结构或版本不符合预期",
            stage="abi.manifest",
            native_code="MANIFEST_SCHEMA_INVALID",
        )

    expected_paths = {CATALOG_REL_PATH, *AGENT_REL_PATHS}
    seen_paths: set[str] = set()
    verified_bytes: dict[str, bytes] = {}

    for entry in manifest["files"]:
        if not isinstance(entry, dict):
            raise NativeManifestError(
                "manifest.json 文件条目格式错误",
                stage="abi.manifest",
                native_code="MANIFEST_ENTRY_INVALID",
            )
        rel_path = _validate_rel_path(entry.get("path"))
        expected_size = entry.get("size")
        expected_sha = entry.get("sha256")
        if (
            rel_path in seen_paths
            or not _is_int_in_range(expected_size, 1, 64 * 1024 * 1024)
            or not is_valid_sha256(expected_sha)
        ):
            raise NativeManifestError(
                "manifest.json 文件条目字段无效或重复",
                stage="abi.manifest",
                native_code="MANIFEST_ENTRY_INVALID",
            )
        seen_paths.add(rel_path)

        raw = _read_regular_file_inside(root, rel_path)
        actual_sha = hashlib.sha256(raw).hexdigest()
        if len(raw) != expected_size or actual_sha != expected_sha:
            raise NativeManifestError(
                "原生脚本或 ABI 目录 SHA-256 校验失败，已拒绝加载",
                stage="abi.manifest",
                native_code="MANIFEST_HASH_MISMATCH",
            )
        verified_bytes[rel_path] = raw

    if seen_paths != expected_paths:
        raise NativeManifestError(
            "manifest.json 缺少必需文件或包含未声明文件",
            stage="abi.manifest",
            native_code="MANIFEST_FILES_MISMATCH",
        )

    return manifest, verified_bytes


# ---------------------------------------------------------------------------
# Runtime Inputs (exact port of WeFlow abi-bridge.cjs `runtimeInputs`)
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class RuntimeTemplateInputs:
    profile: dict[str, Any]
    tables: dict[str, dict[str, Any]]
    account: dict[str, int]
    abi: dict[str, Any]
    numbers: dict[int, int]
    strings: dict[str, str]
    receipt_context: ReceiptContextLayout
    message_layout: dict[str, int]


def valid_message_layout(value: Any) -> dict[str, int]:
    if value is None:
        return dict(DEFAULT_MESSAGE_LAYOUT)
    if not isinstance(value, dict):
        raise NativeAbiUnverifiedError(
            "ABI 消息结构布局格式无效",
            stage="abi.inputs",
            native_code="ABI_MESSAGE_LAYOUT_INVALID",
        )
    merged = dict(DEFAULT_MESSAGE_LAYOUT)
    for key, field_val in value.items():
        if key not in DEFAULT_MESSAGE_LAYOUT or not _is_int_in_range(field_val, 1, 8192):
            raise NativeAbiUnverifiedError(
                "ABI 消息结构偏移字段无效",
                stage="abi.inputs",
                native_code="ABI_MESSAGE_LAYOUT_INVALID",
            )
        merged[key] = field_val
    return merged


def build_runtime_inputs(
    image_or_bytes: ParsedPeImage | bytes | bytearray | memoryview,
    catalog: dict[str, Any],
    resolved: AbiResolutionResult,
    version: str,
    reference: dict[str, Any],
) -> RuntimeTemplateInputs:
    """Build relocated profile, vtables, account RVAs, and template substitution maps."""
    if not is_valid_wechat4_version(version):
        raise NativeAbiUnverifiedError(
            "目标 Weixin.dll 版本号不符合 4.x 规范",
            stage="abi.inputs",
            native_code="ABI_VERSION_INVALID",
        )
    if not resolved.ok or resolved.recipe_id is None or resolved.identity is None:
        raise NativeAbiUnverifiedError(
            "ABI 解析结果未通过校验",
            stage="abi.inputs",
            native_code="ABI_UNRESOLVED",
        )

    image = (
        image_or_bytes
        if isinstance(image_or_bytes, ParsedPeImage)
        else parse_pe_image(image_or_bytes)
    )
    if image.identity != resolved.identity:
        raise NativeAbiUnverifiedError(
            "PE 镜像身份与 ABI 解析结果不一致",
            stage="abi.inputs",
            native_code="ABI_IMAGE_CHANGED",
        )

    recipe = next(
        (item for item in catalog.get("recipes", ()) if item.get("id") == resolved.recipe_id),
        None,
    )
    if recipe is None:
        raise NativeAbiUnverifiedError(
            "ABI 目录中未找到匹配的规则 ID",
            stage="abi.inputs",
            native_code="ABI_RECIPE_INVALID",
        )

    numbers: dict[int, int] = {}
    strings: dict[str, str] = {}

    def record_number(old_val: Any, new_val: Any) -> None:
        if not _is_int_in_range(old_val, 1, MAX_U32) or not _is_int_in_range(new_val, 1, MAX_U32):
            raise NativeAbiUnverifiedError(
                "ABI 数值重定位超出范围",
                stage="abi.inputs",
                native_code="ABI_RELOCATION_INVALID",
            )
        existing = numbers.get(old_val)
        if existing is not None and existing != new_val:
            raise NativeAbiUnverifiedError(
                "ABI 数值重定位映射冲突",
                stage="abi.inputs",
                native_code="ABI_RELOCATION_CONFLICT",
            )
        numbers[old_val] = new_val

    def record_string(old_val: Any, new_val: Any) -> None:
        if not isinstance(old_val, str) or not isinstance(new_val, str):
            raise NativeAbiUnverifiedError(
                "ABI 字符串指纹替换类型无效",
                stage="abi.inputs",
                native_code="ABI_FINGERPRINT_INVALID",
            )
        existing = strings.get(old_val)
        if existing is not None and existing != new_val:
            raise NativeAbiUnverifiedError(
                "ABI 字符串指纹映射冲突",
                stage="abi.inputs",
                native_code="ABI_FINGERPRINT_CONFLICT",
            )
        strings[old_val] = new_val

    ref_profile = reference["profile"]
    profile = copy.deepcopy(ref_profile)
    profile["id"] = f"weixin4-{image.identity.sha256}"
    profile["version"] = version
    profile["sha256"] = image.identity.sha256
    profile["timestamp"] = image.identity.timestamp
    profile["sizeOfImage"] = image.identity.size_of_image

    record_string(ref_profile["id"], profile["id"])
    record_string(ref_profile["version"], version)
    record_string(ref_profile["sha256"], profile["sha256"])
    record_number(ref_profile["timestamp"], profile["timestamp"])
    record_number(ref_profile["sizeOfImage"], profile["sizeOfImage"])

    for group, entries in (
        ("message", profile["expected"]),
        ("friend", profile["friend"]["functions"]),
        ("receipt", profile["receipt"]["hooks"]),
    ):
        for name, spec in list(entries.items()):
            anchor_key = f"{group}.{name}"
            rva = resolved.anchors.get(anchor_key)
            prefix_len = len(spec["prefixHex"]) // 2
            sec = image.section_at(rva, prefix_len) if type(rva) is int else None
            if sec is None or not sec.executable:
                raise NativeAbiUnverifiedError(
                    "目标函数锚点未落在可执行节区内",
                    stage="abi.inputs",
                    native_code="ABI_CODE_UNRESOLVED",
                )
            prefix_hex = image.read_bytes(rva, prefix_len).hex()
            record_number(spec["rva"], rva)
            record_string(spec["prefixHex"], prefix_hex)
            entries[name] = {"rva": rva, "prefixHex": prefix_hex}

    for group in ("friend", "receipt"):
        ref_layout = ref_profile[group]["layout"]
        res_layout = resolved.layout.get(group)
        if not isinstance(res_layout, dict):
            raise NativeAbiUnverifiedError(
                "ABI 解析布局缺少分组定义",
                stage="abi.inputs",
                native_code="ABI_OBJECT_LAYOUT_CHANGED",
            )
        for name, old_val in ref_layout.items():
            if name not in res_layout:
                raise NativeAbiUnverifiedError(
                    "ABI 解析布局缺少字段",
                    stage="abi.inputs",
                    native_code="ABI_OBJECT_LAYOUT_CHANGED",
                )
            new_val = res_layout[name]
            if type(old_val) is int and old_val >= 4096:
                record_number(old_val, new_val)
            elif name != "handlerJobPairFrameOffset" and old_val != new_val:
                raise NativeAbiUnverifiedError(
                    "ABI 结构体常量布局发生变化",
                    stage="abi.inputs",
                    native_code="ABI_OBJECT_LAYOUT_CHANGED",
                )
            profile[group]["layout"][name] = new_val

    tables: dict[str, dict[str, Any]] = {}
    for name, original in reference["tables"].items():
        anchor_old = recipe["anchors"].get(f"table.{name}")
        source_table = next(
            (t for t in recipe["tables"] if t["rva"] == anchor_old),
            None,
        )
        if source_table is None or len(source_table["slots"]) != len(original["slots"]):
            raise NativeAbiUnverifiedError(
                "ABI 虚表锚点未完整解析",
                stage="abi.inputs",
                native_code="ABI_TABLE_UNRESOLVED",
            )
        table_rva = resolved.anchors.get(f"table.{name}")
        relocated_slots = [resolved.relocations.get(old_slot) for old_slot in source_table["slots"]]
        if table_rva is None or any(slot is None for slot in relocated_slots):
            raise NativeAbiUnverifiedError(
                "ABI 虚表槽位未完整重定位",
                stage="abi.inputs",
                native_code="ABI_TABLE_UNRESOLVED",
            )
        record_number(original["rva"], table_rva)
        for old_slot, new_slot in zip(original["slots"], relocated_slots):
            record_number(old_slot, new_slot)
        tables[name] = {"rva": table_rva, "slots": relocated_slots}

    account: dict[str, int] = {
        key[len("account.") :]: val
        for key, val in resolved.anchors.items()
        if key.startswith("account.")
    }
    required_account_keys = ("globalRva", "appVtable", "contextVtable", "identityGetter", "appGetter")
    if any(k not in account for k in required_account_keys):
        raise NativeAbiUnverifiedError(
            "ABI 账号读取锚点不完整",
            stage="abi.inputs",
            native_code="ABI_ACCOUNT_UNRESOLVED",
        )
    profile["account"] = {
        "global": account["globalRva"],
        "app": account["appVtable"],
        "context": account["contextVtable"],
        "getter": account["identityGetter"],
        "appGetter": account["appGetter"],
    }

    receipt_context = extract_receipt_context_layout(resolved.layout)
    message_layout = valid_message_layout(resolved.layout.get("message"))
    abi_meta = {
        "kind": "structural-fingerprint",
        "recipeId": recipe["id"],
        "versionMatching": False,
    }
    return RuntimeTemplateInputs(
        profile=profile,
        tables=tables,
        account=account,
        abi=abi_meta,
        numbers=numbers,
        strings=strings,
        receipt_context=receipt_context,
        message_layout=message_layout,
    )


# ---------------------------------------------------------------------------
# Deterministic JavaScript Lexer & Template Compiler / Renderer
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class _JsToken:
    kind: str  # 'ident' | 'number' | 'string' | 'punct' | 'regex' | 'template'
    text: str
    start: int
    end: int
    value: Any = None
    is_bigint: bool = False


_REGEX_PRECEDING_KEYWORDS = frozenset(
    {
        "return",
        "case",
        "throw",
        "in",
        "instanceof",
        "typeof",
        "void",
        "delete",
        "new",
        "yield",
        "await",
        "of",
        "else",
        "do",
    }
)
_NO_REGEX_AFTER_PUNCT = frozenset({")", "]", "++", "--"})
_MULTI_PUNCTS = (
    ">>>=",
    "===",
    "!==",
    ">>>",
    "<<=",
    ">>=",
    "**=",
    "&&=",
    "||=",
    "??=",
    "...",
    "==",
    "!=",
    "<=",
    ">=",
    "&&",
    "||",
    "??",
    "++",
    "--",
    "=>",
    "?.",
    "**",
    "<<",
    ">>",
    "+=",
    "-=",
    "*=",
    "/=",
    "%=",
    "&=",
    "|=",
    "^=",
)
_SIMPLE_ESCAPES = {
    "n": "\n",
    "r": "\r",
    "t": "\t",
    "b": "\b",
    "f": "\f",
    "v": "\v",
    "0": "\0",
    "\\": "\\",
    "'": "'",
    '"': '"',
}


def _decode_js_string(raw_inner: str) -> str:
    if "\\" not in raw_inner:
        return raw_inner
    out: list[str] = []
    i = 0
    n = len(raw_inner)
    while i < n:
        ch = raw_inner[i]
        if ch != "\\":
            out.append(ch)
            i += 1
            continue
        i += 1
        if i >= n:
            break
        esc = raw_inner[i]
        if esc in _SIMPLE_ESCAPES:
            out.append(_SIMPLE_ESCAPES[esc])
            i += 1
        elif esc == "x" and i + 2 < n:
            out.append(chr(int(raw_inner[i + 1 : i + 3], 16)))
            i += 3
        elif esc == "u":
            if i + 1 < n and raw_inner[i + 1] == "{":
                close = raw_inner.find("}", i + 2)
                if close != -1:
                    out.append(chr(int(raw_inner[i + 2 : close], 16)))
                    i = close + 1
                    continue
            if i + 4 < n:
                out.append(chr(int(raw_inner[i + 1 : i + 5], 16)))
                i += 5
            else:
                out.append("u")
                i += 1
        elif esc == "\r":
            i += 2 if (i + 1 < n and raw_inner[i + 1] == "\n") else 1
        elif esc == "\n":
            i += 1
        else:
            out.append(esc)
            i += 1
    return "".join(out)


def _parse_js_int_literal(text: str) -> tuple[int | None, bool]:
    is_bigint = text.endswith("n")
    body = text[:-1] if is_bigint else text
    cleaned = body.replace("_", "")
    if "." in cleaned or ("e" in cleaned.lower() and not cleaned.lower().startswith("0x")):
        return None, is_bigint
    try:
        if cleaned.startswith(("0x", "0X")):
            return int(cleaned, 16), is_bigint
        if cleaned.startswith(("0b", "0B")):
            return int(cleaned, 2), is_bigint
        if cleaned.startswith(("0o", "0O")):
            return int(cleaned, 8), is_bigint
        return int(cleaned, 10), is_bigint
    except ValueError:
        return None, is_bigint


def _can_start_regex(prev: _JsToken | None) -> bool:
    if prev is None:
        return True
    if prev.kind == "punct":
        return prev.text not in _NO_REGEX_AFTER_PUNCT
    if prev.kind == "ident":
        return prev.text in _REGEX_PRECEDING_KEYWORDS
    return False


def _tokenize_js(source: str) -> list[_JsToken]:
    """Tokenize ES2022 JS source accurately enough for AST-equivalent template compilation."""
    tokens: list[_JsToken] = []
    n = len(source)
    i = 0
    while i < n:
        ch = source[i]
        # Whitespace
        if ch in " \t\r\n\f\v\ufeff":
            i += 1
            continue
        # Line comment
        if ch == "/" and i + 1 < n and source[i + 1] == "/":
            i += 2
            while i < n and source[i] not in "\r\n":
                i += 1
            continue
        # Block comment
        if ch == "/" and i + 1 < n and source[i + 1] == "*":
            end = source.find("*/", i + 2)
            if end == -1:
                raise NativeAbiUnverifiedError(
                    "JS 模板存在未闭合块注释",
                    stage="abi.compile_template",
                    native_code="ABI_TEMPLATE_SYNTAX_ERROR",
                )
            i = end + 2
            continue
        # Regex literal vs division operator
        if ch == "/" and _can_start_regex(tokens[-1] if tokens else None):
            start = i
            i += 1
            in_class = False
            while i < n:
                c = source[i]
                if c == "\\":
                    i += 2
                    continue
                if c == "[":
                    in_class = True
                elif c == "]":
                    in_class = False
                elif c == "/" and not in_class:
                    i += 1
                    break
                elif c in "\r\n":
                    raise NativeAbiUnverifiedError(
                        "JS 模板存在未闭合正则字面量",
                        stage="abi.compile_template",
                        native_code="ABI_TEMPLATE_SYNTAX_ERROR",
                    )
                i += 1
            while i < n and source[i].isalpha():
                i += 1
            tokens.append(_JsToken("regex", source[start:i], start, i))
            continue
        # Single / double quoted string literal
        if ch in ("'", '"'):
            quote = ch
            start = i
            i += 1
            while i < n:
                c = source[i]
                if c == "\\":
                    i += 2
                    continue
                if c == quote:
                    i += 1
                    break
                i += 1
            else:
                raise NativeAbiUnverifiedError(
                    "JS 模板存在未闭合字符串字面量",
                    stage="abi.compile_template",
                    native_code="ABI_TEMPLATE_SYNTAX_ERROR",
                )
            raw_text = source[start:i]
            decoded = _decode_js_string(raw_text[1:-1])
            tokens.append(_JsToken("string", raw_text, start, i, value=decoded))
            continue
        # Template literal (skip safely including nested `${...}`)
        if ch == "`":
            start = i
            i += 1
            expr_depth = 0
            while i < n:
                c = source[i]
                if c == "\\":
                    i += 2
                    continue
                if expr_depth == 0:
                    if c == "`":
                        i += 1
                        break
                    if c == "$" and i + 1 < n and source[i + 1] == "{":
                        expr_depth = 1
                        i += 2
                        continue
                else:
                    if c == "{":
                        expr_depth += 1
                    elif c == "}":
                        expr_depth -= 1
                i += 1
            else:
                raise NativeAbiUnverifiedError(
                    "JS 模板存在未闭合模板字符串",
                    stage="abi.compile_template",
                    native_code="ABI_TEMPLATE_SYNTAX_ERROR",
                )
            tokens.append(_JsToken("template", source[start:i], start, i))
            continue
        # Numeric / BigInt literal
        if ch.isdigit() or (ch == "." and i + 1 < n and source[i + 1].isdigit()):
            start = i
            if ch == "0" and i + 1 < n and source[i + 1] in "xXbBoO":
                i += 2
                while i < n and (source[i] in "0123456789abcdefABCDEF_"):
                    i += 1
                if i < n and source[i] == "n":
                    i += 1
            else:
                while i < n and (source[i].isdigit() or source[i] == "_"):
                    i += 1
                if i < n and source[i] == "." and (i + 1 >= n or source[i + 1] != "."):
                    i += 1
                    while i < n and (source[i].isdigit() or source[i] == "_"):
                        i += 1
                if i < n and source[i] in "eE":
                    i += 1
                    if i < n and source[i] in "+-":
                        i += 1
                    while i < n and (source[i].isdigit() or source[i] == "_"):
                        i += 1
                if i < n and source[i] == "n":
                    i += 1
            raw_num = source[start:i]
            parsed_int, is_bigint = _parse_js_int_literal(raw_num)
            tokens.append(_JsToken("number", raw_num, start, i, value=parsed_int, is_bigint=is_bigint))
            continue
        # Identifier
        if ch.isalpha() or ch in "_$":
            start = i
            i += 1
            while i < n and (source[i].isalnum() or source[i] in "_$"):
                i += 1
            tokens.append(_JsToken("ident", source[start:i], start, i))
            continue
        # Punctuator
        matched_punct = None
        for p in _MULTI_PUNCTS:
            if source.startswith(p, i):
                matched_punct = p
                break
        if matched_punct is not None:
            tokens.append(_JsToken("punct", matched_punct, i, i + len(matched_punct)))
            i += len(matched_punct)
            continue
        tokens.append(_JsToken("punct", ch, i, i + 1))
        i += 1
    return tokens


def _find_matching_delimiter(tokens: list[_JsToken], open_idx: int, open_ch: str, close_ch: str) -> int:
    depth = 0
    for idx in range(open_idx, len(tokens)):
        tok = tokens[idx]
        if tok.kind == "punct":
            if tok.text == open_ch:
                depth += 1
            elif tok.text == close_ch:
                depth -= 1
                if depth == 0:
                    return idx
    raise NativeAbiUnverifiedError(
        "JS 模板括号未闭合",
        stage="abi.compile_template",
        native_code="ABI_TEMPLATE_SYNTAX_ERROR",
    )


def _find_property_value_end(tokens: list[_JsToken], start_idx: int, limit_idx: int) -> int:
    """Find the inclusive end token index of an object property initializer."""
    paren = bracket = brace = 0
    for idx in range(start_idx, limit_idx):
        tok = tokens[idx]
        if tok.kind == "punct":
            if tok.text == "(":
                paren += 1
            elif tok.text == ")":
                paren -= 1
            elif tok.text == "[":
                bracket += 1
            elif tok.text == "]":
                bracket -= 1
            elif tok.text == "{":
                brace += 1
            elif tok.text == "}":
                if paren == 0 and bracket == 0 and brace == 0:
                    return idx - 1
                brace -= 1
            elif tok.text == "," and paren == 0 and bracket == 0 and brace == 0:
                return idx - 1
    return limit_idx - 1


def _extract_reference_keys(reference: dict[str, Any]) -> tuple[set[int], set[str]]:
    ref_profile = reference["profile"]
    number_keys: set[int] = {ref_profile["timestamp"], ref_profile["sizeOfImage"]}
    string_keys: set[str] = {ref_profile["id"], ref_profile["version"], ref_profile["sha256"]}
    for entries in (
        ref_profile["expected"],
        ref_profile["friend"]["functions"],
        ref_profile["receipt"]["hooks"],
    ):
        for spec in entries.values():
            number_keys.add(spec["rva"])
            string_keys.add(spec["prefixHex"])
    for group in ("friend", "receipt"):
        for val in ref_profile[group]["layout"].values():
            if type(val) is int and val >= 4096:
                number_keys.add(val)
    for table in reference["tables"].values():
        number_keys.add(table["rva"])
        for slot in table["slots"]:
            number_keys.add(slot)
    return number_keys, string_keys


def compile_template(source: str, reference: dict[str, Any]) -> list[str | dict[str, Any]]:
    """Compile a JS agent source containing reference literals into template chunks.

    Implements the exact 5 AST rules of WeFlow's `compileTemplate`:
    1. `const MESSAGE_LAYOUT = ... { <field>: <expr>, ... }` -> `message-layout`
    2. `business(<arg0>, this.context.r12, <arg2>)` -> `receipt-output`
    3. `handlerJobPairFrameOffset: <expr>` -> `receipt-frame`
    4. Numeric / BigInt literals in `number_keys` -> `number`
    5. String literals in `string_keys` -> `string`
    """
    number_keys, string_keys = _extract_reference_keys(reference)
    tokens = _tokenize_js(source)
    edits: list[tuple[int, int, dict[str, Any]]] = []
    consumed_token_indices: set[int] = set()

    # Pass 1: Structural context tokens (`MESSAGE_LAYOUT`, `handlerJobPairFrameOffset`, `business(..., this.context.r12, ...)`)
    i = 0
    total = len(tokens)
    while i < total:
        tok = tokens[i]

        # Rule 1: VariableDeclaration `MESSAGE_LAYOUT = ... { ... }`
        if (
            tok.kind == "ident"
            and tok.text == "MESSAGE_LAYOUT"
            and i > 0
            and tokens[i - 1].kind == "ident"
            and tokens[i - 1].text in ("const", "let", "var")
            and i + 1 < total
            and tokens[i + 1].kind == "punct"
            and tokens[i + 1].text == "="
        ):
            # Locate the object literal `{ ... }` inside the initializer (e.g. `Object.freeze({ ... })` or `{ ... }`)
            brace_open = None
            j = i + 2
            while j < total:
                if tokens[j].kind == "punct" and tokens[j].text == "{":
                    brace_open = j
                    break
                if tokens[j].kind == "punct" and tokens[j].text == ";":
                    break
                j += 1
            if brace_open is not None:
                brace_close = _find_matching_delimiter(tokens, brace_open, "{", "}")
                k = brace_open + 1
                while k < brace_close:
                    if (
                        tokens[k].kind == "ident"
                        and tokens[k].text in DEFAULT_MESSAGE_LAYOUT
                        and k + 2 <= brace_close
                        and tokens[k + 1].kind == "punct"
                        and tokens[k + 1].text == ":"
                        and tokens[k - 1].kind == "punct"
                        and tokens[k - 1].text in ("{", ",")
                    ):
                        val_start_idx = k + 2
                        val_end_idx = _find_property_value_end(tokens, val_start_idx, brace_close)
                        if val_end_idx >= val_start_idx:
                            edits.append(
                                (
                                    tokens[val_start_idx].start,
                                    tokens[val_end_idx].end,
                                    {"kind": "message-layout", "field": tokens[k].text},
                                )
                            )
                            for c_idx in range(val_start_idx, val_end_idx + 1):
                                consumed_token_indices.add(c_idx)
                            k = val_end_idx + 1
                            continue
                    k += 1
                i = brace_close + 1
                continue

        # Rule 2: PropertyAssignment `handlerJobPairFrameOffset: <expr>`
        if (
            tok.kind == "ident"
            and tok.text == "handlerJobPairFrameOffset"
            and i > 0
            and tokens[i - 1].kind == "punct"
            and tokens[i - 1].text in ("{", ",")
            and i + 2 < total
            and tokens[i + 1].kind == "punct"
            and tokens[i + 1].text == ":"
        ):
            val_start_idx = i + 2
            val_end_idx = _find_property_value_end(tokens, val_start_idx, total)
            if val_end_idx >= val_start_idx:
                edits.append(
                    (
                        tokens[val_start_idx].start,
                        tokens[val_end_idx].end,
                        {"kind": "receipt-frame"},
                    )
                )
                for c_idx in range(val_start_idx, val_end_idx + 1):
                    consumed_token_indices.add(c_idx)
                i = val_end_idx + 1
                continue

        # Rule 3: CallExpression `business(<arg0>, this.context.r12, <arg2>)`
        if (
            tok.kind == "ident"
            and tok.text == "business"
            and (i == 0 or not (tokens[i - 1].kind == "punct" and tokens[i - 1].text == "."))
            and (i == 0 or not (tokens[i - 1].kind == "ident" and tokens[i - 1].text == "function"))
            and i + 1 < total
            and tokens[i + 1].kind == "punct"
            and tokens[i + 1].text == "("
        ):
            close_paren = _find_matching_delimiter(tokens, i + 1, "(", ")")
            # Split top-level arguments inside `(...)`
            args_ranges: list[tuple[int, int]] = []
            arg_start = i + 2
            paren = bracket = brace = 0
            for k in range(i + 2, close_paren):
                t = tokens[k]
                if t.kind == "punct":
                    if t.text == "(":
                        paren += 1
                    elif t.text == ")":
                        paren -= 1
                    elif t.text == "[":
                        bracket += 1
                    elif t.text == "]":
                        bracket -= 1
                    elif t.text == "{":
                        brace += 1
                    elif t.text == "}":
                        brace -= 1
                    elif t.text == "," and paren == 0 and bracket == 0 and brace == 0:
                        args_ranges.append((arg_start, k - 1))
                        arg_start = k + 1
            if arg_start <= close_paren - 1:
                args_ranges.append((arg_start, close_paren - 1))

            if len(args_ranges) == 3:
                a1_start, a1_end = args_ranges[1]
                arg1_tokens = tokens[a1_start : a1_end + 1]
                if [t.text for t in arg1_tokens] == ["this", ".", "context", ".", "r12"]:
                    edits.append(
                        (
                            tokens[a1_start].start,
                            tokens[a1_end].end,
                            {"kind": "receipt-output"},
                        )
                    )
                    for c_idx in range(a1_start, a1_end + 1):
                        consumed_token_indices.add(c_idx)

        i += 1

    # Pass 2: Numeric / BigInt and String literal tokens not already captured
    for idx, tok in enumerate(tokens):
        if idx in consumed_token_indices:
            continue
        if tok.kind == "number" and tok.value is not None and tok.value in number_keys:
            edits.append(
                (
                    tok.start,
                    tok.end,
                    {"kind": "number", "value": tok.value, "bigint": tok.is_bigint},
                )
            )
        elif tok.kind == "string" and isinstance(tok.value, str) and tok.value in string_keys:
            edits.append(
                (
                    tok.start,
                    tok.end,
                    {"kind": "string", "value": tok.value},
                )
            )

    edits.sort(key=lambda item: item[0])
    chunks: list[str | dict[str, Any]] = []
    offset = 0
    for start, end, token_obj in edits:
        if start < offset:
            raise NativeAbiUnverifiedError(
                "JS 模板令牌区间存在重叠",
                stage="abi.compile_template",
                native_code="ABI_TEMPLATE_OVERLAP",
            )
        chunks.append(source[offset:start])
        chunks.append(token_obj)
        offset = end
    chunks.append(source[offset:])
    return chunks


def render_template(chunks: list[str | dict[str, Any]], inputs: RuntimeTemplateInputs) -> str:
    """Render compiled template chunks with relocated runtime inputs."""
    parts: list[str] = []
    ctx = inputs.receipt_context

    def fmt_offset(val: Any) -> str:
        if not _is_int_in_range(val, 0, 4096):
            raise NativeAbiUnverifiedError(
                "回执栈帧偏移超出允许范围",
                stage="abi.render_template",
                native_code="ABI_RECEIPT_FRAME_INVALID",
            )
        return str(val)

    for chunk in chunks:
        if isinstance(chunk, str):
            parts.append(chunk)
            continue
        kind = chunk.get("kind")
        if kind == "message-layout":
            field_name = chunk.get("field")
            field_val = inputs.message_layout.get(field_name) if isinstance(field_name, str) else None
            if not _is_int_in_range(field_val, 1, 8192):
                raise NativeAbiUnverifiedError(
                    "消息结构偏移令牌渲染失败",
                    stage="abi.render_template",
                    native_code="ABI_MESSAGE_LAYOUT_INVALID",
                )
            parts.append("0x" + format(field_val, "x"))
        elif kind == "number":
            old_num = chunk.get("value")
            new_num = inputs.numbers.get(old_num) if type(old_num) is int else None
            if not _is_int_in_range(new_num, 1, MAX_U32):
                raise NativeAbiUnverifiedError(
                    "数值重定位令牌缺失目标值",
                    stage="abi.render_template",
                    native_code="ABI_TEMPLATE_NUMBER_MISSING",
                )
            suffix = "n" if chunk.get("bigint") else ""
            parts.append("0x" + format(new_num, "x") + suffix)
        elif kind == "string":
            old_str = chunk.get("value")
            new_str = inputs.strings.get(old_str) if isinstance(old_str, str) else None
            if not isinstance(new_str, str):
                raise NativeAbiUnverifiedError(
                    "字符串指纹令牌缺失目标值",
                    stage="abi.render_template",
                    native_code="ABI_TEMPLATE_STRING_MISSING",
                )
            parts.append(json.dumps(new_str))
        elif kind == "receipt-frame":
            parts.append(fmt_offset(ctx.handler_job_pair_frame_offset))
        elif kind == "receipt-output":
            if ctx.output_kind == "register":
                if ctx.output_register != "r12":
                    raise NativeAbiUnverifiedError(
                        "不支持的回执输出寄存器",
                        stage="abi.render_template",
                        native_code="ABI_RECEIPT_OUTPUT_INVALID",
                    )
                parts.append("this.context.r12")
            elif ctx.output_kind == "frame_pointer":
                parts.append(f"pointerAt(this.context.rbp, {fmt_offset(ctx.output_offset)})")
            elif ctx.output_kind == "frame_address":
                parts.append(f"this.context.rbp.add({fmt_offset(ctx.output_offset)})")
            else:
                raise NativeAbiUnverifiedError(
                    "未知的回执输出类型",
                    stage="abi.render_template",
                    native_code="ABI_RECEIPT_OUTPUT_INVALID",
                )
        else:
            raise NativeAbiUnverifiedError(
                "未知的模板令牌类型",
                stage="abi.render_template",
                native_code="ABI_TEMPLATE_TOKEN_INVALID",
            )

    rendered = "".join(parts)
    if len(rendered.encode("utf-8")) > MAX_RENDERED_SOURCE_BYTES:
        raise NativeAbiUnverifiedError(
            "渲染后的脚本体积超出安全上限",
            stage="abi.render_template",
            native_code="ABI_SOURCE_LIMIT",
        )
    return rendered


# ---------------------------------------------------------------------------
# Catalog Manager & Bounded LRU Cache
# ---------------------------------------------------------------------------
def derive_capabilities(anchors: dict[str, int], message_layout: dict[str, int]) -> NativeCapabilities:
    can_quote = all(
        key in anchors
        for key in (
            "message.constructQuoteCore",
            "message.projectQuoteModel",
            "message.rebuildQuoteKey",
            "message.destroyQuoteCore",
        )
    )
    can_send_group = "message.submitNewText" in anchors and "message.constructMessage" in anchors
    can_mention = can_send_group and "mentionsOffset" in message_layout
    can_accept_friend = all(
        key in anchors
        for key in (
            "friend.constructRequest",
            "friend.executeRequest",
            "friend.destroyRequest",
            "friend.resultDispatch",
        )
    )
    receipt_tracking = all(
        key in anchors
        for key in (
            "receipt.constructJob",
            "receipt.enqueueJob",
            "receipt.saveStage",
            "receipt.backfillModel",
            "receipt.singleBackfillModel",
            "receipt.businessResult",
            "receipt.destroyOriginal",
        )
    )
    return NativeCapabilities(
        can_quote=can_quote,
        can_mention_members=can_mention,
        can_send_group=can_send_group,
        can_accept_friend=can_accept_friend,
        receipt_tracking=receipt_tracking,
    )


class NativeAbiCatalog:
    """Manifest-verified ABI catalog and template compiler with bounded LRU cache (max 16)."""

    def __init__(
        self,
        base_dir: Path | None = None,
        *,
        max_cache_entries: int = DEFAULT_MAX_CACHE_ENTRIES,
    ) -> None:
        if not _is_int_in_range(max_cache_entries, 1, DEFAULT_MAX_CACHE_ENTRIES):
            raise ValueError(f"max_cache_entries must be between 1 and {DEFAULT_MAX_CACHE_ENTRIES}")
        self._base_dir = _default_base_dir() if base_dir is None else Path(base_dir)
        self._max_cache_entries = max_cache_entries
        self._lock = threading.Lock()
        self._cache: OrderedDict[tuple[str, str], CompiledAgentBundle] = OrderedDict()

    @property
    def base_dir(self) -> Path:
        return self._base_dir

    @property
    def cache_size(self) -> int:
        with self._lock:
            return len(self._cache)

    def clear_cache(self) -> None:
        with self._lock:
            self._cache.clear()

    def verify_manifest(self) -> dict[str, Any]:
        """Verify `profiles/manifest.json` and every listed file's SHA-256 on disk."""
        manifest, _ = verify_manifest(self._base_dir)
        return manifest

    def load_verified_assets(
        self,
    ) -> tuple[dict[str, Any], dict[str, str], dict[str, list[str | dict[str, Any]]]]:
        """Verify manifest SHA-256, parse catalog, and compile all 8 JS agent templates."""
        _, verified_bytes = verify_manifest(self._base_dir)

        try:
            catalog_doc = json.loads(verified_bytes[CATALOG_REL_PATH].decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise NativeManifestError(
                "wechat4_catalog.json 解析失败",
                stage="abi.catalog",
                native_code="CATALOG_CORRUPT",
            ) from exc

        if (
            not isinstance(catalog_doc, dict)
            or catalog_doc.get("schema") != CATALOG_SCHEMA
            or not isinstance(catalog_doc.get("catalog"), dict)
            or not isinstance(catalog_doc.get("reference"), dict)
        ):
            raise NativeManifestError(
                "wechat4_catalog.json 格式或版本号无效",
                stage="abi.catalog",
                native_code="CATALOG_SCHEMA_INVALID",
            )

        token_map = catalog_doc.get("templateTokenMap") or {}
        required_by_agent = token_map.get("requiredTokensByAgent", DEFAULT_REQUIRED_TOKENS_BY_AGENT)
        reference = catalog_doc["reference"]

        raw_agents: dict[str, str] = {}
        compiled_agents: dict[str, list[str | dict[str, Any]]] = {}
        for name, rel_path in zip(AGENT_LOAD_ORDER, AGENT_REL_PATHS):
            try:
                source = verified_bytes[rel_path].decode("utf-8")
            except UnicodeDecodeError as exc:
                raise NativeManifestError(
                    "原生代理脚本编码无效",
                    stage="abi.catalog",
                    native_code="AGENT_DECODE_FAILED",
                ) from exc
            raw_agents[name] = source
            chunks = compile_template(source, reference)
            present_kinds = {chunk["kind"] for chunk in chunks if isinstance(chunk, dict)}
            expected_kinds = set(required_by_agent.get(name, ()))
            missing_kinds = expected_kinds - present_kinds
            if missing_kinds:
                raise NativeAbiUnverifiedError(
                    "原生代理脚本缺少必需的 ABI 模板令牌",
                    stage="abi.compile_template",
                    native_code="ABI_TEMPLATE_INCOMPLETE",
                )
            compiled_agents[name] = chunks

        return catalog_doc, raw_agents, compiled_agents

    def compile_from_image(
        self,
        image: ParsedPeImage,
        version: str,
        *,
        expected_size_of_image: int | None = None,
    ) -> CompiledAgentBundle:
        """Resolve ABI and render all 8 verified agent scripts for an already-parsed PE image."""
        if not is_valid_wechat4_version(version):
            raise NativeAbiUnverifiedError(
                "目标 Weixin.dll 版本号不符合 4.x 规范",
                stage="abi.compile",
                native_code="ABI_VERSION_INVALID",
            )
        if expected_size_of_image is not None and image.identity.size_of_image != expected_size_of_image:
            raise NativeAbiUnverifiedError(
                "PE 镜像 SizeOfImage 与进程绑定信息不一致",
                stage="abi.compile",
                native_code="ABI_IMAGE_CHANGED",
            )

        cache_key = (version, image.identity.sha256)
        with self._lock:
            cached = self._cache.get(cache_key)
            if cached is not None:
                self._cache.move_to_end(cache_key)
                return cached

        catalog_doc, _, compiled_agents = self.load_verified_assets()
        resolved = resolve_abi_strict(image, catalog_doc["catalog"])
        inputs = build_runtime_inputs(
            image,
            catalog_doc["catalog"],
            resolved,
            version,
            catalog_doc["reference"],
        )

        rendered_map: dict[str, str] = {}
        ordered_sources: list[str] = []
        for name in AGENT_LOAD_ORDER:
            rendered = render_template(compiled_agents[name], inputs)
            rendered_map[name] = rendered
            ordered_sources.append(rendered)

        concatenated = "\n;\n".join(ordered_sources)
        capabilities = derive_capabilities(resolved.anchors, inputs.message_layout)
        bundle = CompiledAgentBundle(
            version=version,
            file_sha256=image.identity.sha256,
            recipe_id=resolved.recipe_id or "",
            profile=inputs.profile,
            agent_source=concatenated,
            agent_sources=rendered_map,
            anchors=dict(resolved.anchors),
            receipt_context=inputs.receipt_context,
            message_layout=dict(inputs.message_layout),
            timestamp=image.identity.timestamp,
            size_of_image=image.identity.size_of_image,
            capabilities=capabilities,
        )

        with self._lock:
            self._cache[cache_key] = bundle
            self._cache.move_to_end(cache_key)
            while len(self._cache) > self._max_cache_entries:
                self._cache.popitem(last=False)

        return bundle

    def compile_for_module(
        self,
        module_path: str | Path,
        version: str,
        expected_sha256: str,
        expected_size_of_image: int | None = None,
        *,
        require_weixin_name: bool = True,
    ) -> CompiledAgentBundle:
        """Verify manifest, safely read disk `Weixin.dll`, resolve ABI, and render all 8 agents.

        Results are cached in an in-memory LRU cache (max 16 entries) keyed by
        `(version, expected_sha256)`.
        """
        if not is_valid_wechat4_version(version):
            raise NativeAbiUnverifiedError(
                "目标 Weixin.dll 版本号不符合 4.x 规范",
                stage="abi.compile",
                native_code="ABI_VERSION_INVALID",
            )
        expected_lower = expected_sha256.lower() if isinstance(expected_sha256, str) else ""
        if not is_valid_sha256(expected_lower):
            raise NativeAbiUnverifiedError(
                "预期模块 SHA-256 格式无效",
                stage="abi.compile",
                native_code="ABI_IMAGE_CHANGED",
            )

        cache_key = (version, expected_lower)
        with self._lock:
            cached = self._cache.get(cache_key)
            if cached is not None:
                if (
                    expected_size_of_image is not None
                    and cached.size_of_image != expected_size_of_image
                ):
                    raise NativeAbiUnverifiedError(
                        "缓存镜像 SizeOfImage 与绑定信息不一致",
                        stage="abi.compile",
                        native_code="ABI_IMAGE_CHANGED",
                    )
                self._cache.move_to_end(cache_key)
                return cached

        # Fail closed on tampered manifest/scripts before touching disk PE image.
        self.verify_manifest()

        pe_bytes, actual_sha256 = read_verified_pe_image(
            module_path,
            expected_sha256=expected_lower,
            require_weixin_name=require_weixin_name,
        )
        image = parse_pe_image(pe_bytes, precomputed_sha256=actual_sha256)
        return self.compile_from_image(
            image,
            version,
            expected_size_of_image=expected_size_of_image,
        )


_default_catalog_lock = threading.Lock()
_default_catalog: NativeAbiCatalog | None = None


def get_abi_catalog() -> NativeAbiCatalog:
    """Return the process-wide singleton `NativeAbiCatalog`."""
    global _default_catalog
    with _default_catalog_lock:
        if _default_catalog is None:
            _default_catalog = NativeAbiCatalog()
        return _default_catalog


__all__ = [
    "AGENT_LOAD_ORDER",
    "AGENT_REL_PATHS",
    "CATALOG_REL_PATH",
    "CATALOG_SCHEMA",
    "DEFAULT_MAX_CACHE_ENTRIES",
    "DEFAULT_MESSAGE_LAYOUT",
    "DEFAULT_REQUIRED_TOKENS_BY_AGENT",
    "MANIFEST_REL_PATH",
    "MANIFEST_SCHEMA",
    "NativeAbiCatalog",
    "RuntimeTemplateInputs",
    "build_runtime_inputs",
    "compile_template",
    "derive_capabilities",
    "get_abi_catalog",
    "render_template",
    "seal_manifest",
    "valid_message_layout",
    "verify_manifest",
]
