import hashlib
import json
from pathlib import Path
import subprocess
import sys

import pytest

from wechat_decrypt_tool import chat_native_folder_commit as native
from wechat_decrypt_tool.chat_export_queue import ChatExportQueueConflict
from wechat_decrypt_tool.chat_native_folder_commit import (
    RESERVED_LOCK, STATE_FILE_NAME, apply_native_folder, bind_native_target, verify_native_input, verify_native_receipt,
)
from wechat_decrypt_tool.output_profile_lock import hold_file_lock
from wechat_decrypt_tool.snapshot_registry import SnapshotRegistryError


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _metadata(data: bytes) -> dict:
    return {"size": len(data), "sha256": _digest(data)}


def _stage(path: Path, files: dict[str, bytes], *, changed=None, stale=(), unchanged=False, indent=None):
    path.mkdir()
    state = json.dumps({"files": {name: _metadata(data) for name, data in files.items()}}, indent=indent).encode()
    payloads = []
    staged = {}
    for index, name in enumerate(files if changed is None else changed):
        data = files[name]
        file_id = str(index)
        source = path / file_id
        source.write_bytes(data)
        staged[file_id] = source
        payloads.append({"fileId": file_id, "path": name, **_metadata(data)})
    state_source = path / "state"
    state_source.write_bytes(state)
    staged["state"] = state_source
    return {"files": payloads, "stale": list(stale), "state": {
        "fileId": "state", "path": STATE_FILE_NAME, **_metadata(state), "unchanged": unchanged,
    }}, staged, state


def test_commits_baseline_last_and_keeps_staged_sources(tmp_path, monkeypatch):
    selected = tmp_path / "chosen"
    selected.mkdir()
    target = selected / "chat"
    manifest, staged, state = _stage(tmp_path / "stage", {"conversations/chat/messages.json": b"messages"})
    binding = bind_native_target(selected, target, None)
    receipts = []
    seen = []
    publish = native._publish_temp_file

    def observe(source, destination, *, overwrite):
        seen.append((destination.name, (target / STATE_FILE_NAME).exists()))
        publish(source, destination, overwrite=overwrite)

    monkeypatch.setattr(native, "_publish_temp_file", observe)
    assert apply_native_folder(binding, manifest, staged, (), before_writes=receipts.append) == target
    assert seen == [("messages.json", False), (STATE_FILE_NAME, False)]
    assert (target / STATE_FILE_NAME).read_bytes() == state
    assert (target / "conversations/chat/messages.json").read_bytes() == b"messages"
    assert staged["0"].read_bytes() == b"messages"
    assert verify_native_receipt(binding, receipts[0]) == target


def test_no_change_preserves_original_baseline_bytes_and_media(tmp_path):
    target = tmp_path / "chosen"
    target.mkdir()
    media = target / "media"
    media.mkdir()
    photo = media / "one.png"
    photo.write_bytes(b"photo")
    baseline = target / STATE_FILE_NAME
    original = json.dumps({"files": {"media/one.png": _metadata(b"photo")}}, indent=3).encode()
    baseline.write_bytes(original)
    initial_timestamps = (baseline.stat().st_mtime_ns, photo.stat().st_mtime_ns)
    manifest, staged, generated = _stage(tmp_path / "stage", {"media/one.png": b"photo"}, changed=[], unchanged=True)
    assert generated != original
    binding = bind_native_target(target, target, _digest(original))
    receipts = []
    apply_native_folder(binding, manifest, staged, ("media/one.png",), before_writes=receipts.append)
    assert (baseline.read_bytes(), receipts[0]["resultBaselineSha256"]) == (original, _digest(original))
    assert (baseline.stat().st_mtime_ns, photo.stat().st_mtime_ns) == initial_timestamps
    assert verify_native_receipt(binding, receipts[0]) == target
    photo.unlink()
    with pytest.raises(ChatExportQueueConflict, match="未变更"):
        verify_native_receipt(binding, receipts[0])


def test_collision_and_baseline_conflict_detected_before_managed_writes(tmp_path):
    target = tmp_path / "chosen"
    target.mkdir()
    baseline = target / STATE_FILE_NAME
    old_file = target / "manifest.json"
    old_file.write_bytes(b"old summary")
    old_state = json.dumps({"files": {"manifest.json": _metadata(b"old summary")}}).encode()
    baseline.write_bytes(old_state)
    unowned_file = target / "media" / "image.png"
    unowned_file.parent.mkdir()
    unowned_file.write_bytes(b"owner's photo")
    binding = bind_native_target(target, target, _digest(old_state))
    manifest, staged, _ = _stage(
        tmp_path / "stage", {"manifest.json": b"new summary", "media/image.png": b"new photo"},
    )
    with pytest.raises(ChatExportQueueConflict, match="不会覆盖"):
        apply_native_folder(binding, manifest, staged, ("manifest.json",))
    assert old_file.read_bytes() == b"old summary"
    assert unowned_file.read_bytes() == b"owner's photo"
    baseline.write_bytes(old_state + b" ")
    with pytest.raises(ChatExportQueueConflict, match="基线已变更"):
        apply_native_folder(binding, manifest, staged, ("manifest.json",))
    assert baseline.read_bytes() == old_state + b" "


def test_stale_detection_rejects_directories_before_any_replace(tmp_path):
    target = tmp_path / "chosen"
    target.mkdir()
    old_state = json.dumps({"files": {"manifest.json": _metadata(b"old")}}).encode()
    (target / STATE_FILE_NAME).write_bytes(old_state)
    (target / "manifest.json").mkdir()
    binding = bind_native_target(target, target, _digest(old_state))
    manifest, staged, _ = _stage(tmp_path / "stage", {"report.json": b"new"}, stale=("manifest.json",))
    with pytest.raises(ChatExportQueueConflict, match="不是普通文件"):
        apply_native_folder(binding, manifest, staged, ("manifest.json",))
    assert not (target / "report.json").exists()
    assert (target / "manifest.json").is_dir()


def test_owned_stale_file_is_removed_without_touching_unrelated_file(tmp_path):
    target = tmp_path / "chosen"
    target.mkdir()
    old_state = json.dumps({"files": {"manifest.json": _metadata(b"old")}}).encode()
    (target / STATE_FILE_NAME).write_bytes(old_state)
    (target / "manifest.json").write_bytes(b"old")
    user_file = target / "keep.me"
    user_file.write_bytes(b"not managed by xwechat")
    binding = bind_native_target(target, target, _digest(old_state))
    manifest, staged, state = _stage(tmp_path / "stage", {"report.json": b"new"}, stale=("manifest.json",))
    receipts = []
    apply_native_folder(binding, manifest, staged, ("manifest.json",), before_writes=receipts.append)
    assert not (target / "manifest.json").exists()
    assert (target / "report.json").read_bytes() == b"new"
    assert (target / STATE_FILE_NAME).read_bytes() == state
    assert user_file.read_bytes() == b"not managed by xwechat"
    assert verify_native_receipt(binding, receipts[0]) == target


def test_tampered_stage_same_length_rejected_before_writing(tmp_path):
    target = tmp_path / "chosen"
    target.mkdir()
    binding = bind_native_target(target, target, None)
    manifest, staged, _ = _stage(tmp_path / "stage", {"manifest.json": b"old", "report.json": b"new"})
    staged["1"].write_bytes(b"bad")
    with pytest.raises(ChatExportQueueConflict, match="未通过增量校验"):
        apply_native_folder(binding, manifest, staged, ())
    assert not (target / "manifest.json").exists()
    assert not (target / "report.json").exists()
    assert not (target / STATE_FILE_NAME).exists()


def test_commit_lock_and_expired_authorization(tmp_path):
    target = tmp_path / "chosen"
    target.mkdir()
    manifest, staged, _ = _stage(tmp_path / "stage", {"manifest.json": b"new"})
    binding = bind_native_target(target, target, None)
    with hold_file_lock(target / RESERVED_LOCK, conflict="unexpected fixture contention"):
        with pytest.raises(ChatExportQueueConflict, match="已.*同一目录"):
            apply_native_folder(binding, manifest, staged, ())
    with pytest.raises(ChatExportQueueConflict, match="授权"):
        apply_native_folder(binding, manifest, staged, (), authorize=lambda _operation: False)
    assert not (target / "manifest.json").exists()
    assert not (target / STATE_FILE_NAME).exists()
    assert list(target.iterdir()) == [target / RESERVED_LOCK]


def test_reselected_paths_and_links_do_not_recreate_or_redirect(tmp_path):
    selected = tmp_path / "chosen"
    selected.mkdir()
    target = selected / "chat"
    binding = bind_native_target(selected, target, None)
    selected.rename(tmp_path / "original")
    with pytest.raises(ChatExportQueueConflict, match="已移除"):
        verify_native_input(binding)
    assert not selected.exists()
    selected.mkdir()
    redirected = tmp_path / "redirected"
    redirected.mkdir()
    try:
        target.symlink_to(redirected, target_is_directory=True)
    except OSError as error:
        pytest.skip(f"directory symlink capability unavailable: {error}")
    with pytest.raises(SnapshotRegistryError, match="cannot contain links"):
        bind_native_target(selected, target, None)
    assert not list(redirected.iterdir())


def test_interrupted_native_write_does_not_replay_or_prove_completed(tmp_path, monkeypatch):
    target = tmp_path / "chosen"
    target.mkdir()
    manifest, staged, _ = _stage(tmp_path / "stage", {"manifest.json": b"new"})
    binding = bind_native_target(target, target, None)
    receipts = []
    publish = native._publish_temp_file

    def interrupted(source, destination, *, overwrite):
        if destination.name == STATE_FILE_NAME:
            raise PermissionError("simulated interrupted baseline write")
        publish(source, destination, overwrite=overwrite)

    monkeypatch.setattr(native, "_publish_temp_file", interrupted)
    with pytest.raises(PermissionError, match="simulated"):
        apply_native_folder(binding, manifest, staged, (), before_writes=receipts.append)
    with pytest.raises(ChatExportQueueConflict, match="基线已变更"):
        verify_native_receipt(binding, receipts[0])
    assert (target / "manifest.json").read_bytes() == b"new"
    assert not (target / STATE_FILE_NAME).exists()
    assert not list(target.rglob("*.part"))


def test_lock_conflicts_with_another_process(tmp_path):
    target = tmp_path / "chosen"
    target.mkdir()
    command = (
        "import sys\n"
        "from pathlib import Path\n"
        "from wechat_decrypt_tool.output_profile_lock import hold_file_lock, OutputProfileInUse\n"
        "try:\n"
        "    with hold_file_lock(Path(sys.argv[1]), conflict='fixture held'):\n"
        "        pass\n"
        "except OutputProfileInUse:\n"
        "    sys.exit(7)\n"
    )
    lock = target / RESERVED_LOCK
    with hold_file_lock(lock, conflict="unexpected fixture contention"):
        held = subprocess.run([sys.executable, "-c", command, str(lock)], capture_output=True, timeout=10)
    assert held.returncode == 7, held.stderr
    free = subprocess.run([sys.executable, "-c", command, str(lock)], capture_output=True, timeout=10)
    assert free.returncode == 0, free.stderr
