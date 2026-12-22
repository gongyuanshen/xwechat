"""Account-owned journals and staged files for background chat exports."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import tempfile

from .archive_checksums import _safe_path
from .chat_export_layout import DIRECTORY_LAYOUTS, is_flat_document, is_type_media
from .snapshot_registry import SnapshotRegistryError, _check_ancestors


class ChatExportQueueConflict(RuntimeError):
    pass


class ChatExportQueueSettingsError(RuntimeError):
    def __init__(self, path: Path, *, invalid: bool):
        self.invalid = invalid
        super().__init__(f"{'Invalid' if invalid else 'Unreadable'} chat export queue concurrency: {path}")


def queue_root(account_dir: Path) -> Path:
    return account_dir.parents[1] / "exports" / account_dir.name / ".chat-export-jobs"


def result_path(job_dir: Path) -> Path:
    path = job_dir / "result.zip"
    _check_ancestors(path)
    return path


def is_sha256(value: object) -> bool:
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def managed_path(value: str, *, layout=None) -> str:
    path = _safe_path(value)
    if layout is not None and layout not in DIRECTORY_LAYOUTS:
        raise ValueError("Invalid chat export directory layout.")
    if not ((layout == "by-type" and (is_type_media(path) or (path.startswith("texts/") and is_flat_document(path))))
            or (layout == "root-by-conversation" and "/" not in path and is_flat_document(path)) or path.startswith(
        ("conversations/", "assets/", "avatars/", "media/", "fonts/", "wxemoji/")
    ) or path in {
        "manifest.json", "report.json", "index.html", "index.xlsx",
    }):
        raise ValueError(f"Not a managed incremental export path: {path}")
    return path


def stage_path(job_dir: Path) -> Path:
    path = job_dir / "staged"
    _check_ancestors(path)
    return path


def read_baseline_input(job_dir: Path) -> dict:
    path = job_dir / "baseline.json"
    _check_ancestors(path)
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not data:
        raise ValueError("后台增量任务的原始基线记录损坏。")
    return data


def clear_stage(job_dir: Path) -> None:
    path = stage_path(job_dir)
    if path.exists():
        shutil.rmtree(path)


def staged_file_paths(job_dir: Path, manifest: dict, state_file: str) -> dict[str, Path]:
    root = stage_path(job_dir)
    state = manifest["state"]
    previous = manifest["previousBaselineSha256"]
    expected = previous if state["unchanged"] else state["sha256"]
    if (previous is not None and not is_sha256(previous)) or not is_sha256(expected) or expected != manifest["resultBaselineSha256"]:
        raise ValueError("Invalid background incremental baseline receipt.")
    seen = set()
    layout = manifest.get("directoryLayout")
    for path in manifest["stale"]:
        folded = managed_path(path, layout=layout).casefold()
        if folded in seen:
            raise ValueError("Duplicate stale background incremental path.")
        seen.add(folded)
    result = {}
    for item in [*manifest["files"], state]:
        path = item["path"]
        if item is state:
            if path != state_file:
                raise ValueError("Invalid background incremental state path.")
        else:
            managed_path(path, layout=layout)
        file_id, size = item["fileId"], item["size"]
        if (not isinstance(file_id, str) or not re.fullmatch(r"[0-9a-f]{32}", file_id)
                or not is_sha256(item["sha256"]) or type(size) is not int or size < 0
                or file_id in result or path.casefold() in seen):
            raise ValueError("Invalid or duplicate background incremental file entry.")
        destination = root / Path(path)
        _check_ancestors(destination)
        if not destination.is_file() or destination.stat().st_size != size:
            raise ValueError(f"Background incremental stage is missing or damaged: {path}")
        seen.add(path.casefold())
        result[file_id] = destination
    return result


def job_records(account_dir: Path):
    root = queue_root(account_dir)
    _check_ancestors(root)
    for job_dir in sorted(root.glob("*")):
        if not re.fullmatch(r"[0-9a-f]{12}", job_dir.name):
            continue
        path = job_dir / "job.json"
        _check_ancestors(path)
        if not path.exists() and not any((job_dir / name).exists() for name in ("result.zip", "result.part")):
            # An interrupted first journal write never admitted the job.
            continue
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or (data.get("version"), data.get("id"), data.get("account")) != (
            1, job_dir.name, account_dir.name
        ):
            raise ValueError(f"Invalid chat export job record: {path}")
        yield job_dir, data


def write_record(path: Path, data: dict, *, create_parent: bool = False) -> None:
    _check_ancestors(path)
    if create_parent:
        path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as file:
        temp = Path(file.name)
        try:
            json.dump(data, file, ensure_ascii=False, separators=(",", ":"))
            file.flush()
            os.fsync(file.fileno())
        except BaseException:
            file.close()
            temp.unlink(missing_ok=True)
            raise
    try:
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def queue_concurrency(path: Path) -> int:
    try:
        _check_ancestors(path)
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return 1
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise ChatExportQueueSettingsError(path, invalid=True) from exc
    except (OSError, SnapshotRegistryError) as exc:
        raise ChatExportQueueSettingsError(path, invalid=False) from exc
    value = data.get("concurrency") if isinstance(data, dict) else None
    if type(value) is not int or not 1 <= value <= 5:
        raise ChatExportQueueSettingsError(path, invalid=True)
    return value
