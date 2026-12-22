"""Exercise actual ZIP and native incremental writers with a shared local attachment."""

from contextlib import closing
from hashlib import md5
import json
import re
import sqlite3
from urllib.parse import unquote
import zipfile

import pytest

from test_chat_export_folder_queue import finished_workers
from test_chat_export_formats import ACCOUNT, BASE, PEER, SECOND, SID, _add_images, rig
from test_chat_export_native_queue import destination, _native, _verified_folder
from test_chat_export_queue import TIMEOUT, _admitted_epoch, _join, _release_next, _submit, checksums_gate
from wechat_decrypt_tool.archive_checksums import validate_zip_checksums
from wechat_decrypt_tool.chat_export_service import ChatExportManager
from wechat_decrypt_tool.chat_incremental_export import ChatIncrementalError, STATE_FILE_NAME


LAYOUTS = ("by-type", "root-by-conversation", "by-conversation")


def _attach_to_second(rig):
    png, identifier = _add_images(rig[0])
    with closing(sqlite3.connect(rig[0] / "message_0.db")) as db, db:
        table = "Msg_" + md5(SECOND.encode()).hexdigest()
        db.execute(f"INSERT INTO {table} VALUES (?, ?, 3, ?, 3, ?, ?, NULL)",
                   (2, SID + 30, 2, BASE + 4, f'<msg><img md5="{identifier}" /></msg>'))
    with closing(sqlite3.connect(rig[0] / "contact.db")) as db, db:
        db.execute("UPDATE contact SET remark=? WHERE username=?", ("Layout # percent % fixture", SECOND))
    return png, identifier


def _check_path(layout, document, media, extension):
    if layout == "by-type":
        assert re.fullmatch(rf"texts/[^/]+\.{extension}", document)
        assert re.fullmatch(r"images/[^/]+\.png", media)
    elif layout == "root-by-conversation":
        stem = document.removeprefix("chat-").removesuffix(f".{extension}")
        assert re.fullmatch(rf"chat-[^/]+\.{extension}", document)
        assert re.fullmatch(rf"media/images/{re.escape(stem)}/[^/]+\.png", media)
    else:
        folder = document.rsplit("/", 1)[0]
        assert re.fullmatch(rf"conversations/[^/]+/messages\.{extension}", document)
        assert re.fullmatch(rf"{re.escape(folder)}/media/images/[^/]+\.png", media)


@pytest.mark.parametrize("layout", LAYOUTS)
def test_queued_zip_layout_survives_restart_and_places_shared_media_correctly(rig, checksums_gate, layout):
    png, _ = _attach_to_second(rig)
    manager = ChatExportManager()
    manager.set_queue_concurrency(1)
    job = _submit(manager, directory_layout=layout, usernames=[PEER, SECOND], end_time=BASE + 4,
                  include_media=True, media_kinds=["image"], message_types=["image"])
    worker, release = checksums_gate.get(timeout=TIMEOUT)
    try:
        assert manager.pause_job(job.export_id, account=ACCOUNT)
    finally:
        release.set()
    _join(worker)
    restarted = ChatExportManager()
    reopened = restarted.get_job(job.export_id, account=ACCOUNT, background=True)
    assert reopened.options["directoryLayout"] == layout
    assert reopened.status == "paused"
    assert restarted.resume_job(job.export_id, account=ACCOUNT, authorization_epoch=_admitted_epoch())
    _release_next(checksums_gate)
    assert reopened.status == "done", reopened.error
    with zipfile.ZipFile(reopened.zip_path) as archive:
        names = validate_zip_checksums(archive)
        assert json.loads(archive.read("manifest.json"))["options"]["directoryLayout"] == layout
        documents = [name for name in names if name.endswith(".json") and name not in {"manifest.json", "report.json"}
                     and not name.endswith("/meta.json")]
        assert len(documents) == 2
        media_paths = set()
        for document in documents:
            messages = json.loads(archive.read(document))["messages"]
            media, = [entry["path"] for message in messages for entry in message.get("offlineMedia", [])]
            _check_path(layout, document, media, "json")
            assert archive.read(media) == png
            media_paths.add(media)
        assert len(media_paths) == (1 if layout == "by-type" else 2)


@pytest.mark.parametrize("layout", LAYOUTS)
def test_staged_browser_delta_reopens_with_original_layout(rig, finished_workers, layout):
    png, identifier = _attach_to_second(rig)
    job = _submit(ChatExportManager(), directory_layout=layout, output_mode="folder",
                  usernames=[SECOND], end_time=BASE + 4,
                  include_media=True, media_kinds=["image"], message_types=["image"])
    finished_workers()
    assert job.status == "awaiting_save", job.error
    restarted = ChatExportManager().get_job(job.export_id, account=ACCOUNT, background=True)
    assert restarted.status == "awaiting_save"
    manifest = restarted.change_manifest
    assert manifest["directoryLayout"] == restarted.options["directoryLayout"] == layout
    state = json.loads(restarted.staged_files[manifest["state"]["fileId"]].read_bytes())
    assert state["config"]["directoryLayout"] == layout
    current, = state["conversations"].values()
    document, = [path for path in current["managedFiles"] if path.endswith(".json") and not path.endswith("/meta.json")]
    media_entry, = [entry for entry in manifest["files"] if entry["path"].endswith(f"/{identifier}.png")]
    _check_path(layout, document, media_entry["path"], "json")
    assert restarted.staged_files[media_entry["fileId"]].read_bytes() == png


@pytest.mark.parametrize("layout", LAYOUTS)
def test_native_html_layout_keeps_links_pagination_and_incremental_ownership(
    rig, destination, finished_workers, layout,
):
    png, identifier = _attach_to_second(rig)
    manager = ChatExportManager()
    options = dict(export_format="html", html_page_size=1, usernames=[PEER, SECOND], end_time=BASE + 20,
                   include_media=True, media_kinds=["image"], message_types=["text", "image"])
    first = _native(manager, destination, directory_layout=layout, **options)
    finished_workers()
    state = _verified_folder(first, destination)
    before = json.loads(state)
    for entry in before["conversations"].values():
        assert entry["session"]["lastTimeText"]
        assert entry["session"]["previewText"]
    media_paths = {relative for relative in before["files"] if relative.endswith(f"/{identifier}.png")}
    assert len(media_paths) == (1 if layout == "by-type" else 2)
    index = (destination / "index.html").read_text(encoding="utf-8")
    documents = [unquote(path) for path in re.findall(r'class="wce-index-item" href="([^"]+)"', index)]
    assert len(documents) == 2
    for document in documents:
        page = destination / document
        html = page.read_text(encoding="utf-8")
        assert (page.parent / unquote(re.search(r'<script[^>]*src="([^"]*chat-export\.js)"', html)[1])).is_file()
        page_meta = json.loads(re.search(r'id="wcePageMeta">([^<]+)', html)[1])
        assert (page.parent / unquote(page_meta["pageFilePrefix"] + "0001.js")).is_file()
        media_urls = re.findall(r'src="([^"]*' + identifier + r'\.png)"', html)
        if not media_urls:
            for previous in (page.parent / unquote(page_meta["pageFilePrefix"])).parent.glob("page-*.js"):
                media_urls.extend(re.findall(r'src=\\"([^"\\]*' + identifier + r'\.png)\\"', previous.read_text(encoding="utf-8")))
        resolved = {(page.parent / unquote(url)).resolve() for url in media_urls}
        media, = resolved
        assert media.read_bytes() == png
        _check_path(layout, document, media.relative_to(destination).as_posix(), "html")
        assert any(document in entry["managedFiles"] for entry in before["conversations"].values())

    second_layout = next(option for option in LAYOUTS if option != layout)
    with pytest.raises(ChatIncrementalError, match="目录布局"):
        _native(manager, destination, directory_layout=second_layout, **options)
    baseline = destination / STATE_FILE_NAME
    assert baseline.read_bytes() == state

    mtimes = {path: (destination / path).stat().st_mtime_ns for path in media_paths}
    noop = _native(ChatExportManager(), destination, **options)
    finished_workers()
    assert noop.options["directoryLayout"] == layout
    assert _verified_folder(noop, destination) == state
    assert noop.incremental["filesChanged"] == 0

    with closing(sqlite3.connect(rig[0] / "message_0.db")) as db, db:
        table = "Msg_" + md5(PEER.encode()).hexdigest()
        db.execute(f"INSERT INTO {table} VALUES (?, ?, 1, ?, 2, ?, ?, NULL)",
                   (90, SID + 90, 90, BASE + 14, "layout fixture appended message"))
    update = _native(manager, destination, **options)
    finished_workers()
    after = json.loads(_verified_folder(update, destination))
    assert update.incremental["messagesAdded"] == 1
    sessions = [entry["session"] for entry in after["conversations"].values()]
    assert next(row for row in sessions if row["username"] == PEER)["previewText"] == "layout fixture appended message"
    catalog = (destination / "assets/chat-sessions.js").read_text(encoding="utf-8")
    for row in sessions:
        assert row["previewText"] in catalog
    assert any("layout fixture appended message" in (destination / document).read_text(encoding="utf-8") for document in documents)
    assert media_paths <= after["files"].keys()
    assert mtimes == {path: (destination / path).stat().st_mtime_ns for path in media_paths}


def test_filtered_legacy_html_needs_explicit_rebuild_to_remove_embedded_previews(
    rig, destination, finished_workers,
):
    manager = ChatExportManager()
    job = _native(manager, destination, export_format="html")
    finished_workers()
    old = json.loads(_verified_folder(job, destination))
    conversation, = old["conversations"].values()
    assert conversation["session"].pop("previewScope") == "exported"
    conversation["session"]["previewText"] = "outside later range"
    baseline = destination / STATE_FILE_NAME
    legacy = json.dumps(old).encode()
    baseline.write_bytes(legacy)
    with pytest.raises(ChatIncrementalError, match="预览"):
        _native(manager, destination, export_format="html")
    assert baseline.read_bytes() == legacy
    rebuilt = _native(manager, destination, export_format="html", background=False, reset_baseline=True)
    finished_workers()
    assert rebuilt.status == "done", rebuilt.error
    assert b"outside later range" not in baseline.read_bytes()
    assert b"identical content" in baseline.read_bytes()
    assert b"outside later range" not in (destination / "assets/chat-sessions.js").read_bytes()


@pytest.mark.parametrize("private", [False, True])
def test_reset_cannot_reuse_a_directory_across_privacy_modes(rig, destination, finished_workers, private):
    manager = ChatExportManager()
    first = _native(manager, destination, privacy_mode=private)
    finished_workers()
    directory = first.folder_path
    assert first.status == "done", first.error
    baseline = directory / STATE_FILE_NAME
    before = baseline.read_bytes()
    with pytest.raises(ChatIncrementalError, match="隐私模式"):
        _native(manager, directory, background=False, privacy_mode=not private, reset_baseline=True)
    assert baseline.read_bytes() == before
