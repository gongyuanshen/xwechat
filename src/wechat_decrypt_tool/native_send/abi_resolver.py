"""PE64 structural ABI resolver for WeChat 4.x (`Weixin.dll`).

Performs safe disk PE image reading (before/after `lstat`, canonical `realpath`,
and full SHA-256 verification), PE64 + `.pdata` `RUNTIME_FUNCTION` parsing via
`pefile`, normalized 32-byte prefix + normalized SHA-256 function matching,
32-round fixed-point reference propagation with fail-fast conflict rejection,
intra-function hook site relocation, `.rdata` vtable lookup, and leaf pattern
verification.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import struct
import time
from typing import Any

import pefile

from .errors import (
    NativeAbiUnsupportedError,
    NativeAbiUnverifiedError,
)
from .models import (
    AbiResolutionResult,
    PeImageIdentity,
    ReceiptContextLayout,
    is_valid_sha256,
)

# ---------------------------------------------------------------------------
# PE & Catalog Validation Bounds (mirroring WeFlow abi-resolver.cjs)
# ---------------------------------------------------------------------------
MIN_PE_BYTES = 512
MIN_DISK_IMAGE_BYTES = 4096
MAX_PE_BYTES = 536_870_912  # 512 MiB
MAX_FUNCTION_SIZE = 131_072
MAX_EXCEPTION_DIR_SIZE = 16_000_000
MAX_SECTIONS = 96
MAX_RECIPES = 16
MAX_RECIPE_FUNCTIONS = 512
MAX_RECIPE_LEAVES = 256
MAX_RECIPE_TABLES = 128
MAX_RECIPE_ANCHORS = 512
MAX_TABLE_SLOTS = 32
MAX_PATTERN_REFERENCES = 32_768
MAX_CANDIDATES = 32
MAX_PROPAGATION_ROUNDS = 32
MAX_USERMODE_VA = 0x8000_0000_0000
MAX_U32 = 0xFFFF_FFFF

_IMAGE_SCN_MEM_EXECUTE = 0x2000_0000
_IMAGE_SCN_MEM_READ = 0x4000_0000
_IMAGE_SCN_MEM_WRITE = 0x8000_0000
_FILE_ATTRIBUTE_REPARSE_POINT = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)

_RECIPE_ID_RE = re.compile(r"^abi-[a-f0-9]{64}$")
_HEX_BYTES_RE = re.compile(r"^(?:[a-f0-9]{2})+$")
_WINDOWS_DRIVE_RE = re.compile(r"^[A-Za-z]:\\")
_FORBIDDEN_PATH_CHARS_RE = re.compile(r'[\x00-\x1f\x7f"<>|?*]')


class _AbiReferenceConflictError(Exception):
    """Internal fail-fast signal when reference propagation contradicts an existing mapping."""


class _AbiReferenceInvalidError(Exception):
    """Internal fail-fast signal when a reference or target address is invalid."""


def _is_int_in_range(value: Any, minimum: int, maximum: int) -> bool:
    return type(value) is int and minimum <= value <= maximum


def _raise_invalid_image(detail: str = "PE 镜像格式或结构校验失败", native_code: str = "ABI_IMAGE_INVALID") -> None:
    raise NativeAbiUnverifiedError(detail, stage="abi.parse_pe", native_code=native_code)


def _same_file_stat(a: os.stat_result, b: os.stat_result) -> bool:
    return (
        a.st_ino == b.st_ino
        and a.st_dev == b.st_dev
        and a.st_size == b.st_size
        and a.st_mtime_ns == b.st_mtime_ns
        and a.st_ctime_ns == b.st_ctime_ns
    )


def _is_reparse_point(st: os.stat_result) -> bool:
    attrs = getattr(st, "st_file_attributes", 0)
    return bool(attrs & _FILE_ATTRIBUTE_REPARSE_POINT)


def validate_module_path(module_path: str | Path, *, require_weixin_name: bool = True) -> str:
    """Validate an absolute Windows PE path without symlink or relative traversal."""
    raw = str(module_path)
    if (
        not raw
        or len(raw) >= 32768
        or _FORBIDDEN_PATH_CHARS_RE.search(raw)
        or not _WINDOWS_DRIVE_RE.match(raw)
        or ":" in raw[2:]
    ):
        raise NativeAbiUnverifiedError(
            "模块路径格式无效",
            stage="abi.read_image",
            native_code="ABI_INVALID_PATH",
        )
    parts = re.split(r"[\\/]", raw)
    if any(part in {".", ".."} for part in parts):
        raise NativeAbiUnverifiedError(
            "模块路径包含不允许的相对路径段",
            stage="abi.read_image",
            native_code="ABI_INVALID_PATH",
        )
    if require_weixin_name and os.path.basename(raw).lower() != "weixin.dll":
        raise NativeAbiUnverifiedError(
            "目标模块文件名必须为 Weixin.dll",
            stage="abi.read_image",
            native_code="ABI_INVALID_PATH",
        )
    return raw


def read_verified_pe_image(
    module_path: str | Path,
    *,
    expected_sha256: str | None = None,
    require_weixin_name: bool = True,
) -> tuple[bytes, str]:
    """Safely read a PE file from disk with before/after lstat, realpath, and SHA-256 checks.

    Rejects symlinks, junctions/reparse points, concurrent modification during read,
    unexpected sizes, and SHA-256 mismatches.
    """
    filename = validate_module_path(module_path, require_weixin_name=require_weixin_name)
    if expected_sha256 is not None:
        expected_lower = expected_sha256.lower()
        if not is_valid_sha256(expected_lower):
            raise NativeAbiUnverifiedError(
                "预期模块 SHA-256 格式无效",
                stage="abi.read_image",
                native_code="ABI_IMAGE_CHANGED",
            )
    else:
        expected_lower = None

    try:
        before = os.lstat(filename)
    except OSError as exc:
        raise NativeAbiUnverifiedError(
            "无法读取目标 PE 文件状态",
            stage="abi.read_image",
            native_code="ABI_IMAGE_CHANGED",
        ) from exc

    if (
        not stat.S_ISREG(before.st_mode)
        or stat.S_ISLNK(before.st_mode)
        or _is_reparse_point(before)
        or not _is_int_in_range(before.st_size, MIN_DISK_IMAGE_BYTES, MAX_PE_BYTES)
    ):
        raise NativeAbiUnverifiedError(
            "目标 PE 文件类型或大小不符合要求",
            stage="abi.read_image",
            native_code="ABI_IMAGE_CHANGED",
        )

    try:
        canonical = os.path.realpath(filename)
    except OSError as exc:
        raise NativeAbiUnverifiedError(
            "无法解析目标 PE 规范路径",
            stage="abi.read_image",
            native_code="ABI_IMAGE_CHANGED",
        ) from exc

    if canonical.replace("/", "\\").lower() != filename.replace("/", "\\").lower():
        raise NativeAbiUnverifiedError(
            "目标 PE 路径与规范路径不一致（拒绝符号链接或重定向）",
            stage="abi.read_image",
            native_code="ABI_IMAGE_CHANGED",
        )

    try:
        with open(filename, "rb") as handle:
            opened_stat = os.fstat(handle.fileno())
            if not _same_file_stat(before, opened_stat):
                raise NativeAbiUnverifiedError(
                    "读取 PE 文件前文件状态已发生变化",
                    stage="abi.read_image",
                    native_code="ABI_IMAGE_CHANGED",
                )
            data = handle.read()
            after_fd_stat = os.fstat(handle.fileno())
            if len(data) != before.st_size or not _same_file_stat(before, after_fd_stat):
                raise NativeAbiUnverifiedError(
                    "读取 PE 文件期间文件大小或状态已发生变化",
                    stage="abi.read_image",
                    native_code="ABI_IMAGE_CHANGED",
                )
        after_lstat = os.lstat(filename)
    except NativeAbiUnverifiedError:
        raise
    except OSError as exc:
        raise NativeAbiUnverifiedError(
            "读取 PE 文件失败",
            stage="abi.read_image",
            native_code="ABI_IMAGE_CHANGED",
        ) from exc

    if not _same_file_stat(before, after_lstat):
        raise NativeAbiUnverifiedError(
            "读取 PE 文件后文件状态已发生变化",
            stage="abi.read_image",
            native_code="ABI_IMAGE_CHANGED",
        )

    actual_sha256 = hashlib.sha256(data).hexdigest()
    if expected_lower is not None and actual_sha256 != expected_lower:
        raise NativeAbiUnverifiedError(
            "PE 磁盘镜像 SHA-256 与绑定值不匹配",
            stage="abi.read_image",
            native_code="ABI_IMAGE_CHANGED",
        )

    return data, actual_sha256


# ---------------------------------------------------------------------------
# PE64 + .pdata Image Representation
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class PeSection:
    rva: int
    size: int
    raw_size: int
    offset: int
    executable: bool
    readable: bool
    writable: bool


class ParsedPeImage:
    """Validated Windows x64 PE32+ image with `.pdata` `RUNTIME_FUNCTION` index."""

    __slots__ = (
        "data",
        "_mv",
        "sections",
        "_rdata_sections",
        "functions",
        "by_size",
        "image_base",
        "size_of_image",
        "identity",
    )

    def __init__(
        self,
        *,
        data: bytes,
        sections: tuple[PeSection, ...],
        functions: dict[int, int],
        by_size: dict[int, list[int]],
        image_base: int,
        size_of_image: int,
        identity: PeImageIdentity,
    ) -> None:
        self.data = data
        self._mv = memoryview(data)
        self.sections = sections
        self._rdata_sections = tuple(
            s for s in sections if s.readable and not s.writable and not s.executable
        )
        self.functions = functions
        self.by_size = by_size
        self.image_base = image_base
        self.size_of_image = size_of_image
        self.identity = identity

    def section_at(self, rva: int, size: int) -> PeSection | None:
        if rva < 0 or size < 0 or rva + size > self.size_of_image:
            return None
        end = rva + size
        for section in self.sections:
            if section.rva <= rva and end <= section.rva + section.size:
                return section
        return None

    def read_view(self, rva: int, size: int) -> memoryview:
        if (
            not _is_int_in_range(rva, 0, self.size_of_image)
            or not _is_int_in_range(size, 0, self.size_of_image - rva)
        ):
            _raise_invalid_image("PE RVA 读取越界")
        section = self.section_at(rva, size)
        if section is None or not section.readable or rva + size > section.rva + section.raw_size:
            _raise_invalid_image("PE RVA 位于不可读或未映射原始区域")
        start = section.offset + (rva - section.rva)
        return self._mv[start : start + size]

    def read_bytes(self, rva: int, size: int) -> bytes:
        return self.read_view(rva, size).tobytes()

    @property
    def rdata_sections(self) -> tuple[PeSection, ...]:
        return self._rdata_sections


def parse_pe_image(data: bytes | bytearray | memoryview, *, precomputed_sha256: str | None = None) -> ParsedPeImage:
    """Parse and strictly validate a Windows x64 PE32+ image and its `.pdata` table via `pefile`."""
    if not isinstance(data, (bytes, bytearray, memoryview)):
        _raise_invalid_image("PE 输入数据类型无效")
    raw = bytes(data) if not isinstance(data, bytes) else data
    total_len = len(raw)
    if not _is_int_in_range(total_len, MIN_PE_BYTES, MAX_PE_BYTES):
        _raise_invalid_image("PE 镜像大小超出合法范围")

    pe: pefile.PE | None = None
    try:
        pe = pefile.PE(data=raw, fast_load=True)
    except Exception as exc:
        _raise_invalid_image("pefile 解析 PE 头部失败")
        raise AssertionError("unreachable") from exc

    try:
        dos = pe.DOS_HEADER
        if dos.e_magic != 0x5A4D:
            _raise_invalid_image("无效的 DOS MZ 头部")
        pe_offset = int(dos.e_lfanew)
        if not _is_int_in_range(pe_offset, 64, 4096):
            _raise_invalid_image("无效的 e_lfanew 偏移")

        nt = pe.NT_HEADERS
        fh = pe.FILE_HEADER
        oh = pe.OPTIONAL_HEADER
        if (
            int(nt.Signature) != 0x4550
            or int(fh.Machine) != 0x8664
            or int(fh.SizeOfOptionalHeader) != 240
            or int(oh.Magic) != 0x20B
        ):
            _raise_invalid_image("仅支持 AMD64 PE32+ 镜像")

        section_count = int(fh.NumberOfSections)
        if not _is_int_in_range(section_count, 1, MAX_SECTIONS) or len(pe.sections) != section_count:
            _raise_invalid_image("PE 节表数量无效")
        if int(oh.NumberOfRvaAndSizes) < 4 or len(oh.DATA_DIRECTORY) < 4:
            _raise_invalid_image("PE 缺少异常目录项")

        image_base = int(oh.ImageBase)
        size_of_image = int(oh.SizeOfImage)
        size_of_headers = int(oh.SizeOfHeaders)
        optional_offset = pe_offset + 24
        min_headers = optional_offset + 240 + section_count * 40
        if (
            image_base < 0x10000
            or image_base + size_of_image >= MAX_USERMODE_VA
            or not _is_int_in_range(size_of_image, MIN_DISK_IMAGE_BYTES, MAX_PE_BYTES)
            or not _is_int_in_range(size_of_headers, min_headers, min(65536, total_len))
        ):
            _raise_invalid_image("PE 镜像基址、大小或头部范围无效")

        sections_list: list[PeSection] = []
        for sec in pe.sections:
            rva = int(sec.VirtualAddress)
            virtual_size = int(sec.Misc_VirtualSize)
            raw_size = int(sec.SizeOfRawData)
            offset = int(sec.PointerToRawData)
            flags = int(sec.Characteristics)
            mapped_size = max(virtual_size, raw_size)
            if (
                not _is_int_in_range(rva, size_of_headers, size_of_image)
                or not _is_int_in_range(mapped_size, 1, size_of_image - rva)
                or (raw_size and (offset < size_of_headers or offset + raw_size > total_len))
                or (not raw_size and offset > total_len)
            ):
                _raise_invalid_image("PE 节区范围越界")

            candidate = PeSection(
                rva=rva,
                size=mapped_size,
                raw_size=raw_size,
                offset=offset,
                executable=bool(flags & _IMAGE_SCN_MEM_EXECUTE),
                readable=bool(flags & _IMAGE_SCN_MEM_READ),
                writable=bool(flags & _IMAGE_SCN_MEM_WRITE),
            )
            for previous in sections_list:
                rva_overlap = rva < previous.rva + previous.size and previous.rva < rva + mapped_size
                raw_overlap = (
                    raw_size > 0
                    and previous.raw_size > 0
                    and offset < previous.offset + previous.raw_size
                    and previous.offset < offset + raw_size
                )
                if rva_overlap or raw_overlap:
                    _raise_invalid_image("PE 节区存在虚拟或文件偏移重叠")
            sections_list.append(candidate)

        exc_dir = oh.DATA_DIRECTORY[3]  # IMAGE_DIRECTORY_ENTRY_EXCEPTION
        dir_rva = int(exc_dir.VirtualAddress)
        dir_size = int(exc_dir.Size)
        timestamp = int(fh.TimeDateStamp)
    finally:
        pe.close()

    if not _is_int_in_range(dir_size, 12, MAX_EXCEPTION_DIR_SIZE) or (dir_size % 12) != 0:
        _raise_invalid_image("PE .pdata 异常目录大小无效")

    sections_tuple = tuple(sections_list)
    # Build temporary image helper for reading `.pdata` with exact bounds checks.
    sha_hex = precomputed_sha256 if precomputed_sha256 is not None else hashlib.sha256(raw).hexdigest()
    identity = PeImageIdentity(
        sha256=sha_hex,
        size=total_len,
        timestamp=timestamp,
        size_of_image=size_of_image,
        arch="x64",
    )

    functions: dict[int, int] = {}
    by_size: dict[int, list[int]] = {}
    image = ParsedPeImage(
        data=raw,
        sections=sections_tuple,
        functions=functions,
        by_size=by_size,
        image_base=image_base,
        size_of_image=size_of_image,
        identity=identity,
    )

    directory_view = image.read_view(dir_rva, dir_size)
    exec_sections = [(s.rva, s.rva + s.size) for s in sections_tuple if s.executable]
    if not exec_sections:
        _raise_invalid_image("PE 缺少可执行代码节")

    # Fast check for the overwhelmingly common single-.text-section case.
    first_exec_start, first_exec_end = exec_sections[0]
    multi_exec = len(exec_sections) > 1
    last_end = 0

    for start, end, unwind in struct.iter_unpack("<III", directory_view):
        if start == 0 and end == 0 and unwind == 0:
            continue
        if start < last_end or end <= start:
            _raise_invalid_image("PE .pdata 函数范围无序或无效")
        if first_exec_start <= start and end <= first_exec_end:
            pass
        elif multi_exec and any(s <= start and end <= e for s, e in exec_sections[1:]):
            pass
        else:
            _raise_invalid_image("PE .pdata 函数不在可执行节区内")
        last_end = end
        functions[start] = end
        fn_size = end - start
        if fn_size <= MAX_FUNCTION_SIZE:
            bucket = by_size.get(fn_size)
            if bucket is None:
                by_size[fn_size] = [start]
            else:
                bucket.append(start)

    if not functions:
        _raise_invalid_image("PE .pdata 未包含有效函数项")

    return image


# ---------------------------------------------------------------------------
# Pattern Validation & Matching
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class _CompiledRef:
    offset: int
    size: int
    next_offset: int
    target: int
    is_branch: bool


@dataclass(frozen=True)
class _CompiledPattern:
    rva: int
    size: int
    sha256: str
    prefix_bytes: bytes
    prefix_refs: tuple[tuple[int, int], ...]
    references: tuple[_CompiledRef, ...]


@dataclass(frozen=True)
class _PatternMatch:
    address: int
    references: tuple[tuple[int, int], ...]


def _validate_and_compile_pattern(pattern: Any) -> _CompiledPattern:
    if not isinstance(pattern, dict):
        _raise_invalid_image("ABI 规则函数模式格式无效")
    rva = pattern.get("rva")
    size = pattern.get("size")
    sha256_hex = pattern.get("sha256")
    prefix_hex = pattern.get("prefixHex")
    raw_refs = pattern.get("references")
    if (
        not _is_int_in_range(rva, 1, MAX_U32)
        or not _is_int_in_range(size, 1, MAX_FUNCTION_SIZE)
        or not is_valid_sha256(sha256_hex)
        or not isinstance(prefix_hex, str)
        or not _HEX_BYTES_RE.fullmatch(prefix_hex)
        or len(prefix_hex) != min(size, 32) * 2
        or not isinstance(raw_refs, list)
        or len(raw_refs) > MAX_PATTERN_REFERENCES
    ):
        _raise_invalid_image("ABI 规则函数指纹字段无效")

    end = 0
    compiled_refs: list[_CompiledRef] = []
    prefix_refs: list[tuple[int, int]] = []
    prefix_len = min(size, 32)
    for ref in raw_refs:
        if not isinstance(ref, dict):
            _raise_invalid_image("ABI 规则引用项格式无效")
        kind = ref.get("kind")
        ref_size = ref.get("size")
        ref_offset = ref.get("offset")
        ref_next = ref.get("next")
        ref_target = ref.get("target")
        if (
            kind not in ("rip", "branch")
            or ref_size not in (1, 4)
            or not _is_int_in_range(ref_offset, end, size - ref_size)
            or not _is_int_in_range(ref_next, ref_offset + ref_size, size)
            or not _is_int_in_range(ref_target, 1, MAX_U32)
        ):
            _raise_invalid_image("ABI 规则引用偏移或目标无效")
        end = ref_offset + ref_size
        compiled_refs.append(
            _CompiledRef(
                offset=ref_offset,
                size=ref_size,
                next_offset=ref_next,
                target=ref_target,
                is_branch=(kind == "branch"),
            )
        )
        if ref_offset < prefix_len:
            prefix_refs.append((ref_offset, min(prefix_len, end)))

    return _CompiledPattern(
        rva=rva,
        size=size,
        sha256=sha256_hex,
        prefix_bytes=bytes.fromhex(prefix_hex),
        prefix_refs=tuple(prefix_refs),
        references=tuple(compiled_refs),
    )


def _match_pattern(image: ParsedPeImage, pattern: _CompiledPattern, address: int) -> _PatternMatch | None:
    sec = image.section_at(address, pattern.size)
    if sec is None or not sec.executable or not sec.readable or address + pattern.size > sec.rva + sec.raw_size:
        return None

    file_start = sec.offset + (address - sec.rva)
    prefix_len = len(pattern.prefix_bytes)
    prefix_slice = image.data[file_start : file_start + prefix_len]
    if pattern.prefix_refs:
        prefix_buf = bytearray(prefix_slice)
        for start, stop in pattern.prefix_refs:
            prefix_buf[start:stop] = b"\x00" * (stop - start)
        if bytes(prefix_buf) != pattern.prefix_bytes:
            return None
    elif prefix_slice != pattern.prefix_bytes:
        return None

    raw = image.data[file_start : file_start + pattern.size]
    normalized = bytearray(raw)
    resolved_refs: list[tuple[int, int]] = []
    fn_end = address + pattern.size
    for ref in pattern.references:
        if ref.size == 1:
            disp = struct.unpack_from("<b", raw, ref.offset)[0]
        else:
            disp = struct.unpack_from("<i", raw, ref.offset)[0]
        target = address + ref.next_offset + disp
        if image.section_at(target, 1) is None:
            return None
        if ref.is_branch and address <= target < fn_end:
            return None
        normalized[ref.offset : ref.offset + ref.size] = b"\x00" * ref.size
        resolved_refs.append((ref.target, target))

    if hashlib.sha256(normalized).hexdigest() != pattern.sha256:
        return None
    return _PatternMatch(address=address, references=tuple(resolved_refs))


# ---------------------------------------------------------------------------
# Fixed-Point Structural Recipe Solver
# ---------------------------------------------------------------------------
def _relocate_layout(value: Any, mapping: dict[int, int]) -> Any:
    if type(value) is int:
        if value >= 4096:
            if value not in mapping:
                raise _AbiReferenceInvalidError("ABI_REFERENCE_INVALID")
            return mapping[value]
        return value
    if isinstance(value, dict):
        return {k: _relocate_layout(v, mapping) for k, v in value.items()}
    if isinstance(value, list):
        return [_relocate_layout(item, mapping) for item in value]
    return value


def extract_receipt_context_layout(layout: dict[str, Any]) -> ReceiptContextLayout:
    """Validate and extract the `ReceiptContextLayout` model from a resolved layout."""
    ctx = layout.get("receiptContext") if isinstance(layout, dict) else None
    if not isinstance(ctx, dict):
        raise NativeAbiUnverifiedError(
            "ABI 布局缺少 receiptContext 定义",
            stage="abi.layout",
            native_code="ABI_RECEIPT_CONTEXT_INVALID",
        )
    frame_offset = ctx.get("handlerJobPairFrameOffset")
    output_kind = ctx.get("outputKind")
    output_register = ctx.get("outputRegister")
    output_offset = ctx.get("outputOffset")

    if not _is_int_in_range(frame_offset, 0, 4096):
        raise NativeAbiUnverifiedError(
            "receiptContext.handlerJobPairFrameOffset 无效",
            stage="abi.layout",
            native_code="ABI_RECEIPT_FRAME_INVALID",
        )
    if output_kind == "register":
        if output_register != "r12":
            raise NativeAbiUnverifiedError(
                "不支持的 receiptContext.outputRegister",
                stage="abi.layout",
                native_code="ABI_RECEIPT_OUTPUT_INVALID",
            )
        return ReceiptContextLayout(
            handler_job_pair_frame_offset=frame_offset,
            output_kind="register",
            output_register="r12",
            output_offset=None,
        )
    if output_kind in ("frame_pointer", "frame_address"):
        if not _is_int_in_range(output_offset, 0, 4096):
            raise NativeAbiUnverifiedError(
                "receiptContext.outputOffset 无效",
                stage="abi.layout",
                native_code="ABI_RECEIPT_OUTPUT_INVALID",
            )
        return ReceiptContextLayout(
            handler_job_pair_frame_offset=frame_offset,
            output_kind=output_kind,
            output_register=None,
            output_offset=output_offset,
        )
    raise NativeAbiUnverifiedError(
        "未知的 receiptContext.outputKind",
        stage="abi.layout",
        native_code="ABI_RECEIPT_OUTPUT_INVALID",
    )


def resolve_recipe(image: ParsedPeImage, recipe: dict[str, Any]) -> AbiResolutionResult:
    """Attempt to resolve a single structural ABI recipe against a parsed PE64 image."""
    if (
        not isinstance(recipe, dict)
        or not isinstance(recipe.get("id"), str)
        or not _RECIPE_ID_RE.fullmatch(recipe["id"])
        or not isinstance(recipe.get("functions"), list)
        or len(recipe["functions"]) > MAX_RECIPE_FUNCTIONS
        or not isinstance(recipe.get("leaves"), list)
        or len(recipe["leaves"]) > MAX_RECIPE_LEAVES
        or not isinstance(recipe.get("tables"), list)
        or len(recipe["tables"]) > MAX_RECIPE_TABLES
        or not isinstance(recipe.get("anchors"), dict)
        or len(recipe["anchors"]) > MAX_RECIPE_ANCHORS
        or not isinstance(recipe.get("sites"), dict)
        or not isinstance(recipe.get("layout"), dict)
    ):
        _raise_invalid_image("ABI 规则集格式无效")

    recipe_id: str = recipe["id"]

    def failure(reason: str, unresolved: tuple[str, ...] = ()) -> AbiResolutionResult:
        return AbiResolutionResult(
            ok=False,
            reason=reason,
            recipe_id=recipe_id,
            identity=image.identity,
            unresolved=unresolved,
            version_matching=False,
            native_executed=False,
        )

    mapping: dict[int, int] = {}
    functions: dict[int, _CompiledPattern] = {}
    matches: dict[int, list[_PatternMatch] | None] = {}
    leaf_map: dict[int, _CompiledPattern] = {}

    def add(old_rva: int, address: int) -> None:
        if not _is_int_in_range(old_rva, 1, MAX_U32) or image.section_at(address, 1) is None:
            raise _AbiReferenceInvalidError("ABI_REFERENCE_INVALID")
        existing = mapping.get(old_rva)
        if existing is not None and existing != address:
            raise _AbiReferenceConflictError("ABI_REFERENCE_CONFLICT")
        mapping[old_rva] = address

    for raw_pattern in recipe["functions"]:
        compiled = _validate_and_compile_pattern(raw_pattern)
        if compiled.rva in functions:
            _raise_invalid_image("ABI 规则包含重复函数 RVA")
        functions[compiled.rva] = compiled
        candidates: list[_PatternMatch] = []
        for address in image.by_size.get(compiled.size, ()):
            matched = _match_pattern(image, compiled, address)
            if matched is not None:
                candidates.append(matched)
                if len(candidates) > MAX_CANDIDATES:
                    break
        matches[compiled.rva] = None if len(candidates) > MAX_CANDIDATES else candidates

    for raw_leaf in recipe["leaves"]:
        compiled_leaf = _validate_and_compile_pattern(raw_leaf)
        if compiled_leaf.rva in leaf_map:
            _raise_invalid_image("ABI 规则包含重复叶函数 RVA")
        leaf_map[compiled_leaf.rva] = compiled_leaf

    tables: list[tuple[int, tuple[int, ...]]] = []
    for table in recipe["tables"]:
        if not isinstance(table, dict):
            _raise_invalid_image("ABI 规则虚表格式无效")
        t_rva = table.get("rva")
        t_slots = table.get("slots")
        if (
            not _is_int_in_range(t_rva, 1, MAX_U32)
            or not isinstance(t_slots, list)
            or not _is_int_in_range(len(t_slots), 1, MAX_TABLE_SLOTS)
            or any(not _is_int_in_range(slot, 1, MAX_U32) for slot in t_slots)
        ):
            _raise_invalid_image("ABI 规则虚表项无效")
        tables.append((t_rva, tuple(t_slots)))

    # Validate sites up-front so malformed catalogs always fail closed.
    sites: list[tuple[int, int, int]] = []
    for old_str, site in recipe["sites"].items():
        if not isinstance(site, dict):
            _raise_invalid_image("ABI 规则站点格式无效")
        try:
            old_site_rva = int(old_str)
        except (TypeError, ValueError) as exc:
            _raise_invalid_image("ABI 规则站点键无效")
            raise AssertionError("unreachable") from exc
        site_start = site.get("start")
        site_offset = site.get("offset")
        parent = functions.get(site_start) if type(site_start) is int else None
        if (
            parent is None
            or not _is_int_in_range(site_offset, 0, parent.size - 1)
            or old_site_rva != site_start + site_offset
        ):
            _raise_invalid_image("ABI 规则站点偏移与父函数不一致")
        sites.append((old_site_rva, site_start, site_offset))

    for anchor_name, anchor_old in recipe["anchors"].items():
        if not isinstance(anchor_name, str) or not _is_int_in_range(anchor_old, 1, MAX_U32):
            _raise_invalid_image("ABI 规则锚点定义无效")

    selected: set[int] = set()
    checked_leaves: set[int] = set()
    checked_tables: set[int] = set()

    def table_at(slots: tuple[int, ...], address: int) -> list[int] | None:
        byte_len = len(slots) * 8
        section = image.section_at(address, byte_len)
        if (
            section is None
            or section.executable
            or section.writable
            or not section.readable
            or (address % 8) != 0
            or address + byte_len > section.rva + section.raw_size
        ):
            return None
        file_start = section.offset + (address - section.rva)
        ptrs = struct.unpack_from(f"<{len(slots)}Q", image.data, file_start)
        values: list[int] = []
        base = image.image_base
        for ptr_val, old_slot in zip(ptrs, slots):
            rel = ptr_val - base
            if rel < 0 or rel > MAX_U32:
                return None
            slot_sec = image.section_at(rel, 1)
            if slot_sec is None or not slot_sec.executable:
                return None
            mapped_old = mapping.get(old_slot)
            if mapped_old is not None and mapped_old != rel:
                return None
            values.append(rel)
        return values

    try:
        for _ in range(MAX_PROPAGATION_ROUNDS):
            before = len(mapping) + len(selected) + len(checked_leaves) + len(checked_tables)

            for old_rva, original in matches.items():
                if original is not None:
                    candidates = original
                elif old_rva in mapping:
                    single = _match_pattern(image, functions[old_rva], mapping[old_rva])
                    candidates = [single] if single is not None else []
                else:
                    candidates = []

                mapped_self = mapping.get(old_rva)
                remaining: list[_PatternMatch] = []
                for cand in candidates:
                    if mapped_self is not None and mapped_self != cand.address:
                        continue
                    compatible = True
                    for ref_from, ref_to in cand.references:
                        mapped_ref = mapping.get(ref_from)
                        if mapped_ref is not None and mapped_ref != ref_to:
                            compatible = False
                            break
                    if compatible:
                        remaining.append(cand)

                if mapped_self is not None and len(remaining) != 1:
                    return failure("function_mismatch")
                if len(remaining) != 1:
                    continue
                chosen = remaining[0]
                add(old_rva, chosen.address)
                selected.add(old_rva)
                for ref_from, ref_to in chosen.references:
                    add(ref_from, ref_to)

            for old_site_rva, site_start, site_offset in sites:
                if site_start in selected:
                    add(old_site_rva, mapping[site_start] + site_offset)

            for t_rva, t_slots in tables:
                if t_rva in checked_tables:
                    continue
                address = mapping.get(t_rva)
                if address is None:
                    slot_idx = -1
                    for idx, slot_old in enumerate(t_slots):
                        if slot_old in mapping:
                            slot_idx = idx
                            break
                    if slot_idx < 0:
                        continue
                    needle = struct.pack("<Q", image.image_base + mapping[t_slots[slot_idx]])
                    found: list[int] = []
                    for section in image.rdata_sections:
                        sec_bytes = image.data[section.offset : section.offset + section.raw_size]
                        pos = sec_bytes.find(needle, 0)
                        while pos >= 0:
                            possible = section.rva + pos - slot_idx * 8
                            if possible >= 0 and table_at(t_slots, possible) is not None:
                                found.append(possible)
                                if len(found) > MAX_CANDIDATES:
                                    break
                            pos = sec_bytes.find(needle, pos + 1)
                        if len(found) > MAX_CANDIDATES:
                            break
                    if len(found) != 1:
                        continue
                    address = found[0]

                values = table_at(t_slots, address)
                if values is None:
                    return failure("vtable_mismatch")
                add(t_rva, address)
                for slot_old, slot_val in zip(t_slots, values):
                    add(slot_old, slot_val)
                checked_tables.add(t_rva)

            for old_leaf, leaf_pattern in leaf_map.items():
                if old_leaf not in mapping or old_leaf in checked_leaves:
                    continue
                matched_leaf = _match_pattern(image, leaf_pattern, mapping[old_leaf])
                if matched_leaf is None:
                    return failure("leaf_mismatch")
                for ref_from, ref_to in matched_leaf.references:
                    add(ref_from, ref_to)
                checked_leaves.add(old_leaf)

            after = len(mapping) + len(selected) + len(checked_leaves) + len(checked_tables)
            if before == after:
                break

        for old_rva in functions:
            if old_rva in mapping and old_rva not in selected:
                return failure("unverified_function")

        unresolved = tuple(
            name for name, old_rva in recipe["anchors"].items() if old_rva not in mapping
        )
        if (
            unresolved
            or len(checked_tables) != len(tables)
            or len(checked_leaves) != len(leaf_map)
        ):
            return failure("unresolved", unresolved=unresolved)

        relocated_layout = _relocate_layout(recipe["layout"], mapping)
        extract_receipt_context_layout(relocated_layout)
        resolved_anchors = {
            name: mapping[old_rva] for name, old_rva in recipe["anchors"].items()
        }
        return AbiResolutionResult(
            ok=True,
            reason=None,
            recipe_id=recipe_id,
            identity=image.identity,
            anchors=resolved_anchors,
            layout=relocated_layout,
            relocations=dict(mapping),
            unresolved=(),
            version_matching=False,
            native_executed=False,
        )
    except _AbiReferenceConflictError:
        return failure("ABI_REFERENCE_CONFLICT")
    except _AbiReferenceInvalidError:
        return failure("ABI_REFERENCE_INVALID")


def resolve_abi(
    image_or_bytes: ParsedPeImage | bytes | bytearray | memoryview,
    catalog: dict[str, Any],
) -> AbiResolutionResult:
    """Resolve a PE64 image against all recipes in `catalog`.

    Requires exactly one unique `(anchors, layout)` interpretation across all
    matching recipes:
    - 0 matches -> `AbiResolutionResult(ok=False, reason="abi_unresolved", ...)`
    - >1 distinct interpretations -> `AbiResolutionResult(ok=False, reason="ambiguous_abi", ...)`
    - 1 unique interpretation -> `AbiResolutionResult(ok=True, ...)`
    """
    if (
        not isinstance(catalog, dict)
        or catalog.get("schema") != "wechat-abi-fingerprints-v1"
        or catalog.get("versionMatching") is not False
        or not isinstance(catalog.get("recipes"), list)
        or not _is_int_in_range(len(catalog["recipes"]), 1, MAX_RECIPES)
    ):
        _raise_invalid_image("ABI 目录格式或版本匹配标志无效")

    started = time.perf_counter()
    image = (
        image_or_bytes
        if isinstance(image_or_bytes, ParsedPeImage)
        else parse_pe_image(image_or_bytes)
    )

    interpretations: dict[str, AbiResolutionResult] = {}
    matched_count = 0
    for recipe in catalog["recipes"]:
        result = resolve_recipe(image, recipe)
        if result.ok:
            matched_count += 1
            key = json.dumps(
                [result.anchors, result.layout],
                sort_keys=True,
                separators=(",", ":"),
            )
            interpretations[key] = result

    elapsed_ms = (time.perf_counter() - started) * 1000.0
    if len(interpretations) != 1:
        return AbiResolutionResult(
            ok=False,
            reason="ambiguous_abi" if matched_count > 0 else "abi_unresolved",
            recipe_id=None,
            identity=image.identity,
            anchors={},
            layout={},
            relocations={},
            unresolved=(),
            version_matching=False,
            native_executed=False,
            elapsed_ms=elapsed_ms,
        )

    winner = next(iter(interpretations.values()))
    return AbiResolutionResult(
        ok=True,
        reason=None,
        recipe_id=winner.recipe_id,
        identity=winner.identity,
        anchors=winner.anchors,
        layout=winner.layout,
        relocations=winner.relocations,
        unresolved=(),
        version_matching=False,
        native_executed=False,
        elapsed_ms=elapsed_ms,
    )


def resolve_abi_strict(
    image_or_bytes: ParsedPeImage | bytes | bytearray | memoryview,
    catalog: dict[str, Any],
) -> AbiResolutionResult:
    """Fail-closed ABI resolution raising Spec 7.2 errors on unsupported/ambiguous images."""
    result = resolve_abi(image_or_bytes, catalog)
    if result.ok:
        return result
    if result.reason == "abi_unresolved":
        raise NativeAbiUnsupportedError(
            "当前本地 Weixin.dll 未匹配到任何结构化 ABI 规则",
            stage="abi.resolve",
            native_code="ABI_UNRESOLVED",
        )
    raise NativeAbiUnverifiedError(
        "当前本地 Weixin.dll 匹配到多个冲突的 ABI 解释，已拒绝继续",
        stage="abi.resolve",
        native_code="ABI_AMBIGUOUS",
    )


__all__ = [
    "ParsedPeImage",
    "PeSection",
    "extract_receipt_context_layout",
    "parse_pe_image",
    "read_verified_pe_image",
    "resolve_abi",
    "resolve_abi_strict",
    "resolve_recipe",
    "validate_module_path",
]
