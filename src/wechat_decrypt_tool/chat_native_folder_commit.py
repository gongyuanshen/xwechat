"""Guard native incremental folder publication and verify interrupted commits without replay."""

from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import stat
import tempfile

from .chat_export_queue import ChatExportQueueConflict, is_sha256, managed_path
from .export_crypto import _publish_temp_file
from .output_profile_lock import OutputProfileInUse, hold_file_lock
from .snapshot_registry import SnapshotRegistryError, _check_ancestors


STATE_FILE_NAME = ".wechat-chat-export.json"
RESERVED_LOCK = ".xwechat-chat-export.lock"


def _require_selected_path(path: Path) -> None:
    if not path.is_absolute() or ".." in path.parts:
        raise ValueError("增量导出需要已选择的绝对目录。")
    _check_ancestors(path)


def _directory_identity(path: Path) -> list[int] | None:
    _check_ancestors(path)
    try:
        info = path.stat()
    except FileNotFoundError:
        return None
    if not stat.S_ISDIR(info.st_mode) or not info.st_ino:
        raise ChatExportQueueConflict(f"无法确认增量目录身份：{path}")
    return [info.st_dev, info.st_ino]


def _file_info(path: Path) -> os.stat_result | None:
    _check_ancestors(path)
    try:
        info = path.stat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode):
        raise ChatExportQueueConflict(f"增量文件路径不是普通文件：{path}")
    return info


def _read_baseline(target: Path) -> bytes | None:
    path = target / STATE_FILE_NAME
    if _file_info(path) is None:
        return None
    return path.read_bytes()


def _baseline_sha(data: bytes | None) -> str | None:
    return None if data is None else hashlib.sha256(data).hexdigest()


def _require_baseline(target: Path, expected: str | None) -> bytes | None:
    baseline = _read_baseline(target)
    if _baseline_sha(baseline) != expected:
        raise ChatExportQueueConflict("增量目录基线已变更；请重新选择并发起任务。")
    return baseline


def _valid_identity(value: object) -> bool:
    return (isinstance(value, list) and len(value) == 2
            and all(type(part) is int for part in value) and value[0] >= 0 and value[1] > 0)


def _target(binding: dict) -> Path:
    selected, target = Path(binding["selected"]), Path(binding["target"])
    _require_selected_path(selected)
    _require_selected_path(target)
    if target != selected and target.parent != selected:
        raise ValueError("增量输出必须位于已选择的目录或其直接子目录。")
    if not _valid_identity(binding["selectedIdentity"]) or (
        binding["targetIdentity"] is not None and not _valid_identity(binding["targetIdentity"])
    ):
        raise ValueError("无效的增量目录身份。")
    if _directory_identity(selected) != binding["selectedIdentity"]:
        raise ChatExportQueueConflict("所选父目录已移除或被替换；不会重新创建旧位置。")
    return target


def bind_native_target(selected: Path, target: Path, previous_sha256: str | None) -> dict:
    _require_selected_path(selected)
    _require_selected_path(target)
    if previous_sha256 is not None and not is_sha256(previous_sha256):
        raise ValueError("无效的增量基线摘要。")
    selected_identity = _directory_identity(selected)
    if selected_identity is None:
        raise ChatExportQueueConflict("所选增量目录不存在。")
    binding = {
        "selected": str(selected), "target": str(target),
        "selectedIdentity": selected_identity, "targetIdentity": _directory_identity(target),
        "previousBaselineSha256": previous_sha256,
    }
    verify_native_input(binding)
    return binding


def _verify_bound_input(binding: dict) -> tuple[Path, list[int] | None, bytes | None]:
    target = _target(binding)
    actual = _directory_identity(target)
    expected = binding["targetIdentity"]
    if expected is not None and actual != expected:
        raise ChatExportQueueConflict("原增量目录已移除或被替换。")
    baseline = _require_baseline(target, binding["previousBaselineSha256"])
    if actual is not None and baseline is None and any(
        entry.name != RESERVED_LOCK or _file_info(entry) is None for entry in target.iterdir()
    ):
        raise ChatExportQueueConflict("增量目录没有可确认的基线，且包含未受管理的文件。")
    return target, actual, baseline


def verify_native_input(binding: dict) -> Path:
    return _verify_bound_input(binding)[0]


@contextmanager
def _commit_lock(target: Path, *, create: bool = True):
    path = target / RESERVED_LOCK
    _file_info(path)
    try:
        with hold_file_lock(path, conflict="已有增量导出正在写入同一目录。", create=create):
            yield
    except OutputProfileInUse as error:
        raise ChatExportQueueConflict(str(error)) from error


def _entry_spec(item: dict) -> dict:
    if not is_sha256(item["sha256"]) or type(item["size"]) is not int or item["size"] < 0:
        raise ValueError("增量提交包含无效的文件摘要。")
    return {key: item[key] for key in ("path", "size", "sha256")}


def _verify_file(path: Path, spec: dict) -> None:
    info = _file_info(path)
    if info is not None and info.st_size == spec["size"]:
        with path.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() == spec["sha256"]:
                return
    raise ChatExportQueueConflict(f"文件缺失或未通过增量校验：{path}")


def _unique_paths(paths, *, layout=None) -> None:
    paths = [managed_path(path, layout=layout) for path in paths]
    folded = {path.casefold() for path in paths}
    if len(folded) != len(paths) or any(
        parent.as_posix() in folded for path in folded for parent in PurePosixPath(path).parents
    ):
        raise ValueError("增量提交包含重复或冲突的路径。")


def _baseline_files(baseline: bytes | None, layout) -> dict:
    if baseline is None:
        return {}
    state = json.loads(baseline)
    if state.get("config", {}).get("directoryLayout") != layout:
        raise ChatExportQueueConflict("增量基线的目录布局与任务不一致。")
    files = state["files"]
    if not isinstance(files, dict):
        raise ValueError("增量基线的文件记录无效。")
    _unique_paths(files, layout=layout)
    return files


def _copy_publish(source: Path, destination: Path, spec: dict, *, overwrite: bool, authorize) -> None:
    descriptor = pending = None

    def create_temp() -> None:
        nonlocal descriptor, pending
        _check_ancestors(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        descriptor, name = tempfile.mkstemp(dir=destination.parent, prefix=".xwechat-chat-", suffix=".part")
        pending = Path(name)

    try:
        authorize(create_temp)
        with os.fdopen(descriptor, "wb", buffering=0) as stream:
            descriptor = None
            with source.open("rb") as original:
                while chunk := original.read(1024 * 1024):
                    def store(chunk: bytes = chunk) -> None:
                        if stream.write(chunk) != len(chunk):
                            raise OSError(f"Could not write the complete staged export block: {pending}")

                    authorize(store)
            os.fsync(stream.fileno())
        _verify_file(pending, spec)

        def publish() -> None:
            _file_info(destination)
            _publish_temp_file(pending, destination, overwrite=overwrite)

        authorize(publish)
    finally:
        if descriptor is not None:
            os.close(descriptor)
        if pending is not None:
            pending.unlink(missing_ok=True)


def apply_native_folder(binding: dict, manifest: dict, staged_files: dict[str, Path], old_paths, *,
                        before_writes=None, authorize=None, on_file_error=None) -> Path:
    target = verify_native_input(binding)

    def apply(operation) -> None:
        if authorize is None:
            operation()
        elif authorize(operation) is False:
            raise ChatExportQueueConflict("增量提交的授权已失效。")

    if not target.exists():
        apply(lambda: target.mkdir(exist_ok=True))
    with _commit_lock(target):
        _, target_identity, baseline = _verify_bound_input(binding)
        if target_identity is None:
            raise ChatExportQueueConflict("增量提交目录已离线。")
        previous = binding["previousBaselineSha256"]
        layout = manifest.get("directoryLayout")
        owned = set(_baseline_files(baseline, layout))
        if owned != set(old_paths):
            raise ChatExportQueueConflict("入队时的受管理文件与当前增量基线不一致。")

        state = manifest["state"]
        if state["path"] != STATE_FILE_NAME or type(state["unchanged"]) is not bool:
            raise ValueError("无效的增量提交基线。")
        state_spec = _entry_spec(state)
        state_path = Path(staged_files[state["fileId"]])
        _verify_file(state_path, state_spec)
        files = [_entry_spec(item) for item in manifest["files"]]
        stale = manifest["stale"]
        _unique_paths([item["path"] for item in files] + stale, layout=layout)
        changed = {item["path"] for item in files}
        if state["unchanged"] and (previous is None or files or stale):
            raise ValueError("无变更增量提交包含了待写文件。")
        new_files = _baseline_files(baseline if state["unchanged"] else state_path.read_bytes(), layout)
        if not changed.issubset(new_files) or set(stale) != owned - set(new_files):
            raise ChatExportQueueConflict("增量提交清单与新旧基线的文件归属不一致。")
        for path, spec in new_files.items():
            info = _file_info(target / path)
            if path not in changed and (path not in owned or info is None or info.st_size != spec["size"]):
                raise ChatExportQueueConflict(f"受管理文件已变化或缺失，请重新发起增量导出：{path}")
        for entry, spec in zip(manifest["files"], files, strict=True):
            path = spec["path"]
            if any(new_files[path][key] != spec[key] for key in ("size", "sha256")):
                raise ChatExportQueueConflict(f"文件与新基线摘要不一致：{path}")
            if _file_info(target / path) is not None and path not in owned:
                raise ChatExportQueueConflict(f"不会覆盖未受管理的文件：{path}")
            _verify_file(Path(staged_files[entry["fileId"]]), spec)
        for path in stale:
            _file_info(target / path)

        result = previous if state["unchanged"] else state_spec["sha256"]
        _require_baseline(target, previous)
        if _directory_identity(target) != target_identity:
            raise ChatExportQueueConflict("增量提交目录在检查期间已被替换。")
        if before_writes is not None:
            before_writes({
                "targetIdentity": target_identity, "resultBaselineSha256": result,
                "files": files, "stale": stale,
                **({"directoryLayout": layout} if layout is not None else {}),
            })
        for entry, spec in zip(manifest["files"], files, strict=True):
            relative = spec["path"]
            source = Path(staged_files[entry["fileId"]])
            try:
                _copy_publish(source, target / relative, spec, overwrite=relative in owned, authorize=apply)
            except OSError as exc:
                if on_file_error is not None and exc.filename != str(source):
                    on_file_error(relative, exc)
                raise
        for path in stale:
            def remove(destination: Path = target / path) -> None:
                if _file_info(destination) is not None:
                    destination.unlink()

            apply(remove)
        if not state["unchanged"]:
            _require_baseline(target, previous)
            _copy_publish(state_path, target / STATE_FILE_NAME, state_spec,
                          overwrite=previous is not None, authorize=apply)
    return target


def verify_native_receipt(binding: dict, receipt: dict) -> Path:
    target = _target(binding)
    if not _valid_identity(receipt["targetIdentity"]) or _directory_identity(target) != receipt["targetIdentity"] or (
        binding["targetIdentity"] is not None and receipt["targetIdentity"] != binding["targetIdentity"]
    ):
        raise ChatExportQueueConflict("提交回执中的原增量目录已变更。")
    expected = receipt["resultBaselineSha256"]
    if not is_sha256(expected):
        raise ValueError("增量提交回执缺少有效的基线摘要。")
    files = [_entry_spec(item) for item in receipt["files"]]
    stale = receipt["stale"]
    layout = receipt.get("directoryLayout")
    _unique_paths([item["path"] for item in files] + stale, layout=layout)
    with _commit_lock(target, create=False):
        if _directory_identity(target) != receipt["targetIdentity"]:
            raise ChatExportQueueConflict("提交回执中的原增量目录已变更。")
        baseline = _baseline_files(_require_baseline(target, expected), layout)
        changed = {spec["path"]: spec for spec in files}
        if not changed.keys() <= baseline.keys():
            raise ChatExportQueueConflict("提交回执与增量基线的文件归属不符。")
        for path, metadata in baseline.items():
            if (spec := changed.get(path)) is None:
                info = _file_info(target / path)
                if info is None or info.st_size != metadata["size"]:
                    raise ChatExportQueueConflict(f"未变更文件已丢失或大小不同：{path}")
                continue
            if any(metadata[key] != spec[key] for key in ("size", "sha256")):
                raise ChatExportQueueConflict(f"提交回执与基线文件摘要不符：{path}")
            _verify_file(target / path, spec)
        for path in stale:
            if path in baseline or _file_info(target / path) is not None:
                raise ChatExportQueueConflict(f"旧文件未完成清理：{path}")
    return target


def verify_native_baseline(binding: dict, expected_sha256: str | None = None) -> dict:
    """Verify a native incremental folder's identity, baseline JSON, and every managed file."""
    target = _target(binding)
    actual_target_identity = _directory_identity(target)
    if actual_target_identity is None:
        raise ChatExportQueueConflict("增量目录不存在或已移除。")
    if binding.get("targetIdentity") is not None and actual_target_identity != binding["targetIdentity"]:
        raise ChatExportQueueConflict("原增量目录已移除或被替换。")
    if expected_sha256 is not None and not is_sha256(expected_sha256):
        raise ValueError("无效的增量基线摘要。")
    with _commit_lock(target, create=False):
        if _directory_identity(target) != actual_target_identity:
            raise ChatExportQueueConflict("增量目录在核对期间已被替换。")
        raw_baseline = _read_baseline(target)
        if raw_baseline is None:
            raise ChatExportQueueConflict("增量目录缺少已验证基线文件，请先完成一次手动增量导出。")
        actual_sha = _baseline_sha(raw_baseline)
        if expected_sha256 is not None and actual_sha != expected_sha256:
            raise ChatExportQueueConflict("增量目录基线已变更，请先重新核对。")
        try:
            parsed_state = json.loads(raw_baseline.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ChatExportQueueConflict("增量目录基线文件损坏，无法验证。") from exc
        if not isinstance(parsed_state, dict):
            raise ChatExportQueueConflict("增量目录基线内容格式无效。")
        layout = (parsed_state.get("config") or {}).get("directoryLayout") if isinstance(parsed_state.get("config"), dict) else None
        files = _baseline_files(raw_baseline, layout)
        for path, metadata in files.items():
            if not isinstance(metadata, dict):
                raise ChatExportQueueConflict(f"增量基线文件条目无效：{path}")
            spec = _entry_spec({"path": path, "size": metadata.get("size"), "sha256": metadata.get("sha256")})
            _verify_file(target / path, spec)
    return {
        "selected": str(Path(binding["selected"])),
        "target": str(target),
        "selectedIdentity": list(binding["selectedIdentity"]),
        "targetIdentity": actual_target_identity,
        "baselineSha256": actual_sha,
        "state": parsed_state,
    }


def native_folder_available(binding: dict, receipt: dict) -> bool:
    try:
        return _directory_identity(_target(binding)) == receipt["targetIdentity"]
    except (ChatExportQueueConflict, SnapshotRegistryError):
        # A saved job remains historical even if the user moves or replaces its folder.
        return False
