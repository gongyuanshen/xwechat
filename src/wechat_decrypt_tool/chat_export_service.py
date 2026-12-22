from __future__ import annotations

from .data_source import normalize_data_source
from .account_identity import resolve_account_username
from .snapshot_registry import SnapshotRegistryError, _check_ancestors, begin_account_work, resolve_account_database_dir, capture_snapshot_work, start_snapshot_thread

import copy
from contextvars import Context
import functools
import base64
import hashlib
import heapq
import html
import io
import ipaddress
import itertools
import json
import os
import posixpath
import re
import sqlite3
import socket
import tempfile
import threading
import time
import traceback
import uuid
import zipfile
from dataclasses import dataclass, field, replace
from contextlib import ExitStack
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator, Literal, Optional
from urllib.parse import quote, urlencode, urljoin, urlparse
from xml.etree import ElementTree as ET

import requests

from .account_identity import resolve_account_self_rowid, resolve_account_self_username

from .archive_checksums import ArchiveChecksumError, _safe_path as _portable_archive_path, validate_zip_checksums, write_zip_checksums
from .chat_export_queue import (
    ChatExportQueueConflict, ChatExportQueueSettingsError, clear_stage, is_sha256, job_records, queue_concurrency,
    queue_root, read_baseline_input, result_path, stage_path, staged_file_paths, write_record,
)
from .chat_export_layout import DIRECTORY_LAYOUTS, DirectoryLayout, document_path, media_path
from .credential_vault import get_credential_vault
from .chat_native_folder_commit import apply_native_folder, native_folder_available, verify_native_input, verify_native_receipt
from . import independent_html
from .anti_revoke import get_revoked_messages_map, get_revoked_messages_list
from .chat_export_formats import (
    ChatLabJsonlWriter,
    CompactJsonWriter,
    ExportFormat,
    WeCloneCsvWriter,
    validate_chat_export_format,
)
from .chat_helpers import (
    _decode_message_content,
    _decode_sqlite_text,
    _extract_md5_from_packed_info,
    _extract_voice_transcript_from_packed_info,
    _extract_sender_from_group_xml,
    _extract_xml_attr,
    _extract_image_cdn_refs,
    _extract_image_md5_candidates,
    _extract_xml_tag_or_attr,
    _extract_xml_tag_text,
    _format_session_time,
    _infer_message_brief_by_local_type,
    _infer_transfer_status_text,
    _iter_message_db_paths,
    _load_contact_rows,
    _lookup_resource_md5,
    _parse_app_message,
    _parse_location_message,
    _parse_system_message_content,
    _parse_pat_message,
    _build_avatar_url,
    _pick_display_name,
    _quote_ident,
    _resolve_account_dir,
    _resolve_msg_table_name,
    _resource_lookup_chat_id,
    _should_keep_session,
    _split_group_sender_prefix,
    _resolve_msg_table_name_by_map,
)


from .chat_incremental_export import (
    STATE_FILE_NAME,
    ChatFolderContext,
    ChatIncrementalError,
    allocate_conversation_directory,
    build_config as build_incremental_config,
    conversation_key as incremental_conversation_key,
    materialize_folder_archive,
    missing_conversation_keys,
    normalize_pending_media,
    prepare_folder_context,
)
from .logging_config import get_logger
from .ffmpeg_runtime import FfmpegUnavailableError, resolve_ffmpeg_status
from .media_helpers import (
    MediaPathIndex,
    _convert_silk_to_browser_audio,
    _detect_image_media_type,
    _fallback_search_media_by_file_id,
    _read_and_maybe_decrypt_media,
    _resolve_account_db_storage_dir,
    _resolve_account_wxid_dir,
    _resolve_media_path_for_kind,
    _try_find_decrypted_resource,
    _validate_image_bytes,
)
from .perf_trace import create_perf_trace
from .session_last_message import _normalize_preview
from .sqlite_diagnostics import open_sqlite_readonly

from .independent_html import export_css as _export_css


from .export_crypto import (
    _publish_temp_file,
    encrypt_export_file_and_remove_source,
    erase_export_content_key,
)

from .xlsx_export import build_xlsx_workbook
from .key_service import prepare_export_image_keys
from .image_key_memory_scan import ImageKeyScanCancelled

from .voice_transcription import (
    VoiceTranscriptionConfig,
    VoiceTranscriptionError,
    _VoiceTranscriptionCancelled,
    acquire_voice_model_activity,
    capture_voice_transcript_cache_generation,
    get_voice_transcription_service,
    release_voice_model_activity,
)

logger = get_logger(__name__)

ExportScope = Literal["selected", "all", "groups", "singles"]
ChatSource = Literal["auto", "decrypted"]
ExportStatus = Literal["queued", "running", "pausing", "paused", "cancelling", "finalizing", "awaiting_save", "done", "error", "cancelled"]
ExportOutputMode = Literal["zip", "folder"]
MediaKind = Literal["image", "emoji", "video", "video_thumb", "voice", "file"]

_EXPORT_PROGRESS_LOG_INTERVAL = 1000
_EXPORT_SLOW_STEP_MS = 500.0


def _elapsed_ms(started_at: float) -> float:
    return round((time.perf_counter() - started_at) * 1000.0, 1)


def _safe_json_dumps(value: Any) -> str:
    try:
        return json.dumps(value, ensure_ascii=False, default=str)
    except Exception:
        return str(value)


def _extract_safe_failure_origin(exc: BaseException) -> str:
    try:
        frames = traceback.extract_tb(exc.__traceback__)
        if not frames:
            return "unknown"
        chosen = frames[-1]
        for frame in reversed(frames):
            normalized = str(frame.filename or "").replace("\\", "/")
            if "/wechat_decrypt_tool/" in normalized:
                chosen = frame
                break
        return f"{Path(chosen.filename).name}:{chosen.lineno}({chosen.name})"
    except Exception:
        return "unknown"


def _safe_trace(trace_log: Optional[Callable[..., None]], phase: str, **fields: Any) -> None:
    if trace_log is None:
        return
    try:
        trace_log(phase, **fields)
    except Exception:
        pass


def _log_export_slow_step(stage: str, started_at: float, **fields: Any) -> None:
    elapsed = _elapsed_ms(started_at)
    if elapsed < _EXPORT_SLOW_STEP_MS:
        return
    payload = {
        **{key: fields[key] for key in ("scanned", "bytes", "hit", "knownMissing", "streamed") if key in fields},
        "stage": stage,
        "elapsedMs": elapsed,
        "thread": threading.current_thread().name,
    }
    logger.info("chat export slow step %s", _safe_json_dumps(payload))


def _raise_if_job_cancelled(
    job: Any,
    stage: str,
    trace_log: Optional[Callable[..., None]] = None,
    **fields: Any,
) -> None:
    epoch = getattr(job, "authorization_epoch", None)
    if not bool(getattr(job, "cancel_requested", False)) and (
        epoch is None or get_credential_vault().request_epoch_is_current(epoch)
    ):
        return
    export_id = str(getattr(job, "export_id", "") or "")
    payload = {
        **{key: fields[key] for key in ("index", "scanned", "exported", "page", "totalPages") if key in fields},
        "exportId": export_id,
        "stage": stage,
        "thread": threading.current_thread().name,
    }
    _safe_trace(trace_log, "cancel_detected", **payload)
    logger.info("chat export cancel detected %s", _safe_json_dumps(payload))
    raise _JobCancelled()


def _log_writer_progress(
    trace_log: Optional[Callable[..., None]],
    *,
    export_format: str,
    job: Any,
    conv_username: str,
    scanned: int,
    exported: int,
    force: bool = False,
) -> None:
    if not force and (scanned <= 0 or scanned % _EXPORT_PROGRESS_LOG_INTERVAL != 0):
        return
    progress = getattr(job, "progress", None)
    _safe_trace(
        trace_log,
        "writer_progress",
        format=export_format,
        conversation=conv_username,
        scanned=scanned,
        exported=exported,
        messagesExported=int(getattr(progress, "messages_exported", 0) or 0),
        mediaCopied=int(getattr(progress, "media_copied", 0) or 0),
        mediaMissing=int(getattr(progress, "media_missing", 0) or 0),
    )


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


_INVALID_PATH_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def _safe_name(s: str, max_len: int = 80) -> str:
    t = str(s or "").strip()
    if not t:
        return ""
    t = _INVALID_PATH_CHARS.sub("_", t)
    t = re.sub(r"\s+", " ", t).strip()
    if len(t) > max_len:
        t = t[:max_len].rstrip()
    return t


def _resolve_export_output_dir(account_dir: Path, output_dir_raw: Any) -> Path:
    text = str(output_dir_raw or "").strip()
    if not text:
        default_dir = account_dir.parents[1] / "exports" / account_dir.name
        default_dir.mkdir(parents=True, exist_ok=True)
        return default_dir

    out_dir = Path(text).expanduser()
    if not out_dir.is_absolute():
        raise ValueError("output_dir must be an absolute path.")

    try:
        out_dir.mkdir(parents=True, exist_ok=True)
    except Exception as e:
        raise ValueError(f"Failed to prepare output_dir: {e}") from e

    return out_dir.resolve()


class UiAssetsUnavailableError(RuntimeError):
    """UI assets needed for emoji rendering or HTML exports are missing or unreadable."""


_WECHAT_EMOJI_TABLE_RELATIVE = Path("wxemoji") / "wechat-emojis.json"

# Every icon the HTML exporter can reference through `wechat_icon(...)`.
_HTML_EXPORT_WECHAT_ICONS = (
    "WeChat-Icon-Logo.wine.svg",
    "excel.png",
    "overdue.png",
    "pdf.png",
    "wechat-audio-call.svg",
    "wechat-returned.png",
    "wechat-trans-icon1.png",
    "wechat-trans-icon2.png",
    "wechat-trans-icon3.png",
    "wechat-trans-icon4.png",
    "wechat-video-call.svg",
    "word.png",
    "zip.png",
)


def _resolve_ui_public_dir() -> Path:
    """Resolve the UI directory that holds export assets (wxemoji, fonts, WeChat icons).

    `WECHAT_TOOL_UI_DIR` (set by the packaged desktop app) is used as configured.
    Without it, the repository's generated Nuxt output, copied desktop UI, or
    `frontend/public` sources are used, in that order.
    """

    ui_dir_env = os.environ.get("WECHAT_TOOL_UI_DIR", "").strip()
    if ui_dir_env:
        configured = Path(ui_dir_env)
        if not (configured / _WECHAT_EMOJI_TABLE_RELATIVE).is_file():
            raise UiAssetsUnavailableError(
                f"WECHAT_TOOL_UI_DIR 指向的界面资源目录不完整：缺少 {configured / _WECHAT_EMOJI_TABLE_RELATIVE}"
            )
        return configured

    repo_root = Path(__file__).resolve().parents[2]
    candidates = (
        repo_root / "frontend" / ".output" / "public",
        repo_root / "desktop" / "resources" / "ui",
        repo_root / "frontend" / "public",
    )
    for candidate in candidates:
        if (candidate / _WECHAT_EMOJI_TABLE_RELATIVE).is_file():
            return candidate
    checked = "；".join(str(c) for c in candidates)
    raise UiAssetsUnavailableError(
        f"找不到界面资源目录（需要 {_WECHAT_EMOJI_TABLE_RELATIVE}）。已检查：{checked}。"
        "请重新安装应用，或在源码环境中设置 WECHAT_TOOL_UI_DIR。"
    )


_CHAT_HISTORY_URL_TAG_RE = re.compile(r"(?i)<(?:sourceheadurl|cdnurlstring|encrypturlstring|externurl)>(https?://[^<\s]+)<")


def _iter_chat_history_media_refs(record_item: str) -> Iterable[dict[str, str]]:
    """Read declared media types, including XML embedded in nested records.

    Keep the existing record-item video mapping. A declared file extension can
    identify video without guessing between the different favorite numbering
    schemes. Unknown media-bearing types fail instead of trying other decoders.
    """
    if re.search(r"<!\s*(?:DOCTYPE|ENTITY)\b", record_item, re.IGNORECASE):
        raise ValueError("Merged record XML cannot contain document type or entity declarations")
    root = ET.fromstring(record_item)
    for node in root.iter("dataitem"):
        datatype = str(node.get("datatype") or node.findtext("datatype") or "").strip()
        fmt = str(node.findtext("datafmt") or "").strip().lower().lstrip(".")
        nested = node.find("recorditem")
        if nested is None:
            nested = node.find("recordxml")
        if nested is not None and nested.text and nested.text.lstrip().startswith("<"):
            yield from _iter_chat_history_media_refs(nested.text)
        if datatype == "17":
            continue
        kind = {"2": "image", "3": "image", "4": "video", "5": "image", "8": "file", "37": "emoji", "47": "emoji"}.get(datatype, "")
        if fmt == "mp4" and datatype != "8":
            kind = "video"
        md5 = str(node.findtext("fullmd5") or node.findtext("md5") or node.findtext("emoticonmd5") or node.findtext("emojimd5") or "").strip().lower()
        thumb = str(node.findtext("thumbfullmd5") or node.findtext("cdnthumbmd5") or "").strip().lower()
        if datatype == "5" and kind == "image":
            md5 = thumb or md5
            if not md5:
                continue
        if not kind:
            if md5 or thumb:
                raise ValueError(f"Unsupported merged record media type: datatype={datatype}, datafmt={fmt}")
            continue
        for digest in (md5, thumb):
            if digest and not _is_md5(digest):
                raise ValueError(f"Invalid merged record media MD5: {digest}")
        yield {"kind": kind, "md5": md5, "fileId": str(node.get("dataid") or node.findtext("dataid") or "").strip(),
               "serverId": str(node.findtext("fromnewmsgid") or "").strip(),
               "title": str(node.findtext("datatitle") or "").strip()}
        if thumb and kind == "video":
            yield {"kind": "video_thumb", "md5": thumb, "fileId": "", "title": ""}


_VOICE_TRANSCRIPT_EXPORT_CSS = """
/* Optional local voice transcription. Kept in public Python source so the
   private wce_integrity source and its production signing key stay isolated. */
.wechat-voice-wrapper { display: flex; flex-direction: column; width: 100%; position: relative; gap: 6px; }
.wechat-voice-wrapper--received { align-items: flex-start; }
.wechat-voice-wrapper--sent { align-items: flex-end; }
.wechat-voice-transcript {
  width: fit-content;
  max-width: min(404px, 100%);
  padding: 8px 12px;
  border-radius: var(--message-radius);
  font-size: 14px;
  line-height: 1.55;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
.wechat-voice-transcript--received { background: #fff; color: #1a1a1a; }
.wechat-voice-transcript--sent { background: #95EC69; color: #1a1a1a; }
.wechat-voice-transcript--error { background: #fff; color: #b45309; }
""".strip()


_MOBILE_EXPORT_CSS = """
/* 离线导出页的移动端布局：桌面端保留三栏结构，窄屏切换为微信式聊天界面。 */
.wce-mobile-back,
.wce-mobile-sessions-toggle,
.wce-mobile-session-heading,
.wce-mobile-tools-toggle,
.wce-mobile-tools-button { display: none; }
.wce-chat-heading { display: flex; align-items: center; min-width: 0; }

@supports(height: 100dvh) {
  .wce-root { height: 100dvh; }
}

@media(max-width: 767px) {
  html, body { width: 100%; height: 100%; overflow: hidden; }
  body { background: #ededed; overscroll-behavior: none; }
  .wce-root {
    width: 100%;
    height: 100vh;
    height: 100dvh;
    min-height: 0;
    overflow: hidden;
  }
  .wce-rail { display: none !important; }
  .wce-session-panel { display: none !important; }
  .wce-mobile-sessions-toggle {
    position: absolute;
    top: env(safe-area-inset-top, 0px);
    left: max(0px, env(safe-area-inset-left, 0px));
    z-index: 60;
    display: block;
    width: 48px;
    height: 48px;
    margin: 0;
    opacity: 0;
    cursor: pointer;
    -webkit-appearance: none;
    appearance: none;
  }
  .wce-mobile-sessions-toggle:checked ~ .wce-session-panel {
    position: absolute;
    inset: 0;
    z-index: 50;
    display: flex !important;
    width: 100% !important;
    max-width: none !important;
    height: 100%;
    border-right: 0;
  }
  .wce-mobile-session-heading {
    position: relative;
    box-sizing: content-box;
    display: flex;
    flex: 0 0 auto;
    height: 48px;
    align-items: center;
    justify-content: center;
    padding-top: env(safe-area-inset-top, 0px);
    border-bottom: 1px solid rgba(0, 0, 0, 0.08);
    background: #ededed;
  }
  .wce-mobile-session-close {
    position: absolute;
    bottom: 0;
    left: max(0px, env(safe-area-inset-left, 0px));
    display: flex;
    width: 48px;
    height: 48px;
    align-items: center;
    justify-content: center;
    color: #181818;
  }
  .wce-mobile-session-title {
    margin: 0;
    color: #191919;
    font-size: 17px;
    font-weight: 600;
    line-height: 1.2;
  }
  .wce-mobile-sessions-toggle:active ~ .wce-session-panel .wce-mobile-session-close,
  .wce-mobile-sessions-toggle:not(:checked):active ~ .wce-chat-area .wce-mobile-back { opacity: 0.45; }
  .wce-mobile-sessions-toggle:focus-visible ~ .wce-session-panel .wce-mobile-session-close,
  .wce-mobile-sessions-toggle:not(:checked):focus-visible ~ .wce-chat-area .wce-mobile-back {
    border-radius: 6px;
    outline: 2px solid rgba(7, 193, 96, 0.75);
    outline-offset: -5px;
  }
  .wce-chat-area,
  .wce-chat-main,
  .wce-chat-col { width: 100%; min-width: 0; }
  .wce-chat-header {
    position: relative;
    z-index: 30;
    flex: 0 0 auto;
    justify-content: center;
    box-sizing: content-box;
    height: 48px;
    min-height: 48px;
    padding: env(safe-area-inset-top, 0px) 52px 0;
    border-bottom: 1px solid rgba(0, 0, 0, 0.08);
    background: #ededed;
  }
  .wce-chat-heading { width: 100%; justify-content: center; }
  .wce-chat-title {
    max-width: 100%;
    overflow: hidden;
    color: #191919;
    font-size: 17px;
    font-weight: 600;
    line-height: 1.2;
    text-align: center;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .wce-mobile-back,
  .wce-mobile-tools-button {
    position: absolute;
    bottom: 0;
    display: flex;
    width: 48px;
    height: 48px;
    align-items: center;
    justify-content: center;
    color: #181818;
    -webkit-tap-highlight-color: transparent;
  }
  .wce-mobile-back { left: max(0px, env(safe-area-inset-left, 0px)); }
  .wce-mobile-tools-toggle {
    position: absolute;
    right: max(0px, env(safe-area-inset-right, 0px));
    bottom: 0;
    z-index: 2;
    display: block;
    width: 48px;
    height: 48px;
    margin: 0;
    opacity: 0;
    cursor: pointer;
    -webkit-appearance: none;
    appearance: none;
  }
  .wce-mobile-tools-button {
    right: max(0px, env(safe-area-inset-right, 0px));
    padding: 0;
    border: 0;
    background: transparent;
    cursor: pointer;
  }
  .wce-mobile-tools-toggle:active + .wce-mobile-tools-button { opacity: 0.45; }
  .wce-mobile-tools-toggle:focus-visible + .wce-mobile-tools-button {
    border-radius: 6px;
    outline: 2px solid rgba(7, 193, 96, 0.75);
    outline-offset: -5px;
  }
  .wce-chat-tools {
    position: absolute;
    top: 100%;
    margin-top: 6px;
    right: max(8px, env(safe-area-inset-right, 0px));
    left: max(8px, env(safe-area-inset-left, 0px));
    z-index: 40;
    display: none;
    max-height: calc(100dvh - 72px - env(safe-area-inset-top, 0px));
    overflow-y: auto;
    flex-direction: column;
    align-items: stretch;
    gap: 10px;
    padding: 12px;
    border: 1px solid rgba(0, 0, 0, 0.08);
    border-radius: 8px;
    background: rgba(255, 255, 255, 0.98);
    box-shadow: 0 8px 28px rgba(0, 0, 0, 0.18);
  }
  .wce-mobile-tools-toggle:checked ~ .wce-chat-tools { display: flex; }
  .wce-tool-group { display: flex; width: 100%; gap: 6px; }
  .wce-tool-input,
  .wce-tool-btn,
  .message-filter-select { min-height: 36px; font-size: 13px; }
  .wce-tool-input { min-width: 0; flex: 1 1 auto; background: #f7f7f7; }
  .wce-tool-search,
  .wce-tool-date { width: auto; max-width: none; }
  .wce-tool-status { max-width: 72px; flex: 0 1 auto; }
  .message-filter-select {
    width: 100%;
    padding: 0 10px;
    border: 1px solid #d1d5db;
    background: #f7f7f7;
  }
  #messageContainer {
    padding: 14px 10px max(34px, env(safe-area-inset-bottom, 0px));
    overflow-x: hidden;
    overscroll-behavior-y: contain;
    -webkit-overflow-scrolling: touch;
  }
  .wce-pager { padding: 2px 0 16px; }
  .wce-msg-row { margin-bottom: 18px; }
  .wce-msg { max-width: 100%; min-width: 0; }
  .wce-avatar { width: 40px; height: 40px; border-radius: 5px; }
  .wce-avatar-sent { margin-left: 8px; }
  .wce-avatar-received { margin-right: 8px; }
  .wce-msg-content {
    min-width: 0;
    max-width: calc(100vw - 68px - env(safe-area-inset-left, 0px) - env(safe-area-inset-right, 0px));
  }
  .msg-bubble,
  .wce-bubble {
    max-width: min(72vw, 320px);
    padding: 9px 12px;
    font-size: 16px;
    line-height: 1.45;
  }
  .wechat-special-card,
  .wechat-voice-wrapper,
  .wechat-voice-transcript,
  .wce-file,
  .wce-audio,
  .wce-media-img,
  .wce-video-wrap,
  .wce-video-thumb { max-width: 100%; }
  .wce-msg-content > .absolute { display: none; }
  .wce-system { margin: 12px 0; }
  .wce-brand-attribution {
    right: max(6px, env(safe-area-inset-right, 0px));
    bottom: max(5px, env(safe-area-inset-bottom, 0px));
    max-width: calc(100vw - 12px);
    padding: 4px 8px;
    font-size: 9px;
  }

  .wce-index { height: 100vh; height: 100dvh; overflow-y: auto; background: #f7f7f7; }
  .wce-index-container { max-width: none; padding: 0 0 max(34px, env(safe-area-inset-bottom, 0px)); }
  .wce-index-heading {
    position: sticky;
    top: 0;
    z-index: 10;
    display: flex;
    box-sizing: content-box;
    height: 48px;
    align-items: center;
    justify-content: center;
    padding: env(safe-area-inset-top, 0px) 16px 0;
    border-bottom: 1px solid rgba(0, 0, 0, 0.08);
    background: #ededed;
  }
  .wce-index-title {
    max-width: 100%;
    margin: 0;
    overflow: hidden;
    font-size: 17px;
    font-weight: 600;
    line-height: 1.2;
    text-align: center;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .wce-index-heading .wce-index-sub { display: none; }
  .wce-index-card { border: 0; border-radius: 0; background: #fff; }
  .wce-index-item {
    min-height: 68px;
    gap: 12px;
    padding: 9px 12px;
    border-bottom-color: #ededed;
  }
  .wce-session-avatar { width: 48px; height: 48px; border-radius: 5px; }
  .wce-session-name { font-size: 16px; font-weight: 500; }
  .wce-session-sub { margin-top: 3px; font-size: 13px; color: #999; }
  .wce-index-container > .wce-index-sub { margin: 14px 16px 0 !important; line-height: 1.55; }
}

@media(max-width: 374px) {
  .wce-tool-status { display: none; }
  .msg-bubble,
  .wce-bubble { max-width: 70vw; }
  .wce-brand-attribution span:first-of-type,
  .wce-brand-dot { display: none; }
}

@media(prefers-reduced-motion: reduce) {
  .wce-mobile-back,
  .wce-mobile-tools-toggle + .wce-mobile-tools-button { transition: none; }
}
""".strip()


def _load_ui_css_bundle(*, ui_public_dir: Optional[Path], report: dict[str, Any]) -> str:
    del ui_public_dir, report
    return (
        f'{_export_css("chat").rstrip()}\n'
        f'{_VOICE_TRANSCRIPT_EXPORT_CSS}\n'
        f'{_MOBILE_EXPORT_CSS}\n'
    )


@functools.lru_cache(maxsize=1)
def _load_wechat_emoji_table() -> dict[str, str]:
    """Load WeChat built-in text emoji mapping from one fixed UI asset path."""

    path = _resolve_ui_public_dir() / _WECHAT_EMOJI_TABLE_RELATIVE
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise UiAssetsUnavailableError(f"无法读取微信表情映射 {path}：{exc}") from exc
    if not isinstance(payload, dict):
        raise UiAssetsUnavailableError(f"微信表情映射格式无效（应为对象）：{path}")
    table = {
        str(key): str(value)
        for key, value in payload.items()
        if str(key or "").strip() and str(value or "").strip()
    }
    if not table:
        raise UiAssetsUnavailableError(f"微信表情映射为空：{path}")
    return table


@functools.lru_cache(maxsize=1)
def _load_wechat_emoji_regex() -> re.Pattern[str]:
    keys = sorted(_load_wechat_emoji_table().keys(), key=len, reverse=True)
    return re.compile(f"({'|'.join(re.escape(k) for k in keys)})")


def _zip_write_tree(
    *,
    zf: zipfile.ZipFile,
    src_dir: Path,
    dest_prefix: str,
    written: set[str],
) -> int:
    """Recursively add a directory tree to the zip under `dest_prefix`.

    Skips any file whose `arcname` already exists in `written`. A missing
    `src_dir` adds nothing; read or write failures propagate.
    Returns number of files written.
    """

    if not src_dir.is_dir():
        return 0

    prefix = str(dest_prefix or "").strip().strip("/").replace("\\", "/")
    count = 0
    for p in src_dir.rglob("*"):
        if not p.is_file():
            continue
        rel = p.relative_to(src_dir).as_posix()
        arc = f"{prefix}/{rel}" if prefix else rel
        arc = arc.lstrip("/").replace("\\", "/")
        if not arc or arc in written:
            continue
        zf.write(str(p), arcname=arc)
        written.add(arc)
        count += 1
    return count


_REMOTE_IMAGE_MAX_BYTES = 5 * 1024 * 1024
_REMOTE_IMAGE_TIMEOUT = (5, 10)
_REMOTE_IMAGE_ALLOWED_CT: dict[str, str] = {
    "image/jpeg": "jpg",
    "image/jpg": "jpg",
    "image/png": "png",
    "image/gif": "gif",
    "image/webp": "webp",
}


def _is_public_ip(ip_text: str) -> bool:
    try:
        ip = ipaddress.ip_address(str(ip_text or "").strip())
    except Exception:
        return False
    return bool(getattr(ip, "is_global", False))


def _is_safe_remote_host(hostname: str, port: Optional[int]) -> bool:
    host = str(hostname or "").strip().lower().rstrip(".")
    if not host:
        return False
    if host == "localhost" or host.endswith(".localhost"):
        return False
    try:
        if _is_public_ip(host):
            return True
        if re.fullmatch(r"[0-9a-f:]+", host) and ":" in host and (not _is_public_ip(host)):
            return False
    except Exception:
        pass

    try:
        infos = socket.getaddrinfo(host, int(port or 443), type=socket.SOCK_STREAM)
    except Exception:
        return False

    for info in infos:
        try:
            sockaddr = info[4]
            ip_text = str(sockaddr[0] or "")
        except Exception:
            ip_text = ""
        if not _is_public_ip(ip_text):
            return False
    return True


def _download_remote_image_to_zip(
    *,
    zf: zipfile.ZipFile,
    url: str,
    remote_written: dict[str, str],
    job: ExportJob,
    conversation: str = "",
) -> str:
    started_at = time.perf_counter()
    _raise_if_job_cancelled(job, "remote_image.start")
    raw = str(url or "").strip()
    if not raw:
        raise ValueError("Remote image URL is empty")

    cached = remote_written.get(raw)
    if cached is not None:
        return cached

    current = raw
    for _ in range(4):  # 0..3 redirects
        _raise_if_job_cancelled(job, "remote_image.request")
        parsed = urlparse(current)
        if parsed.scheme not in {"http", "https"}:
            raise ValueError(f"Remote image unsupported scheme: {parsed.scheme}")
        host = parsed.hostname or ""
        if not host:
            raise ValueError("Remote image URL missing hostname")
        if not _is_safe_remote_host(host, parsed.port):
            raise ValueError(f"Remote image blocked host: {host}")

        resp = None
        try:
            resp = requests.get(
                current,
                stream=True,
                timeout=_REMOTE_IMAGE_TIMEOUT,
                allow_redirects=False,
                headers={
                    "User-Agent": "wechat-chat-export/1.0",
                    "Accept": "image/*",
                },
            )
            _raise_if_job_cancelled(job, "remote_image.response")
            if int(resp.status_code) in {301, 302, 303, 307, 308}:
                loc = str(resp.headers.get("Location") or "").strip()
                if not loc:
                    raise ValueError(f"Remote image redirect without Location ({resp.status_code})")
                current = urljoin(current, loc)
                continue

            if int(resp.status_code) != 200:
                raise requests.HTTPError(f"Remote image HTTP {resp.status_code}", response=resp)

            cl = str(resp.headers.get("Content-Length") or "").strip()
            if cl:
                if int(cl) > _REMOTE_IMAGE_MAX_BYTES:
                    raise ValueError(f"Remote image too large: {cl} bytes")

            buf = bytearray()
            for chunk in resp.iter_content(chunk_size=65536):
                _raise_if_job_cancelled(job, "remote_image.chunk")
                if not chunk:
                    continue
                buf.extend(chunk)
                if len(buf) > _REMOTE_IMAGE_MAX_BYTES:
                    raise ValueError(f"Remote image too large: >{_REMOTE_IMAGE_MAX_BYTES} bytes")

        except requests.RequestException:
            _raise_if_job_cancelled(job, "remote_image.request_failed")
            raise
        finally:
            if resp is not None:
                resp.close()

        _raise_if_job_cancelled(job, "remote_image.validate")
        data = bytes(buf)
        media_type = _validate_image_bytes(data)
        ext = _REMOTE_IMAGE_ALLOWED_CT[media_type]
        h = hashlib.sha256(raw.encode("utf-8", errors="ignore")).hexdigest()
        arc = media_path(job.options.get("directoryLayout"), conversation, "remote", f"{h[:32]}.{ext}")
        _raise_if_job_cancelled(job, "remote_image.write")
        zf.writestr(arc, data)
        _raise_if_job_cancelled(job, "remote_image.done")
        remote_written[raw] = arc
        _log_export_slow_step(
            "download_remote_image",
            started_at,
            urlHash=h,
            host=host,
            arc=arc,
            contentType=media_type,
            bytes=len(buf),
        )
        return arc

    raise ValueError("Remote image redirect limit (3) exceeded")


def _html_export_attribution_html() -> str:
    return independent_html.attribution_html()


def _html_export_page_fragment_js(*, export_id: str, arc_js: str, page_no: int, fragment_html: str) -> str:
    return independent_html.page_fragment_js(page_no, fragment_html)




def _zip_arcname(value: Any) -> str:
    s = str(value or "").strip().replace("\\", "/").lstrip("/")
    while "//" in s:
        s = s.replace("//", "/")
    return s


def _replace_ordered_export_index_item(
    index: dict[str, dict[str, Any]],
    item: dict[str, Any],
) -> None:
    """Replace an index item while retaining the old remove-then-append order.

    ``dict`` preserves insertion order.  Removing the existing conversation
    before assigning it again is therefore equivalent to the previous
    ``[... if convDir != current]`` plus ``append`` implementation, without
    rescanning the complete index for every conversation.
    """

    conv_dir = str(item.get("convDir") or "")
    index.pop(conv_dir, None)
    index[conv_dir] = item


def _html_export_folder_sessions_js(session_items: list[dict[str, Any]], layout: DirectoryLayout | None = None) -> str:
    """生成增量 HTML 共用的会话目录；字段只取已经过隐私处理的会话摘要。"""

    items: list[dict[str, Any]] = []
    seen_directories: set[str] = set()
    for value in session_items:
        if not isinstance(value, dict):
            continue
        conv_dir = _zip_arcname(value.get("convDir")).rstrip("/")
        conv_parts = [part for part in conv_dir.split("/") if part]
        if (
            len(conv_parts) < 2
            or conv_parts[0] != "conversations"
            or any(part in {".", ".."} for part in conv_parts)
            or conv_dir in seen_directories
        ):
            continue
        seen_directories.add(conv_dir)

        avatar_path = _zip_arcname(value.get("avatarPath"))
        if any(part in {".", ".."} for part in avatar_path.split("/") if part):
            avatar_path = ""
        items.append(
            {
                "username": str(value.get("username") or "").strip(),
                "displayName": str(value.get("displayName") or "").strip() or "会话",
                "isGroup": bool(value.get("isGroup")),
                "convDir": conv_dir,
                **({"messagePath": document_path(layout, conv_dir, "messages.html")} if layout is not None else {}),
                "avatarPath": avatar_path,
                "lastTimeText": str(value.get("lastTimeText") or "").strip(),
                "previewText": str(value.get("previewText") or "").strip(),
            }
        )

    payload = json.dumps(
        {"version": 1, "items": items},
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    ).replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    return f"window.__WCE_FOLDER_SESSIONS__={payload};\n"


def _minify_css_for_export(css: str) -> str:
    text = str(css or "")
    if not text:
        return ""
    try:
        text = re.sub(r"/\*.*?\*/", "", text, flags=re.DOTALL)
        text = re.sub(r"\s+", " ", text)
        text = re.sub(r"\s*([{}:;,>+~])\s*", r"\1", text)
        text = text.replace(";}", "}")
        return text.strip()
    except Exception:
        return str(css or "")


def _minify_html_for_export(text: str) -> str:
    html_text = str(text or "")
    if not html_text:
        return ""
    try:
        html_text = re.sub(r"<!--(?!\[if).*?-->", "", html_text, flags=re.DOTALL)
        html_text = re.sub(r">\s+<", "><", html_text)
        return html_text.strip() + "\n"
    except Exception:
        return str(text or "")


def _format_ts(ts: int) -> str:
    if not ts:
        return ""
    try:
        return datetime.fromtimestamp(int(ts)).strftime("%Y-%m-%d %H:%M:%S")
    except Exception:
        return str(ts)


def _is_md5(s: str) -> bool:
    return bool(re.fullmatch(r"(?i)[0-9a-f]{32}", str(s or "").strip()))


def _normalize_render_type_key(value: Any) -> str:
    v = str(value or "").strip()
    if not v:
        return ""
    if v == "redPacket":
        return "redpacket"
    lower = v.lower()
    if lower in {"redpacket", "red_packet", "red-packet", "redenvelope", "red_envelope"}:
        return "redpacket"
    return lower


def _is_render_type_selected(render_type: Any, selected_render_types: Optional[set[str]]) -> bool:
    if selected_render_types is None:
        return True
    rt = _normalize_render_type_key(render_type) or "text"
    return rt in selected_render_types


def _media_kinds_from_selected_types(selected_render_types: Optional[set[str]]) -> Optional[set[MediaKind]]:
    if selected_render_types is None:
        return None

    out: set[MediaKind] = set()
    # Merged-forward chat history items can contain arbitrary media types; enable packing those
    # even when users only select `chatHistory` in the renderType filter.
    if "chathistory" in selected_render_types:
        out.update({"image", "emoji", "video", "video_thumb", "voice", "file"})
    if "image" in selected_render_types or "link" in selected_render_types:
        out.add("image")
    if "emoji" in selected_render_types:
        out.add("emoji")
    if "video" in selected_render_types:
        out.add("video")
        out.add("video_thumb")
    if "voice" in selected_render_types:
        out.add("voice")
    if "file" in selected_render_types:
        out.add("file")
    return out


def _resolve_effective_media_kinds(
    *,
    include_media: bool,
    media_kinds: list[MediaKind],
    selected_render_types: Optional[set[str]],
    privacy_mode: bool,
) -> tuple[bool, list[MediaKind]]:
    if privacy_mode or (not include_media):
        return False, []

    kinds = [k for k in media_kinds if k in {"image", "emoji", "video", "video_thumb", "voice", "file"}]
    if not kinds:
        return False, []

    selected_media_kinds = _media_kinds_from_selected_types(selected_render_types)
    if selected_media_kinds is not None:
        kinds = [k for k in kinds if k in selected_media_kinds]

    kinds = list(dict.fromkeys(kinds))
    if not kinds:
        return False, []
    return True, kinds


@dataclass
class ExportProgress:
    conversations_total: int = 0
    conversations_done: int = 0
    current_conversation_index: int = 0  # 1-based
    current_conversation_username: str = ""
    current_conversation_name: str = ""
    current_conversation_messages_total: int = 0
    current_conversation_messages_exported: int = 0
    messages_exported: int = 0
    media_copied: int = 0
    media_missing: int = 0
    media_missing_references: int = 0


def _media_error(exc: Exception, stage: str) -> dict[str, Any]:
    code = getattr(exc, "winerror", None) or getattr(exc, "errno", None) or getattr(exc, "code", None)
    return {"stage": stage, "reasonCode": {"read": "READ_FAILED", "write": "WRITE_FAILED"}.get(stage, "UNKNOWN"),
            "errorCode": str(code if code is not None else type(exc).__name__),
            "errorText": str(getattr(exc, "strerror", None) or str(exc) or type(exc).__name__)[:500]}


@dataclass
class ExportJob:
    export_id: str
    account: str
    status: ExportStatus = "queued"
    created_at: float = field(default_factory=time.time)
    started_at: Optional[float] = None
    finished_at: Optional[float] = None
    error: str = ""
    warning: str = ""
    incremental: dict[str, int] = field(default_factory=dict)
    zip_path: Optional[Path] = None
    folder_path: Optional[Path] = None
    staging_dir: Optional[Path] = field(default=None, repr=False)
    staged_files: dict[str, Path] = field(default_factory=dict, repr=False)
    change_manifest: dict[str, Any] = field(default_factory=dict)
    repair_candidates: list[dict[str, Any]] = field(default_factory=list)
    unresolved_media: dict[str, Any] = field(default_factory=dict)
    media_issues: list[dict[str, Any]] = field(default_factory=list, repr=False)
    media_targets: dict[str, list[dict[str, Any]]] = field(default_factory=dict, repr=False)
    missing_media_keys: set[tuple[str, str]] = field(default_factory=set, repr=False)
    options: dict[str, Any] = field(default_factory=dict)
    progress: ExportProgress = field(default_factory=ExportProgress)
    cancel_requested: bool = False
    cancel_event: threading.Event = field(default_factory=threading.Event, repr=False)
    content_key: Optional[bytearray] = field(default=None, repr=False)
    voice_cache_generation: Optional[int] = field(default=None, repr=False)
    journal: Optional[Path] = field(default=None, repr=False)
    authorization_epoch: Optional[int] = field(default=None, repr=False)
    pause_requested: bool = field(default=False, repr=False)
    native_target: Optional[dict[str, Any]] = field(default=None, repr=False)
    native_receipt: Optional[dict[str, Any]] = field(default=None, repr=False)
    schedule_run_key: Optional[str] = field(default=None, repr=False)
    schedule_plan_id: Optional[str] = field(default=None, repr=False)
    schedule_plan_revision: Optional[int] = field(default=None, repr=False)

    @property
    def background(self) -> bool:
        return self.journal is not None

    @property
    def background_folder(self) -> bool:
        return self.background and self.options.get("outputMode") == "folder"

    def record_output_failure(self, relative, exc):
        for row in self.media_targets.get(relative, []):
            self.media_issues.append({**row, **_media_error(exc, "write")})

    def inherit_media_issues(self, username, pending):
        for item in pending:
            for ref in item["references"]:
                self.media_issues.append({
                    **ref, "kind": item["kind"], "conversation": username,
                    "reasonCode": ref.get("reasonCode") or item["reasonCode"] or "UNKNOWN",
                })

    def to_public_dict(self) -> dict[str, Any]:
        folder_ready = bool(self.status == "done" and self.folder_path) and (
            native_folder_available(self.native_target, self.native_receipt)
            if self.background and self.native_target is not None else self.folder_path.is_dir()
        )
        public_options = {
            key: value
            for key, value in self.options.items()
            if not key.startswith("_") and key not in {"baseline", "baselineSha256", "missingFiles"}
            and not (self.background and key == "outputDir")
        }
        return {
            "exportId": self.export_id,
            "account": self.account,
            "status": self.status,
            "background": self.background,
            "createdAt": int(self.created_at),
            "startedAt": int(self.started_at) if self.started_at else None,
            "finishedAt": int(self.finished_at) if self.finished_at else None,
            "error": self.error or "",
            "warning": self.warning or "",
            "zipPath": str(self.zip_path) if self.zip_path and not self.background else "",
            "fileName": self.options.get("fileName") if self.background else None,
            "zipReady": bool(self.zip_path and self.zip_path.exists()),
            "folderPath": str(self.folder_path) if self.folder_path and not (
                self.background and (not folder_ready or self.options.get("privacyMode"))
            ) else "",
            "folderReady": folder_ready,
            "folderUnavailable": (self.background_folder and self.native_target is not None
                                  and self.status == "done" and not folder_ready),
            "folderName": str(self.change_manifest.get("folderName") or ""),
            "filesReady": bool(self.staged_files),
            "incremental": self.incremental,
            "repairCandidates": self.repair_candidates,
            "unresolvedMedia": self.unresolved_media,
            "missingDetailCount": len(self.media_issues),
            **(
                {
                    "schedule": {
                        "runKey": self.schedule_run_key,
                        "planId": self.schedule_plan_id,
                        "planRevision": self.schedule_plan_revision,
                    }
                }
                if self.schedule_run_key
                else {}
            ),
            "options": public_options,
            "progress": {
                "conversationsTotal": self.progress.conversations_total,
                "conversationsDone": self.progress.conversations_done,
                "currentConversationIndex": self.progress.current_conversation_index,
                "currentConversationUsername": self.progress.current_conversation_username,
                "currentConversationName": self.progress.current_conversation_name,
                "currentConversationMessagesTotal": self.progress.current_conversation_messages_total,
                "currentConversationMessagesExported": self.progress.current_conversation_messages_exported,
                "messagesExported": self.progress.messages_exported,
                "mediaCopied": self.progress.media_copied,
                "mediaMissing": self.progress.media_missing,
                "mediaMissingReferences": self.progress.media_missing_references,
            },
        }


class _JobCancelled(Exception):
    pass


_QUEUE_OPTIONS = (
    "scope", "source", "usernames", "format", "startTime", "endTime", "includeHidden",
    "includeOfficial", "includeMedia", "mediaKinds", "messageTypes", "htmlPageSize", "privacyMode", "fileName",
)
_FOLDER_QUEUE_OPTIONS = (
    "outputMode", "folderName", "baselineSha256", "missingFiles", "resetBaseline", "repairUsernames", "recheckMedia",
)
_QUEUE_TERMINAL = {"done", "error", "cancelled"}


class ChatExportManager:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._jobs: dict[str, ExportJob] = {}
        self._queue_active: set[str] = set()
        self._queue_threads: set[threading.Thread] = set()
        self._draining = False

    def list_jobs(self, account: Optional[str] = None, *, background: Optional[bool] = None) -> list[ExportJob]:
        with self._lock:
            if background:
                return self._load_queue_locked(self._queue_account(account))
            return [job for job in self._jobs.values() if not job.background and (account is None or job.account == account)]

    def get_job(self, export_id: str, account: Optional[str] = None, *, background: Optional[bool] = None) -> Optional[ExportJob]:
        with self._lock:
            if account is not None and background is not False:
                job = next((item for item in self.list_jobs(account, background=True) if item.export_id == export_id), None)
                if job is not None or background:
                    return job
            job = self._jobs.get(export_id)
            return job if job and not job.background and (account is None or job.account == account) else None

    def cancel_job(self, export_id: str, account: Optional[str] = None, *, background: Optional[bool] = None,
                   authorization_epoch: Optional[int] = None) -> bool:
        with self._lock:
            job = self.get_job(export_id, account, background=background)
            if not job:
                logger.info("chat export cancel requested for missing job export_id=%s", export_id)
                return False
            if job.background:
                if authorization_epoch is not None:
                    self._require_queue_epoch(authorization_epoch)
                if job.status not in {"queued", "paused", "running", "pausing"}:
                    raise ChatExportQueueConflict("当前任务无法取消。")
                if job.status in {"queued", "paused"}:
                    finished_at = time.time()
                    self._save_queue_locked(replace(job, status="cancelled", finished_at=finished_at))
                    job.status = "cancelled"
                    job.finished_at = finished_at
                else:
                    self._save_queue_locked(replace(job, status="cancelling"))
                    job.status = "cancelling"
                    job.pause_requested = False
                    job.cancel_requested = True
                    job.cancel_event.set()
                return True
            job.cancel_requested = True
            job.cancel_event.set()
            logger.info(
                "chat export cancel requested %s",
                _safe_json_dumps(
                    {
                        "exportId": job.export_id,
                        "status": job.status,
                        "createdAt": job.created_at,
                        "startedAt": job.started_at,
                        "progress": {
                            "conversationsDone": job.progress.conversations_done,
                            "conversationsTotal": job.progress.conversations_total,
                            "currentConversationIndex": job.progress.current_conversation_index,
                            "messagesExported": job.progress.messages_exported,
                            "mediaCopied": job.progress.media_copied,
                            "mediaMissing": job.progress.media_missing,
                            "mediaMissingReferences": job.progress.media_missing_references,
                        },
                    }
                ),
            )
            if job.status in {"queued"}:
                job.status = "cancelled"
                job.finished_at = time.time()
                logger.info("chat export queued job cancelled export_id=%s", job.export_id)
            return True

    @staticmethod
    def _queue_account(account: Optional[str]) -> Path:
        if not account:
            raise ValueError("后台导出需要指定账号。")
        directory = _resolve_account_dir(account).absolute()
        if directory.name != account:
            raise ValueError("后台导出需要使用账号的准确目录名。")
        return directory

    @staticmethod
    def _queue_limit_path() -> Path:
        from .app_paths import get_output_dir

        return get_output_dir() / "exports" / ".chat-export-queue.json"

    def get_queue_concurrency(self) -> int:
        return queue_concurrency(self._queue_limit_path())

    def set_queue_concurrency(self, value: int, *, authorization_epoch: Optional[int] = None) -> int:
        if type(value) is not int or not 1 <= value <= 5:
            raise ValueError("导出并发数必须在 1 到 5 之间。")
        with self._lock:
            if authorization_epoch is not None:
                self._require_queue_epoch(authorization_epoch)
            try:
                self.get_queue_concurrency()
            except ChatExportQueueSettingsError as exc:
                if not exc.invalid:
                    raise
                logger.warning("Replacing malformed chat export queue settings by explicit request", exc_info=True)
            write_record(self._queue_limit_path(), {"concurrency": value}, create_parent=True)
            self._dispatch_locked(value)
        return value

    @staticmethod
    def _save_queue_locked(job: ExportJob, *, create: bool = False) -> None:
        if create:
            job.journal.parent.mkdir(parents=True, exist_ok=False)
            if job.background_folder and job.options["baselineSha256"] is not None:
                write_record(job.journal.with_name("baseline.json"), job.options["baseline"])
        keys = _QUEUE_OPTIONS + (_FOLDER_QUEUE_OPTIONS if job.background_folder else ())
        if "directoryLayout" in job.options:
            keys += ("directoryLayout",)
        write_record(job.journal, {
            "version": 1, "id": job.export_id, "account": job.account, "status": job.status,
            "createdAt": job.created_at, "startedAt": job.started_at, "finishedAt": job.finished_at,
            "error": job.error, "warning": job.warning,
            "mediaIssues": job.media_issues, "unresolvedMedia": job.unresolved_media,
            "repairCandidates": job.repair_candidates,
            **({"mediaTargets": job.media_targets} if job.status == "awaiting_save" else {}),
            "options": {key: job.options[key] for key in keys},
            **({"nativeTarget": job.native_target} if job.native_target is not None else {}),
            **({"nativeReceipt": job.native_receipt, "incremental": job.incremental} if job.native_receipt is not None else {}),
            **(
                {
                    "schedule": {
                        "runKey": job.schedule_run_key,
                        "planId": job.schedule_plan_id,
                        "planRevision": job.schedule_plan_revision,
                    }
                }
                if job.schedule_run_key
                else {}
            ),
            **({"changeManifest": job.change_manifest} if job.background_folder and job.native_target is None
               and job.status in {"awaiting_save", "done"} else {}),
        })

    def _load_queue_locked(self, account_dir: Path) -> list[ExportJob]:
        jobs = []
        lease = begin_account_work(account_dir)
        try:
            for job_dir, record in job_records(account_dir):
                existing = self._jobs.get(job_dir.name)
                journal = job_dir / "job.json"
                if existing is not None and existing.journal == journal:
                    jobs.append(existing)
                    continue
                status = record["status"]
                options = record["options"]
                folder = options.get("outputMode") == "folder"
                native_target = record.get("nativeTarget")
                if native_target is not None and (not folder or not isinstance(native_target, dict)):
                    raise ValueError(f"Invalid native incremental destination record: {journal}")
                valid_states = _QUEUE_TERMINAL | {"queued", "running", "pausing", "paused", "cancelling"}
                valid_keys = set(_QUEUE_OPTIONS + (_FOLDER_QUEUE_OPTIONS if folder else ()))
                if "directoryLayout" in options and options["directoryLayout"] in DIRECTORY_LAYOUTS:
                    valid_keys.add("directoryLayout")
                if status not in valid_states | ({"awaiting_save"} if folder and native_target is None else {"finalizing"}) or set(options) != valid_keys:
                    raise ValueError(f"Invalid chat export job options or state: {journal}")
                schedule_meta = record.get("schedule")
                if schedule_meta is not None:
                    if (
                        not isinstance(schedule_meta, dict)
                        or not isinstance(schedule_meta.get("runKey"), str)
                        or not schedule_meta["runKey"].strip()
                    ):
                        raise ValueError(f"Invalid scheduled export metadata: {journal}")
                job = ExportJob(export_id=job_dir.name, account=account_dir.name, journal=journal,
                                status=status, options=options, created_at=record["createdAt"],
                                started_at=record["startedAt"], finished_at=record["finishedAt"],
                                error=record["error"], warning=record["warning"], native_target=native_target,
                                media_issues=record.get("mediaIssues", []), media_targets=record.get("mediaTargets", {}),
                                unresolved_media=record.get("unresolvedMedia", {}), repair_candidates=record.get("repairCandidates", []),
                                native_receipt=record.get("nativeReceipt"), incremental=record.get("incremental", {}),
                                schedule_run_key=schedule_meta["runKey"] if schedule_meta else None,
                                schedule_plan_id=schedule_meta.get("planId") if schedule_meta else None,
                                schedule_plan_revision=schedule_meta.get("planRevision") if schedule_meta else None)
                artifact = result_path(job_dir)
                if status in {"queued", "running", "pausing", "cancelling", "finalizing"}:
                    (job_dir / "result.part").unlink(missing_ok=True)
                    if folder and status != "finalizing":
                        clear_stage(job_dir)
                    if status == "finalizing":
                        try:
                            if native_target is not None:
                                job.folder_path = verify_native_receipt(native_target, job.native_receipt)
                            else:
                                with zipfile.ZipFile(artifact) as archive:
                                    validate_zip_checksums(archive)
                                    if json.loads(archive.read("manifest.json"))["exportId"] != job.export_id:
                                        raise ArchiveChecksumError("Archive is attributed to a different job.")
                        except (OSError, zipfile.BadZipFile, ValueError, KeyError, TypeError, SnapshotRegistryError, ChatExportQueueConflict) as exc:
                            job.status = "error"
                            job.error = f"后台任务在提交时中断，未能验证成品：{exc}"
                        else:
                            job.status = "done"
                        job.finished_at = time.time()
                    elif status == "cancelling":
                        job.status = "cancelled"
                        job.finished_at = time.time()
                    else:
                        job.status = "paused"
                        job.error = ""
                    self._save_queue_locked(job)
                if native_target is not None and job.status == "done":
                    job.folder_path = Path(native_target["target"])
                    clear_stage(job_dir)
                elif folder and job.status in {"awaiting_save", "done"}:
                    job.change_manifest = record["changeManifest"]
                    job.incremental = job.change_manifest["stats"]
                    if not is_sha256(job.change_manifest["resultBaselineSha256"]):
                        raise ValueError(f"Invalid background incremental completion receipt: {journal}")
                    if job.status == "awaiting_save":
                        job.staging_dir = stage_path(job_dir)
                        job.staged_files = staged_file_paths(job_dir, job.change_manifest, STATE_FILE_NAME)
                    else:
                        clear_stage(job_dir)
                elif job.status == "done":
                    job.zip_path = artifact
                self._jobs[job.export_id] = job
                jobs.append(job)
        finally:
            lease.release()
        return jobs

    def pause_job(self, export_id: str, *, account: str, authorization_epoch: Optional[int] = None) -> bool:
        with self._lock:
            job = self.get_job(export_id, account, background=True)
            if job is None:
                return False
            if authorization_epoch is not None:
                self._require_queue_epoch(authorization_epoch)
            if job.status not in {"queued", "running"} or job.cancel_requested:
                raise ChatExportQueueConflict("当前任务无法暂停。")
            status = "paused" if job.status == "queued" else "pausing"
            self._save_queue_locked(replace(job, status=status))
            job.status = status
            if status == "pausing":
                job.pause_requested = True
                job.cancel_requested = True
                job.cancel_event.set()
            return True

    @staticmethod
    def _require_queue_epoch(epoch: Optional[int]) -> None:
        if epoch is None or not get_credential_vault().request_epoch_is_current(epoch):
            raise ChatExportQueueConflict("应用锁已变更，请解锁后重新操作。")

    def resume_job(self, export_id: str, *, account: str, authorization_epoch: int) -> bool:
        with self._lock:
            self._require_queue_epoch(authorization_epoch)
            job = self.get_job(export_id, account, background=True)
            if job is None:
                return False
            if self._draining or job.status != "paused" or job.export_id in self._queue_active:
                raise ChatExportQueueConflict("当前任务无法恢复。")
            if job.options["format"] == "weclone_csv":
                validate_chat_export_format(
                    "weclone_csv", "folder" if job.background_folder else "zip",
                    allow_process_key_extract=False, directory_layout=job.options.get("directoryLayout"),
                )
            concurrency = self.get_queue_concurrency()
            # A failed journal write must not make this job eligible for a later dispatch.
            self._save_queue_locked(replace(job, status="queued", error=""))
            job.status = "queued"
            job.error = ""
            job.cancel_requested = job.pause_requested = False
            job.cancel_event.clear()
            job.authorization_epoch = authorization_epoch
            self._dispatch_locked(concurrency)
            return True

    def _dispatch_locked(self, concurrency: int) -> None:
        if self._draining:
            return
        available = concurrency - len(self._queue_active)
        if available <= 0:
            return
        for job in self._jobs.values():
            if not job.background or job.status != "queued":
                continue
            try:
                if not job.journal.is_file():
                    job.status = "cancelled"
                    continue
                try:
                    self._require_queue_epoch(job.authorization_epoch)
                except ChatExportQueueConflict:
                    try:
                        self._save_queue_locked(replace(job, status="paused"))
                    except (OSError, SnapshotRegistryError):
                        logger.exception("Cannot record pause for a background chat export whose authorization expired: %s", job.export_id)
                    else:
                        job.status = "paused"
                    continue
                account_dir = self._queue_account(job.account)
                if queue_root(account_dir) != job.journal.parent.parent:
                    raise ChatExportQueueConflict("任务原有的账号存储位置已变更。")
                job.status = "running"
                job.started_at = time.time()
                job.progress = ExportProgress()
                job.missing_media_keys.clear()
                job.media_issues.clear()
                job.media_targets.clear()
                job.options.pop("_folderResourceOwners", None)
                job.options.pop("_folderMediaLinks", None)
                self._save_queue_locked(job)
                worker = Context().run(start_snapshot_thread, account_dir, self._run_queued,
                                       args=(job, account_dir), name=f"chat-export-background-{job.export_id}")
            except Exception as exc:
                logger.exception("Background chat export could not start: %s", job.export_id)
                job.status = "error"
                job.error = str(exc)
                job.finished_at = time.time()
                try:
                    if job.journal.is_file():
                        self._save_queue_locked(job)
                except (OSError, SnapshotRegistryError):
                    logger.exception("Cannot record background chat export startup failure: %s", job.export_id)
                continue
            self._queue_active.add(job.export_id)
            self._queue_threads = {thread for thread in self._queue_threads if thread.is_alive()}
            self._queue_threads.add(worker)
            available -= 1
            if available <= 0:
                break

    def _run_queued(self, job: ExportJob, account_dir: Path) -> None:
        try:
            with self._lock:
                if not job.journal.is_file():
                    job.status = "cancelled"
                    return
            self._run_job_safe(job, account_dir)
            with self._lock:
                if job.status != "awaiting_save":
                    self._save_queue_locked(job)
                if job.status == "done" and job.native_target is not None:
                    clear_stage(job.journal.parent)
                    job.staged_files = {}
                    job.staging_dir = None
        finally:
            with self._lock:
                self._queue_active.remove(job.export_id)
                if not self._draining:
                    try:
                        concurrency = self.get_queue_concurrency()
                    except ChatExportQueueSettingsError:
                        logger.exception("Background chat export dispatch stopped: cannot read valid queue settings")
                    else:
                        self._dispatch_locked(concurrency)

    def shutdown_queue(self) -> None:
        running = ()
        try:
            with self._lock:
                self._draining = True
                running = tuple(self._queue_threads)
                pending = []
                for job in self._jobs.values():
                    if not job.background:
                        continue
                    if job.status == "queued":
                        job.status = "paused"
                        pending.append(job)
                    elif job.status == "running" and not job.cancel_requested:
                        job.pause_requested = True
                        job.cancel_requested = True
                        job.cancel_event.set()
                for job in pending:
                    if job.journal.is_file():
                        self._save_queue_locked(job)
        finally:
            for thread in running:
                thread.join()

    def find_job_by_schedule_run_key(self, account: str, run_key: str) -> Optional[ExportJob]:
        key = str(run_key or "").strip()
        if not key:
            return None
        with self._lock:
            for job in self.list_jobs(account=account, background=True):
                if job.schedule_run_key == key:
                    return job
        return None

    def open_queue(self) -> None:
        with self._lock:
            self._draining = False

    def get_staged_file(self, export_id: str, file_id: str, *, account: Optional[str] = None) -> Optional[Path]:
        with self._lock:
            job = self.get_job(export_id, account)
            if not job or job.status != ("awaiting_save" if job.background_folder else "done"):
                return None
            path = job.staged_files.get(str(file_id or "").strip())
            if path is not None and job.background_folder:
                _check_ancestors(path)
        if path is None or not path.is_file():
            return None
        return path

    def commit_staged_files(self, export_id: str, *, account: Optional[str] = None, state_sha256: Optional[str] = None,
                            authorization_epoch: Optional[int] = None) -> bool:
        with self._lock:
            job = self.get_job(export_id, account)
            if not job or (job.background and (not job.background_folder or job.native_target is not None)):
                return False
            if job.background_folder:
                self._require_queue_epoch(authorization_epoch)
                if job.status not in {"awaiting_save", "done"}:
                    raise ChatExportQueueConflict("增量目录还没有可保存的文件。")
                if state_sha256 != job.change_manifest["resultBaselineSha256"]:
                    raise ChatExportQueueConflict("增量目录未读回本任务的基线。")
                lease = begin_account_work(self._queue_account(account))
                try:
                    if job.status != "done":
                        previous = job.change_manifest
                        job.change_manifest = {key: previous[key] for key in ("folderName", "resultBaselineSha256", "stats")}
                        job.status, job.finished_at = "done", time.time()
                        try:
                            if not get_credential_vault().run_if_request_epoch_current(
                                authorization_epoch, lambda: self._save_queue_locked(job),
                            ):
                                raise ChatExportQueueConflict("应用锁已变更，请解锁后重新操作。")
                        except Exception:
                            job.change_manifest = previous
                            job.status, job.finished_at = "awaiting_save", None
                            raise
                    job.staged_files = {}
                    job.staging_dir = None
                    clear_stage(job.journal.parent)
                finally:
                    lease.release()
                return True
            staging_dir = job.staging_dir
            job.staged_files = {}
            job.staging_dir = None
        if staging_dir and staging_dir.exists():
            # 只清理当前聊天导出任务创建的临时目录。
            import shutil

            shutil.rmtree(staging_dir, ignore_errors=True)
        return True

    def create_job(
        self,
        *,
        account: Optional[str],
        source: Optional[ChatSource] = "auto",
        scope: ExportScope,
        usernames: list[str],
        export_format: ExportFormat,
        start_time: Optional[int],
        end_time: Optional[int],
        include_hidden: bool,
        include_official: bool,
        include_media: bool,
        media_kinds: list[MediaKind],
        message_types: list[str],
        output_dir: Optional[str],
        allow_process_key_extract: bool,
        download_remote_media: bool,
        html_page_size: int = 1000,
        privacy_mode: bool,
        file_name: Optional[str],
        encrypt: bool = False,
        content_key: bytearray | None = None,
        transcribe_voice: bool = False,
        output_mode: ExportOutputMode = "zip",
        folder_name: Optional[str] = None,
        baseline: Optional[dict[str, Any]] = None,
        missing_files: Optional[list[str]] = None,
        reset_baseline: bool = False,
        repair_usernames: Optional[list[str]] = None,
        recheck_media: bool = False,
        background: bool = False,
        authorization_epoch: Optional[int] = None,
        baseline_sha256: Optional[str] = None,
        directory_layout: DirectoryLayout | None = None,
        schedule_run_key: Optional[str] = None,
        schedule_plan_id: Optional[str] = None,
        schedule_plan_revision: Optional[int] = None,
    ) -> ExportJob:
        if bool(encrypt) != (content_key is not None):
            raise ValueError("encrypted chat export requires one validated content key")
        output_mode_norm: ExportOutputMode = "folder" if str(output_mode or "zip") == "folder" else "zip"
        validate_chat_export_format(export_format, output_mode_norm, allow_process_key_extract=allow_process_key_extract,
                                    directory_layout=directory_layout)
        if directory_layout is not None and directory_layout not in DIRECTORY_LAYOUTS:
            raise ValueError("未知聊天导出目录布局。")
        if output_mode_norm == "folder" and bool(encrypt):
            raise ValueError("增量目录不支持整包加密，请使用 ZIP 全量导出。")
        native_folder = output_mode_norm == "folder" and bool(str(output_dir or "").strip())
        if background and ((output_dir and not native_folder) or encrypt or transcribe_voice
                           or allow_process_key_extract or download_remote_media):
            raise ValueError("后台任务只使用本地数据；仅原生增量目录可以指定本地输出路径。")
        if background and native_folder and (baseline is not None or baseline_sha256 is not None or missing_files or reset_baseline):
            raise ValueError("桌面后台增量任务只读取原目录的基线；重置请使用即时更新。")
        if background and output_mode_norm == "folder" and not native_folder:
            if baseline is None and baseline_sha256 is not None or baseline is not None and (not baseline or not is_sha256(baseline_sha256)):
                raise ValueError("后台增量任务必须提供原始基线及其 SHA-256，首次导出不需要基线。")
        if background:
            self._require_queue_epoch(authorization_epoch)
        account_dir = self._queue_account(account) if background else _resolve_account_dir(account)
        source_requested = normalize_data_source(source, default="auto")
        source_norm = source_requested
        export_id = uuid.uuid4().hex[:12]

        preview_folder_context = None
        if output_mode_norm == "folder":
            normalized_message_types = [
                str(value or "").strip()
                for value in (message_types or [])
                if str(value or "").strip()
            ]
            normalized_want = {
                key
                for value in normalized_message_types
                if (key := _normalize_render_type_key(value))
            }
            effective_include_media, effective_media_kinds = _resolve_effective_media_kinds(
                include_media=bool(include_media),
                media_kinds=list(media_kinds),
                selected_render_types=normalized_want or None,
                privacy_mode=bool(privacy_mode),
            )
            try:
                preview_html_page_size = int(html_page_size or 1000)
            except Exception:
                preview_html_page_size = 1000
            if preview_html_page_size < 0:
                preview_html_page_size = 0
            preview_config = build_incremental_config(
                export_format=str(export_format),
                start_time=int(start_time) if start_time else None,
                end_time=int(end_time) if end_time else None,
                message_types=sorted(normalized_want),
                include_media=effective_include_media,
                media_kinds=list(effective_media_kinds),
                download_remote_media=bool(download_remote_media),
                html_page_size=preview_html_page_size,
                privacy_mode=bool(privacy_mode),
                transcribe_voice=bool(transcribe_voice) and not bool(privacy_mode),
                directory_layout=directory_layout,
            )
            preview_folder_context = prepare_folder_context(
                account=account_dir.name,
                exports_root=Path(str(output_dir).strip()).expanduser() if native_folder else _resolve_export_output_dir(account_dir, None),
                requested_folder_name=str(folder_name or ""),
                config=preview_config,
                privacy_mode=bool(privacy_mode),
                desktop_output=bool(str(output_dir or "").strip()),
                supplied_baseline=baseline if isinstance(baseline, dict) else {},
                missing_files=list(missing_files or []),
                reset_baseline=bool(reset_baseline),
            )
            if bool(reset_baseline) and str(scope or "") == "selected":
                old_conversations = (
                    preview_folder_context.old_state.get("conversations")
                    if isinstance(preview_folder_context.old_state.get("conversations"), dict)
                    else {}
                )
                selected_keys = {
                    incremental_conversation_key(
                        salt=preview_folder_context.salt,
                        username=str(username or "").strip(),
                    )
                    for username in (usernames or [])
                    if str(username or "").strip()
                }
                if set(old_conversations) - selected_keys:
                    raise ChatIncrementalError(
                        "incremental_reset_incomplete",
                        "重置基线需要选择该目录内的全部既有会话；无法补齐时请改用新目录。",
                    )

        if preview_folder_context is not None:
            directory_layout = preview_folder_context.config.get("directoryLayout")
        voice_cache_generation = (
            capture_voice_transcript_cache_generation()
            if bool(transcribe_voice) and not bool(privacy_mode)
            else None
        )
        job = ExportJob(
            export_id=export_id,
            account=account_dir.name,
            status="queued",
            options={
                "scope": scope,
                "source": source_norm,
                "usernames": usernames,
                "format": export_format,
                "startTime": int(start_time) if start_time else None,
                "endTime": int(end_time) if end_time else None,
                "includeHidden": bool(include_hidden),
                "includeOfficial": bool(include_official),
                "includeMedia": bool(include_media),
                "mediaKinds": media_kinds,
                "messageTypes": list(dict.fromkeys([str(t or "").strip() for t in (message_types or []) if str(t or "").strip()])),
                "outputDir": str(output_dir or "").strip(),
                "allowProcessKeyExtract": bool(allow_process_key_extract),
                "downloadRemoteMedia": bool(download_remote_media),
                "htmlPageSize": int(html_page_size) if int(html_page_size or 0) > 0 else int(html_page_size or 0),
                "privacyMode": bool(privacy_mode),
                "fileName": str(file_name or "").strip(),
                "encrypted": bool(encrypt),
                "transcribeVoice": bool(transcribe_voice),
                **({"directoryLayout": directory_layout} if directory_layout is not None else {}),
                **(
                    {
                        "outputMode": "folder",
                        "folderName": str(folder_name or "").strip(),
                        "baseline": copy.deepcopy(baseline or {}),
                        "missingFiles": list(dict.fromkeys([
                            str(value or "").strip()
                            for value in (missing_files or [])
                            if str(value or "").strip()
                        ])),
                        "resetBaseline": bool(reset_baseline),
                        "repairUsernames": list(dict.fromkeys([
                            str(value or "").strip()
                            for value in (repair_usernames or [])
                            if str(value or "").strip()
                        ])),
                        "recheckMedia": bool(recheck_media),
                    }
                    if output_mode_norm == "folder"
                    else {}
                ),
            },
            content_key=content_key,
            voice_cache_generation=voice_cache_generation,
            native_target=preview_folder_context.native_target if native_folder else None,
            schedule_run_key=str(schedule_run_key).strip() if schedule_run_key else None,
            schedule_plan_id=str(schedule_plan_id).strip() if schedule_plan_id else None,
            schedule_plan_revision=int(schedule_plan_revision) if schedule_plan_revision is not None else None,
        )

        if background:
            lease = begin_account_work(account_dir)
            try:
                with self._lock:
                    self._require_queue_epoch(authorization_epoch)
                    if self._draining:
                        raise ChatExportQueueConflict("后台导出正在停止。")
                    concurrency = self.get_queue_concurrency()
                    job.journal = queue_root(account_dir) / export_id / "job.json"
                    job.authorization_epoch = authorization_epoch
                    if job.background_folder:
                        job.options["baselineSha256"] = baseline_sha256
                    else:
                        job.options["fileName"] = _safe_name(job.options["fileName"], max_len=120) or f"wechat_chat_export_{export_id}.zip"
                        if not job.options["fileName"].lower().endswith(".zip"):
                            job.options["fileName"] += ".zip"
                    self._save_queue_locked(job, create=True)
                    if job.background_folder:
                        job.options.pop("baseline", None)
                    self._jobs[export_id] = job
                    self._dispatch_locked(concurrency)
            finally:
                lease.release()
            return job

        voice_activity_key = ""
        if bool(transcribe_voice) and not bool(privacy_mode):
            service = get_voice_transcription_service()
            model = str(
                getattr(getattr(service, "config", None), "model", "")
                or VoiceTranscriptionConfig.from_env().model
            )
            voice_activity_key = acquire_voice_model_activity(
                model
            )

        with self._lock:
            self._jobs[export_id] = job

        try:
            start_snapshot_thread(account_dir, self._run_job_safe, args=(job, account_dir),
                                  kwargs={"voice_activity_key": voice_activity_key}, name=f"chat-export-{export_id}")
        except Exception:
            release_voice_model_activity(voice_activity_key)
            erase_export_content_key(job.content_key)
            job.content_key = None
            with self._lock:
                job.status = "error"
                job.error = "导出任务启动失败。"
                job.finished_at = time.time()
            raise
        return job

    def _run_job_safe(
        self,
        job: ExportJob,
        account_dir: Path,
        *,
        voice_activity_key: Optional[str] = None,
    ) -> None:
        try:
            if job.background:
                _raise_if_job_cancelled(job, "before_start")
            if job.background_folder and job.options["baselineSha256"] is not None:
                job.options["baseline"] = read_baseline_input(job.journal.parent)
            if voice_activity_key is None and bool((job.options or {}).get("transcribeVoice")) and not bool(
                (job.options or {}).get("privacyMode")
            ):
                service = get_voice_transcription_service()
                model = str(
                    getattr(getattr(service, "config", None), "model", "")
                    or VoiceTranscriptionConfig.from_env().model
                )
                voice_activity_key = acquire_voice_model_activity(
                    model
                )
            if bool((job.options or {}).get("transcribeVoice")) and job.voice_cache_generation is None:
                job.voice_cache_generation = capture_voice_transcript_cache_generation()
            self._run_job(job, account_dir)
        except _JobCancelled:
            self._mark_job_stopped(job)
        except Exception as e:
            logger.error(
                "chat export failed export_id=%s error_type=%s error_code=%s origin=%s",
                job.export_id,
                type(e).__name__,
                getattr(e, "code", "") or "-",
                _extract_safe_failure_origin(e),
            )
            with self._lock:
                job.status = "error"
                job.error = str(e)
                job.finished_at = time.time()
        finally:
            if job.background_folder:
                job.options.pop("baseline", None)
            release_voice_model_activity(voice_activity_key or "")
            erase_export_content_key(job.content_key)
            job.content_key = None

    def _mark_job_stopped(self, job: ExportJob) -> None:
        with self._lock:
            paused = job.background and job.status != "cancelling" and (
                job.pause_requested or not get_credential_vault().request_epoch_is_current(job.authorization_epoch)
            )
            job.status = "paused" if paused else "cancelled"
            job.finished_at = None if paused else time.time()

    def run_prepared_archive(
        self,
        *,
        account_dir: Path,
        source: Literal["decrypted"],
        output_dir: Path,
        file_name: str,
        title: str,
        export_format: ExportFormat,
        conversations: list[dict[str, Any]],
        include_media: bool,
        media_kinds: list[MediaKind],
        message_types: list[str],
        encrypt: bool = False,
        content_key: bytearray | None = None,
    ) -> ExportJob:
        if source != "decrypted":
            raise ValueError("Prepared archive source must be decrypted.")
        if bool(encrypt) != (content_key is not None):
            raise ValueError("encrypted chat export requires one validated content key")
        if export_format not in {"html", "json", "txt", "excel"}:
            raise ValueError(f"Unsupported export format: {export_format}")
        prepared = [copy.deepcopy(item) for item in conversations if isinstance(item, dict)]
        if not prepared:
            raise ValueError("No prepared conversations to export.")

        export_id = uuid.uuid4().hex[:12]
        job = ExportJob(
            export_id=export_id,
            account=Path(account_dir).name,
            options={
                "scope": "selected",
                "source": source,
                "format": export_format,
                "includeHidden": False,
                "includeOfficial": False,
                "includeMedia": bool(include_media),
                "mediaKinds": list(media_kinds),
                "messageTypes": list(message_types),
                "outputDir": str(output_dir),
                "allowProcessKeyExtract": False,
                # Prepared archives (favorites/records) have no interactive
                # HTML options panel; keep their default offline and fast.
                "downloadRemoteMedia": False,
                "htmlPageSize": 1000,
                "privacyMode": False,
                "fileName": str(file_name or "").strip(),
                "encrypted": bool(encrypt),
                "transcribeVoice": False,
                "_archiveTitle": str(title or "").strip() or "聊天记录",
                "_preparedConversations": prepared,
            },
            content_key=content_key,
        )
        capture_snapshot_work(Path(account_dir)).run(
            self._run_job_safe, job, Path(account_dir)
        )
        return job

    def _should_cancel(self, job: ExportJob) -> bool:
        with self._lock:
            return bool(job.cancel_requested)

    def _run_job(self, job: ExportJob, account_dir: Path) -> None:
        with self._lock:
            if job.status == "cancelled":
                return
            if not job.background:
                job.status = "running"
                job.started_at = time.time()
                job.error = ""

        _trace_id, trace = create_perf_trace(
            logger,
            "chat_export_job",
            exportId=job.export_id,
            account=account_dir.name,
        )
        _safe_trace(trace, "job_started", thread=threading.current_thread().name)
        opts = dict(job.options or {})
        prepared_conversations: list[dict[str, Any]] = []
        prepared_usernames: set[str] = set()
        for index, raw in enumerate(opts.get("_preparedConversations") or [], start=1):
            if not isinstance(raw, dict):
                continue
            username = str(raw.get("username") or "").strip() or f"__prepared_{index:04d}__"
            if username in prepared_usernames:
                username = f"{username}_{index:04d}"
            messages = [copy.deepcopy(msg) for msg in (raw.get("messages") or []) if isinstance(msg, dict)]
            prepared = dict(raw)
            prepared["username"] = username
            prepared["messages"] = messages
            prepared_conversations.append(prepared)
            prepared_usernames.add(username)
        prepared_by_username = {
            str(item.get("username") or "").strip(): item
            for item in prepared_conversations
            if str(item.get("username") or "").strip()
        }
        has_prepared_conversations = bool(prepared_by_username)
        source_requested = normalize_data_source(opts.get("source"), default="auto")
        source_norm = source_requested
        self_username = resolve_account_username(account_dir)


        scope: ExportScope = str(opts.get("scope") or "selected")  # type: ignore[assignment]
        export_format_raw = str(opts.get("format") or "json").strip() or "json"
        export_format: ExportFormat = export_format_raw  # type: ignore[assignment]
        output_mode: ExportOutputMode = "folder" if str(opts.get("outputMode") or "zip") == "folder" else "zip"
        layout = opts.get("directoryLayout")
        allow_process_key_extract = bool(opts.get("allowProcessKeyExtract"))
        validate_chat_export_format(export_format, output_mode, allow_process_key_extract=allow_process_key_extract,
                                    directory_layout=layout)
        if output_mode == "folder" and job.content_key is not None:
            raise ValueError("增量目录不支持整包加密，请使用 ZIP 全量导出。")
        include_hidden = bool(opts.get("includeHidden"))
        include_official = bool(opts.get("includeOfficial"))
        include_media = bool(opts.get("includeMedia"))
        download_remote_media = bool(opts.get("downloadRemoteMedia"))
        privacy_mode = bool(opts.get("privacyMode"))
        transcribe_voice = bool(opts.get("transcribeVoice")) and not privacy_mode
        job.options["_transcribeVoiceActive"] = transcribe_voice
        try:
            html_page_size = int(opts.get("htmlPageSize") or 1000)
        except Exception:
            html_page_size = 1000
        if html_page_size < 0:
            html_page_size = 0

        media_kinds_raw = opts.get("mediaKinds") or []
        media_kinds: list[MediaKind] = []
        for k in media_kinds_raw:
            ks = str(k or "").strip()
            if ks in {"image", "emoji", "video", "video_thumb", "voice", "file"}:
                media_kinds.append(ks)  # type: ignore[arg-type]

        st = int(opts.get("startTime") or 0) or None
        et = int(opts.get("endTime") or 0) or None

        message_types_raw = opts.get("messageTypes") or []
        want_types: Optional[set[str]] = None
        if message_types_raw:
            parts = [_normalize_render_type_key(x) for x in message_types_raw]
            want = {p for p in parts if p}
            if want:
                want_types = want

        include_media, media_kinds = _resolve_effective_media_kinds(
            include_media=include_media,
            media_kinds=media_kinds,
            selected_render_types=want_types,
            privacy_mode=privacy_mode,
        )
        if include_media and (("video" in media_kinds) or ("voice" in media_kinds)):
            ffmpeg_status = resolve_ffmpeg_status()
            if ffmpeg_status.source != "none" and not ffmpeg_status.ok:
                raise FfmpegUnavailableError(
                    f"导出前 FFmpeg 自检失败：{ffmpeg_status.error}",
                    code=ffmpeg_status.code,
                    executable=ffmpeg_status.executable,
                )

        local_types = None
        estimate_local_types = None

        _safe_trace(
            trace,
            "options_resolved",
            scope=scope,
            source=source_norm,
            sourceRequested=source_requested,
            format=export_format,
            includeMedia=include_media,
            mediaKinds=media_kinds,
            messageTypes=sorted(want_types) if want_types else None,
            startTime=st,
            endTime=et,
            htmlPageSize=html_page_size,
            downloadRemoteMedia=download_remote_media,
            privacyMode=privacy_mode,
            transcribeVoice=transcribe_voice,
            outputMode=output_mode,
        )
        _raise_if_job_cancelled(job, "options_resolved", trace)

        phase_started = time.perf_counter()
        if has_prepared_conversations:
            target_usernames = list(prepared_by_username)
        else:
            target_usernames = _resolve_export_targets(
                account_dir=account_dir,
                scope=scope,
                usernames=list(opts.get("usernames") or []),
                include_hidden=include_hidden,
                include_official=include_official,
                source=source_norm,
            )
        _safe_trace(
            trace,
            "targets_resolved",
            durationMs=_elapsed_ms(phase_started),
            conversationCount=len(target_usernames),
            scope=scope,
        )
        if not target_usernames:
            raise ValueError("No target conversations to export.")

        weclone_directories = {}
        if export_format == "weclone_csv" and not privacy_mode:
            used_names: set[str] = set()
            for username in target_usernames:
                try:
                    if "/" in username or len(username) > 100:
                        raise ArchiveChecksumError("Conversation ID is not a portable directory name")
                    directory = _portable_archive_path(username)
                except ArchiveChecksumError:
                    directory = f"chat-{uuid.uuid5(uuid.NAMESPACE_DNS, username).hex}"
                if directory.casefold() in used_names:
                    raise ValueError("WeClone 会话目录名冲突，请分别导出这些会话。")
                used_names.add(directory.casefold())
                weclone_directories[username] = directory

        phase_started = time.perf_counter()
        if job.native_target is not None:
            verify_native_input(job.native_target)
        native_selected = (
            Path(job.native_target["selected"]) if job.native_target is not None else
            Path(str(opts["outputDir"])).expanduser() if output_mode == "folder" and opts.get("outputDir") else None
        )
        exports_root = job.journal.parent if job.background else _resolve_export_output_dir(
            account_dir, None if native_selected is not None else opts.get("outputDir"),
        )
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        _safe_trace(trace, "output_dir_resolved", durationMs=_elapsed_ms(phase_started), outputDir=str(exports_root))

        folder_context: Optional[ChatFolderContext] = None
        folder_missing_owner_keys: set[str] = set()
        if output_mode == "folder":
            incremental_config = build_incremental_config(
                export_format=export_format,
                start_time=st,
                end_time=et,
                message_types=sorted(want_types) if want_types else [],
                include_media=include_media,
                media_kinds=list(media_kinds),
                download_remote_media=download_remote_media,
                html_page_size=html_page_size,
                privacy_mode=privacy_mode,
                transcribe_voice=transcribe_voice,
                directory_layout=layout,
            )
            folder_context = prepare_folder_context(
                account=account_dir.name,
                exports_root=native_selected if native_selected is not None else exports_root,
                requested_folder_name=str(opts.get("folderName") or ""),
                config=incremental_config,
                privacy_mode=privacy_mode,
                desktop_output=native_selected is not None,
                supplied_baseline=opts.get("baseline") if isinstance(opts.get("baseline"), dict) else {},
                missing_files=list(opts.get("missingFiles") or []),
                reset_baseline=bool(opts.get("resetBaseline")),
            )
            if job.native_target is not None:
                if (
                    folder_context.native_target["target"] != job.native_target["target"]
                    or folder_context.native_target["previousBaselineSha256"] != job.native_target["previousBaselineSha256"]
                ):
                    raise ChatExportQueueConflict("增量目录基线已变更；请重新选择并发起任务。")
                folder_context.native_target = job.native_target
            preferred_missing_owner_keys = {
                incremental_conversation_key(salt=folder_context.salt, username=username)
                for username in target_usernames
            }
            folder_missing_owner_keys = missing_conversation_keys(
                folder_context,
                preferred_keys=preferred_missing_owner_keys,
            )
            if folder_missing_owner_keys:
                original_target_count = len(target_usernames)
                username_by_key: dict[str, str] = {}
                old_conversations = (
                    folder_context.old_state.get("conversations")
                    if isinstance(folder_context.old_state.get("conversations"), dict)
                    else {}
                )
                for key, raw_state in old_conversations.items():
                    if not isinstance(raw_state, dict):
                        continue
                    meta = raw_state.get("meta") if isinstance(raw_state.get("meta"), dict) else {}
                    username = str(meta.get("username") or "").strip()
                    if username and incremental_conversation_key(
                        salt=folder_context.salt,
                        username=username,
                    ) == str(key or ""):
                        username_by_key[str(key)] = username

                unresolved_keys = folder_missing_owner_keys - set(username_by_key)
                if unresolved_keys:
                    if has_prepared_conversations:
                        candidates = list(prepared_by_username)
                    else:
                        candidates = _resolve_export_targets(
                            account_dir=account_dir,
                            scope="all",
                            usernames=[],
                            include_hidden=True,
                            include_official=True,
                            source=source_norm,
                        )
                    for username in candidates:
                        key = incremental_conversation_key(
                            salt=folder_context.salt,
                            username=username,
                        )
                        if key in unresolved_keys:
                            username_by_key[key] = username

                selected_usernames = set(target_usernames)
                for key in sorted(folder_missing_owner_keys):
                    username = username_by_key.get(key, "")
                    if username and username not in selected_usernames:
                        target_usernames.append(username)
                        selected_usernames.add(username)
                folder_context.unresolved_missing_owner_keys = (
                    folder_missing_owner_keys - set(username_by_key)
                )
                _safe_trace(
                    trace,
                    "incremental_missing_files_resolved",
                    missingFiles=len(folder_context.missing_files),
                    ownerConversations=len(folder_missing_owner_keys),
                    autoSelected=max(0, len(target_usernames) - original_target_count),
                    unresolvedOwners=len(folder_context.unresolved_missing_owner_keys),
                )
            if folder_context.reset_baseline:
                old_conversations = (
                    folder_context.old_state.get("conversations")
                    if isinstance(folder_context.old_state.get("conversations"), dict)
                    else {}
                )
                selected_keys = {
                    incremental_conversation_key(salt=folder_context.salt, username=username)
                    for username in target_usernames
                }
                if set(old_conversations) - selected_keys:
                    raise ChatIncrementalError(
                        "incremental_reset_incomplete",
                        "重置基线需要选择该目录内的全部既有会话；无法补齐时请改用新目录。",
                    )
            job.options["_folderRuntimeId"] = folder_context.export_runtime_id
            job.options["folderName"] = folder_context.folder_name

        base_name = str(opts.get("fileName") or "").strip()
        if output_mode == "folder":
            base_name = f".chat_incremental_{job.export_id}.zip"
        elif not base_name:
            if privacy_mode:
                base_name = f"wechat_chat_export_privacy_{ts}_{job.export_id}.zip"
            else:
                base_name = f"wechat_chat_export_{account_dir.name}_{ts}_{job.export_id}.zip"
        else:
            base_name = _safe_name(base_name, max_len=120) or f"wechat_chat_export_{account_dir.name}_{ts}_{job.export_id}.zip"
            if not base_name.lower().endswith(".zip"):
                base_name += ".zip"

        if job.background:
            final_zip = result_path(exports_root)
            tmp_zip = exports_root / "result.part"
        else:
            final_zip = (exports_root / base_name).resolve()
            tmp_zip = (exports_root / f".{base_name}.{job.export_id}.part").resolve()
        _safe_trace(trace, "zip_paths_prepared", finalZip=str(final_zip), tmpZip=str(tmp_zip))

        contact_db_path = resolve_account_database_dir(account_dir) / "contact.db"
        message_resource_db_path = resolve_account_database_dir(account_dir) / "message_resource.db"
        media_db_path = resolve_account_database_dir(account_dir) / "media_0.db"
        head_image_db_path = resolve_account_database_dir(account_dir) / "head_image.db"

        phase_started = time.perf_counter()
        resource_conn: Optional[sqlite3.Connection] = None
        try:
            if message_resource_db_path.exists():
                resource_conn = sqlite3.connect(str(message_resource_db_path))
                resource_conn.row_factory = sqlite3.Row
        except Exception:
            try:
                if resource_conn is not None:
                    resource_conn.close()
            except Exception:
                pass
            resource_conn = None

        head_image_conn: Optional[sqlite3.Connection] = None
        if not privacy_mode:
            try:
                if head_image_db_path.exists():
                    head_image_conn = sqlite3.connect(str(head_image_db_path))
            except Exception:
                try:
                    if head_image_conn is not None:
                        head_image_conn.close()
                except Exception:
                    pass
                head_image_conn = None

        _safe_trace(
            trace,
            "db_connections_opened",
            durationMs=_elapsed_ms(phase_started),
            hasResourceDb=resource_conn is not None,
            hasHeadImageDb=head_image_conn is not None,
            hasMediaDb=media_db_path.exists(),
        )
        _raise_if_job_cancelled(job, "db_connections_opened", trace)

        contact_cache: dict[str, str] = {}
        contact_row_cache: dict[str, sqlite3.Row] = {}
        wcdb_display_cache: dict[str, str] = {}
        prepared_media_usernames: list[str] = []
        if has_prepared_conversations:
            for prepared in prepared_conversations:
                prepared_username = str(prepared.get("username") or "").strip()
                prepared_name = str(prepared.get("displayName") or "").strip()
                if prepared_username and prepared_name:
                    contact_cache[prepared_username] = prepared_name
                for message in prepared.get("messages") or []:
                    if not isinstance(message, dict):
                        continue
                    sender_username = str(message.get("senderUsername") or "").strip()
                    sender_name = str(message.get("senderDisplayName") or "").strip()
                    if sender_username and sender_name:
                        contact_cache.setdefault(sender_username, sender_name)
                    media_username = str(message.get("_mediaUsername") or "").strip()
                    if media_username and media_username not in prepared_media_usernames:
                        prepared_media_usernames.append(media_username)

        def resolve_display_name(u: str) -> str:
            if not u:
                return ""
            if u in contact_cache:
                return contact_cache[u]
            wd = str(wcdb_display_cache.get(u) or "").strip()
            if wd and wd != u:
                contact_cache[u] = wd
                return wd
            rows = _load_contact_rows(contact_db_path, [u])
            row = rows.get(u)
            if row is not None:
                contact_row_cache[u] = row
            name = _pick_display_name(row, u)
            contact_cache[u] = name
            return name

        phase_started = time.perf_counter()
        conv_rows = _load_contact_rows(contact_db_path, target_usernames)
        for k, v in conv_rows.items():
            contact_row_cache[k] = v
            contact_cache.setdefault(k, _pick_display_name(v, k))

        def conversation_meta(username: str) -> tuple[str, bool, str, list[dict[str, Any]] | None]:
            prepared = prepared_by_username.get(username)
            if prepared is not None:
                display_name = str(prepared.get("displayName") or "").strip() or username
                avatar_username = str(prepared.get("avatarUsername") or "").strip()
                messages = prepared.get("messages") if isinstance(prepared.get("messages"), list) else []
                return display_name, bool(prepared.get("isGroup")), avatar_username, messages
            return resolve_display_name(username), bool(username.endswith("@chatroom")), username, None

        def conversation_directory(idx: int, username: str, display_name: str) -> tuple[str, str]:
            if folder_context is None:
                # A stable hash of a contact ID would link separate private archives.
                if privacy_mode:
                    return f"chat_{idx:04d}", ""
                if export_format == "weclone_csv":
                    return weclone_directories[username], ""
                return _conversation_dir_name(idx, display_name, username), ""
            key = incremental_conversation_key(salt=folder_context.salt, username=username)
            folder_context.selected_keys.add(key)
            directory = allocate_conversation_directory(
                old_state=folder_context.old_state,
                key=key,
                display_name=display_name,
                privacy_mode=privacy_mode,
            )
            return directory.removeprefix("conversations/"), key
        _safe_trace(
            trace,
            "contacts_preloaded",
            durationMs=_elapsed_ms(phase_started),
            requested=len(target_usernames),
            loaded=len(conv_rows),
        )
        _raise_if_job_cancelled(job, "contacts_preloaded", trace)

        media_index: Optional[MediaPathIndex] = None
        media_index_required = bool(
            include_media
            and any(kind in {"image", "emoji", "video", "video_thumb", "file"} for kind in media_kinds)
        )

        def ensure_media_index() -> Optional[MediaPathIndex]:
            nonlocal media_index
            if not media_index_required or media_index is not None:
                return media_index
            phase_started = time.perf_counter()
            media_index = MediaPathIndex.build(
                account_dir=account_dir,
                usernames=prepared_media_usernames or target_usernames,
                media_kinds=media_kinds,
            )
            _safe_trace(
                trace,
                "media_index_built",
                durationMs=_elapsed_ms(phase_started),
                usernames=len(prepared_media_usernames or target_usernames),
                mediaKinds=media_kinds,
                md5Keys=int(media_index.stats.get("md5Keys") or 0),
                fileIdKeys=int(media_index.stats.get("fileIdKeys") or 0),
                scannedFiles=int(media_index.stats.get("scannedFiles") or 0),
                hardlinkRows=int(media_index.stats.get("hardlinkRows") or 0),
            )
            _raise_if_job_cancelled(job, "media_index_built", trace)
            return media_index

        # ZIP 仍沿用原先的预构建时机；目录模式等确认确有新增或修复任务后再加载媒体索引。
        if folder_context is None:
            ensure_media_index()

        shared_media_written: dict[str, str] = {}
        avatar_written: dict[str, str] = {}
        report: dict[str, Any] = {
            "schemaVersion": 1,
            "exportId": job.export_id,
            "account": "hidden" if privacy_mode else account_dir.name,
            "createdAt": _now_iso(),
            "missingMedia": [],
            "errors": [],
        }
        with self._lock:
            job.progress.conversations_total = len(target_usernames)
            job.progress.conversations_done = 0
            job.progress.messages_exported = 0
            job.progress.media_copied = 0
            job.progress.media_missing = 0
            job.progress.media_missing_references = 0
            job.missing_media_keys.clear()
        _safe_trace(trace, "progress_initialized", conversationCount=len(target_usernames))

        encrypted_output_path: Optional[Path] = None
        owns_part = not job.background
        try:
            if allow_process_key_extract and include_media and "image" in media_kinds:
                key_source = prepare_export_image_keys(account_dir, cancel_event=job.cancel_event)
                _safe_trace(trace, "image_keys_ready", source=key_source)
                _raise_if_job_cancelled(job, "image_keys_ready", trace)
            if not job.background and tmp_zip.exists():
                try:
                    tmp_zip.unlink()
                except Exception:
                    pass

            phase_started = time.perf_counter()
            _safe_trace(trace, "zip_open_start", tmpZip=str(tmp_zip))
            with zipfile.ZipFile(tmp_zip, mode="x" if job.background else "w",
                                 compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
                owns_part = True
                _safe_trace(trace, "zip_opened", durationMs=_elapsed_ms(phase_started))
                # Keep the indexes keyed by conversation directory while the
                # export is running.  Folder exports replace existing entries
                # and intentionally move them to the end; dict pop+assign
                # preserves that order in O(1), unlike filtering a growing
                # list for every conversation.
                html_index_by_conv_dir: dict[str, dict[str, Any]] = {}
                excel_index_by_conv_dir: dict[str, dict[str, Any]] = {}
                html_index_items: list[dict[str, Any]] = []
                excel_index_items: list[dict[str, Any]] = []
                self_avatar_path = ""
                session_items_by_conv_dir: dict[str, dict[str, Any]] = {}
                session_items: list[dict[str, Any]] = []
                if folder_context is not None and not folder_context.reset_baseline:
                    old_conversations = (
                        folder_context.old_state.get("conversations")
                        if isinstance(folder_context.old_state.get("conversations"), dict)
                        else {}
                    )
                    for old_value in old_conversations.values():
                        if not isinstance(old_value, dict):
                            continue
                        old_session = old_value.get("session")
                        has_old_session = False
                        if isinstance(old_session, dict) and str(old_session.get("convDir") or "").strip():
                            _replace_ordered_export_index_item(
                                session_items_by_conv_dir,
                                dict(old_session),
                            )
                            has_old_session = True
                        old_meta = old_value.get("meta")
                        old_directory = str(old_value.get("directory") or "").strip()
                        if old_directory and not has_old_session:
                            meta_value = dict(old_meta) if isinstance(old_meta, dict) else {}
                            _replace_ordered_export_index_item(
                                session_items_by_conv_dir,
                                {
                                    "username": str(meta_value.get("username") or "").strip(),
                                    "displayName": (
                                        str(meta_value.get("displayName") or old_value.get("displayName") or "").strip()
                                        or "会话"
                                    ),
                                    "isGroup": bool(meta_value.get("isGroup", old_value.get("isGroup"))),
                                    "convDir": old_directory,
                                    "avatarPath": str(meta_value.get("avatarPath") or "").strip(),
                                    "lastTimeText": "",
                                    "previewText": "",
                                },
                            )
                        if isinstance(old_meta, dict) and old_directory:
                            item = {"convDir": old_directory, "meta": dict(old_meta)}
                            _replace_ordered_export_index_item(html_index_by_conv_dir, item)
                            _replace_ordered_export_index_item(excel_index_by_conv_dir, item)
                shared_remote_written: dict[str, str] = {}
                remote_download_enabled = bool(download_remote_media) and (export_format == "html") and include_media and (not privacy_mode)
                if export_format == "html":
                    phase_started = time.perf_counter()
                    _safe_trace(trace, "html_assets_start")
                    ui_public_dir = _resolve_ui_public_dir()
                    css_asset_path = "assets/chat-export.css"
                    js_asset_path = "assets/chat-export.js"
                    css_payload = _minify_css_for_export(_load_ui_css_bundle(ui_public_dir=ui_public_dir, report=report))
                    js_payload = (
                        (independent_html.runtime_js())
                    )
                    job.options["_htmlAssets"] = {
                        "cssPath": css_asset_path,
                        "jsPath": js_asset_path,
                    }
                    job.options["_htmlAssets"]["folderMode"] = True
                    job.options["_htmlAssets"]["sessionCatalogPath"] = "assets/chat-sessions.js"
                    zf.writestr(css_asset_path, css_payload)
                    zf.writestr(js_asset_path, js_payload)

                    # Bundle UI static assets so the HTML works offline.
                    repo_root = Path(__file__).resolve().parents[2]
                    static_written: set[str] = {
                        css_asset_path,
                        js_asset_path,
                    }

                    _zip_write_tree(
                        zf=zf,
                        src_dir=ui_public_dir / "fonts",
                        dest_prefix="fonts",
                        written=static_written,
                    )
                    _zip_write_tree(
                        zf=zf,
                        src_dir=ui_public_dir / "wxemoji",
                        dest_prefix="wxemoji",
                        written=static_written,
                    )
                    _zip_write_tree(
                        zf=zf,
                        src_dir=ui_public_dir / "assets" / "images" / "wechat",
                        dest_prefix="assets/images/wechat",
                        written=static_written,
                    )

                    # Source checkouts keep some icons outside the generated UI;
                    # packaged builds merge them into WECHAT_TOOL_UI_DIR (desktop/scripts/copy-ui.cjs).
                    _zip_write_tree(
                        zf=zf,
                        src_dir=repo_root / "frontend" / "public" / "assets" / "images" / "wechat",
                        dest_prefix="assets/images/wechat",
                        written=static_written,
                    )
                    _zip_write_tree(
                        zf=zf,
                        src_dir=repo_root / "frontend" / "assets" / "images" / "wechat",
                        dest_prefix="assets/images/wechat",
                        written=static_written,
                    )
                    missing_icons = [
                        name for name in _HTML_EXPORT_WECHAT_ICONS
                        if f"assets/images/wechat/{name}" not in static_written
                    ]
                    if missing_icons:
                        raise UiAssetsUnavailableError(
                            f"界面资源目录缺少 HTML 导出所需的图标：{', '.join(missing_icons)}（{ui_public_dir}）"
                        )
                    _safe_trace(
                        trace,
                        "html_assets_done",
                        durationMs=_elapsed_ms(phase_started),
                        uiPublicDir=str(ui_public_dir),
                        staticFiles=len(static_written),
                    )
                    _raise_if_job_cancelled(job, "html_assets_done", trace)

                    preview_by_username: dict[str, str] = {}
                    last_ts_by_username: dict[str, int] = {}

                    if not privacy_mode:
                        phase_started = time.perf_counter()
                        self_avatar_path = _materialize_avatar(
                            zf=zf,
                            head_image_conn=head_image_conn,
                            username=self_username,
                            avatar_written=avatar_written,
                        )

                        if has_prepared_conversations:
                            for prepared in prepared_conversations:
                                username = str(prepared.get("username") or "").strip()
                                if not username:
                                    continue
                                preview_by_username[username] = str(prepared.get("previewText") or "").strip()
                                try:
                                    last_timestamp = int(prepared.get("lastTimestamp") or 0)
                                except Exception:
                                    last_timestamp = 0
                                if last_timestamp <= 0:
                                    for message in prepared.get("messages") or []:
                                        try:
                                            last_timestamp = max(last_timestamp, int((message or {}).get("createTime") or 0))
                                        except Exception:
                                            continue
                                last_ts_by_username[username] = last_timestamp
                        _safe_trace(
                            trace,
                            "html_session_metadata_loaded",
                            durationMs=_elapsed_ms(phase_started),
                            previews=len(preview_by_username),
                            lastTimestamps=len(last_ts_by_username),
                            hasSelfAvatar=bool(self_avatar_path),
                        )
                        _raise_if_job_cancelled(job, "html_session_metadata_loaded", trace)

                    phase_started = time.perf_counter()
                    for idx, conv_username in enumerate(target_usernames, start=1):
                        _raise_if_job_cancelled(job, "html_session_index", trace, index=idx)
                        conv_row = contact_row_cache.get(conv_username)
                        prepared_name, prepared_is_group, conv_avatar_username, _prepared_messages = conversation_meta(conv_username)
                        conv_name = prepared_name if not privacy_mode else _pick_display_name(conv_row, conv_username)
                        conv_is_group = prepared_is_group
                        conv_part, conv_key = conversation_directory(idx, conv_username, conv_name)
                        conv_dir = f"conversations/{conv_part}"

                        conv_avatar_path = ""
                        if not privacy_mode and conv_avatar_username:
                            conv_avatar_path = _materialize_avatar(
                                zf=zf,
                                head_image_conn=head_image_conn,
                                username=conv_avatar_username,
                                avatar_written=avatar_written,
                            )

                        session_value = {
                            "username": "" if privacy_mode else conv_username,
                            "displayName": (f"会话 {idx:04d}" if privacy_mode else conv_name),
                            "isGroup": bool(conv_is_group),
                            "convDir": conv_dir,
                            "avatarPath": "" if privacy_mode else conv_avatar_path,
                            "lastTimeText": ("" if privacy_mode else _format_session_time(last_ts_by_username.get(conv_username))),
                            "previewText": ("" if privacy_mode else str(preview_by_username.get(conv_username) or "")),
                        }
                        _replace_ordered_export_index_item(
                            session_items_by_conv_dir,
                            session_value,
                        )
                    # Keep message previews in the shared catalog, not duplicated inside every incremental page.
                    session_items = [dict(item, previewText="", lastTimeText="") for item in session_items_by_conv_dir.values()]
                    _safe_trace(
                        trace,
                        "html_session_index_built",
                        durationMs=_elapsed_ms(phase_started),
                        sessionItems=len(session_items),
                    )

                for idx, conv_username in enumerate(target_usernames, start=1):
                    _raise_if_job_cancelled(job, "conversation_loop_start", trace, index=idx)

                    conv_started = time.perf_counter()
                    conv_row = contact_row_cache.get(conv_username)
                    prepared_name, prepared_is_group, conv_avatar_username, prepared_messages = conversation_meta(conv_username)
                    conv_name = prepared_name if not privacy_mode else _pick_display_name(conv_row, conv_username)
                    conv_is_group = prepared_is_group

                    conv_part, conv_key = conversation_directory(idx, conv_username, conv_name)
                    conv_dir = f"conversations/{conv_part}"
                    scoped_media = layout in {"root-by-conversation", "by-conversation"}
                    media_written = {} if scoped_media else shared_media_written
                    remote_written = {} if scoped_media else shared_remote_written

                    with self._lock:
                        job.progress.current_conversation_index = idx
                        job.progress.current_conversation_username = conv_username
                        job.progress.current_conversation_name = conv_name
                        job.progress.current_conversation_messages_exported = 0
                        job.progress.current_conversation_messages_total = 0

                    phase_started = time.perf_counter()
                    if prepared_messages is not None:
                        estimated_total = len(prepared_messages)
                    else:
                        estimate_start_time = st
                        if folder_context is not None and conv_key and export_format == "html" and html_page_size > 0:
                            estimate_old_conversations = (
                                folder_context.old_state.get("conversations")
                                if isinstance(folder_context.old_state.get("conversations"), dict)
                                else {}
                            )
                            estimate_old = (
                                estimate_old_conversations.get(conv_key)
                                if isinstance(estimate_old_conversations.get(conv_key), dict)
                                else {}
                            )
                            estimate_watermark = _incremental_watermark(estimate_old.get("watermark"))
                            estimate_repair_requested = bool(
                                bool(opts.get("resetBaseline"))
                                or conv_username in set(opts.get("repairUsernames") or [])
                            )
                            estimate_managed_missing = conv_key in folder_missing_owner_keys or any(
                                str(path or "") in folder_context.missing_files
                                for path in (estimate_old.get("managedFiles") or [])
                            )
                            # 正常追加时，进度估算也必须从旧水位开始，避免先统计整段历史。
                            if (
                                estimate_watermark is not None
                                and not estimate_repair_requested
                                and not estimate_managed_missing
                            ):
                                estimate_start_time = int(estimate_watermark[0] or 0)
                                if st is not None:
                                    estimate_start_time = max(int(st), estimate_start_time)
                        try:
                            estimated_total = _estimate_conversation_message_count(
                                account_dir=account_dir,
                                conv_username=conv_username,
                                start_time=estimate_start_time,
                                end_time=et,
                                local_types=estimate_local_types,
                                source=source_norm,
                            )
                        except Exception:
                            estimated_total = 0
                    _safe_trace(
                        trace,
                        "conversation_estimated",
                        index=idx,
                        conversation=conv_username,
                        displayName=conv_name,
                        durationMs=_elapsed_ms(phase_started),
                        estimatedTotal=estimated_total,
                    )
                    _raise_if_job_cancelled(job, "conversation_estimated", trace, index=idx, conversation=conv_username)

                    with self._lock:
                        job.progress.current_conversation_messages_total = int(estimated_total)

                    chat_id = None
                    try:
                        phase_started = time.perf_counter()
                        if resource_conn is not None and prepared_messages is None:
                            chat_id = _resource_lookup_chat_id(resource_conn, conv_username)
                    except Exception:
                        chat_id = None
                    _safe_trace(
                        trace,
                        "conversation_resource_lookup",
                        index=idx,
                        conversation=conv_username,
                        durationMs=_elapsed_ms(phase_started),
                        chatId=chat_id,
                    )
                    _raise_if_job_cancelled(job, "conversation_resource_lookup", trace, index=idx, conversation=conv_username)

                    incremental_old: dict[str, Any] = {}
                    incremental_probe: dict[str, Any] = {}
                    incremental_should_render = True
                    incremental_reasons: list[str] = []
                    incremental_append_mode = False
                    incremental_append_messages: list[dict[str, Any]] = []
                    incremental_append_snapshot: Optional[dict[str, Any]] = None
                    if folder_context is not None and conv_key:
                        old_conversations = (
                            folder_context.old_state.get("conversations")
                            if isinstance(folder_context.old_state.get("conversations"), dict)
                            else {}
                        )
                        incremental_old = (
                            dict(old_conversations.get(conv_key))
                            if isinstance(old_conversations.get(conv_key), dict)
                            else {}
                        )
                        repair_requested = bool(
                            bool(opts.get("resetBaseline"))
                            or conv_username in set(opts.get("repairUsernames") or [])
                            or bool(opts.get("recheckMedia"))
                        )
                        managed_missing = conv_key in folder_missing_owner_keys or any(
                            str(path or "") in folder_context.missing_files
                            for path in (incremental_old.get("managedFiles") or [])
                        )
                        append_html_path = (
                            folder_context.target_root / document_path(layout, conv_dir, "messages.html")
                            if folder_context.target_root is not None
                            else None
                        )
                        if append_html_path is not None and append_html_path.is_file():
                            incremental_append_snapshot = _html_incremental_snapshot(append_html_path)
                        append_probe_allowed = bool(
                            export_format == "html"
                            and html_page_size > 0
                            and incremental_old
                            and _incremental_watermark(incremental_old.get("watermark")) is not None
                            and incremental_append_snapshot is not None
                            and not repair_requested
                            and not managed_missing
                            and (
                                privacy_mode
                                or str(incremental_old.get("displayName") or "") == str(conv_name or "")
                            )
                            and (
                                not transcribe_voice
                                or incremental_old.get("voiceCacheGeneration") is None
                                or int(incremental_old.get("voiceCacheGeneration") or 0)
                                == int(job.voice_cache_generation or 0)
                            )
                        )
                        _safe_trace(
                            trace,
                            "incremental_append_eligibility",
                            conversation=conv_username,
                            allowed=append_probe_allowed,
                            format=export_format,
                            pageSize=html_page_size,
                            hasBaseline=bool(incremental_old),
                            hasWatermark=_incremental_watermark(incremental_old.get("watermark")) is not None,
                            hasHtmlSnapshot=incremental_append_snapshot is not None,
                            repairRequested=repair_requested,
                            managedMissing=managed_missing,
                            profileStable=(
                                privacy_mode
                                or str(incremental_old.get("displayName") or "") == str(conv_name or "")
                            ),
                        )
                        if prepared_messages is None:
                            if append_probe_allowed:
                                incremental_probe = _probe_incremental_append(
                                    account_dir=account_dir,
                                    conv_username=conv_username,
                                    start_time=st,
                                    end_time=et,
                                    source=source_norm,
                                    old_state=incremental_old,
                                    want_types=want_types,
                                    is_group=conv_is_group,
                                    checkpoint=lambda: _raise_if_job_cancelled(
                                        job,
                                        "incremental_append_probe",
                                        trace,
                                        conversation=conv_username,
                                    ),
                                )
                                incremental_append_messages = list(
                                    incremental_probe.get("preparedMessages") or []
                                )
                                if len(incremental_append_messages) > int(html_page_size):
                                    incremental_probe = {}
                                    incremental_append_messages = []
                            if not incremental_probe:
                                incremental_probe = _probe_incremental_conversation(
                                    account_dir=account_dir,
                                    conv_username=conv_username,
                                    start_time=st,
                                    end_time=et,
                                    source=source_norm,
                                    old_state=incremental_old,
                                    want_types=want_types,
                                    is_group=conv_is_group,
                                    privacy_mode=privacy_mode,
                                    checkpoint=lambda: _raise_if_job_cancelled(
                                        job,
                                        "incremental_probe",
                                        trace,
                                        conversation=conv_username,
                                    ),
                                )
                        else:
                            incremental_probe = {
                                "messageCount": len(prepared_messages),
                                "newMessageCount": len(prepared_messages),
                                "watermark": [],
                                "historyFingerprint": hashlib.sha256(
                                    json.dumps(prepared_messages, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")
                                ).hexdigest(),
                                "historyChanged": False,
                            }

                        has_new_messages = int(incremental_probe.get("newMessageCount") or 0) > 0
                        content_history_changed = bool(incremental_probe.get("historyChanged"))
                        history_changed = content_history_changed
                        profile_changed = False
                        transcript_changed = False
                        if (
                            incremental_old
                            and not privacy_mode
                            and str(incremental_old.get("displayName") or "") != str(conv_name or "")
                        ):
                            profile_changed = True
                            history_changed = True
                            incremental_reasons.append("profile_changed")
                        if (
                            transcribe_voice
                            and incremental_old
                            and incremental_old.get("voiceCacheGeneration") is not None
                            and int(incremental_old.get("voiceCacheGeneration") or 0)
                            != int(job.voice_cache_generation or 0)
                        ):
                            transcript_changed = True
                            history_changed = True
                            incremental_reasons.append("transcript_changed")
                        pending_media = normalize_pending_media(incremental_old.get("pendingMedia") or [])
                        repairable_pending: list[dict[str, Any]] = []
                        if pending_media:
                            pending_media, pending_changed = _classify_pending_media(
                                account_dir=account_dir,
                                conv_username=conv_username,
                                values=pending_media,
                                media_index=ensure_media_index(),
                            )
                            incremental_old["pendingMedia"] = pending_media
                            folder_context.metadata_changed = bool(folder_context.metadata_changed or pending_changed)
                            repairable_pending = [
                                item for item in pending_media if bool(item.get("repairable"))
                            ]
                            unavailable_pending = [
                                item for item in pending_media if not bool(item.get("repairable"))
                            ]
                            if repairable_pending:
                                incremental_reasons.append("media_recoverable")
                            if unavailable_pending:
                                folder_context.unresolved_media_conversations.append(
                                    {
                                        "username": "" if privacy_mode else conv_username,
                                        "conversationKey": conv_key,
                                        "displayName": "" if privacy_mode else conv_name,
                                        "uniqueCount": len(unavailable_pending),
                                        "referenceCount": sum(
                                            max(1, int(item.get("occurrenceCount") or 1))
                                            for item in unavailable_pending
                                        ),
                                    }
                                )

                        if managed_missing:
                            incremental_reasons.append("managed_file_missing")

                        incremental_append_mode = bool(
                            incremental_probe.get("appendProbe")
                            and has_new_messages
                            and not history_changed
                            and incremental_append_snapshot is not None
                            and incremental_append_messages
                        )
                        if incremental_probe.get("appendProbe"):
                            with self._lock:
                                append_total = int(incremental_probe.get("newMessageCount") or 0)
                                job.progress.current_conversation_messages_total = append_total
                                job.progress.current_conversation_messages_exported = 0

                        if not incremental_old:
                            incremental_should_render = True
                        elif repair_requested or managed_missing:
                            incremental_should_render = True
                        elif profile_changed and not content_history_changed and not transcript_changed:
                            # 资料变化可以直接同步，不需要用户再确认一次“修复”。
                            incremental_should_render = True
                        elif history_changed and not has_new_messages:
                            incremental_should_render = False
                            reasons = list(dict.fromkeys(["history_changed", *incremental_reasons]))
                            folder_context.repair_candidates.append(
                                {
                                    "username": conv_username,
                                    "conversationKey": conv_key,
                                    "displayName": "" if privacy_mode else conv_name,
                                    "reasons": reasons,
                                    "newMessageCount": 0,
                                }
                            )
                        elif repairable_pending and not has_new_messages:
                            incremental_should_render = False
                            folder_context.repair_candidates.append(
                                {
                                    "username": conv_username,
                                    "conversationKey": conv_key,
                                    "displayName": "" if privacy_mode else conv_name,
                                    "reasons": ["media_recoverable"],
                                    "newMessageCount": 0,
                                }
                            )
                        else:
                            incremental_should_render = has_new_messages or history_changed

                        if history_changed and has_new_messages:
                            folder_context.history_synced.append(
                                {
                                    "username": conv_username,
                                    "conversationKey": conv_key,
                                    "displayName": "" if privacy_mode else conv_name,
                                    "reasons": list(dict.fromkeys(["history_changed", *incremental_reasons])),
                                    "newMessageCount": int(incremental_probe.get("newMessageCount") or 0),
                                }
                            )
                        elif repairable_pending and incremental_append_mode:
                            # 新消息仍按真正增量追加；旧媒体确认可恢复后再由用户明确重建。
                            folder_context.repair_candidates.append(
                                {
                                    "username": conv_username,
                                    "conversationKey": conv_key,
                                    "displayName": "" if privacy_mode else conv_name,
                                    "reasons": ["media_recoverable"],
                                    "newMessageCount": int(incremental_probe.get("newMessageCount") or 0),
                                }
                            )
                        if not incremental_should_render or incremental_append_mode:
                            job.inherit_media_issues(conv_username, pending_media)
                        if incremental_old and not incremental_should_render:
                            reused_count = int(incremental_old.get("messageCount") or 0)
                            reused_state = dict(incremental_old)
                            reused_state["rendered"] = False
                            reused_state["newMessageCount"] = 0
                            folder_context.current_conversations[conv_key] = reused_state
                            if export_format == "html" and reused_state.get("session"):
                                session_items_by_conv_dir[conv_dir] = reused_state["session"]
                            with self._lock:
                                reused_progress = (
                                    0 if incremental_probe.get("appendProbe") else reused_count
                                )
                                job.progress.current_conversation_messages_exported = reused_progress
                                job.progress.current_conversation_messages_total = reused_progress
                                job.progress.conversations_done += 1
                            _safe_trace(
                                trace,
                                "conversation_reused",
                                index=idx,
                                conversation=conv_username,
                                durationMs=_elapsed_ms(conv_started),
                                exportedCount=reused_count,
                                conversationsDone=job.progress.conversations_done,
                            )
                            continue

                    if folder_context is not None:
                        ensure_media_index()
                        if opts.get("recheckMedia") and not history_changed and not folder_context.reset_baseline:
                            for key, path in incremental_old.get("mediaLinks", {}).items():
                                previous = folder_context.old_state["files"][path]
                                if path not in folder_context.missing_files and conv_key in previous.get("owners", []):
                                    media_written[key] = path
                    conv_avatar_path = ""
                    if not privacy_mode and conv_avatar_username:
                        phase_started = time.perf_counter()
                        conv_avatar_path = _materialize_avatar(
                            zf=zf,
                            head_image_conn=head_image_conn,
                            username=conv_avatar_username,
                            avatar_written=avatar_written,
                        )
                        _safe_trace(
                            trace,
                            "conversation_avatar_materialized",
                            index=idx,
                            conversation=conv_username,
                            durationMs=_elapsed_ms(phase_started),
                            hasAvatar=bool(conv_avatar_path),
                        )
                    _raise_if_job_cancelled(job, "conversation_avatar_materialized", trace, index=idx, conversation=conv_username)

                    phase_started = time.perf_counter()
                    if export_format == "txt":
                        exported_count = _write_conversation_txt(
                            zf=zf,
                            conv_dir=conv_dir,
                            account_dir=account_dir,
                            conv_username=conv_username,
                            conv_name=conv_name,
                            conv_avatar_path=conv_avatar_path,
                            conv_is_group=conv_is_group,
                            start_time=st,
                            end_time=et,
                            want_types=want_types,
                            local_types=local_types,
                            source=source_norm,
                            resource_conn=resource_conn,
                            resource_chat_id=chat_id,
                            head_image_conn=head_image_conn,
                            resolve_display_name=resolve_display_name,
                            privacy_mode=privacy_mode,
                            include_media=include_media,
                            media_kinds=media_kinds,
                            media_written=media_written,
                            avatar_written=avatar_written,
                            report=report,
                            allow_process_key_extract=allow_process_key_extract,
                            media_db_path=media_db_path,
                            media_index=media_index,
                            job=job,
                            lock=self._lock,
                            prepared_messages=prepared_messages,
                        )
                    elif export_format == "excel":
                        exported_count = _write_conversation_excel(
                            zf=zf,
                            conv_dir=conv_dir,
                            account_dir=account_dir,
                            conv_username=conv_username,
                            conv_name=conv_name,
                            conv_avatar_path=conv_avatar_path,
                            conv_is_group=conv_is_group,
                            start_time=st,
                            end_time=et,
                            want_types=want_types,
                            local_types=local_types,
                            source=source_norm,
                            resource_conn=resource_conn,
                            resource_chat_id=chat_id,
                            head_image_conn=head_image_conn,
                            resolve_display_name=resolve_display_name,
                            privacy_mode=privacy_mode,
                            include_media=include_media,
                            media_kinds=media_kinds,
                            media_written=media_written,
                            avatar_written=avatar_written,
                            report=report,
                            allow_process_key_extract=allow_process_key_extract,
                            media_db_path=media_db_path,
                            media_index=media_index,
                            job=job,
                            lock=self._lock,
                            prepared_messages=prepared_messages,
                        )
                    elif export_format == "html":
                        html_writer_options = dict(
                            account_dir=account_dir,
                            conv_username=conv_username,
                            conv_name=conv_name,
                            conv_avatar_path=conv_avatar_path,
                            conv_is_group=conv_is_group,
                            self_avatar_path=self_avatar_path,
                            session_items=session_items,
                            preview_session=None if privacy_mode or has_prepared_conversations else session_items_by_conv_dir[conv_dir],
                            download_remote_media=remote_download_enabled,
                            remote_written=remote_written,
                            html_page_size=html_page_size,
                            start_time=st,
                            end_time=et,
                            want_types=want_types,
                            local_types=local_types,
                            source=source_norm,
                            resource_conn=resource_conn,
                            resource_chat_id=chat_id,
                            head_image_conn=head_image_conn,
                            resolve_display_name=resolve_display_name,
                            privacy_mode=privacy_mode,
                            include_media=include_media,
                            media_kinds=media_kinds,
                            media_written=media_written,
                            avatar_written=avatar_written,
                            report=report,
                            allow_process_key_extract=allow_process_key_extract,
                            media_db_path=media_db_path,
                            media_index=media_index,
                            job=job,
                            lock=self._lock,
                        )
                        if incremental_append_mode and incremental_append_snapshot is not None:
                            exported_count = _write_conversation_html_append(
                                zf=zf,
                                conv_dir=conv_dir,
                                existing_snapshot=incremental_append_snapshot,
                                old_state=incremental_old,
                                new_messages=incremental_append_messages,
                                runtime_id=(folder_context.export_runtime_id if folder_context is not None else ""),
                                writer_options=html_writer_options,
                            )
                        else:
                            exported_count = _write_conversation_html(
                                zf=zf,
                                conv_dir=conv_dir,
                                prepared_messages=prepared_messages,
                                **html_writer_options,
                            )
                    else:
                        exported_count = _write_conversation_json(
                            zf=zf,
                            conv_dir=conv_dir,
                            account_dir=account_dir,
                            conv_username=conv_username,
                            conv_name=conv_name,
                            conv_avatar_path=conv_avatar_path,
                            conv_is_group=conv_is_group,
                            start_time=st,
                            end_time=et,
                            want_types=want_types,
                            local_types=local_types,
                            source=source_norm,
                            resource_conn=resource_conn,
                            resource_chat_id=chat_id,
                            head_image_conn=head_image_conn,
                            resolve_display_name=resolve_display_name,
                            privacy_mode=privacy_mode,
                            include_media=include_media,
                            media_kinds=media_kinds,
                            media_written=media_written,
                            avatar_written=avatar_written,
                            report=report,
                            allow_process_key_extract=allow_process_key_extract,
                            media_db_path=media_db_path,
                            media_index=media_index,
                            job=job,
                            lock=self._lock,
                            prepared_messages=prepared_messages,
                            payload_format=export_format,
                        )

                    _safe_trace(
                        trace,
                        "conversation_writer_done",
                        index=idx,
                        conversation=conv_username,
                        displayName=conv_name,
                        format=export_format,
                        durationMs=_elapsed_ms(phase_started),
                        exportedCount=exported_count,
                        mediaCopied=job.progress.media_copied,
                        mediaMissing=job.progress.media_missing,
                    )
                    _raise_if_job_cancelled(job, "conversation_writer_done", trace, index=idx, conversation=conv_username)

                    phase_started = time.perf_counter()
                    meta = {
                        "schemaVersion": 1,
                        "username": "" if privacy_mode else conv_username,
                        "displayName": "已隐藏" if privacy_mode else conv_name,
                        "avatarPath": "" if privacy_mode else (conv_avatar_path or ""),
                        "isGroup": bool(conv_is_group),
                        "exportedAt": _now_iso(),
                        "messageCount": int(exported_count),
                    }
                    zf.writestr(f"{conv_dir}/meta.json", json.dumps(meta, ensure_ascii=False, indent=2))
                    if export_format == "weclone_csv" and not (privacy_mode or conv_is_group):
                        zf.writestr(f"{conv_dir}/users.json", json.dumps({conv_username: {"remark": conv_name}}, ensure_ascii=False))
                    effective_meta = meta
                    if folder_context is not None and not incremental_should_render:
                        old_meta = incremental_old.get("meta")
                        if isinstance(old_meta, dict):
                            effective_meta = dict(old_meta)
                    if export_format == "html":
                        _replace_ordered_export_index_item(
                            html_index_by_conv_dir,
                            {"convDir": conv_dir, "meta": effective_meta},
                        )
                    elif export_format == "excel":
                        _replace_ordered_export_index_item(
                            excel_index_by_conv_dir,
                            {"convDir": conv_dir, "meta": effective_meta},
                        )

                    if folder_context is not None and conv_key:
                        previous_state = dict(incremental_old)
                        if incremental_should_render:
                            session_item = session_items_by_conv_dir.get(conv_dir)
                            session_value = dict(session_item) if isinstance(session_item, dict) else {}
                            pending_media = normalize_pending_media(
                                [
                                    item
                                    for item in (report.get("missingMedia") or [])
                                    if isinstance(item, dict)
                                    and str(item.get("conversation") or "") == conv_username
                                ],
                                default_state="source_unavailable",
                                default_reason="SOURCE_NOT_FOUND",
                            )
                            if incremental_append_mode:
                                pending_media = normalize_pending_media(
                                    [
                                        *list(incremental_old.get("pendingMedia") or []),
                                        *pending_media,
                                    ],
                                    default_state="source_unavailable",
                                    default_reason="SOURCE_NOT_FOUND",
                                )
                            current_state = {
                                "directory": conv_dir,
                                "displayName": "" if privacy_mode else conv_name,
                                "isGroup": bool(conv_is_group),
                                "sourceRowCount": int(incremental_probe.get("messageCount") or 0),
                                "messageCount": int(exported_count),
                                "watermark": list(incremental_probe.get("watermark") or []),
                                "historyFingerprint": str(incremental_probe.get("historyFingerprint") or ""),
                                "voiceCacheGeneration": int(job.voice_cache_generation or 0) if transcribe_voice else None,
                                "pendingMedia": pending_media,
                                "mediaLinks": {
                                    **(incremental_old.get("mediaLinks", {}) if incremental_append_mode else {}),
                                    **job.options.get("_folderMediaLinks", {}).pop(conv_username, {}),
                                },
                                "session": session_value,
                                "meta": effective_meta,
                                "rendered": True,
                                "appendOnly": bool(incremental_append_mode),
                                "newMessageCount": int(incremental_probe.get("newMessageCount") or 0),
                            }
                        else:
                            current_state = previous_state
                            current_state["rendered"] = False
                            current_state["newMessageCount"] = 0
                        folder_context.current_conversations[conv_key] = current_state
                        unresolved_items = [
                            item
                            for item in normalize_pending_media(current_state.get("pendingMedia") or [])
                            if not bool(item.get("repairable"))
                        ]
                        folder_context.unresolved_media_conversations = [
                            item
                            for item in folder_context.unresolved_media_conversations
                            if str(item.get("conversationKey") or "") != conv_key
                        ]
                        if unresolved_items:
                            folder_context.unresolved_media_conversations.append(
                                {
                                    "username": "" if privacy_mode else conv_username,
                                    "conversationKey": conv_key,
                                    "displayName": "" if privacy_mode else conv_name,
                                    "uniqueCount": len(unresolved_items),
                                    "referenceCount": sum(
                                        max(1, int(item.get("occurrenceCount") or 1))
                                        for item in unresolved_items
                                    ),
                                }
                            )

                    with self._lock:
                        progress_count = (
                            int(incremental_probe.get("newMessageCount") or 0)
                            if incremental_append_mode
                            else int(exported_count)
                        )
                        job.progress.current_conversation_messages_exported = progress_count
                        job.progress.current_conversation_messages_total = progress_count
                        job.progress.conversations_done += 1
                    _safe_trace(
                        trace,
                        "conversation_done",
                        index=idx,
                        conversation=conv_username,
                        durationMs=_elapsed_ms(conv_started),
                        metaWriteMs=_elapsed_ms(phase_started),
                        conversationsDone=job.progress.conversations_done,
                        exportedCount=exported_count,
                    )

                # Materialize each ordered index once after all conversation
                # writes.  During the loop the keyed maps above avoid an O(N)
                # filter for every item while retaining folder replacement
                # order for the final HTML/Excel catalog.
                html_index_items = list(html_index_by_conv_dir.values())
                excel_index_items = list(excel_index_by_conv_dir.values())
                if export_format == "html":
                    phase_started = time.perf_counter()
                    zf.writestr(
                        "assets/chat-sessions.js",
                        _html_export_folder_sessions_js(list(session_items_by_conv_dir.values()), layout),
                    )
                    archive_title = str(opts.get("_archiveTitle") or "").strip() or "聊天记录"
                    def esc_text(v: Any) -> str:
                        return html.escape(str(v or ""), quote=False)

                    def esc_attr(v: Any) -> str:
                        return html.escape(str(v or ""), quote=True)

                    parts: list[str] = []
                    parts.append("<!doctype html>\n")
                    parts.append('<html lang="zh-CN">\n')
                    parts.append("<head>\n")
                    parts.append('  <meta charset="utf-8" />\n')
                    parts.append('  <meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover" />\n')
                    parts.append(f"  <title>{esc_text(archive_title)}导出</title>\n")
                    html_assets = dict(job.options.get("_htmlAssets") or {})
                    css_asset_path = str(html_assets.get("cssPath") or "assets/chat-export.css")
                    js_asset_path = str(html_assets.get("jsPath") or "assets/chat-export.js")
                    session_catalog_path = str(html_assets.get("sessionCatalogPath") or "assets/chat-sessions.js")
                    parts.append(independent_html.HEAD)
                    parts.append(f'  <link id="wceStyle" rel="stylesheet" href="{esc_attr(css_asset_path)}" />\n')
                    parts.append(
                        f'  <script defer src="{esc_attr(session_catalog_path)}" data-wce-folder-sessions="1"></script>\n'
                    )
                    parts.append(f'  <script defer src="{esc_attr(js_asset_path)}"></script>\n')
                    parts.append("</head>\n")
                    parts.append("<body>\n")
                    parts.append(
                        '  <div id="wceJsMissing" style="position:fixed;top:0;left:0;right:0;z-index:9999;background:#FEF3C7;color:#92400E;border-bottom:1px solid #F59E0B;padding:8px 12px;font-size:12px;line-height:1.4">'
                        + (
                            "提示：此页面需要 JavaScript 才能使用“合并聊天记录”等交互功能。若该提示一直存在，请确认导出目录中的运行时文件完整。</div>\n"
                            if folder_context is not None
                            else "提示：此页面需要 JavaScript 才能使用“合并聊天记录”等交互功能。若该提示一直存在，请确认已完整解压导出目录，并检查 assets/ 下的运行时文件是否完整。</div>\n"
                        )
                    )
                    parts.append('<div class="wce-index">\n')
                    parts.append('  <div class="wce-index-container">\n')
                    parts.append('    <div class="wce-index-heading">\n')
                    parts.append(f'      <h1 class="wce-index-title">{esc_text(archive_title)}导出（HTML）</h1>\n')
                    parts.append(
                        f'      <p class="wce-index-sub">账号: {esc_text("hidden" if privacy_mode else account_dir.name)} · 会话数: {len(html_index_items)} · 导出时间: {esc_text(_now_iso())}</p>\n'
                    )
                    parts.append("    </div>\n")
                    parts.append('    <div class="wce-index-card">\n')

                    for item in html_index_items:
                        conv_dir0 = str(item.get("convDir") or "").strip()
                        meta0 = item.get("meta") or {}
                        display_name = str(meta0.get("displayName") or "会话").strip() or "会话"
                        avatar_path = str(meta0.get("avatarPath") or "").strip()
                        try:
                            msg_count = int(meta0.get("messageCount") or 0)
                        except Exception:
                            msg_count = 0

                        href = quote(document_path(layout, conv_dir0, "messages.html")) if conv_dir0 else ""
                        parts.append(f'      <a class="wce-index-item" href="{esc_attr(href)}">\n')
                        parts.append('        <div class="wce-session-avatar" aria-hidden="true">')
                        if avatar_path:
                            parts.append(
                                f'<img src="{esc_attr(avatar_path)}" alt="avatar" referrerpolicy="no-referrer" />'
                            )
                        else:
                            parts.append(
                                f'<div style="width:100%;height:100%;display:flex;align-items:center;justify-content:center;color:#fff;font-size:12px;font-weight:700;background-color:#4B5563">{esc_text(display_name[:1] or "?")}</div>'
                            )
                        parts.append("</div>\n")
                        parts.append('        <div class="wce-session-meta">\n')
                        parts.append(f'          <div class="wce-session-name">{esc_text(display_name)}</div>\n')
                        parts.append(f'          <div class="wce-session-sub">共 {msg_count} 条消息</div>\n')
                        parts.append("        </div>\n")
                        parts.append("      </a>\n")

                    parts.append("    </div>\n")
                    parts.append('    <p class="wce-index-sub" style="margin-top:16px">提示：完整解压后直接打开本文件。</p>\n')
                    parts.append("  </div>\n")
                    parts.append("</div>\n")
                    parts.append(_html_export_attribution_html())
                    parts.append("</body>\n")
                    parts.append("</html>\n")
                    zf.writestr("index.html", _minify_html_for_export("".join(parts)))
                    _safe_trace(
                        trace,
                        "html_index_written",
                        durationMs=_elapsed_ms(phase_started),
                        conversations=len(html_index_items),
                    )
                    _raise_if_job_cancelled(job, "html_index_written", trace)
                elif export_format == "excel":
                    zf.writestr(
                        "index.xlsx",
                        build_xlsx_workbook(
                            [
                                (
                                    "会话目录",
                                    ["会话", "用户名", "群聊", "消息数", "文件"],
                                    [
                                        [
                                            str((item.get("meta") or {}).get("displayName") or ""),
                                            str((item.get("meta") or {}).get("username") or ""),
                                            "是" if bool((item.get("meta") or {}).get("isGroup")) else "否",
                                            str((item.get("meta") or {}).get("messageCount") or 0),
                                            document_path(layout, item["convDir"], "messages.xlsx"),
                                        ]
                                        for item in excel_index_items
                                    ],
                                )
                            ]
                        ),
                    )

                phase_started = time.perf_counter()
                manifest = {
                    "schemaVersion": 1,
                    "exportedAt": _now_iso(),
                    "exportId": job.export_id,
                    "account": "hidden" if privacy_mode else account_dir.name,
                    "source": source_norm,
                    "format": export_format,
                    "scope": scope,
                    "filters": {
                        "startTime": st,
                        "endTime": et,
                        "messageTypes": sorted(want_types) if want_types else None,
                        "includeHidden": include_hidden,
                        "includeOfficial": include_official,
                    },
                    "options": {
                        "includeMedia": include_media,
                        "mediaKinds": media_kinds,
                        "allowProcessKeyExtract": allow_process_key_extract,
                        "downloadRemoteMedia": bool(download_remote_media),
                        "htmlPageSize": int(html_page_size) if export_format == "html" else None,
                        "privacyMode": privacy_mode,
                        "transcribeVoice": transcribe_voice,
                        "sourceRequested": source_requested,
                        **({"directoryLayout": layout} if layout is not None else {}),
                    },
                    "stats": {
                        "conversations": len(target_usernames),
                        "messagesExported": job.progress.messages_exported,
                        "mediaCopied": job.progress.media_copied,
                        "mediaMissing": job.progress.media_missing,
                    },
                }
                zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
                zf.writestr("report.json", json.dumps(report, ensure_ascii=False, indent=2))
                if folder_context is None:
                    write_zip_checksums(zf, job.export_id, check_cancel=lambda: _raise_if_job_cancelled(job, "checksums"))
                _safe_trace(
                    trace,
                    "manifest_written",
                    durationMs=_elapsed_ms(phase_started),
                    messagesExported=job.progress.messages_exported,
                    mediaCopied=job.progress.media_copied,
                    mediaMissing=job.progress.media_missing,
                    errors=len(report.get("errors") or []),
                    missingMedia=len(report.get("missingMedia") or []),
                )

            _safe_trace(trace, "zip_closed", tmpZip=str(tmp_zip))
            _raise_if_job_cancelled(job, "before_finalize", trace)

            phase_started = time.perf_counter()
            if job.background_folder:
                materialize_folder_archive(
                    job=job, archive_path=tmp_zip, context=folder_context, staging_dir=stage_path(job.journal.parent),
                    defer_native_commit=job.native_target is not None,
                    checkpoint=lambda: _raise_if_job_cancelled(job, "stage_incremental", trace),
                )
                tmp_zip.unlink()
                if job.native_target is None:
                    with self._lock:
                        _raise_if_job_cancelled(job, "before_stage_ready", trace)
                        manifest = job.change_manifest
                        manifest["previousBaselineSha256"] = opts["baselineSha256"]
                        manifest["resultBaselineSha256"] = (
                            opts["baselineSha256"] if manifest["state"]["unchanged"] else manifest["state"]["sha256"]
                        )
                        job.staged_files = staged_file_paths(job.journal.parent, manifest, STATE_FILE_NAME)
                        job.status = "awaiting_save"
                        self._save_queue_locked(job)
                    return

                def record_native_intent(receipt: dict) -> None:
                    with self._lock:
                        _raise_if_job_cancelled(job, "before_native_publish", trace)
                        job.native_receipt = receipt
                        job.status = "finalizing"
                        self._save_queue_locked(job)

                final_out = apply_native_folder(
                    job.native_target, job.change_manifest, job.staged_files, folder_context.old_state.get("files", {}),
                    before_writes=record_native_intent, on_file_error=job.record_output_failure,
                    authorize=lambda operation: get_credential_vault().run_if_request_epoch_current(
                        job.authorization_epoch, operation,
                    ),
                )
                job.folder_path = final_out
            elif job.background:
                with tmp_zip.open("rb+") as stream:
                    os.fsync(stream.fileno())
                with self._lock:
                    _raise_if_job_cancelled(job, "before_publish", trace)
                    job.status = "finalizing"
                    self._save_queue_locked(job)
                if not get_credential_vault().run_if_request_epoch_current(
                    job.authorization_epoch, lambda: _publish_temp_file(tmp_zip, final_zip, overwrite=False)
                ):
                    raise _JobCancelled()
                final_out = final_zip
            elif folder_context is not None:
                final_out = materialize_folder_archive(
                    job=job,
                    archive_path=tmp_zip,
                    context=folder_context,
                    staging_parent=exports_root,
                )
                tmp_zip.unlink(missing_ok=True)
            elif job.content_key is not None:
                final_out = final_zip.with_name(final_zip.name + ".wec")
                if final_out.exists():
                    final_out = final_out.with_name(
                        f"{final_zip.stem}_{job.export_id}{final_zip.suffix}.wec"
                    )
                encrypted_output_path = final_out
                encrypt_export_file_and_remove_source(
                    tmp_zip,
                    final_out,
                    export_id=job.export_id,
                    content_key=job.content_key,
                )
            else:
                if final_zip.exists():
                    final_zip = (exports_root / f"{final_zip.stem}_{job.export_id}{final_zip.suffix}").resolve()
                tmp_zip.replace(final_zip)
                final_out = final_zip
            if folder_context is not None:
                warning_parts: list[str] = []
                if folder_context.reset_baseline:
                    warning_parts.append("已重置基线并完整重建本次选择的会话。")
                recovered_files = int(job.incremental.get("filesRecovered") or 0)
                if recovered_files:
                    warning_parts.append(f"已补回 {recovered_files} 个缺失或异常的受管理文件。")
                if folder_context.repair_candidates:
                    warning_parts.append(f"发现 {len(folder_context.repair_candidates)} 个会话存在可恢复差异。")
                unresolved_unique = int(job.unresolved_media.get("uniqueCount") or 0)
                unresolved_references = int(job.unresolved_media.get("referenceCount") or 0)
                if unresolved_unique:
                    warning_parts.append(f"有 {unresolved_unique} 个媒体当前在源端不可用，影响 {unresolved_references} 条消息；重复修复不会产生变化。")
                if folder_context.history_synced:
                    warning_parts.append(f"已在追加新消息时同步 {len(folder_context.history_synced)} 个会话的历史变化。")
                if folder_context.unresolved_missing_owner_keys:
                    warning_parts.append(f"有 {len(folder_context.unresolved_missing_owner_keys)} 个缺失文件所属会话已不在当前数据源中，将在后续更新时继续尝试补回。")
                job.warning = " ".join(warning_parts)
            _safe_trace(trace, "zip_finalized", durationMs=_elapsed_ms(phase_started), finalZip=str(final_out))

            voice_failed = int(report.get("voiceTranscription", {}).get("failed", 0))
            if voice_failed:
                job.warning = f"{job.warning} {voice_failed} 条语音转写失败，具体原因已写入对应消息。".strip()
            with self._lock:
                job.status = "done"
                job.zip_path = final_out if folder_context is None else None
                job.finished_at = time.time()
            _safe_trace(
                trace,
                "job_done",
                durationMs=round(((job.finished_at or time.time()) - (job.started_at or job.created_at)) * 1000.0, 1),
                finalZip=str(final_out) if folder_context is None else "",
                folderPath=str(final_out) if folder_context is not None else "",
                messagesExported=job.progress.messages_exported,
                mediaCopied=job.progress.media_copied,
                mediaMissing=job.progress.media_missing,
            )
        except (_JobCancelled, ImageKeyScanCancelled):
            if job.background:
                if owns_part:
                    tmp_zip.unlink(missing_ok=True)
                if job.background_folder and job.staging_dir is not None:
                    clear_stage(job.journal.parent)
                    job.staging_dir = None
                    job.staged_files = {}
                raise _JobCancelled()
            try:
                if tmp_zip.exists():
                    tmp_zip.unlink()
            except Exception:
                pass
            if encrypted_output_path is not None:
                encrypted_output_path.unlink(missing_ok=True)
            with self._lock:
                job.status = "cancelled"
                job.finished_at = time.time()
            _safe_trace(
                trace,
                "job_cancelled",
                durationMs=round(((job.finished_at or time.time()) - (job.started_at or job.created_at)) * 1000.0, 1),
                messagesExported=job.progress.messages_exported,
                mediaCopied=job.progress.media_copied,
                mediaMissing=job.progress.media_missing,
            )
        except Exception:
            if owns_part:
                tmp_zip.unlink(missing_ok=True)
            if job.content_key is not None or folder_context is not None:
                if encrypted_output_path is not None:
                    encrypted_output_path.unlink(missing_ok=True)
                if job.staging_dir is not None and job.staging_dir.exists():
                    import shutil

                    shutil.rmtree(job.staging_dir, ignore_errors=True)
                    job.staging_dir = None
                    job.staged_files = {}
            raise
        finally:
            try:
                if resource_conn is not None:
                    resource_conn.close()
            except Exception:
                pass
            try:
                if head_image_conn is not None:
                    head_image_conn.close()
            except Exception:
                pass


def _resolve_export_targets(
    *,
    account_dir: Path,
    scope: ExportScope,
    usernames: list[str],
    include_hidden: bool,
    include_official: bool,
    source: str = "decrypted",
) -> list[str]:
    if scope == "selected":
        uniq = list(dict.fromkeys([str(u or "").strip() for u in usernames if str(u or "").strip()]))
        return uniq


    session_rows, session_hidden_by_username = _load_export_session_targets(account_dir)
    contact_usernames = _load_export_contact_usernames(account_dir)
    self_aliases = {account_dir.name, resolve_account_username(account_dir)}
    discovered_message_targets = _load_message_backed_export_targets(
        account_dir=account_dir,
        seed_usernames=contact_usernames,
    )

    def should_include(u: str) -> bool:
        if not u or u in self_aliases:
            return False
        if not include_hidden and int(session_hidden_by_username.get(u) or 0) == 1:
            return False
        if not _should_keep_session(u, include_official=include_official):
            return False
        if scope == "groups" and (not u.endswith("@chatroom")):
            return False
        if scope == "singles" and u.endswith("@chatroom"):
            return False
        return True

    out: list[str] = []
    seen: set[str] = set()
    for u, _sort_ts in session_rows:
        if u in seen or (not should_include(u)):
            continue
        seen.add(u)
        out.append(u)

    for u, _sort_ts in sorted(discovered_message_targets.items(), key=lambda item: (-int(item[1] or 0), item[0])):
        if u in seen or (not should_include(u)):
            continue
        seen.add(u)
        out.append(u)

    return out


from .shared_utils import pick_case_insensitive_value as _pick_case_insensitive_value


def _to_int(value: Any) -> int:
    try:
        return int(value or 0)
    except Exception:
        return 0


def _load_export_session_targets(account_dir: Path) -> tuple[list[tuple[str, int]], dict[str, int]]:
    session_db_path = resolve_account_database_dir(account_dir) / "session.db"
    if not session_db_path.exists():
        return [], {}

    conn = sqlite3.connect(str(session_db_path))
    conn.row_factory = sqlite3.Row
    try:
        columns = _sqlite_table_columns(conn, "SessionTable")
        if "username" not in columns:
            return [], {}

        hidden_expr = "is_hidden" if "is_hidden" in columns else "0"
        if "sort_timestamp" in columns:
            sort_expr = "sort_timestamp"
        elif "last_timestamp" in columns:
            sort_expr = "last_timestamp"
        else:
            sort_expr = "0"

        rows = conn.execute(
            f"""
            SELECT username, {hidden_expr} AS is_hidden, {sort_expr} AS sort_timestamp
            FROM SessionTable
            ORDER BY sort_timestamp DESC
            """,
        ).fetchall()
    finally:
        conn.close()

    out: list[tuple[str, int]] = []
    hidden_by_username: dict[str, int] = {}
    seen: set[str] = set()
    for r in rows:
        u = str(r["username"] or "").strip()
        if not u:
            continue
        try:
            hidden = int(r["is_hidden"] or 0)
        except Exception:
            hidden = 0
        if hidden:
            hidden_by_username[u] = 1
        else:
            hidden_by_username.setdefault(u, 0)
        if u in seen:
            continue
        seen.add(u)
        try:
            sort_ts = int(r["sort_timestamp"] or 0)
        except Exception:
            sort_ts = 0
        out.append((u, sort_ts))
    return out, hidden_by_username


def _sqlite_table_columns(conn: sqlite3.Connection, table_name: str) -> set[str]:
    rows = conn.execute(f"PRAGMA table_info({_quote_ident(table_name)})").fetchall()

    columns: set[str] = set()
    for row in rows:
        try:
            name = str(row["name"] if isinstance(row, sqlite3.Row) else row[1] or "").strip().lower()
        except Exception:
            name = ""
        if name:
            columns.add(name)
    return columns


def _load_export_contact_usernames(account_dir: Path) -> set[str]:
    contact_db_path = resolve_account_database_dir(account_dir) / "contact.db"
    if not contact_db_path.exists():
        return set()

    out: set[str] = set()
    conn = sqlite3.connect(str(contact_db_path))
    conn.row_factory = sqlite3.Row
    try:
        for table in ("contact", "stranger"):
            columns = _sqlite_table_columns(conn, table)
            if "username" not in columns:
                continue
            rows = conn.execute(f"SELECT username FROM {_quote_ident(table)}").fetchall()
            for row in rows:
                try:
                    username = str(row["username"] or "").strip()
                except Exception:
                    username = ""
                if username:
                    out.add(username)
    finally:
        conn.close()
    return out


def _load_name2id_usernames(conn: sqlite3.Connection) -> set[str]:
    columns = _sqlite_table_columns(conn, "Name2Id")
    username_col = "user_name" if "user_name" in columns else ("username" if "username" in columns else "")
    if not username_col:
        return set()

    out: set[str] = set()
    rows = conn.execute(f"SELECT {_quote_ident(username_col)} AS username FROM Name2Id").fetchall()
    for row in rows:
        try:
            username = str(row["username"] if isinstance(row, sqlite3.Row) else row[0] or "").strip()
        except Exception:
            username = ""
        if username:
            out.add(username)
    return out


def _message_table_latest_timestamp(conn: sqlite3.Connection, table_name: str) -> Optional[int]:
    quoted = _quote_ident(table_name)
    row = conn.execute(f"SELECT MAX(create_time) FROM {quoted}").fetchone()
    if row is not None and row[0] is not None:
        return int(row[0] or 0)

    row = conn.execute(f"SELECT 1 FROM {quoted} LIMIT 1").fetchone()
    if row is not None:
        return 0
    return None


def _load_message_backed_export_targets(*, account_dir: Path, seed_usernames: set[str]) -> dict[str, int]:
    out: dict[str, int] = {}
    self_aliases = {account_dir.name, resolve_account_username(account_dir)}
    for db_path in _iter_message_db_paths(account_dir):
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = sqlite3.connect(str(db_path))
            conn.row_factory = sqlite3.Row
            rows = conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            table_names = [str(r["name"] if isinstance(r, sqlite3.Row) else r[0] or "") for r in rows]
            lower_to_actual = {name.lower(): name for name in table_names if name}
            if not lower_to_actual:
                continue

            candidates = set(seed_usernames)
            candidates.update(_load_name2id_usernames(conn))
            for username in candidates:
                u = str(username or "").strip()
                if not u or u in self_aliases:
                    continue
                table_name = _resolve_msg_table_name_by_map(lower_to_actual, u)
                if not table_name:
                    continue
                latest_ts = _message_table_latest_timestamp(conn, table_name)
                if latest_ts is None:
                    continue
                previous_ts = out.get(u)
                if previous_ts is None or int(latest_ts or 0) > int(previous_ts or 0):
                    out[u] = int(latest_ts or 0)
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass
    return out


def build_chat_export_targets_preview(
    *,
    account_dir: Path,
    source: str = "auto",
    include_hidden: bool = True,
    include_official: bool = False,
    base_url: str = "",
) -> dict[str, Any]:
    source_requested = normalize_data_source(source, default="auto")
    source_norm = source_requested

    targets = _resolve_export_targets(
        account_dir=account_dir,
        scope="all",
        usernames=[],
        include_hidden=bool(include_hidden),
        include_official=bool(include_official),
        source=source_norm,
    )
    session_hidden_by_username: dict[str, int] = {}
    session_rows, session_hidden_by_username = _load_export_session_targets(account_dir)
    session_usernames = {u for u, _sort_ts in session_rows}
    contact_rows = _load_contact_rows(resolve_account_database_dir(account_dir) / "contact.db", targets)
    base = str(base_url or "").rstrip("/")

    conversations: list[dict[str, Any]] = []
    for u in targets:
        row = contact_rows.get(u)
        display_name = _pick_display_name(row, u) if row is not None else u
        avatar_path = _build_avatar_url(account_dir.name, u)
        conversations.append(
            {
                "username": u,
                "name": display_name,
                "displayName": display_name,
                "isGroup": bool(u.endswith("@chatroom")),
                "isHidden": bool(int(session_hidden_by_username.get(u) or 0) == 1),
                "inSessionList": bool(u in session_usernames),
                "avatar": f"{base}{avatar_path}" if base else avatar_path,
            }
        )

    group_count = sum(1 for item in conversations if bool(item.get("isGroup")))
    return {
        "status": "success",
        "account": account_dir.name,
        "source": source_norm,

        "includeHidden": bool(include_hidden),
        "includeOfficial": bool(include_official),
        "targets": conversations,
        "counts": {
            "total": len(conversations),
            "groups": group_count,
            "singles": len(conversations) - group_count,
        },
    }


def get_chat_export_targets_preview(
    *,
    account: Optional[str],
    source: Optional[str] = "auto",
    include_hidden: bool = True,
    include_official: bool = False,
    base_url: str = "",
) -> dict[str, Any]:
    account_dir = _resolve_account_dir(account)
    source_norm = normalize_data_source(source, default="auto")
    return build_chat_export_targets_preview(
        account_dir=account_dir,
        source=source_norm,
        include_hidden=include_hidden,
        include_official=include_official,
        base_url=base_url,
    )


def _conversation_dir_name(idx: int, display_name: str, username: str) -> str:
    h = uuid.uuid5(uuid.NAMESPACE_DNS, username).hex[:8] if username else uuid.uuid4().hex[:8]
    base = _safe_name(display_name, max_len=40) or "conversation"
    user_part = _safe_name(username, max_len=50) or "unknown"
    return f"{idx:04d}_{base}_{user_part}_{h}"


def _estimate_conversation_message_count(
    *,
    account_dir: Path,
    conv_username: str,
    start_time: Optional[int],
    end_time: Optional[int],
    local_types: Optional[set[int]] = None,
    source: str = "decrypted",
) -> int:

    total = 0
    for db_path in _iter_message_db_paths(account_dir):
        conn = sqlite3.connect(str(db_path))
        try:
            table = _resolve_msg_table_name(conn, conv_username)
            if not table:
                continue
            quoted = _quote_ident(table)
            where = []
            params: list[Any] = []
            if local_types:
                lt = sorted({int(x) for x in local_types if int(x) != 0})
                if lt:
                    placeholders = ",".join(["?"] * len(lt))
                    where.append(f"local_type IN ({placeholders})")
                    params.extend(lt)
            if start_time is not None:
                where.append("create_time >= ?")
                params.append(int(start_time))
            if end_time is not None:
                where.append("create_time <= ?")
                params.append(int(end_time))
            where_sql = (" WHERE " + " AND ".join(where)) if where else ""
            row = conn.execute(f"SELECT COUNT(1) FROM {quoted}{where_sql}", params).fetchone()
            if row and row[0] is not None:
                total += int(row[0])
        finally:
            conn.close()
    return total


@dataclass
class _Row:
    db_stem: str
    table_name: str
    local_id: int
    server_id: int
    local_type: int
    sort_seq: int
    create_time: int
    raw_text: str
    sender_username: str
    is_sent: bool
    packed_info_data: Any = None
    msg_source: Any = None
    is_revoked: bool = False
    revoke_time: int = 0
    extra_json: str = "{}"


def _merge_anti_revoke_into_row_stream(
    row_stream: Iterable[_Row],
    *,
    account_dir: Path,
    conv_username: str,
    start_time: Optional[int],
    end_time: Optional[int],
    local_types: Optional[set[int]] = None,
    descending: bool = False,
) -> Iterable[_Row]:
    revoked_map = get_revoked_messages_map(account_dir, conv_username)
    revoked_list = get_revoked_messages_list(account_dir, conv_username)

    def sort_key(r: _Row) -> tuple[int, int, int]:
        return (int(r.create_time or 0), int(r.sort_seq or 0), int(r.local_id or 0))

    if not revoked_map and not revoked_list:
        yield from row_stream
        return

    deleted_rows: list[_Row] = []
    for rev_row in revoked_list:
        ct = int(rev_row.get("create_time") or 0)
        if start_time is not None and ct < int(start_time):
            continue
        if end_time is not None and ct > int(end_time):
            continue
        lt = int(rev_row.get("local_type") or 1)
        if local_types is not None and lt not in local_types:
            continue
        rlid = int(rev_row.get("local_id") or 0)
        rsid_str = str(rev_row.get("server_id") or "").strip()
        rsid = int(rsid_str) if rsid_str.isdigit() else 0
        deleted_rows.append(
            _Row(
                db_stem=str(rev_row.get("source_db") or "anti_revoke"),
                table_name=str(rev_row.get("source_table") or "revoked_messages"),
                local_id=rlid,
                server_id=rsid,
                local_type=lt,
                sort_seq=int(rev_row.get("sort_seq") or 0),
                create_time=ct,
                raw_text=str(rev_row.get("content") or ""),
                sender_username=str(rev_row.get("sender_username") or ""),
                is_sent=bool(rev_row.get("is_sent")),
                packed_info_data=rev_row.get("packed_info_data"),
                msg_source=None,
                is_revoked=True,
                revoke_time=int(rev_row.get("revoke_time") or ct),
                extra_json=str(rev_row.get("extra_json") or "{}"),
            )
        )
    deleted_rows.sort(key=sort_key, reverse=descending)

    def tagged_stream() -> Iterable[_Row]:
        for r in row_stream:
            sid = str(r.server_id or 0).strip()
            lid = int(r.local_id or 0)
            if int(r.local_type or 0) != 10000:
                match = None
                if sid and sid != "0":
                    match = revoked_map.get(f"server:{sid}")
                elif lid > 0:
                    local_identity = f"{r.db_stem}:{r.table_name}:{lid}" if r.db_stem or r.table_name else str(lid)
                    match = revoked_map.get(f"local:{local_identity}")
                    if match is not None and str(match.get("server_id") or "0") != "0":
                        match = None
                if match is not None:
                    r.is_revoked = True
                    r.revoke_time = int(match.get("revoke_time") or r.create_time or 0)
                    if not getattr(r, "extra_json", "") or r.extra_json == "{}":
                        r.extra_json = str(match.get("extra_json") or "{}")
            yield r

    seen_non_sys_servers: set[str] = set()
    seen_non_sys_locals: set[tuple[str, str, int]] = set()
    tagged = tagged_stream()
    try:
        for r in heapq.merge(tagged, deleted_rows, key=sort_key, reverse=descending):
            sid = str(r.server_id or 0).strip()
            lid = int(r.local_id or 0)
            is_sys = (int(r.local_type or 0) == 10000)
            if not is_sys:
                if sid and sid != "0":
                    if sid in seen_non_sys_servers:
                        continue
                    seen_non_sys_servers.add(sid)
                elif lid > 0:
                    local_identity = (r.db_stem, r.table_name, lid)
                    if local_identity in seen_non_sys_locals:
                        continue
                    seen_non_sys_locals.add(local_identity)
            yield r
    finally:
        tagged.close()
        if hasattr(row_stream, 'close'):
            row_stream.close()


def _iter_rows_for_conversation(
    *,
    account_dir: Path,
    conv_username: str,
    start_time: Optional[int],
    end_time: Optional[int],
    local_types: Optional[set[int]] = None,
    source: str = "decrypted",
    checkpoint: Optional[Callable[[], None]] = None,
    descending: bool = False,
    include_archive: bool = True,
    db_paths: Optional[list[Path]] = None,
) -> Iterable[_Row]:

    if db_paths is None:
        db_paths = _iter_message_db_paths(account_dir)
    if not db_paths:
        raise FileNotFoundError(f"No decrypted message databases found for account {account_dir.name}.")

    account_wxid = resolve_account_self_username(account_dir)
    direction = 'DESC' if descending else 'ASC'

    def iter_db(db_path: Path) -> Iterable[_Row]:
        conn = sqlite3.connect(db_path.resolve().as_uri() + '?mode=ro', uri=True)
        conn.row_factory = sqlite3.Row
        try:
            table_name = _resolve_msg_table_name(conn, conv_username)
            if not table_name:
                return

            has_sender_names = "user_name" in _sqlite_table_columns(conn, "Name2Id")
            if (not has_sender_names):
                raise sqlite3.DatabaseError(f"Missing Name2Id.user_name sender mapping in {db_path}")
            # Force sqlite3 to return TEXT as raw bytes for this query, so we can zstd-decompress
            # compress_content reliably (and avoid losing binary payloads).
            conn.text_factory = bytes

            my_rowid, _matched_self_username = resolve_account_self_rowid(
                conn,
                account_dir,
            )
            if my_rowid is None:
                native_self_username = resolve_account_username(account_dir)
                if native_self_username:
                    native_rowid, native_match = resolve_account_self_rowid(
                        conn,
                        account_dir,
                        candidates=(native_self_username,),
                    )
                    if native_rowid is not None:
                        my_rowid, _matched_self_username = native_rowid, native_match
            resolved_account_wxid = _matched_self_username or account_wxid

            quoted = _quote_ident(table_name)
            has_packed_info_data = False
            source_column = None
            cols = conn.execute(f"PRAGMA table_info({quoted})").fetchall()
            column_names = {_decode_sqlite_text(c[1]).strip().lower() for c in cols}
            source_column = next((c for c in ('source', 'msg_source') if c in column_names), None)
            has_packed_info_data = "packed_info_data" in column_names

            where = []
            params: list[Any] = []
            if local_types:
                lt = sorted({int(x) for x in local_types if int(x) != 0})
                if lt:
                    placeholders = ",".join(["?"] * len(lt))
                    where.append(f"m.local_type IN ({placeholders})")
                    params.extend(lt)
            if start_time is not None:
                where.append("m.create_time >= ?")
                params.append(int(start_time))
            if end_time is not None:
                where.append("m.create_time <= ?")
                params.append(int(end_time))
            where_sql = (" WHERE " + " AND ".join(where)) if where else ""

            packed_select = (
                "m.packed_info_data AS packed_info_data, " if has_packed_info_data else "NULL AS packed_info_data, "
            )
            # AI 读取保留微信原始 @ 身份；旧库没有该列时仍可读取。
            packed_select += f'm.{source_column} AS msg_source, ' if source_column else 'NULL AS msg_source, '
            sql_with_join = (
                "SELECT "
                "m.local_id, m.server_id, m.local_type, m.sort_seq, m.real_sender_id, m.create_time, "
                "m.message_content, m.compress_content, "
                + packed_select
                + "n.user_name AS sender_username "
                f"FROM {quoted} m "
                "LEFT JOIN Name2Id n ON m.real_sender_id = n.rowid "
                f"{where_sql} "
                f"ORDER BY m.create_time {direction}, m.sort_seq {direction}, m.local_id {direction} "
            )
            sql_no_join = (
                "SELECT "
                "m.local_id, m.server_id, m.local_type, m.sort_seq, m.real_sender_id, m.create_time, "
                "m.message_content, m.compress_content, "
                + packed_select
                + "'' AS sender_username "
                f"FROM {quoted} m "
                f"{where_sql} "
                f"ORDER BY m.create_time {direction}, m.sort_seq {direction}, m.local_id {direction} "
            )

            cur = conn.execute(sql_with_join if has_sender_names else sql_no_join, params)

            batch = 400
            while True:
                rows = cur.fetchmany(batch)
                if not rows:
                    break
                for r in rows:
                    local_id = int(r["local_id"] or 0)
                    server_id = int(r["server_id"] or 0)
                    local_type = int(r["local_type"] or 0)
                    sort_seq = int(r["sort_seq"] or 0) if r["sort_seq"] is not None else 0
                    create_time = int(r["create_time"] or 0)
                    sender_username = _decode_sqlite_text(r["sender_username"]).strip()
                    raw_text = _decode_message_content(r["compress_content"], r["message_content"]).strip()
                    # Native pat/video records may store their actor in XML rather than Name2Id.
                    sender_from_xml = local_type in (266287972401, 43) and not sender_username
                    if sender_from_xml:
                        sender_username = _extract_sender_from_group_xml(raw_text, local_type=local_type)

                    if (local_type != 10000) and (not sender_username):
                        raise sqlite3.DatabaseError(
                            f"Missing Name2Id sender mapping for message {local_id} in {db_path}"
                        )

                    is_sent = False
                    if sender_from_xml or local_type == 266287972401:
                        is_sent = sender_username == resolved_account_wxid
                    elif my_rowid is not None:
                        try:
                            is_sent = int(r["real_sender_id"] or 0) == int(my_rowid)
                        except Exception:
                            is_sent = False

                    is_group = bool(conv_username.endswith("@chatroom"))

                    if is_sent:
                        sender_username = resolved_account_wxid
                    elif (not is_group) and (not sender_username):
                        sender_username = conv_username

                    yield _Row(
                        db_stem=db_path.stem,
                        table_name=table_name,
                        local_id=local_id,
                        server_id=server_id,
                        local_type=local_type,
                        sort_seq=sort_seq,
                        create_time=create_time,
                        raw_text=raw_text,
                        sender_username=sender_username,
                        is_sent=bool(is_sent),
                        packed_info_data=r["packed_info_data"],
                        msg_source=r["msg_source"],
                    )
        finally:
            try:
                conn.close()
            except Exception:
                pass

    streams = [iter_db(p) for p in db_paths]

    def sort_key(r: _Row) -> tuple[int, int, int]:
        return (int(r.create_time or 0), int(r.sort_seq or 0), int(r.local_id or 0))

    def merged_rows():
        try:
            yield from heapq.merge(*streams, key=sort_key, reverse=descending)
        finally:
            # heapq.merge 不负责关闭输入流；需主动释放各分库的 SQLite 连接。
            for stream in streams:
                stream.close()

    if not include_archive:
        return merged_rows()

    return _merge_anti_revoke_into_row_stream(
        merged_rows(),
        account_dir=account_dir,
        conv_username=conv_username,
        start_time=start_time,
        end_time=end_time,
        local_types=local_types,
        descending=descending,
    )


def _incremental_row_key(row: _Row) -> tuple[int, int, int, int, str, str]:
    return (
        int(row.create_time or 0),
        int(row.sort_seq or 0),
        int(row.local_id or 0),
        int(row.server_id or 0),
        str(row.db_stem or ""),
        str(row.table_name or ""),
    )


def _incremental_row_payload(row: _Row, message: dict[str, Any]) -> bytes:
    normalized_message = {
        key: value
        for key, value in message.items()
        if key not in {"createTimeText", "conversationUsername", "_mediaUsername"}
    }
    value = {
        "key": list(_incremental_row_key(row)),
        "message": normalized_message,
    }
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")


def _incremental_watermark(value: Any) -> tuple[int, int, int, int, str, str] | None:
    raw = value if isinstance(value, list) else []
    if len(raw) < 6:
        return None
    try:
        return (
            int(raw[0] or 0),
            int(raw[1] or 0),
            int(raw[2] or 0),
            int(raw[3] or 0),
            str(raw[4] or ""),
            str(raw[5] or ""),
        )
    except Exception:
        return None


def _probe_incremental_append(
    *,
    account_dir: Path,
    conv_username: str,
    start_time: Optional[int],
    end_time: Optional[int],
    source: str,
    old_state: dict[str, Any],
    want_types: Optional[set[str]] = None,
    is_group: bool = False,
    checkpoint: Optional[Callable[[], None]] = None,
) -> dict[str, Any]:
    """只读取旧水位之后的消息，供可分页格式执行真正的追加更新。"""

    old_watermark = _incremental_watermark(old_state.get("watermark"))
    if old_watermark is None:
        raise ValueError("incremental append requires one valid watermark")

    lower_bound = int(old_watermark[0] or 0)
    if start_time is not None:
        lower_bound = max(lower_bound, int(start_time))
    prepared_messages: list[dict[str, Any]] = []
    new_payloads: list[bytes] = []
    watermark = old_watermark
    rows = _iter_rows_for_conversation(
        account_dir=account_dir,
        conv_username=conv_username,
        start_time=lower_bound,
        end_time=end_time,
        local_types=None,
        source=source,
        checkpoint=checkpoint,
    )
    for row in rows:
        key = _incremental_row_key(row)
        if key <= old_watermark:
            continue
        watermark = max(watermark, key)
        parsed = _parse_message_for_export(
            row=row,
            conv_username=conv_username,
            is_group=is_group,
            resource_conn=None,
            resource_chat_id=None,
        )
        if not _is_render_type_selected(parsed.get("renderType"), want_types):
            continue
        prepared_messages.append(parsed)
        new_payloads.append(_incremental_row_payload(row, parsed))

    old_count = int(old_state.get("sourceRowCount") or old_state.get("messageCount") or 0)
    chained_hash = hashlib.sha256()
    chained_hash.update(b"wce-incremental-append-v1\0")
    chained_hash.update(str(old_state.get("historyFingerprint") or "").encode("ascii", errors="ignore"))
    for payload in new_payloads:
        chained_hash.update(len(payload).to_bytes(4, "big"))
        chained_hash.update(payload)
    return {
        "messageCount": old_count + len(prepared_messages),
        "newMessageCount": len(prepared_messages),
        "watermark": list(watermark),
        "historyFingerprint": (
            chained_hash.hexdigest()
            if prepared_messages
            else str(old_state.get("historyFingerprint") or "")
        ),
        "historyChanged": False,
        "preparedMessages": prepared_messages,
        "appendProbe": True,
    }


def _probe_incremental_conversation(
    *,
    account_dir: Path,
    conv_username: str,
    start_time: Optional[int],
    end_time: Optional[int],
    source: str,
    old_state: dict[str, Any],
    want_types: Optional[set[str]] = None,
    is_group: bool = False,
    privacy_mode: bool = False,
    checkpoint: Optional[Callable[[], None]] = None,
) -> dict[str, Any]:
    """流式计算旧水位前的历史指纹和当前会话水位。"""

    old_watermark = _incremental_watermark(old_state.get("watermark"))

    full_hash = hashlib.sha256()
    prefix_hash = hashlib.sha256()
    count = 0
    prefix_count = 0
    new_count = 0
    watermark: tuple[int, int, int, int, str, str] | None = None
    privacy_sender_alias_map: dict[str, int] = {}
    rows = _iter_rows_for_conversation(
        account_dir=account_dir,
        conv_username=conv_username,
        start_time=start_time,
        end_time=end_time,
        local_types=None,
        source=source,
        checkpoint=checkpoint,
    )
    for row in rows:
        parsed = _parse_message_for_export(
            row=row,
            conv_username=conv_username,
            is_group=is_group,
            resource_conn=None,
            resource_chat_id=None,
        )
        if not _is_render_type_selected(parsed.get("renderType"), want_types):
            continue
        if privacy_mode:
            _privacy_scrub_message(
                parsed,
                conv_is_group=is_group,
                sender_alias_map=privacy_sender_alias_map,
            )
        payload = _incremental_row_payload(row, parsed)
        key = _incremental_row_key(row)
        full_hash.update(len(payload).to_bytes(4, "big"))
        full_hash.update(payload)
        count += 1
        watermark = key
        if old_watermark is not None and key <= old_watermark:
            prefix_hash.update(len(payload).to_bytes(4, "big"))
            prefix_hash.update(payload)
            prefix_count += 1
        elif old_watermark is not None:
            new_count += 1

    old_exists = bool(old_state)
    if not old_exists or old_watermark is None:
        new_count = count
    old_count = int(old_state.get("sourceRowCount") or old_state.get("messageCount") or 0)
    old_fingerprint = str(old_state.get("historyFingerprint") or "")
    history_changed = bool(
        old_exists
        and old_watermark is not None
        and (
            prefix_count != old_count
            or prefix_hash.hexdigest() != old_fingerprint
        )
    )
    return {
        "messageCount": count,
        "newMessageCount": max(0, new_count),
        "watermark": list(watermark) if watermark is not None else [],
        "historyFingerprint": full_hash.hexdigest(),
        "historyChanged": history_changed,
    }


def _parse_message_for_export(
    *,
    row: _Row,
    conv_username: str,
    is_group: bool,
    resource_conn: Optional[sqlite3.Connection],
    resource_chat_id: Optional[int],
    sender_alias: str = "",
    resolve_display_name: Optional[Callable[[str], str]] = None,
) -> dict[str, Any]:
    raw_text = row.raw_text or ""
    sender_username = str(row.sender_username or "").strip()
    local_type = int(row.local_type or 0)

    if is_group and raw_text and (not raw_text.startswith("<")) and (not raw_text.startswith('"<')):
        sender_prefix, raw_text = _split_group_sender_prefix(raw_text, sender_username, sender_alias)
        if sender_prefix and (not sender_username):
            sender_username = sender_prefix

    # Ordinary group text is user content; only the sender mapping identifies its author.
    if is_group and local_type != 1 and raw_text and (raw_text.startswith("<") or raw_text.startswith('"<')):
        xml_sender = _extract_sender_from_group_xml(raw_text, local_type=local_type)
        if xml_sender:
            sender_username = xml_sender

    native_voice_transcript = (
        _extract_voice_transcript_from_packed_info(row.packed_info_data)
        if local_type == 34
        else ""
    )
    is_sent = bool(row.is_sent)

    render_type = "text"
    content_text = raw_text
    title = ""
    url = ""
    from_name = ""
    from_username = ""
    link_type = ""
    link_style = ""
    record_item = ""
    image_md5 = ""
    image_md5_candidates: list[str] = []
    image_file_id = ""
    image_file_id_candidates: list[str] = []
    emoji_md5 = ""
    emoji_url = ""
    thumb_url = ""
    image_url = ""
    video_md5 = ""
    video_thumb_md5 = ""
    video_file_id = ""
    video_thumb_file_id = ""
    video_url = ""
    video_thumb_url = ""
    voice_length = ""
    quote_username = ""
    quote_server_id = ""
    quote_type = ""
    quote_thumb_url = ""
    quote_voice_length = ""
    quote_title = ""
    quote_content = ""
    object_id = ""
    object_nonce_id = ""
    amount = ""
    cover_url = ""
    file_size = ""
    pay_sub_type = ""
    transfer_status = ""
    file_md5 = ""
    transfer_id = ""
    voip_type = ""
    location_lat: Optional[float] = None
    location_lng: Optional[float] = None
    location_poiname = ""
    location_label = ""

    if local_type == 10000:
        render_type = "system"
        system_display_name_resolver = None
        if resolve_display_name is not None:
            def system_display_name_resolver(username: str, fallback_display_name: str) -> str:
                resolved = str(resolve_display_name(username) or "").strip()
                if resolved and resolved != username:
                    return resolved
                fallback = str(fallback_display_name or "").strip()
                return fallback or resolved or username
        content_text = _parse_system_message_content(
            raw_text,
            resolve_display_name=system_display_name_resolver,
        )
    elif local_type == 49:
        parsed = _parse_app_message(raw_text)
        render_type = str(parsed.get("renderType") or "text")
        content_text = str(parsed.get("content") or "")
        title = str(parsed.get("title") or "")
        url = str(parsed.get("url") or "")
        from_name = str(parsed.get("from") or "")
        from_username = str(parsed.get("fromUsername") or "")
        link_type = str(parsed.get("linkType") or "")
        link_style = str(parsed.get("linkStyle") or "")
        object_id = str(parsed.get("objectId") or "")
        object_nonce_id = str(parsed.get("objectNonceId") or "")
        record_item = str(parsed.get("recordItem") or "")
        quote_username = str(parsed.get("quoteUsername") or "")
        quote_server_id = str(parsed.get("quoteServerId") or "")
        quote_type = str(parsed.get("quoteType") or "")
        quote_thumb_url = str(parsed.get("quoteThumbUrl") or "")
        quote_voice_length = str(parsed.get("quoteVoiceLength") or "")
        quote_title = str(parsed.get("quoteTitle") or "")
        quote_content = str(parsed.get("quoteContent") or "")
        amount = str(parsed.get("amount") or "")
        cover_url = str(parsed.get("coverUrl") or "")
        thumb_url = str(parsed.get("thumbUrl") or "")
        file_size = str(parsed.get("size") or "")
        pay_sub_type = str(parsed.get("paySubType") or "")
        file_md5 = str(parsed.get("fileMd5") or "")
        transfer_id = str(parsed.get("transferId") or "")

        if render_type == "transfer":
            if not transfer_id:
                transfer_id = _extract_xml_tag_or_attr(raw_text, "transferid") or ""
            transfer_status = _infer_transfer_status_text(
                is_sent=is_sent,
                paysubtype=pay_sub_type,
                receivestatus=str(parsed.get("receiveStatus") or ""),
                sendertitle=str(parsed.get("senderTitle") or ""),
                receivertitle=str(parsed.get("receiverTitle") or ""),
                senderdes=str(parsed.get("senderDes") or ""),
                receiverdes=str(parsed.get("receiverDes") or ""),
            )
            if not content_text:
                content_text = transfer_status or "转账"
    elif local_type == 266287972401:
        render_type = "system"
        template = _extract_xml_tag_text(raw_text, "template")
        content_text = "[拍一拍]" if template else "[拍一拍]"
    elif local_type == 244813135921:
        render_type = "quote"
        parsed = _parse_app_message(raw_text)
        content_text = str(parsed.get("content") or "[引用消息]")
        quote_username = str(parsed.get("quoteUsername") or "")
        quote_server_id = str(parsed.get("quoteServerId") or "")
        quote_type = str(parsed.get("quoteType") or "")
        quote_thumb_url = str(parsed.get("quoteThumbUrl") or "")
        quote_voice_length = str(parsed.get("quoteVoiceLength") or "")
        quote_title = str(parsed.get("quoteTitle") or "")
        quote_content = str(parsed.get("quoteContent") or "")
    elif local_type == 48:
        parsed = _parse_location_message(raw_text)
        render_type = str(parsed.get("renderType") or "location")
        content_text = str(parsed.get("content") or "[Location]")
        location_lat = parsed.get("locationLat")
        location_lng = parsed.get("locationLng")
        location_poiname = str(parsed.get("locationPoiname") or "")
        location_label = str(parsed.get("locationLabel") or "")
    elif local_type == 3:
        render_type = "image"
        image_md5_candidates = _extract_image_md5_candidates(raw_text)

        # Prefer message_resource.db md5 for local files: XML md5 frequently differs from the on-disk *.dat basename
        # (especially for *_t.dat thumbnails), causing offline media materialization to miss.
        if resource_conn is not None:
            try:
                md5_hit = _lookup_resource_md5(
                    resource_conn,
                    resource_chat_id,
                    message_local_type=local_type,
                    server_id=int(row.server_id or 0),
                    local_id=int(row.local_id or 0),
                    create_time=int(row.create_time or 0),
                )
            except Exception:
                md5_hit = ""

            md5_hit = str(md5_hit or "").strip().lower()
            if _is_md5(md5_hit):
                try:
                    image_md5_candidates.remove(md5_hit)
                except ValueError:
                    pass
                image_md5_candidates.insert(0, md5_hit)

        # Realtime/WCDB exports and newer decrypted tables may carry the real local media basename
        # in packed_info_data. Chat rendering already uses this field; keep HTML export aligned so
        # clipboard/pasted images with sparse XML still materialize offline instead of falling back to [图片].
        packed_md5 = _extract_md5_from_packed_info(getattr(row, "packed_info_data", None))
        if _is_md5(packed_md5):
            try:
                image_md5_candidates.remove(packed_md5)
            except ValueError:
                pass
            image_md5_candidates.insert(0, packed_md5)

        image_md5 = image_md5_candidates[0] if image_md5_candidates else ""

        image_url, image_file_id, image_file_id_candidates = _extract_image_cdn_refs(raw_text)
        content_text = "[图片]"
    elif local_type == 34:
        render_type = "voice"
        duration = _extract_xml_attr(raw_text, "voicelength")
        voice_length = duration
        content_text = f"[语音 {duration}秒]" if duration else "[语音]"
    elif local_type == 43 or local_type == 62:
        render_type = "video"
        video_md5 = _extract_xml_attr(raw_text, "md5")
        video_thumb_md5 = _extract_xml_attr(raw_text, "cdnthumbmd5")
        video_thumb_url_or_id = _extract_xml_attr(raw_text, "cdnthumburl") or _extract_xml_tag_text(
            raw_text, "cdnthumburl"
        )
        video_url_or_id = _extract_xml_attr(raw_text, "cdnvideourl") or _extract_xml_tag_text(
            raw_text, "cdnvideourl"
        )

        video_thumb_url = (
            video_thumb_url_or_id
            if str(video_thumb_url_or_id or "").strip().lower().startswith(("http://", "https://"))
            else ""
        )
        video_url = (
            video_url_or_id if str(video_url_or_id or "").strip().lower().startswith(("http://", "https://")) else ""
        )
        video_thumb_file_id = "" if video_thumb_url else (str(video_thumb_url_or_id or "").strip() or "")
        video_file_id = "" if video_url else (str(video_url_or_id or "").strip() or "")
        if (not video_thumb_md5) and resource_conn is not None:
            video_thumb_md5 = _lookup_resource_md5(
                resource_conn,
                resource_chat_id,
                message_local_type=local_type,
                server_id=int(row.server_id or 0),
                local_id=int(row.local_id or 0),
                create_time=int(row.create_time or 0),
            )
        packed_video_token = _extract_md5_from_packed_info(getattr(row, "packed_info_data", None))
        if _is_md5(packed_video_token):
            video_md5 = packed_video_token
            if not _is_md5(video_thumb_md5):
                video_thumb_md5 = packed_video_token
                video_thumb_file_id = ""
        content_text = "[视频]"
    elif local_type == 47:
        render_type = "emoji"
        emoji_md5 = _extract_xml_attr(raw_text, "md5")
        if not emoji_md5:
            emoji_md5 = _extract_xml_tag_text(raw_text, "md5")
        emoji_url = _extract_xml_attr(raw_text, "cdnurl")
        if not emoji_url:
            emoji_url = _extract_xml_tag_text(raw_text, "cdn_url")
        if (not emoji_md5) and resource_conn is not None:
            emoji_md5 = _lookup_resource_md5(
                resource_conn,
                resource_chat_id,
                message_local_type=local_type,
                server_id=int(row.server_id or 0),
                local_id=int(row.local_id or 0),
                create_time=int(row.create_time or 0),
            )
        content_text = "[表情]"
    elif local_type == 50:
        render_type = "voip"
        try:
            import re as _re

            block = raw_text
            m_voip = _re.search(
                r"(<VoIPBubbleMsg[^>]*>.*?</VoIPBubbleMsg>)",
                raw_text,
                flags=_re.IGNORECASE | _re.DOTALL,
            )
            if m_voip:
                block = m_voip.group(1) or raw_text
            room_type = str(_extract_xml_tag_text(block, "room_type") or "").strip()
            if room_type == "0":
                voip_type = "video"
            elif room_type == "1":
                voip_type = "audio"

            voip_msg = str(_extract_xml_tag_text(block, "msg") or "").strip()
            content_text = voip_msg or "通话"
        except Exception:
            content_text = "通话"
    elif local_type != 1:
        if not content_text:
            content_text = _infer_message_brief_by_local_type(local_type)
        else:
            if content_text.startswith("<") or content_text.startswith('"<'):
                parsed_special = False
                if "<appmsg" in content_text.lower():
                    parsed = _parse_app_message(content_text)
                    rt = str(parsed.get("renderType") or "")
                    if rt and rt != "text":
                        parsed_special = True
                        render_type = rt
                        content_text = str(parsed.get("content") or content_text)
                        title = str(parsed.get("title") or title)
                        url = str(parsed.get("url") or url)
                        from_name = str(parsed.get("from") or from_name)
                        from_username = str(parsed.get("fromUsername") or from_username)
                        link_type = str(parsed.get("linkType") or link_type)
                        link_style = str(parsed.get("linkStyle") or link_style)
                        object_id = str(parsed.get("objectId") or object_id)
                        object_nonce_id = str(parsed.get("objectNonceId") or object_nonce_id)
                        record_item = str(parsed.get("recordItem") or record_item)
                        quote_username = str(parsed.get("quoteUsername") or quote_username)
                        quote_server_id = str(parsed.get("quoteServerId") or quote_server_id)
                        quote_type = str(parsed.get("quoteType") or quote_type)
                        quote_thumb_url = str(parsed.get("quoteThumbUrl") or quote_thumb_url)
                        quote_voice_length = str(parsed.get("quoteVoiceLength") or quote_voice_length)
                        quote_title = str(parsed.get("quoteTitle") or quote_title)
                        quote_content = str(parsed.get("quoteContent") or quote_content)
                        amount = str(parsed.get("amount") or amount)
                        cover_url = str(parsed.get("coverUrl") or cover_url)
                        thumb_url = str(parsed.get("thumbUrl") or thumb_url)
                        file_size = str(parsed.get("size") or file_size)
                        pay_sub_type = str(parsed.get("paySubType") or pay_sub_type)
                        file_md5 = str(parsed.get("fileMd5") or file_md5)
                        transfer_id = str(parsed.get("transferId") or transfer_id)

                        if render_type == "transfer":
                            if not transfer_id:
                                transfer_id = _extract_xml_tag_or_attr(content_text, "transferid") or ""
                            transfer_status = _infer_transfer_status_text(
                                is_sent=is_sent,
                                paysubtype=pay_sub_type,
                                receivestatus=str(parsed.get("receiveStatus") or ""),
                                sendertitle=str(parsed.get("senderTitle") or ""),
                                receivertitle=str(parsed.get("receiverTitle") or ""),
                                senderdes=str(parsed.get("senderDes") or ""),
                                receiverdes=str(parsed.get("receiverDes") or ""),
                            )
                            if not content_text:
                                content_text = transfer_status or "转账"

                if not parsed_special:
                    t = _extract_xml_tag_text(content_text, "title")
                    d = _extract_xml_tag_text(content_text, "des")
                    content_text = t or d or _infer_message_brief_by_local_type(local_type)

    extra_raw = getattr(row, "extra_json", "")
    extra_meta: dict[str, Any] = {}
    if extra_raw and isinstance(extra_raw, str) and extra_raw != "{}":
        try:
            extra_meta = json.loads(extra_raw)
        except Exception:
            extra_meta = {}
    elif isinstance(extra_raw, dict):
        extra_meta = extra_raw

    if extra_meta:
        if not image_md5 and extra_meta.get("imageMd5"):
            image_md5 = str(extra_meta["imageMd5"])
            if image_md5 not in image_md5_candidates:
                image_md5_candidates.append(image_md5)
        if not native_voice_transcript and extra_meta.get("voiceTranscript"):
            native_voice_transcript = str(extra_meta["voiceTranscript"])
        if not video_md5 and extra_meta.get("videoMd5"):
            video_md5 = str(extra_meta["videoMd5"])
        if not video_thumb_md5 and extra_meta.get("videoThumbMd5"):
            video_thumb_md5 = str(extra_meta["videoThumbMd5"])
        if not emoji_md5 and extra_meta.get("emojiMd5"):
            emoji_md5 = str(extra_meta["emojiMd5"])
        if not file_md5 and extra_meta.get("fileMd5"):
            file_md5 = str(extra_meta["fileMd5"])
        if not file_size and extra_meta.get("fileSize"):
            file_size = str(extra_meta["fileSize"])
        if not title and extra_meta.get("title"):
            title = str(extra_meta["title"])
        if not url and extra_meta.get("url"):
            url = str(extra_meta["url"])
        if not link_type and extra_meta.get("linkType"):
            link_type = str(extra_meta["linkType"])
        if not link_style and extra_meta.get("linkStyle"):
            link_style = str(extra_meta["linkStyle"])
        if not quote_title and extra_meta.get("quoteTitle"):
            quote_title = str(extra_meta["quoteTitle"])
        if not quote_content and extra_meta.get("quoteContent"):
            quote_content = str(extra_meta["quoteContent"])
        if not quote_username and extra_meta.get("quoteUsername"):
            quote_username = str(extra_meta["quoteUsername"])
        if not quote_server_id and extra_meta.get("quoteServerId"):
            quote_server_id = str(extra_meta["quoteServerId"])
        if not amount and extra_meta.get("amount"):
            amount = str(extra_meta["amount"])
        if not transfer_status and extra_meta.get("transferStatus"):
            transfer_status = str(extra_meta["transferStatus"])
        if not voice_length and extra_meta.get("voiceLength"):
            voice_length = str(extra_meta["voiceLength"])
        if extra_meta.get("renderType") and (render_type == "text" or render_type == "unknown"):
            render_type = str(extra_meta["renderType"])
        if (not content_text or content_text in ("[链接]", "[引用]", "[聊天记录]", "[文件]")) and extra_meta.get("content"):
            content_text = str(extra_meta["content"])

    if not content_text:
        content_text = _infer_message_brief_by_local_type(local_type)

    if local_type == 266287972401:
        try:
            if raw_text:
                content_text = _parse_pat_message(raw_text, {})
        except Exception:
            pass

    return {
        "id": f"{row.db_stem}:{row.table_name}:{row.local_id}",
        "localId": row.local_id,
        "serverId": row.server_id,
        "createTime": row.create_time,
        "createTimeText": _format_ts(row.create_time),
        "sortSeq": row.sort_seq,
        "type": local_type,
        "renderType": render_type,
        "isSent": bool(is_sent),
        "senderUsername": sender_username,
        "conversationUsername": conv_username,
        "isGroup": bool(is_group),
        "content": content_text,
        "title": title,
        "url": url,
        "from": from_name,
        "fromUsername": from_username,
        "linkType": link_type,
        "linkStyle": link_style,
        "objectId": object_id,
        "objectNonceId": object_nonce_id,
        "recordItem": record_item,
        "thumbUrl": thumb_url,
        "imageMd5": image_md5,
        "imageFileId": image_file_id,
        "imageMd5Candidates": image_md5_candidates,
        "imageFileIdCandidates": image_file_id_candidates,
        "imageUrl": image_url,
        "emojiMd5": emoji_md5,
        "emojiUrl": emoji_url,
        "videoMd5": video_md5,
        "videoThumbMd5": video_thumb_md5,
        "videoFileId": video_file_id,
        "videoThumbFileId": video_thumb_file_id,
        "videoUrl": video_url,
        "videoThumbUrl": video_thumb_url,
        "voiceLength": voice_length,
        "voiceTranscript": native_voice_transcript,
        "voiceTranscriptStatus": "success" if native_voice_transcript else "idle",
        "voiceTranscriptError": "",
        "voiceTranscriptLanguage": "",
        "voiceTranscriptModel": "wechat-native" if native_voice_transcript else "",
        "quoteUsername": quote_username,
        "quoteServerId": quote_server_id,
        "quoteType": quote_type,
        "quoteThumbUrl": quote_thumb_url,
        "quoteVoiceLength": quote_voice_length,
        "quoteTitle": quote_title,
        "quoteContent": quote_content,
        "amount": amount,
        "coverUrl": cover_url,
        "fileSize": file_size,
        "fileMd5": file_md5,
        "paySubType": pay_sub_type,
        "transferStatus": transfer_status,
        "transferId": transfer_id,
        "voipType": voip_type,
        "locationLat": location_lat,
        "locationLng": location_lng,
        "locationPoiname": location_poiname,
        "locationLabel": location_label,
        "isRevoked": bool(getattr(row, "is_revoked", False)),
        "revokeTime": int(getattr(row, "revoke_time", 0) or 0),
    }


def _write_conversation_json(
    *,
    zf: zipfile.ZipFile,
    conv_dir: str,
    account_dir: Path,
    conv_username: str,
    conv_name: str,
    conv_avatar_path: str,
    conv_is_group: bool,
    start_time: Optional[int],
    end_time: Optional[int],
    want_types: Optional[set[str]],
    local_types: Optional[set[int]],
    source: str = "decrypted",
    resource_conn: Optional[sqlite3.Connection],
    resource_chat_id: Optional[int],
    head_image_conn: Optional[sqlite3.Connection],
    resolve_display_name: Any,
    privacy_mode: bool,
    include_media: bool,
    media_kinds: list[MediaKind],
    media_written: dict[str, str],
    avatar_written: dict[str, str],
    report: dict[str, Any],
    allow_process_key_extract: bool,
    media_db_path: Path,
    media_index: Optional[MediaPathIndex],
    job: ExportJob,
    lock: threading.Lock,
    prepared_messages: Optional[list[dict[str, Any]]] = None,
    after_payload_written: Optional[Callable[[Path], None]] = None,
    include_archive_payload: bool = True,
    payload_format: Literal["json", "weclone_csv", "compact_json", "chatlab_jsonl"] = "json",
) -> int:
    arcname = document_path(job.options.get("directoryLayout"), conv_dir, "messages.json")
    exported = 0
    _trace_id, trace = create_perf_trace(
        logger,
        "chat_export_conversation_writer",
        exportId=job.export_id,
        format=payload_format,
        conversation=conv_username,
    )
    _safe_trace(
        trace,
        "writer_started",
        convDir=conv_dir,
        displayName=conv_name,
        includeMedia=include_media,
        mediaKinds=media_kinds,
        privacyMode=privacy_mode,
        messageTypes=sorted(want_types) if want_types else None,
    )

    contact_conn: Optional[sqlite3.Connection] = None
    alias_cache: dict[str, str] = {}
    phase_started = time.perf_counter()
    if conv_is_group:
        try:
            contact_db_path = resolve_account_database_dir(account_dir) / "contact.db"
            if contact_db_path.exists():
                contact_conn = open_sqlite_readonly(contact_db_path)
        except Exception:
            contact_conn = None
    _safe_trace(
        trace,
        "alias_db_ready",
        durationMs=_elapsed_ms(phase_started),
        isGroup=conv_is_group,
        hasAliasDb=contact_conn is not None,
    )

    def lookup_alias(username: str) -> str:
        u = str(username or "").strip()
        if not u or contact_conn is None:
            return ""
        if u in alias_cache:
            return alias_cache[u]

        alias = ""
        try:
            r = contact_conn.execute("SELECT alias FROM contact WHERE username = ? LIMIT 1", (u,)).fetchone()
            if r is not None and r[0] is not None:
                alias = str(r[0] or "").strip()
            if not alias:
                r = contact_conn.execute("SELECT alias FROM stranger WHERE username = ? LIMIT 1", (u,)).fetchone()
                if r is not None and r[0] is not None:
                    alias = str(r[0] or "").strip()
        except Exception:
            alias = ""

        alias_cache[u] = alias
        return alias

    # NOTE: Do not keep an entry handle opened while also writing other entries (avatars/media).
    # zipfile forbids interleaving writes; stream to a temp file then add it to zip at the end.
    with tempfile.TemporaryDirectory(prefix="wechat_chat_export_") as tmp_dir:
        tmp_path = Path(tmp_dir) / "payload"
        with open(tmp_path, "w", encoding="utf-8", newline="") as tw, ExitStack() as writer_handles:
            if contact_conn is not None:
                writer_handles.callback(contact_conn.close)
            metadata = {
                "schemaVersion": 1,
                "exportedAt": _now_iso(),
                "account": "hidden" if privacy_mode else account_dir.name,
                "conversation": {
                    "username": "" if privacy_mode else conv_username,
                    "displayName": "已隐藏" if privacy_mode else conv_name,
                    "avatarPath": "" if privacy_mode else (conv_avatar_path or ""),
                    "isGroup": bool(conv_is_group),
                },
                "filters": {
                    "startTime": int(start_time) if start_time else None,
                    "endTime": int(end_time) if end_time else None,
                    "messageTypes": sorted(want_types) if want_types else None,
                },
            }
            writer: ChatLabJsonlWriter | CompactJsonWriter | WeCloneCsvWriter | None = None
            media_ref_counter: Optional[Iterator[int]] = None
            if payload_format == "compact_json":
                writer = CompactJsonWriter(tw, metadata=metadata, privacy=privacy_mode)
            elif payload_format == "weclone_csv":
                room = Path(conv_dir).name if privacy_mode else conv_username
                writer = WeCloneCsvWriter(tw, room=room, privacy=privacy_mode)
            elif payload_format == "chatlab_jsonl":
                writer = ChatLabJsonlWriter(tw, metadata=metadata, privacy=privacy_mode)
                media_ref_counter = itertools.count(1)
            else:
                tw.write("{\n")
                for name, value in metadata.items():
                    tw.write(f'  "{name}": {json.dumps(value, ensure_ascii=False)},\n')
                tw.write('  "messages": [\n')

            sender_alias_map: dict[str, int] = {}
            first = True
            scanned = 0
            source_messages: Iterable[Any] = prepared_messages if prepared_messages is not None else _iter_rows_for_conversation(
                account_dir=account_dir,
                conv_username=conv_username,
                start_time=start_time,
                end_time=end_time,
                local_types=local_types,
                source=source,
                checkpoint=lambda: _raise_if_job_cancelled(
                    job,
                    "json.snapshot_fetch",
                    trace,
                    conversation=conv_username,
                ),
            )
            if prepared_messages is None:
                writer_handles.callback(source_messages.close)
            for source_message in source_messages:
                scanned += 1
                _raise_if_job_cancelled(
                    job,
                    "json.scan",
                    trace,
                    conversation=conv_username,
                    scanned=scanned,
                    exported=exported,
                )
                _log_writer_progress(
                    trace,
                    export_format=payload_format,
                    job=job,
                    conv_username=conv_username,
                    scanned=scanned,
                    exported=exported,
                )

                if prepared_messages is not None:
                    msg = copy.deepcopy(source_message)
                else:
                    row = source_message
                    sender_alias = ""
                    if conv_is_group and row.raw_text and (not row.raw_text.startswith("<")) and (not row.raw_text.startswith('"<')):
                        sep = row.raw_text.find(":\n")
                        if sep > 0:
                            prefix = row.raw_text[:sep].strip()
                            su = str(row.sender_username or "").strip()
                            if prefix and su and prefix != su:
                                strong_hint = prefix.startswith("wxid_") or prefix.endswith("@chatroom") or "@" in prefix
                                if not strong_hint:
                                    body_probe = row.raw_text[sep + 2 :].lstrip("\n").lstrip()
                                    body_is_xml = body_probe.startswith("<") or body_probe.startswith('"<')
                                    if not body_is_xml:
                                        sender_alias = lookup_alias(su)

                    phase_started = time.perf_counter()
                    msg = _parse_message_for_export(
                        row=row,
                        conv_username=conv_username,
                        is_group=conv_is_group,
                        resource_conn=resource_conn,
                        resource_chat_id=resource_chat_id,
                        sender_alias=sender_alias,
                        resolve_display_name=resolve_display_name,
                    )
                    _log_export_slow_step(
                        "json.parse_message",
                        phase_started,
                        exportId=job.export_id,
                        conversation=conv_username,
                        scanned=scanned,
                        localType=row.local_type,
                        serverId=row.server_id,
                    )
                if not _is_render_type_selected(msg.get("renderType"), want_types):
                    continue

                media_conv_username = str(msg.pop("_mediaUsername", "") or "").strip() or conv_username
                su = str(msg.get("senderUsername") or "").strip()
                if privacy_mode:
                    _privacy_scrub_message(msg, conv_is_group=conv_is_group, sender_alias_map=sender_alias_map)
                else:
                    msg["senderDisplayName"] = resolve_display_name(su) if su else ""
                    phase_started = time.perf_counter()
                    msg["senderAvatarPath"] = (
                        _materialize_avatar(
                            zf=zf,
                            head_image_conn=head_image_conn,
                            username=su,
                            avatar_written=avatar_written,
                        )
                        if (su and head_image_conn is not None)
                        else ""
                    )
                    _log_export_slow_step(
                        "json.sender_avatar",
                        phase_started,
                        exportId=job.export_id,
                        conversation=conv_username,
                        scanned=scanned,
                        sender=su,
                    )

                if include_media:
                    phase_started = time.perf_counter()
                    _attach_offline_media(
                        zf=zf,
                        conv_dir=conv_dir,
                        account_dir=account_dir,
                        conv_username=media_conv_username,
                        owner_username=conv_username,
                        msg=msg,
                        media_written=media_written,
                        report=report,
                        media_kinds=media_kinds,
                        allow_process_key_extract=allow_process_key_extract,
                        media_db_path=media_db_path,
                        media_index=media_index,
                        resource_conn=resource_conn,
                        lock=lock,
                        job=job,
                        message_seq=(exported + 1) if payload_format == "chatlab_jsonl" else None,
                        media_ref_counter=media_ref_counter,
                    )
                    _log_export_slow_step(
                        "json.attach_media",
                        phase_started,
                        exportId=job.export_id,
                        conversation=conv_username,
                        scanned=scanned,
                        renderType=msg.get("renderType"),
                        localId=msg.get("localId"),
                        serverId=msg.get("serverId"),
                    )

                _attach_voice_transcript(
                    account_dir=account_dir,
                    msg=msg,
                    report=report,
                    job=job,
                )

                if msg.get("isRevoked"):
                    c = str(msg.get("content") or "").strip()
                    if not c:
                        c = str(_infer_message_brief_by_local_type(int(msg.get("type") or 1)))
                    if not c.startswith("【已撤回】"):
                        msg["content"] = f"【已撤回】{c}"

                if writer is not None:
                    writer.append(msg)
                else:
                    if not first:
                        tw.write(",\n")
                    tw.write("    " + json.dumps(msg, ensure_ascii=False))
                first = False

                exported += 1
                with lock:
                    job.progress.messages_exported += 1
                    job.progress.current_conversation_messages_exported = exported

            if writer is not None:
                arcname = document_path(job.options.get("directoryLayout"), conv_dir, writer.finish())
            else:
                tw.write("\n  ]\n}\n")
            tw.flush()
            _log_writer_progress(
                trace,
                export_format=payload_format,
                job=job,
                conv_username=conv_username,
                scanned=scanned,
                exported=exported,
                force=True,
            )
            _safe_trace(trace, "messages_temp_written", scanned=scanned, exported=exported)

        if after_payload_written is not None:
            after_payload_written(tmp_path)

        if include_archive_payload:
            phase_started = time.perf_counter()
            zf.write(str(tmp_path), arcname)
            _safe_trace(trace, "zip_entry_written", durationMs=_elapsed_ms(phase_started), arcname=arcname)
    if contact_conn is not None:
        try:
            contact_conn.close()
        except Exception:
            pass

    _safe_trace(trace, "writer_done", exported=exported)
    return exported


def _write_conversation_excel(**kwargs: Any) -> int:
    """Write an Excel view from the normalized JSON conversation payload.

    The JSON writer provides the normalized temporary payload, while the workbook
    is the only conversation data file added to an Excel archive.
    """
    zf = kwargs["zf"]
    conv_dir = str(kwargs["conv_dir"])

    def write_workbook(json_path: Path) -> None:
        payload = json.loads(json_path.read_text(encoding="utf-8"))
        messages = payload.get("messages") if isinstance(payload, dict) else []
        rows: list[list[str]] = []
        for index, message_raw in enumerate(messages if isinstance(messages, list) else [], start=1):
            message = message_raw if isinstance(message_raw, dict) else {"value": message_raw}
            if str(message.get("renderType") or "") == "voice" and message.get("voiceTranscriptStatus") == "success":
                transcript = str(message.get("voiceTranscript") or "").strip() or "[未识别到文字]"
                content = f"{message.get('content') or '[语音]'} 转写：{transcript}"
            elif str(message.get("renderType") or "") == "voice" and message.get("voiceTranscriptStatus") == "error":
                content = f"{message.get('content') or '[语音]'} 转写失败：{message['voiceTranscriptError']}"
            else:
                content = str(
                    message.get("content")
                    or message.get("title")
                    or message.get("description")
                    or message.get("fileName")
                    or ""
                ).strip()
            if not content:
                content = json.dumps(message, ensure_ascii=False, default=str, sort_keys=True)
            is_revoked = bool(message.get("isRevoked"))
            if is_revoked and not content.startswith("【已撤回】"):
                content = f"【已撤回】{content}"
            msg_type = str(message.get("renderType") or message.get("type") or "")
            if is_revoked and not msg_type.startswith("【已撤回】"):
                msg_type = f"【已撤回】{msg_type}"
            rows.append(
                [
                    str(index),
                    str(message.get("createTimeText") or message.get("createTime") or message.get("timestamp") or ""),
                    str(message.get("senderDisplayName") or message.get("senderUsername") or ""),
                    msg_type,
                    content,
                    str(message.get("localId") or ""),
                    str(message.get("serverId") or ""),
                ]
            )
        conversation = payload.get("conversation") if isinstance(payload, dict) else {}
        filters = payload.get("filters") if isinstance(payload, dict) else {}
        workbook = build_xlsx_workbook(
            [
                ("消息", ["序号", "时间", "发送者", "消息类型", "内容", "本地 ID", "服务 ID"], rows),
                (
                    "会话信息",
                    ["字段", "值"],
                    [
                        ["账号", payload.get("account", "") if isinstance(payload, dict) else ""],
                        ["会话", conversation.get("displayName", "") if isinstance(conversation, dict) else ""],
                        ["用户名", conversation.get("username", "") if isinstance(conversation, dict) else ""],
                        ["是否群聊", conversation.get("isGroup", "") if isinstance(conversation, dict) else ""],
                        ["导出时间", payload.get("exportedAt", "") if isinstance(payload, dict) else ""],
                        ["筛选条件", json.dumps(filters, ensure_ascii=False, default=str) if isinstance(filters, dict) else ""],
                    ],
                ),
            ]
        )
        zf.writestr(document_path(kwargs["job"].options.get("directoryLayout"), conv_dir, "messages.xlsx"), workbook)

    return _write_conversation_json(
        **kwargs,
        after_payload_written=write_workbook,
        include_archive_payload=False,
    )


def _write_conversation_txt(
    *,
    zf: zipfile.ZipFile,
    conv_dir: str,
    account_dir: Path,
    conv_username: str,
    conv_name: str,
    conv_avatar_path: str,
    conv_is_group: bool,
    start_time: Optional[int],
    end_time: Optional[int],
    want_types: Optional[set[str]],
    local_types: Optional[set[int]],
    source: str = "decrypted",
    resource_conn: Optional[sqlite3.Connection],
    resource_chat_id: Optional[int],
    head_image_conn: Optional[sqlite3.Connection],
    resolve_display_name: Any,
    privacy_mode: bool,
    include_media: bool,
    media_kinds: list[MediaKind],
    media_written: dict[str, str],
    avatar_written: dict[str, str],
    report: dict[str, Any],
    allow_process_key_extract: bool,
    media_db_path: Path,
    media_index: Optional[MediaPathIndex],
    job: ExportJob,
    lock: threading.Lock,
    prepared_messages: Optional[list[dict[str, Any]]] = None,
) -> int:
    arcname = document_path(job.options.get("directoryLayout"), conv_dir, "messages.txt")
    exported = 0
    _trace_id, trace = create_perf_trace(
        logger,
        "chat_export_conversation_writer",
        exportId=job.export_id,
        format="txt",
        conversation=conv_username,
    )
    _safe_trace(
        trace,
        "writer_started",
        convDir=conv_dir,
        displayName=conv_name,
        includeMedia=include_media,
        mediaKinds=media_kinds,
        privacyMode=privacy_mode,
        messageTypes=sorted(want_types) if want_types else None,
    )

    contact_conn: Optional[sqlite3.Connection] = None
    alias_cache: dict[str, str] = {}
    phase_started = time.perf_counter()
    if conv_is_group:
        try:
            contact_db_path = resolve_account_database_dir(account_dir) / "contact.db"
            if contact_db_path.exists():
                contact_conn = sqlite3.connect(str(contact_db_path))
        except Exception:
            contact_conn = None
    _safe_trace(
        trace,
        "alias_db_ready",
        durationMs=_elapsed_ms(phase_started),
        isGroup=conv_is_group,
        hasAliasDb=contact_conn is not None,
    )

    def lookup_alias(username: str) -> str:
        u = str(username or "").strip()
        if not u or contact_conn is None:
            return ""
        if u in alias_cache:
            return alias_cache[u]

        alias = ""
        try:
            r = contact_conn.execute("SELECT alias FROM contact WHERE username = ? LIMIT 1", (u,)).fetchone()
            if r is not None and r[0] is not None:
                alias = str(r[0] or "").strip()
            if not alias:
                r = contact_conn.execute("SELECT alias FROM stranger WHERE username = ? LIMIT 1", (u,)).fetchone()
                if r is not None and r[0] is not None:
                    alias = str(r[0] or "").strip()
        except Exception:
            alias = ""

        alias_cache[u] = alias
        return alias

    # Same as JSON: write to temp file first to avoid zip interleaving writes.
    with tempfile.TemporaryDirectory(prefix="wechat_chat_export_") as tmp_dir:
        tmp_path = Path(tmp_dir) / "messages.txt"
        with open(tmp_path, "w", encoding="utf-8", newline="\n") as tw, ExitStack() as writer_handles:
            if contact_conn is not None:
                writer_handles.callback(contact_conn.close)
            if privacy_mode:
                tw.write("会话: 已隐藏\n")
                tw.write("账号: hidden\n")
            else:
                tw.write(f"会话: {conv_name} ({conv_username})\n")
                tw.write(f"账号: {account_dir.name}\n")
                if conv_avatar_path:
                    tw.write(f"会话头像: {conv_avatar_path}\n")
            if start_time or end_time:
                st = _format_ts(int(start_time)) if start_time else "不限"
                et = _format_ts(int(end_time)) if end_time else "不限"
                tw.write(f"时间范围: {st} ~ {et}\n")
            if want_types:
                tw.write(f"消息类型: {', '.join(sorted(want_types))}\n")
            tw.write(f"导出时间: {_now_iso()}\n")
            tw.write("\n")

            sender_alias_map: dict[str, int] = {}
            scanned = 0
            source_messages: Iterable[Any] = prepared_messages if prepared_messages is not None else _iter_rows_for_conversation(
                account_dir=account_dir,
                conv_username=conv_username,
                start_time=start_time,
                end_time=end_time,
                local_types=local_types,
                source=source,
                checkpoint=lambda: _raise_if_job_cancelled(
                    job,
                    "txt.snapshot_fetch",
                    trace,
                    conversation=conv_username,
                ),
            )
            if prepared_messages is None:
                writer_handles.callback(source_messages.close)
            for source_message in source_messages:
                scanned += 1
                _raise_if_job_cancelled(
                    job,
                    "txt.scan",
                    trace,
                    conversation=conv_username,
                    scanned=scanned,
                    exported=exported,
                )
                _log_writer_progress(
                    trace,
                    export_format="txt",
                    job=job,
                    conv_username=conv_username,
                    scanned=scanned,
                    exported=exported,
                )
                if prepared_messages is not None:
                    msg = copy.deepcopy(source_message)
                else:
                    row = source_message
                    sender_alias = ""
                    if conv_is_group and row.raw_text and (not row.raw_text.startswith("<")) and (not row.raw_text.startswith('"<')):
                        sep = row.raw_text.find(":\n")
                        if sep > 0:
                            prefix = row.raw_text[:sep].strip()
                            su = str(row.sender_username or "").strip()
                            if prefix and su and prefix != su:
                                strong_hint = prefix.startswith("wxid_") or prefix.endswith("@chatroom") or "@" in prefix
                                if not strong_hint:
                                    body_probe = row.raw_text[sep + 2 :].lstrip("\n").lstrip()
                                    body_is_xml = body_probe.startswith("<") or body_probe.startswith('"<')
                                    if not body_is_xml:
                                        sender_alias = lookup_alias(su)

                    phase_started = time.perf_counter()
                    msg = _parse_message_for_export(
                        row=row,
                        conv_username=conv_username,
                        is_group=conv_is_group,
                        resource_conn=resource_conn,
                        resource_chat_id=resource_chat_id,
                        sender_alias=sender_alias,
                        resolve_display_name=resolve_display_name,
                    )
                    _log_export_slow_step(
                        "txt.parse_message",
                        phase_started,
                        exportId=job.export_id,
                        conversation=conv_username,
                        scanned=scanned,
                        localType=row.local_type,
                        serverId=row.server_id,
                    )
                if not _is_render_type_selected(msg.get("renderType"), want_types):
                    continue

                media_conv_username = str(msg.pop("_mediaUsername", "") or "").strip() or conv_username
                su = str(msg.get("senderUsername") or "").strip()
                if privacy_mode:
                    _privacy_scrub_message(msg, conv_is_group=conv_is_group, sender_alias_map=sender_alias_map)
                else:
                    msg["senderDisplayName"] = resolve_display_name(su) if su else ""
                    phase_started = time.perf_counter()
                    msg["senderAvatarPath"] = (
                        _materialize_avatar(
                            zf=zf,
                            head_image_conn=head_image_conn,
                            username=su,
                            avatar_written=avatar_written,
                        )
                        if (su and head_image_conn is not None)
                        else ""
                    )
                    _log_export_slow_step(
                        "txt.sender_avatar",
                        phase_started,
                        exportId=job.export_id,
                        conversation=conv_username,
                        scanned=scanned,
                        sender=su,
                    )

                if include_media:
                    phase_started = time.perf_counter()
                    _attach_offline_media(
                        zf=zf,
                        conv_dir=conv_dir,
                        account_dir=account_dir,
                        conv_username=media_conv_username,
                        owner_username=conv_username,
                        msg=msg,
                        media_written=media_written,
                        report=report,
                        media_kinds=media_kinds,
                        allow_process_key_extract=allow_process_key_extract,
                        media_db_path=media_db_path,
                        media_index=media_index,
                        resource_conn=resource_conn,
                        lock=lock,
                        job=job,
                    )
                    _log_export_slow_step(
                        "txt.attach_media",
                        phase_started,
                        exportId=job.export_id,
                        conversation=conv_username,
                        scanned=scanned,
                        renderType=msg.get("renderType"),
                        localId=msg.get("localId"),
                        serverId=msg.get("serverId"),
                    )

                _attach_voice_transcript(
                    account_dir=account_dir,
                    msg=msg,
                    report=report,
                    job=job,
                )

                tw.write(_format_message_line_txt(msg=msg) + "\n")

                exported += 1
                with lock:
                    job.progress.messages_exported += 1
                    job.progress.current_conversation_messages_exported = exported

            tw.flush()
            _log_writer_progress(
                trace,
                export_format="txt",
                job=job,
                conv_username=conv_username,
                scanned=scanned,
                exported=exported,
                force=True,
            )
            _safe_trace(trace, "messages_temp_written", scanned=scanned, exported=exported)

        phase_started = time.perf_counter()
        zf.write(str(tmp_path), arcname)
        _safe_trace(trace, "zip_entry_written", durationMs=_elapsed_ms(phase_started), arcname=arcname)
    if contact_conn is not None:
        try:
            contact_conn.close()
        except Exception:
            pass

    _safe_trace(trace, "writer_done", exported=exported)
    return exported


def _html_incremental_snapshot_text(text: str) -> Optional[dict[str, Any]]:
    """读取 HTML 的最后一页和分页元数据；结构不匹配时安全回退全量生成。"""

    marker = '<div id="wceMessageList">\n'
    marker_at = text.find(marker)
    if marker_at < 0:
        return None
    content_start = marker_at + len(marker)
    page_pattern = re.compile(
        r'<script type="application/json" id="wcePageMeta">(.*?)</script>',
        flags=re.DOTALL,
    )
    page_match = page_pattern.search(text, content_start)
    brand_at = text.find('<div id="wceBrandAttribution"', content_start)
    boundary = page_match.start() if page_match is not None else brand_at
    if boundary < 0:
        return None
    close_marker = "\n          </div>\n        </div>\n"
    content_end = text.rfind(close_marker, content_start, boundary)
    if content_end < content_start:
        return None

    page_meta: dict[str, Any] = {}
    page_span: tuple[int, int] | None = None
    if page_match is not None:
        try:
            value = json.loads(page_match.group(1))
            if not isinstance(value, dict):
                return None
            page_meta = value
            page_span = (page_match.start(), page_match.end())
        except Exception:
            return None

    media_pattern = re.compile(
        r'<script type="application/json" id="wceMediaIndex">(.*?)</script>',
        flags=re.DOTALL,
    )
    media_match = media_pattern.search(text, boundary)
    media_index: dict[str, Any] = {}
    if media_match is not None:
        try:
            value = json.loads(media_match.group(1))
            if isinstance(value, dict):
                media_index = value
        except Exception:
            media_index = {}

    return {
        "text": text,
        "contentStart": content_start,
        "contentEnd": content_end,
        "closeMarker": close_marker,
        "fragment": text[content_start:content_end],
        "pageMeta": page_meta,
        "pageSpan": page_span,
        "mediaIndex": media_index,
    }


def _html_incremental_snapshot(path: Path) -> Optional[dict[str, Any]]:
    try:
        return _html_incremental_snapshot_text(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def _merge_html_media_index(old_value: Any, new_value: Any) -> Any:
    if not isinstance(old_value, dict) or not isinstance(new_value, dict):
        return copy.deepcopy(new_value if new_value not in ({}, None) else old_value)
    merged = copy.deepcopy(old_value)
    for key, value in new_value.items():
        if key in merged and isinstance(merged[key], dict) and isinstance(value, dict):
            merged[key] = _merge_html_media_index(merged[key], value)
        else:
            merged[key] = copy.deepcopy(value)
    return merged


def _write_conversation_html(
    *,
    zf: zipfile.ZipFile,
    conv_dir: str,
    account_dir: Path,
    conv_username: str,
    conv_name: str,
    conv_avatar_path: str,
    conv_is_group: bool,
    self_avatar_path: str,
    session_items: list[dict[str, Any]],
    preview_session: Optional[dict[str, Any]],
    download_remote_media: bool,
    remote_written: dict[str, str],
    html_page_size: int = 1000,
    start_time: Optional[int],
    end_time: Optional[int],
    want_types: Optional[set[str]],
    local_types: Optional[set[int]],
    source: str = "decrypted",
    resource_conn: Optional[sqlite3.Connection],
    resource_chat_id: Optional[int],
    head_image_conn: Optional[sqlite3.Connection],
    resolve_display_name: Any,
    privacy_mode: bool,
    include_media: bool,
    media_kinds: list[MediaKind],
    media_written: dict[str, str],
    avatar_written: dict[str, str],
    report: dict[str, Any],
    allow_process_key_extract: bool,
    media_db_path: Path,
    media_index: Optional[MediaPathIndex],
    job: ExportJob,
    lock: threading.Lock,
    prepared_messages: Optional[list[dict[str, Any]]] = None,
) -> int:
    layout = job.options.get("directoryLayout")
    arcname = document_path(layout, conv_dir, "messages.html")
    exported = 0
    _trace_id, trace = create_perf_trace(
        logger,
        "chat_export_conversation_writer",
        exportId=job.export_id,
        format="html",
        conversation=conv_username,
    )
    _safe_trace(
        trace,
        "writer_started",
        convDir=conv_dir,
        displayName=conv_name,
        includeMedia=include_media,
        mediaKinds=media_kinds,
        privacyMode=privacy_mode,
        messageTypes=sorted(want_types) if want_types else None,
        downloadRemoteMedia=download_remote_media,
        htmlPageSize=html_page_size,
        sessionItems=len(session_items),
    )

    rel_root = "../" * arcname.count("/")
    html_assets = dict(getattr(job, "options", {}).get("_htmlAssets") or {})
    css_asset_path = str(html_assets.get("cssPath") or "assets/chat-export.css")
    js_asset_path = str(html_assets.get("jsPath") or "assets/chat-export.js")
    session_catalog_path = str(html_assets.get("sessionCatalogPath") or "assets/chat-sessions.js")
    folder_mode = bool(html_assets.get("folderMode"))
    css_href = rel_root + css_asset_path
    js_src = rel_root + js_asset_path
    session_catalog_src = rel_root + session_catalog_path

    def esc_text(v: Any) -> str:
        return html.escape(str(v or ""), quote=False)

    def esc_attr(v: Any) -> str:
        return html.escape(str(v or ""), quote=True)

    def is_http_url(u: str) -> bool:
        s = str(u or "").strip().lower()
        return s.startswith("http://") or s.startswith("https://")

    def rel_path(p: Any) -> str:
        s = str(p or "").strip().lstrip("/").replace("\\", "/")
        if not s:
            return ""
        return rel_root + quote(s)

    def offline_path(msg: dict[str, Any], kind: str) -> str:
        media = msg.get("offlineMedia") or []
        if not isinstance(media, list):
            return ""
        for item in media:
            try:
                k = str(item.get("kind") or "").strip()
            except Exception:
                k = ""
            if k != kind:
                continue
            try:
                p = str(item.get("path") or "").strip()
            except Exception:
                p = ""
            if p:
                return rel_path(p)
        return ""

    def maybe_download_remote_image(url: str) -> str:
        if not download_remote_media:
            return ""
        u = str(url or "").strip()
        if u:
            try:
                u = html.unescape(u).strip()
            except Exception:
                pass
            try:
                u = re.sub(r"\s+", "", u)
            except Exception:
                pass
        if not is_http_url(u):
            return ""
        arc = _download_remote_image_to_zip(
            zf=zf,
            url=u,
            remote_written=remote_written,
            job=job,
            conversation=conv_dir,
        )
        local = rel_path(arc)
        try:
            page_media_index.setdefault("remote", {})[u] = local
        except Exception:
            pass
        return local

    emoji_table = _load_wechat_emoji_table()
    emoji_regex = _load_wechat_emoji_regex()

    def render_text_with_emojis(v: Any) -> str:
        text = str(v or "")
        if not text:
            return ""

        parts: list[str] = []
        last = 0
        for match in emoji_regex.finditer(text):
            start = match.start()
            end = match.end()
            if start > last:
                parts.append(esc_text(text[last:start]))

            key = match.group(0)
            value = str(emoji_table.get(key) or "")
            if value:
                src = rel_path(f"wxemoji/{value}")
                parts.append(
                    f'<img class="inline-block w-[1.25em] h-[1.25em] align-text-bottom mx-px" src="{esc_attr(src)}" alt="{esc_attr(key)}" />'
                )
            else:
                parts.append(esc_text(key))
            last = end

        if last < len(text):
            parts.append(esc_text(text[last:]))
        return "".join(parts)

    def build_avatar_html(*, src: str, fallback_text: str, extra_class: str) -> str:
        safe_fallback = esc_text((fallback_text or "?")[:1] or "?")
        if src:
            return (
                f'<div class="wce-avatar {extra_class} w-[calc(42px/var(--dpr))] h-[calc(42px/var(--dpr))] rounded-md overflow-hidden bg-gray-300 flex-shrink-0">'
                f'<img src="{esc_attr(src)}" alt="avatar" class="w-full h-full object-cover" referrerpolicy="no-referrer" />'
                f"</div>"
            )
        return (
            f'<div class="wce-avatar {extra_class} w-[calc(42px/var(--dpr))] h-[calc(42px/var(--dpr))] rounded-md overflow-hidden bg-gray-300 flex-shrink-0">'
            f'<div style="width:100%;height:100%;display:flex;align-items:center;justify-content:center;color:#fff;font-size:12px;font-weight:700;background-color:#4B5563">{safe_fallback}</div>'
            f"</div>"
        )

    def wechat_icon(name: str) -> str:
        return rel_path(f"assets/images/wechat/{name}")

    def format_file_size(size: Any) -> str:
        if not size:
            return ""
        s = str(size).strip()
        try:
            num = float(s)
        except Exception:
            return s

        if num < 0:
            return s

        def fmt_num(n: float) -> str:
            if float(n).is_integer():
                return str(int(n))
            txt = f"{n:.2f}"
            return txt.rstrip("0").rstrip(".")

        if num < 1024:
            return f"{fmt_num(num)} B"
        if num < 1024 * 1024:
            return f"{(num / 1024):.2f} KB"
        return f"{(num / 1024 / 1024):.2f} MB"

    def format_transfer_amount(amount: Any) -> str:
        s = str(amount if amount is not None else "").strip()
        if not s:
            return ""
        return re.sub(r"[￥¥]", "", s).strip()

    def get_red_packet_text(message: dict[str, Any]) -> str:
        text = str(message.get("content") if message is not None else "").strip()
        if (not text) or text == "[Red Packet]":
            return "恭喜发财，大吉大利"
        return text

    def is_transfer_returned(message: dict[str, Any]) -> bool:
        pay_sub_type = str(message.get("paySubType") or "").strip()
        if pay_sub_type in {"4", "9"}:
            return True
        st = str(message.get("transferStatus") or "").strip()
        c = str(message.get("content") or "").strip()
        text = f"{st} {c}".strip()
        if not text:
            return False
        return ("退回" in text) or ("退还" in text)

    def is_transfer_overdue(message: dict[str, Any]) -> bool:
        pay_sub_type = str(message.get("paySubType") or "").strip()
        if pay_sub_type == "10":
            return True
        st = str(message.get("transferStatus") or "").strip()
        c = str(message.get("content") or "").strip()
        text = f"{st} {c}".strip()
        if not text:
            return False
        return "过期" in text

    def is_transfer_received(message: dict[str, Any]) -> bool:
        pay_sub_type = str(message.get("paySubType") or "").strip()
        if pay_sub_type == "3":
            return True
        st = str(message.get("transferStatus") or "").strip()
        if not st:
            return False
        return ("已收款" in st) or ("已被接收" in st)

    def get_transfer_title(message: dict[str, Any], *, is_sent: bool) -> str:
        pay_sub_type = str(message.get("paySubType") or "").strip()
        transfer_status = str(message.get("transferStatus") or "").strip()
        if transfer_status:
            return transfer_status
        if pay_sub_type == "1":
            return "转账"
        if pay_sub_type == "3":
            return "已被接收" if is_sent else "已收款"
        if pay_sub_type == "8":
            return "发起转账"
        if pay_sub_type == "4":
            return "已退还"
        if pay_sub_type == "9":
            return "已被退还"
        if pay_sub_type == "10":
            return "已过期"
        content = str(message.get("content") or "").strip()
        if content and content not in {"转账", "[转账]"}:
            return content
        return "转账"

    def get_voice_duration_in_seconds(duration_ms: Any) -> int:
        try:
            ms = int(str(duration_ms or "0").strip() or "0")
        except Exception:
            ms = 0
        return int(round(ms / 1000.0))

    def get_voice_width(duration_ms: Any) -> str:
        seconds = get_voice_duration_in_seconds(duration_ms)
        min_width = 80
        max_width = 200
        width = min(max_width, min_width + seconds * 4)
        return f"{width}px"

    def get_chat_history_preview_lines(message: dict[str, Any]) -> list[str]:
        raw = str(message.get("content") or "").strip()
        if not raw:
            return []
        lines = [ln.strip() for ln in raw.splitlines()]
        lines = [ln for ln in lines if ln]
        return lines[:4]

    def get_file_icon_url(file_name: str) -> str:
        ext = ""
        try:
            ext = (str(file_name or "").rsplit(".", 1)[-1] or "").lower().strip()
        except Exception:
            ext = ""

        if ext == "pdf":
            return wechat_icon("pdf.png")
        if ext in {"zip", "rar", "7z", "tar", "gz"}:
            return wechat_icon("zip.png")
        if ext in {"doc", "docx"}:
            return wechat_icon("word.png")
        if ext in {"xls", "xlsx", "csv"}:
            return wechat_icon("excel.png")
        return wechat_icon("zip.png")

    def get_link_from_text(message: dict[str, Any], *, url: str) -> str:
        raw = str(message.get("from") or "").strip()
        if raw:
            return raw
        try:
            from urllib.parse import urlparse

            host = urlparse(str(url or "")).hostname
            return str(host or "").strip()
        except Exception:
            return ""

    def first_glyph(text: str) -> str:
        t = str(text or "").strip()
        if not t:
            return ""
        try:
            return next(iter(t)) or ""
        except Exception:
            return t[:1]

    page_media_index: dict[str, Any] = {
        "images": {},
        "emojis": {},
        "videos": {},
        "videoThumbs": {},
        "files": {},
        "serverMd5": {},
        "remote": {},
    }

    def _remember_offline_media(message: dict[str, Any]) -> None:
        media = message.get("offlineMedia") or []
        if not isinstance(media, list):
            return
        for item in media:
            kind = str(item.get("kind") or "").strip()
            md5 = str(item.get("md5") or "").strip().lower()
            key = md5 or str(item.get("fileId") or "").strip().lower()
            path0 = str(item.get("path") or "").strip()
            if not key or not path0:
                continue
            url0 = rel_path(path0)
            if md5 and item.get("serverId"):
                page_media_index["serverMd5"][str(item["serverId"])] = md5
            if kind == "image":
                page_media_index["images"][key] = url0
            elif kind == "emoji":
                page_media_index["emojis"][key] = url0
            elif kind == "video":
                page_media_index["videos"][key] = url0
            elif kind == "video_thumb":
                page_media_index["videoThumbs"][key] = url0
            elif kind == "file":
                page_media_index["files"][key] = url0

    chat_title = "已隐藏" if privacy_mode else (conv_name or conv_username or "会话")
    page_title = chat_title

    options = [
        ("all", "全部"),
        ("text", "文本"),
        ("image", "图片"),
        ("emoji", "表情"),
        ("video", "视频"),
        ("voice", "语音"),
        ("location", "位置"),
        ("chatHistory", "聊天记录"),
        ("transfer", "转账"),
        ("redPacket", "红包"),
        ("file", "文件"),
        ("link", "链接"),
        ("quote", "引用"),
        ("system", "系统"),
        ("voip", "通话"),
    ]

    page_size = 0
    try:
        page_size = int(html_page_size or 0)
    except Exception:
        page_size = 0
    if page_size < 0:
        page_size = 0

    # NOTE: write to a temp file first to avoid zip interleaving writes.
    with tempfile.TemporaryDirectory(prefix="wechat_chat_export_") as tmp_dir:
        tmp_path = Path(tmp_dir) / "messages.html"
        pages_frag_dir = Path(tmp_dir) / "pages_fragments"
        page_frag_paths: list[Path] = []
        paged_old_page_paths: list[Path] = []
        paged_total_pages = 1
        paged_pad_width = 4
        with open(tmp_path, "w", encoding="utf-8", newline="\n") as hw, ExitStack() as writer_handles:
            class _WriteProxy:
                def __init__(self, default_target):
                    self._default = default_target
                    self._target = default_target

                def set_target(self, target) -> None:
                    self._target = target or self._default

                def write(self, s: str) -> Any:
                    return self._target.write(s)

                def flush(self) -> None:
                    try:
                        if self._target is not self._default:
                            self._target.flush()
                    except Exception:
                        pass
                    try:
                        self._default.flush()
                    except Exception:
                        pass

            tw = _WriteProxy(hw)
            tw.write("<!doctype html>\n")
            tw.write('<html lang="zh-CN">\n')
            tw.write("<head>\n")
            tw.write('  <meta charset="utf-8" />\n')
            tw.write('  <meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover" />\n')
            tw.write(f"  <title>{esc_text(page_title)}</title>\n")
            tw.write(independent_html.HEAD)
            tw.write(f'  <link id="wceStyle" rel="stylesheet" href="{esc_attr(css_href)}" />\n')
            if folder_mode:
                tw.write(f'  <script defer src="{esc_attr(session_catalog_src)}" data-wce-folder-sessions="1"></script>\n')
            tw.write(f'  <script defer src="{esc_attr(js_src)}"></script>\n')
            tw.write("</head>\n")
            tw.write("<body>\n")
            tw.write(
                '  <div id="wceJsMissing" style="position:fixed;top:0;left:0;right:0;z-index:9999;background:#FEF3C7;color:#92400E;border-bottom:1px solid #F59E0B;padding:8px 12px;font-size:12px;line-height:1.4">'
                + (
                    "提示：此页面需要 JavaScript 才能使用“合并聊天记录”等交互功能。若该提示一直存在，请确认导出目录中的运行时文件完整。</div>\n"
                    if folder_mode
                    else "提示：此页面需要 JavaScript 才能使用“合并聊天记录”等交互功能。若该提示一直存在，请确认已完整解压导出目录，并检查 assets/ 下的运行时文件是否完整。</div>\n"
                )
            )

            # Root
            tw.write('<div class="wce-root h-screen flex overflow-hidden" style="background-color:#EDEDED">\n')
            tw.write('  <input id="wceMobileSessionsToggle" class="wce-mobile-sessions-toggle" type="checkbox" aria-controls="wceSessionPanel" aria-label="切换会话列表" autocomplete="off" />\n')

            # Left rail (avatar + chat icon)
            tw.write(
                '<div class="wce-rail border-r border-gray-200 flex flex-col" style="background-color:#e8e7e7;width:60px;min-width:60px;max-width:60px">\n'
            )

            self_avatar_src = "" if privacy_mode else rel_path(self_avatar_path)
            tw.write('  <div class="w-full h-[60px] flex items-center justify-center">\n')
            tw.write('    <div data-wce-rail-avatar="1" class="w-[40px] h-[40px] rounded-md overflow-hidden bg-gray-300 flex-shrink-0">\n')
            if self_avatar_src:
                tw.write(
                    f'      <img src="{esc_attr(self_avatar_src)}" alt="avatar" class="w-full h-full object-cover" referrerpolicy="no-referrer" />\n'
                )
            else:
                tw.write(
                    '      <div class="w-full h-full flex items-center justify-center text-white text-xs font-bold" style="background-color:#4B5563">我</div>\n'
                )
            tw.write("    </div>\n")
            tw.write("  </div>\n")

            tw.write(
                f'  <a href="{esc_attr(rel_root + "index.html")}" class="w-full h-[var(--sidebar-rail-step)] flex items-center justify-center group" aria-label="会话列表" title="会话列表">\n'
            )
            tw.write(
                '    <div class="w-[var(--sidebar-rail-btn)] h-[var(--sidebar-rail-btn)] rounded-md bg-transparent group-hover:bg-[#E1E1E1] flex items-center justify-center transition-colors">\n'
            )
            tw.write('      <div class="w-[var(--sidebar-rail-icon)] h-[var(--sidebar-rail-icon)] text-[#07b75b]">\n')
            tw.write('        <svg class="w-full h-full" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">\n')
            tw.write(
                '          <path d="M12 19.8C17.52 19.8 22 15.99 22 11.3C22 6.6 17.52 2.8 12 2.8C6.48 2.8 2 6.6 2 11.3C2 13.29 2.8 15.12 4.15 16.57C4.6 17.05 4.82 17.29 4.92 17.44C5.14 17.79 5.21 17.99 5.23 18.4C5.24 18.59 5.22 18.81 5.16 19.26C5.1 19.75 5.07 19.99 5.13 20.16C5.23 20.49 5.53 20.71 5.87 20.72C6.04 20.72 6.27 20.63 6.72 20.43L8.07 19.86C8.43 19.71 8.61 19.63 8.77 19.59C8.95 19.55 9.04 19.54 9.22 19.54C9.39 19.53 9.64 19.57 10.14 19.65C10.74 19.75 11.37 19.8 12 19.8Z" />\n'
            )
            tw.write("        </svg>\n")
            tw.write("      </div>\n")
            tw.write("    </div>\n")
            tw.write("  </a>\n")
            tw.write("</div>\n")

            # Middle session list (all exported conversations)
            tw.write(
                '<div id="wceSessionPanel" class="wce-session-panel session-list-panel border-r border-gray-200 flex flex-col min-h-0 shrink-0 relative" style="background-color:#F7F7F7;--session-list-width:295px">\n'
            )
            tw.write('  <div class="wce-mobile-session-heading">\n')
            tw.write('    <label class="wce-mobile-session-close" for="wceMobileSessionsToggle" aria-hidden="true">\n')
            tw.write('      <svg width="24" height="24" viewBox="0 0 24 24" fill="none" aria-hidden="true">\n')
            tw.write('        <path d="M15 5L8 12L15 19" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" />\n')
            tw.write("      </svg>\n")
            tw.write("    </label>\n")
            tw.write('    <h2 class="wce-mobile-session-title">聊天</h2>\n')
            tw.write("  </div>\n")
            tw.write('  <div class="p-3 border-b border-gray-200" style="background-color:#F7F7F7">\n')
            tw.write(
                '    <div class="flex items-center gap-2">\n'
            )
            tw.write('      <div class="contact-search-wrapper flex-1">\n')
            tw.write('        <svg class="contact-search-icon" fill="none" stroke="currentColor" viewBox="0 0 16 16">\n')
            tw.write(
                '          <path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.5" d="M7.33333 12.6667C10.2789 12.6667 12.6667 10.2789 12.6667 7.33333C12.6667 4.38781 10.2789 2 7.33333 2C4.38781 2 2 4.38781 2 7.33333C2 10.2789 4.38781 12.6667 7.33333 12.6667Z" />\n'
            )
            tw.write(
                '          <path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.5" d="M14 14L11.1 11.1" />\n'
            )
            tw.write("        </svg>\n")
            search_input_cls = "contact-search-input"
            if privacy_mode:
                search_input_cls += " privacy-blur"
            tw.write(
                f'        <input id="sessionSearchInput" type="text" placeholder="搜索联系人" class="{esc_attr(search_input_cls)}" autocomplete="off" />\n'
            )
            tw.write(
                '        <button type="button" id="sessionSearchClear" class="contact-search-clear" style="display:none" aria-label="清空搜索">\n'
            )
            tw.write('          <svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">\n')
            tw.write(
                '            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12"/>\n'
            )
            tw.write("          </svg>\n")
            tw.write("        </button>\n")
            tw.write("      </div>\n")
            tw.write("    </div>\n")
            tw.write("  </div>\n")
            tw.write('  <div class="flex-1 overflow-y-auto min-h-0" data-wce-session-list="1">\n')

            conv_dir_norm = str(conv_dir or "").strip().strip("/").replace("\\", "/")
            for item in session_items:
                item_conv_dir = str(item.get("convDir") or "").strip().strip("/").replace("\\", "/")
                if not item_conv_dir:
                    continue

                href = rel_path(document_path(layout, item_conv_dir, "messages.html"))
                item_display_name = str(item.get("displayName") or "").strip() or "会话"
                item_avatar_path = str(item.get("avatarPath") or "").strip()
                item_avatar_src = rel_path(item_avatar_path) if item_avatar_path else ""
                item_last_time = str(item.get("lastTimeText") or "").strip()
                item_preview = str(item.get("previewText") or "").strip()

                is_active = False
                try:
                    is_active = (str(item.get("username") or "").strip() == conv_username) or (item_conv_dir == conv_dir_norm)
                except Exception:
                    is_active = item_conv_dir == conv_dir_norm

                safe_char = (item_display_name[:1] or "?").strip() or "?"
                classes = (
                    "px-3 cursor-pointer transition-colors duration-150 border-b border-gray-100 "
                    "h-[calc(80px/var(--dpr))] flex items-center"
                )
                if is_active:
                    classes += " bg-[#DEDEDE]"
                else:
                    classes += " hover:bg-[#F5F5F5]"

                item_username = str(item.get("username") or "").strip()
                tw.write(
                    f'    <a href="{esc_attr(href)}" class="{esc_attr(classes)}" data-wce-session-item="1" '
                    f'data-wce-session-name="{esc_attr(item_display_name)}" data-wce-session-username="{esc_attr(item_username)}"'
                )
                if is_active:
                    tw.write(' aria-current="page"')
                tw.write(">\n")
                tw.write('      <div class="relative">\n')
                tw.write(
                    '        <div class="w-[calc(45px/var(--dpr))] h-[calc(45px/var(--dpr))] rounded-md overflow-hidden bg-gray-300">\n'
                )
                if item_avatar_src and (not privacy_mode):
                    tw.write(
                        f'          <img src="{esc_attr(item_avatar_src)}" alt="{esc_attr(item_display_name)}" class="w-full h-full object-cover" referrerpolicy="no-referrer" />\n'
                    )
                else:
                    tw.write(
                        f'          <div class="w-full h-full flex items-center justify-center text-white text-xs font-bold" style="background-color:#4B5563">{esc_text(safe_char)}</div>\n'
                    )
                tw.write("        </div>\n")
                tw.write("      </div>\n")
                tw.write('      <div class="flex-1 min-w-0 ml-3">\n')
                tw.write('        <div class="flex items-center justify-between">\n')
                tw.write(
                    f'          <h3 class="text-sm font-medium text-gray-900 truncate">{esc_text(item_display_name)}</h3>\n'
                )
                tw.write('          <div class="flex items-center flex-shrink-0 ml-2">\n')
                tw.write(f'            <span class="text-xs text-gray-500">{esc_text(item_last_time)}</span>\n')
                tw.write("          </div>\n")
                tw.write("        </div>\n")
                tw.write(
                    f'        <p class="text-xs text-gray-500 truncate mt-0.5 leading-tight">{render_text_with_emojis(item_preview)}</p>\n'
                )
                tw.write("      </div>\n")
                tw.write("    </a>\n")

            tw.write("  </div>\n")
            tw.write("</div>\n")

            # Right chat area
            tw.write('<div class="wce-chat-area flex-1 flex flex-col min-h-0" style="background-color:#EDEDED">\n')
            tw.write('  <div class="wce-chat-main flex-1 flex min-h-0">\n')
            tw.write('    <div class="wce-chat-col flex-1 flex flex-col min-h-0 min-w-0">\n')
            tw.write('      <div class="flex-1 flex flex-col min-h-0 relative">\n')

            tw.write('        <div class="chat-header wce-chat-header">\n')
            tw.write('          <label class="wce-mobile-back" for="wceMobileSessionsToggle" aria-hidden="true">\n')
            tw.write('            <svg width="24" height="24" viewBox="0 0 24 24" fill="none" aria-hidden="true">\n')
            tw.write('              <path d="M15 5L8 12L15 19" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" />\n')
            tw.write("            </svg>\n")
            tw.write("          </label>\n")
            tw.write('          <div class="wce-chat-heading">\n')
            tw.write(f'            <h2 class="wce-chat-title text-base font-medium text-gray-900">{esc_text(chat_title)}</h2>\n')
            tw.write("          </div>\n")
            tw.write('          <input id="wceMobileToolsToggle" class="wce-mobile-tools-toggle" type="checkbox" aria-controls="wceChatTools" aria-label="聊天工具" title="聊天工具" autocomplete="off" />\n')
            tw.write('          <label class="wce-mobile-tools-button" for="wceMobileToolsToggle" aria-hidden="true">\n')
            tw.write('            <svg width="25" height="25" viewBox="0 0 25 25" fill="currentColor" aria-hidden="true">\n')
            tw.write('              <circle cx="5" cy="12.5" r="1.8" /><circle cx="12.5" cy="12.5" r="1.8" /><circle cx="20" cy="12.5" r="1.8" />\n')
            tw.write("            </svg>\n")
            tw.write("          </label>\n")
            tw.write('          <div id="wceChatTools" class="ml-auto wce-chat-tools">\n')
            tw.write('            <div class="wce-tool-group" title="搜索当前聊天记录；分页导出会在首次搜索时加载全部分页">\n')
            tw.write('              <input id="wceMessageSearchInput" class="wce-tool-input wce-tool-search" type="search" placeholder="搜索聊天记录" autocomplete="off" />\n')
            tw.write('              <button id="wceMessageSearchBtn" class="wce-tool-btn" type="button">搜索</button>\n')
            tw.write('              <button id="wceMessageSearchPrev" class="wce-tool-btn" type="button" title="上一个搜索结果">↑</button>\n')
            tw.write('              <button id="wceMessageSearchNext" class="wce-tool-btn" type="button" title="下一个搜索结果">↓</button>\n')
            tw.write('              <span id="wceMessageSearchStatus" class="wce-tool-status" aria-live="polite"></span>\n')
            tw.write("            </div>\n")
            tw.write('            <div class="wce-tool-group" title="按日期定位当前筛选下的第一条消息">\n')
            tw.write('              <input id="wceDateJumpInput" class="wce-tool-input wce-tool-date" type="date" />\n')
            tw.write('              <button id="wceDateJumpBtn" class="wce-tool-btn" type="button">定位</button>\n')
            tw.write('              <span id="wceDateJumpStatus" class="wce-tool-status" aria-live="polite"></span>\n')
            tw.write("            </div>\n")
            tw.write('            <select id="messageTypeFilter" class="message-filter-select" title="筛选消息类型">\n')
            for value, label in options:
                tw.write(f'              <option value="{esc_attr(value)}">{esc_text(label)}</option>\n')
            tw.write("            </select>\n")
            tw.write("          </div>\n")
            tw.write("        </div>\n")

            tw.write('        <div id="messageContainer" class="flex-1 overflow-y-auto p-4 min-h-0">\n')
            tw.write('          <div id="wcePager" class="wce-pager" style="display:none">\n')
            tw.write('            <button id="wceLoadPrevBtn" type="button" class="wce-pager-btn">加载更早消息</button>\n')
            tw.write('            <span id="wceLoadPrevStatus" class="wce-pager-status"></span>\n')
            tw.write("          </div>\n")
            tw.write('          <div id="wceMessageList">\n')

            page_fp = None
            page_fp_path: Optional[Path] = None
            page_no = 1
            page_msg_count = 0

            def _open_page_fp() -> Any:
                nonlocal page_fp, page_fp_path
                pages_frag_dir.mkdir(parents=True, exist_ok=True)
                page_fp_path = pages_frag_dir / f"page_{page_no}.htmlfrag"
                page_fp = writer_handles.enter_context(open(page_fp_path, "w", encoding="utf-8", newline="\n"))
                return page_fp

            def _close_page_fp() -> None:
                nonlocal page_fp, page_fp_path
                if page_fp is None:
                    page_fp_path = None
                    return
                page_fp.close()
                if page_fp_path is not None:
                    page_frag_paths.append(page_fp_path)
                page_fp = None
                page_fp_path = None
                tw.set_target(hw)

            last_exported = None

            def _mark_exported(message: dict[str, Any]) -> None:
                nonlocal exported, page_no, page_msg_count, last_exported
                last_exported = message
                exported += 1
                with lock:
                    job.progress.messages_exported += 1
                    job.progress.current_conversation_messages_exported = exported
                if page_size > 0:
                    page_msg_count += 1
                    if page_msg_count >= page_size:
                        _close_page_fp()
                        page_no += 1
                        page_msg_count = 0

            sender_alias_map: dict[str, int] = {}
            prev_ts = 0
            scanned = 0
            source_messages: Iterable[Any] = prepared_messages if prepared_messages is not None else _iter_rows_for_conversation(
                account_dir=account_dir,
                conv_username=conv_username,
                start_time=start_time,
                end_time=end_time,
                local_types=local_types,
                source=source,
                checkpoint=lambda: _raise_if_job_cancelled(
                    job,
                    "html.snapshot_fetch",
                    trace,
                    conversation=conv_username,
                ),
            )
            if prepared_messages is None:
                writer_handles.callback(source_messages.close)
            for source_message in source_messages:
                scanned += 1
                _raise_if_job_cancelled(
                    job,
                    "html.scan",
                    trace,
                    conversation=conv_username,
                    scanned=scanned,
                    exported=exported,
                )
                _log_writer_progress(
                    trace,
                    export_format="html",
                    job=job,
                    conv_username=conv_username,
                    scanned=scanned,
                    exported=exported,
                )

                if prepared_messages is not None:
                    msg = copy.deepcopy(source_message)
                else:
                    row = source_message
                    phase_started = time.perf_counter()
                    msg = _parse_message_for_export(
                        row=row,
                        conv_username=conv_username,
                        is_group=conv_is_group,
                        resource_conn=resource_conn,
                        resource_chat_id=resource_chat_id,
                        sender_alias="",
                        resolve_display_name=resolve_display_name,
                    )
                    _log_export_slow_step(
                        "html.parse_message",
                        phase_started,
                        exportId=job.export_id,
                        conversation=conv_username,
                        scanned=scanned,
                        localType=row.local_type,
                        serverId=row.server_id,
                    )
                if not _is_render_type_selected(msg.get("renderType"), want_types):
                    continue

                media_conv_username = str(msg.pop("_mediaUsername", "") or "").strip() or conv_username
                sender_username = str(msg.get("senderUsername") or "").strip()
                if privacy_mode:
                    _privacy_scrub_message(msg, conv_is_group=conv_is_group, sender_alias_map=sender_alias_map)
                else:
                    msg["senderDisplayName"] = resolve_display_name(sender_username) if sender_username else ""
                    phase_started = time.perf_counter()
                    msg["senderAvatarPath"] = (
                        _materialize_avatar(
                            zf=zf,
                            head_image_conn=head_image_conn,
                            username=sender_username,
                            avatar_written=avatar_written,
                        )
                        if (sender_username and head_image_conn is not None)
                        else ""
                    )
                    _log_export_slow_step(
                        "html.sender_avatar",
                        phase_started,
                        exportId=job.export_id,
                        conversation=conv_username,
                        scanned=scanned,
                        sender=sender_username,
                    )

                if include_media:
                    phase_started = time.perf_counter()
                    _attach_offline_media(
                        zf=zf,
                        conv_dir=conv_dir,
                        account_dir=account_dir,
                        conv_username=media_conv_username,
                        owner_username=conv_username,
                        msg=msg,
                        media_written=media_written,
                        report=report,
                        media_kinds=media_kinds,
                        allow_process_key_extract=allow_process_key_extract,
                        media_db_path=media_db_path,
                        media_index=media_index,
                        resource_conn=resource_conn,
                        remote_written=remote_written,
                        lock=lock,
                        job=job,
                    )
                    _remember_offline_media(msg)
                    _log_export_slow_step(
                        "html.attach_media",
                        phase_started,
                        exportId=job.export_id,
                        conversation=conv_username,
                        scanned=scanned,
                        renderType=msg.get("renderType"),
                        localId=msg.get("localId"),
                        serverId=msg.get("serverId"),
                    )

                _attach_voice_transcript(
                    account_dir=account_dir,
                    msg=msg,
                    report=report,
                    job=job,
                )

                rt = str(msg.get("renderType") or "text").strip() or "text"
                create_time_text = str(msg.get("createTimeText") or "").strip()
                try:
                    ts = int(msg.get("createTime") or 0)
                except Exception:
                    ts = 0
                date_attr = ""
                if ts:
                    try:
                        date_attr = datetime.fromtimestamp(int(ts)).strftime("%Y-%m-%d")
                    except Exception:
                        date_attr = ""

                show_divider = False
                if ts and ((prev_ts == 0) or (abs(ts - prev_ts) >= 300)):
                    show_divider = True

                if page_size > 0:
                    if page_fp is None:
                        _open_page_fp()
                    tw.set_target(page_fp)

                if show_divider:
                    divider_text = _format_session_time(ts)
                    if divider_text:
                        tw.write('          <div class="flex justify-center mb-4" data-wce-time-divider="1">\n')
                        tw.write(f'            <div class="px-3 py-1 text-xs text-[#9e9e9e]">{esc_text(divider_text)}</div>\n')
                        tw.write("          </div>\n")

                # Wrapper (for filter)
                tw.write(
                    f'          <div class="mb-6" data-render-type="{esc_attr(rt)}" '
                    f'data-wce-create-time="{esc_attr(str(ts) if ts else "")}" data-wce-date="{esc_attr(date_attr)}" '
                    f'title="{esc_attr(create_time_text)}">\n'
                )

                if rt == "system":
                    tw.write('            <div class="wce-system flex justify-center">\n')
                    tw.write(f'              <div class="px-3 py-1 text-xs text-[#9e9e9e]">{esc_text(msg.get("content") or "")}</div>\n')
                    tw.write("            </div>\n")
                    tw.write("          </div>\n")
                    _mark_exported(msg)
                    if ts:
                        prev_ts = ts
                    continue

                is_sent = bool(msg.get("isSent"))
                row_cls = "wce-msg-row wce-msg-row-sent flex items-center justify-end" if is_sent else "wce-msg-row wce-msg-row-received flex items-center justify-start"
                msg_cls = "wce-msg wce-msg-sent flex items-start max-w-md flex-row-reverse" if is_sent else "wce-msg flex items-start max-w-md"
                avatar_extra = "wce-avatar-sent ml-3" if is_sent else "wce-avatar-received mr-3"

                tw.write(f'            <div class="{esc_attr(row_cls)}">\n')
                tw.write(f'              <div class="{esc_attr(msg_cls)}">\n')

                avatar_src = rel_path(str(msg.get("senderAvatarPath") or "").strip())
                display_name = str(msg.get("senderDisplayName") or "").strip()
                fallback_char = (display_name or sender_username or "?")[:1]
                tw.write("                " + build_avatar_html(src=avatar_src, fallback_text=fallback_char, extra_class=avatar_extra) + "\n")

                align_cls = "items-end" if is_sent else "items-start"
                tw.write(f'                <div class="wce-msg-content flex flex-col relative group {esc_attr(align_cls)}" style="min-width:0">\n')
                if conv_is_group and (not is_sent) and display_name:
                    tw.write(f'                  <div class="text-[11px] text-gray-500 mb-1 text-left">{esc_text(display_name)}</div>\n')

                pos_cls = "right-0" if is_sent else "left-0"
                tw.write(
                    '                  <div class="absolute -top-6 z-10 rounded bg-black/70 text-white text-[10px] px-2 py-1 opacity-0 group-hover:opacity-100 transition-opacity pointer-events-none whitespace-nowrap '
                    + pos_cls
                    + f'">{esc_text(create_time_text)}</div>\n'
                )

                # Message body
                is_revoked = bool(msg.get("isRevoked"))
                revoked_flex_cls = "flex items-end gap-1.5 " + ("flex-row-reverse" if is_sent else "flex-row")
                if is_revoked:
                    tw.write(f'                  <div class="{esc_attr(revoked_flex_cls)}">\n')

                bubble_dir_cls = "bg-[#95EC69] text-black bubble-tail-r" if is_sent else "bg-white text-gray-800 bubble-tail-l"
                bubble_base_cls = "px-3 py-2 text-sm max-w-sm relative msg-bubble whitespace-pre-wrap break-words leading-relaxed"
                bubble_unknown_cls = (
                    "px-3 py-2 text-xs max-w-sm relative msg-bubble whitespace-pre-wrap break-words leading-relaxed text-gray-700"
                )

                if rt == "image":
                    src = offline_path(msg, "image")
                    if not src:
                        url = str(msg.get("imageUrl") or "").strip()
                        src = url if is_http_url(url) else ""
                    if src:
                        tw.write('                  <div class="max-w-sm">\n')
                        tw.write('                    <div class="msg-radius overflow-hidden cursor-pointer">\n')
                        tw.write(f'                      <a href="{esc_attr(src)}" target="_blank" rel="noreferrer noopener">\n')
                        tw.write(f'                        <img src="{esc_attr(src)}" alt="图片" class="max-w-[240px] max-h-[240px] object-cover hover:opacity-90 transition-opacity" loading="lazy" decoding="async" />\n')
                        tw.write("                      </a>\n")
                        tw.write("                    </div>\n")
                        tw.write("                  </div>\n")
                    else:
                        tw.write(f'                  <div class="{esc_attr(bubble_base_cls + " " + bubble_dir_cls)}">{render_text_with_emojis(msg.get("content") or "")}</div>\n')
                elif rt == "emoji":
                    src = offline_path(msg, "emoji")
                    if not src:
                        url = str(msg.get("emojiUrl") or "").strip()
                        src = url if is_http_url(url) else ""
                    if src:
                        emoji_dir = " flex-row-reverse" if is_sent else ""
                        tw.write(f'                  <div class="max-w-sm flex items-center{emoji_dir}">\n')
                        tw.write(f'                    <img src="{esc_attr(src)}" alt="表情" class="w-24 h-24 object-contain" loading="lazy" decoding="async" />\n')
                        tw.write("                  </div>\n")
                    else:
                        tw.write(f'                  <div class="{esc_attr(bubble_base_cls + " " + bubble_dir_cls)}">{render_text_with_emojis(msg.get("content") or "")}</div>\n')
                elif rt == "video":
                    thumb = offline_path(msg, "video_thumb")
                    if not thumb:
                        url = str(msg.get("videoThumbUrl") or "").strip()
                        thumb = url if is_http_url(url) else ""
                    video = offline_path(msg, "video")
                    if not video:
                        url = str(msg.get("videoUrl") or "").strip()
                        video = url if is_http_url(url) else ""
                    if thumb:
                        tw.write('                  <div class="max-w-sm">\n')
                        tw.write('                    <div class="msg-radius overflow-hidden relative bg-black/5">\n')
                        tw.write(f'                      <img src="{esc_attr(thumb)}" alt="视频" class="block w-[220px] max-w-[260px] h-auto max-h-[260px] object-cover" loading="lazy" decoding="async" />\n')
                        if video:
                            tw.write(f'                      <a href="{esc_attr(video)}" target="_blank" rel="noreferrer noopener" class="absolute inset-0 flex items-center justify-center">\n')
                            tw.write('                        <div class="w-12 h-12 rounded-full bg-black/45 flex items-center justify-center">\n')
                            tw.write('                          <svg class="w-6 h-6 text-white" fill="currentColor" viewBox="0 0 24 24"><path d="M8 5v14l11-7z"/></svg>\n')
                            tw.write("                        </div>\n")
                            tw.write("                      </a>\n")
                        else:
                            tw.write('                      <div class="absolute inset-0 flex items-center justify-center">\n')
                            tw.write('                        <div class="w-12 h-12 rounded-full bg-black/45 flex items-center justify-center">\n')
                            tw.write('                          <svg class="w-6 h-6 text-white" fill="currentColor" viewBox="0 0 24 24"><path d="M8 5v14l11-7z"/></svg>\n')
                            tw.write("                        </div>\n")
                            tw.write("                      </div>\n")
                        tw.write("                    </div>\n")
                        tw.write("                  </div>\n")
                    else:
                        tw.write(f'                  <div class="{esc_attr(bubble_base_cls + " " + bubble_dir_cls)}">{render_text_with_emojis(msg.get("content") or "")}</div>\n')
                elif rt == "voice":
                    voice = offline_path(msg, "voice")
                    duration_ms = msg.get("voiceLength")
                    width = get_voice_width(duration_ms)
                    seconds = get_voice_duration_in_seconds(duration_ms)
                    voice_dir_cls = "wechat-voice-sent" if is_sent else "wechat-voice-received"
                    content_dir_cls = " flex-row-reverse" if is_sent else ""
                    icon_dir_cls = "voice-icon-sent" if is_sent else "voice-icon-received"
                    wrapper_dir_cls = "wechat-voice-wrapper--sent" if is_sent else "wechat-voice-wrapper--received"
                    transcript_dir_cls = "wechat-voice-transcript--sent" if is_sent else "wechat-voice-transcript--received"
                    voice_id = str(msg.get("id") or "").strip()

                    tw.write(f'                  <div class="wechat-voice-wrapper {esc_attr(wrapper_dir_cls)}">\n')
                    tw.write(
                        f'                    <div class="wechat-voice-bubble msg-radius {esc_attr(voice_dir_cls)}" style="width: {esc_attr(width)}" data-voice-id="{esc_attr(voice_id)}">\n'
                    )
                    tw.write(f'                      <div class="wechat-voice-content{esc_attr(content_dir_cls)}">\n')
                    tw.write(
                        f'                        <svg class="wechat-voice-icon {esc_attr(icon_dir_cls)}" viewBox="0 0 32 32" fill="currentColor">\n'
                    )
                    tw.write(
                        '                          <path d="M10.24 11.616l-4.224 4.192 4.224 4.192c1.088-1.056 1.76-2.56 1.76-4.192s-0.672-3.136-1.76-4.192z"></path>\n'
                    )
                    tw.write(
                        '                          <path class="voice-wave-2" d="M15.199 6.721l-1.791 1.76c1.856 1.888 3.008 4.48 3.008 7.328s-1.152 5.44-3.008 7.328l1.791 1.76c2.336-2.304 3.809-5.536 3.809-9.088s-1.473-6.784-3.809-9.088z"></path>\n'
                    )
                    tw.write(
                        '                          <path class="voice-wave-3" d="M20.129 1.793l-1.762 1.76c3.104 3.168 5.025 7.488 5.025 12.256s-1.921 9.088-5.025 12.256l1.762 1.76c3.648-3.616 5.887-8.544 5.887-14.016s-2.239-10.432-5.887-14.016z"></path>\n'
                    )
                    tw.write("                        </svg>\n")
                    tw.write(f'                        <span class="wechat-voice-duration">{esc_text(seconds)}"</span>\n')
                    tw.write("                      </div>\n")
                    tw.write("                    </div>\n")
                    if voice:
                        tw.write(f'                    <audio src="{esc_attr(voice)}" preload="none" class="hidden"></audio>\n')
                    transcript = str(msg.get("voiceTranscript") or "").strip()
                    transcript_status = str(msg.get("voiceTranscriptStatus") or "").strip()
                    transcript_error = str(msg.get("voiceTranscriptError") or "").strip()
                    if transcript_status == "success":
                        display_transcript = transcript or "未识别到文字"
                        tw.write(
                            '                    <div class="wechat-voice-transcript wechat-voice-transcript--success '
                            f'{esc_attr(transcript_dir_cls)}">'
                            f'{esc_text(display_transcript)}</div>\n'
                        )
                    elif transcript_status == "error" and transcript_error:
                        tw.write(
                            '                    <div class="wechat-voice-transcript wechat-voice-transcript--error '
                            f'{esc_attr(transcript_dir_cls)}">'
                            f'转写失败：{esc_text(transcript_error)}</div>\n'
                        )
                    tw.write("                  </div>\n")
                elif rt == "location":
                    title = str(
                        msg.get("locationPoiname")
                        or msg.get("title")
                        or msg.get("content")
                        or "位置"
                    ).strip() or "位置"
                    label = str(msg.get("locationLabel") or "").strip()
                    lat_text = str(msg.get("locationLat") or "").strip()
                    lng_text = str(msg.get("locationLng") or "").strip()
                    lat_value: Optional[float] = None
                    lng_value: Optional[float] = None
                    try:
                        candidate = float(lat_text)
                        if -90 <= candidate <= 90:
                            lat_value = candidate
                    except Exception:
                        pass
                    try:
                        candidate = float(lng_text)
                        if -180 <= candidate <= 180:
                            lng_value = candidate
                    except Exception:
                        pass

                    if lat_value is not None and lng_value is not None:
                        coordinate_text = f"{lng_value:.6f}, {lat_value:.6f}"
                        location_url = "https://uri.amap.com/marker?" + urlencode(
                            {
                                "position": f"{lng_value:.6f},{lat_value:.6f}",
                                "name": title,
                            }
                        )
                    else:
                        coordinate_text = ""
                        location_url = "https://uri.amap.com/search?" + urlencode({"keyword": title})

                    wrap_side = "sent" if is_sent else "received"
                    card_side = " wechat-location-card--sent" if is_sent else ""
                    tw.write(
                        f'                  <div class="wechat-location-card-wrap wechat-location-card-wrap--{wrap_side}" '
                        'style="position:relative;display:inline-block">\n'
                    )
                    tw.write(
                        f'                    <a href="{esc_attr(location_url)}" target="_blank" rel="noreferrer noopener" '
                        f'class="wechat-location-card{card_side} msg-radius" '
                        'style="display:block;width:208px;overflow:hidden;color:inherit;text-decoration:none;background:#fff">\n'
                    )
                    tw.write('                      <div class="wechat-location-card__text" style="padding:10px 12px 8px">\n')
                    tw.write(
                        f'                        <div class="wechat-location-card__title" '
                        f'style="font-size:13px;font-weight:500;line-height:1.4">{esc_text(title)}</div>\n'
                    )
                    if label and label != title:
                        tw.write(
                            f'                        <div class="wechat-location-card__subtitle" '
                            f'style="margin-top:4px;color:#8a8f99;font-size:11px;line-height:1.4">{esc_text(label)}</div>\n'
                        )
                    if coordinate_text:
                        tw.write(
                            f'                        <div class="wechat-location-card__coordinates" '
                            f'style="margin-top:3px;color:#9ca3af;font-size:10px;line-height:1.4">{esc_text(coordinate_text)}</div>\n'
                        )
                    tw.write("                      </div>\n")
                    tw.write(
                        '                      <div class="wechat-location-card__map wechat-location-card__map--placeholder" '
                        'style="position:relative;height:98px;overflow:hidden;background:#e4edf0">\n'
                    )
                    tw.write(
                        '                        <div aria-hidden="true" style="position:absolute;inset:0;opacity:.72;'
                        'background:linear-gradient(90deg,rgba(255,255,255,.72) 0 8%,transparent 8% 34%,rgba(255,255,255,.72) 34% 42%,transparent 42%),'
                        'linear-gradient(0deg,rgba(255,255,255,.75) 0 10%,transparent 10% 38%,rgba(255,255,255,.75) 38% 46%,transparent 46%)"></div>\n'
                    )
                    tw.write(
                        '                        <div class="wechat-location-card__pin" aria-hidden="true" '
                        'style="position:absolute;left:50%;top:54%;width:22px;height:22px;transform:translate(-50%,-92%)">'
                        '<svg viewBox="0 0 24 24" fill="none" style="display:block;width:100%;height:100%">'
                        '<path d="M12 22s7-5.82 7-12a7 7 0 1 0-14 0c0 6.18 7 12 7 12Z" fill="#22c55e"/>'
                        '<circle cx="12" cy="10" r="3.2" fill="#fff"/></svg></div>\n'
                    )
                    tw.write("                      </div>\n")
                    tw.write("                    </a>\n")
                    tw.write("                  </div>\n")
                elif rt == "file":
                    fsrc = offline_path(msg, "file")
                    title = str(msg.get("title") or msg.get("content") or "文件").strip()
                    size = str(msg.get("fileSize") or "").strip()
                    size_text = format_file_size(size)
                    sent_side_cls = " wechat-special-sent-side" if is_sent else ""
                    cls = f"wechat-redpacket-card wechat-special-card wechat-file-card msg-radius{sent_side_cls}"
                    tag = "a" if fsrc else "div"
                    attrs = f' href="{esc_attr(fsrc)}" download' if fsrc else ""
                    tw.write(f'                  <{tag}{attrs} class="{esc_attr(cls)}">\n')
                    tw.write('                    <div class="wechat-redpacket-content">\n')
                    tw.write('                      <div class="wechat-redpacket-info wechat-file-info">\n')
                    tw.write(f'                        <span class="wechat-file-name">{esc_text(title or "文件")}</span>\n')
                    if size_text:
                        tw.write(f'                        <span class="wechat-file-size">{esc_text(size_text)}</span>\n')
                    tw.write("                      </div>\n")
                    tw.write(f'                      <img src="{esc_attr(get_file_icon_url(title))}" alt="" class="wechat-file-icon" />\n')
                    tw.write("                    </div>\n")
                    tw.write('                    <div class="wechat-redpacket-bottom wechat-file-bottom">\n')
                    tw.write(f'                      <img src="{esc_attr(wechat_icon("WeChat-Icon-Logo.wine.svg"))}" alt="" class="wechat-file-logo" />\n')
                    tw.write("                      <span>微信电脑版</span>\n")
                    tw.write("                    </div>\n")
                    tw.write(f"                  </{tag}>\n")
                elif rt == "link":
                    url = str(msg.get("url") or "").strip()
                    safe_url = url if is_http_url(url) else ""
                    is_finder = msg.get("linkType") == "finder"
                    if safe_url or is_finder:
                        tag = "div" if is_finder else "a"
                        attrs = "" if is_finder else f' href="{esc_attr(safe_url)}" target="_blank" rel="noreferrer"'
                        cursor_style = "cursor:default;" if is_finder else ""
                        heading = str(msg.get("title") or msg.get("content") or safe_url).strip()
                        abstract = str(msg.get("content") or "").strip()
                        preview = str(msg.get("thumbUrl") or "").strip()
                        preview_url = offline_path(msg, "image")
                        if not preview_url and is_http_url(preview):
                            local = maybe_download_remote_image(preview)
                            preview_url = local if download_remote_media else preview
                        variant = str(msg.get("linkStyle") or "").strip().lower()

                        from_text = get_link_from_text(msg, url=safe_url)
                        from_avatar_text = first_glyph(from_text) or "\u200B"
                        from_text = from_text or "\u200B"
                        sent_side_cls = " wechat-special-sent-side" if is_sent else ""

                        if variant == "cover":
                            cls = f"wechat-link-card-cover wechat-special-card msg-radius{sent_side_cls}"
                            tw.write(
                                f'                  <{tag}{attrs} class="{esc_attr(cls)}" '
                                f'style="{cursor_style}width:137px;min-width:137px;max-width:137px;display:flex;flex-direction:column;box-sizing:border-box;flex:0 0 auto;background:#fff;border:none;box-shadow:none;text-decoration:none;outline:none">\n'
                            )
                            if preview_url:
                                tw.write('                    <div class="wechat-link-cover-image-wrap">\n')
                                tw.write(
                                    f'                      <img src="{esc_attr(preview_url)}" alt="{esc_attr(heading or "链接封面")}" class="wechat-link-cover-image" referrerpolicy="no-referrer" />\n'
                                )
                                tw.write('                      <div class="wechat-link-cover-from">\n')
                                tw.write(
                                    f'                        <div class="wechat-link-cover-from-avatar" aria-hidden="true">{esc_text(from_avatar_text)}</div>\n'
                                )
                                tw.write(f'                        <div class="wechat-link-cover-from-name">{esc_text(from_text)}</div>\n')
                                tw.write("                      </div>\n")
                                tw.write("                    </div>\n")
                            else:
                                tw.write('                    <div class="wechat-link-cover-from">\n')
                                tw.write(
                                    f'                      <div class="wechat-link-cover-from-avatar" aria-hidden="true">{esc_text(from_avatar_text)}</div>\n'
                                )
                                tw.write(f'                      <div class="wechat-link-cover-from-name">{esc_text(from_text)}</div>\n')
                                tw.write("                    </div>\n")
                            tw.write(f'                    <div class="wechat-link-cover-title">{esc_text(heading or safe_url)}</div>\n')
                            if is_finder:
                                tw.write('                    <div class="wechat-link-cover-title">请在微信中打开原消息播放</div>\n')
                            tw.write(f"                  </{tag}>\n")
                        else:
                            cls = f"wechat-link-card wechat-special-card msg-radius{sent_side_cls}"
                            tw.write(
                                f'                  <{tag}{attrs} class="{esc_attr(cls)}" '
                                f'style="{cursor_style}width:210px;min-width:210px;max-width:210px;display:flex;flex-direction:column;box-sizing:border-box;flex:0 0 auto;background:#fff;border:none;box-shadow:none;text-decoration:none;outline:none">\n'
                            )
                            tw.write('                    <div class="wechat-link-content">\n')
                            tw.write('                      <div class="wechat-link-info">\n')
                            tw.write(f'                        <div class="wechat-link-title">{esc_text(heading or safe_url)}</div>\n')
                            if abstract:
                                tw.write(f'                        <div class="wechat-link-desc">{esc_text(abstract)}</div>\n')
                            if is_finder:
                                tw.write('                        <div class="wechat-link-desc">请在微信中打开原消息播放</div>\n')
                            tw.write("                      </div>\n")
                            if preview_url:
                                tw.write('                      <div class="wechat-link-thumb">\n')
                                tw.write(
                                    f'                        <img src="{esc_attr(preview_url)}" alt="{esc_attr(heading or "链接预览")}" class="wechat-link-thumb-img" referrerpolicy="no-referrer" />\n'
                                )
                                tw.write("                      </div>\n")
                            tw.write("                    </div>\n")
                            tw.write('                    <div class="wechat-link-from">\n')
                            tw.write(
                                f'                      <div class="wechat-link-from-avatar" aria-hidden="true">{esc_text(from_avatar_text)}</div>\n'
                            )
                            tw.write(f'                      <div class="wechat-link-from-name">{esc_text(from_text)}</div>\n')
                            tw.write("                    </div>\n")
                            tw.write(f"                  </{tag}>\n")
                    else:
                        tw.write(f'                  <div class="{esc_attr(bubble_base_cls + " " + bubble_dir_cls)}">{render_text_with_emojis(msg.get("content") or "")}</div>\n')
                elif rt == "voip":
                    voip_dir_cls = "wechat-voip-sent" if is_sent else "wechat-voip-received"
                    content_dir_cls = " flex-row-reverse" if is_sent else ""
                    voip_type = str(msg.get("voipType") or "").strip().lower()
                    icon = "wechat-video-call.svg" if voip_type == "video" else "wechat-audio-call.svg"
                    icon_type_cls = " wechat-voip-icon--video" if voip_type == "video" else ""
                    icon_dir_cls = " wechat-voip-icon--mirrored" if voip_type == "video" and is_sent else ""
                    tw.write(f'                  <div class="wechat-voip-bubble msg-radius {esc_attr(voip_dir_cls)}">\n')
                    tw.write(f'                    <div class="wechat-voip-content{esc_attr(content_dir_cls)}">\n')
                    tw.write(f'                      <img src="{esc_attr(wechat_icon(icon))}" class="wechat-voip-icon{esc_attr(icon_type_cls)}{esc_attr(icon_dir_cls)}" alt="" />\n')
                    tw.write(f'                      <span class="wechat-voip-text">{esc_text(msg.get("content") or "通话")}</span>\n')
                    tw.write("                    </div>\n")
                    tw.write("                  </div>\n")
                elif rt == "quote":
                    tw.write(
                        f'                  <div class="{esc_attr(bubble_base_cls + " " + bubble_dir_cls)}">{render_text_with_emojis(msg.get("content") or "")}</div>\n'
                    )

                    qt = str(msg.get("quoteTitle") or "").strip()
                    qc = str(msg.get("quoteContent") or "").strip()
                    qthumb = str(msg.get("quoteThumbUrl") or "").strip()
                    qtype = str(msg.get("quoteType") or "").strip()
                    qsid_raw = str(msg.get("quoteServerId") or "").strip()
                    qsid = int(qsid_raw) if qsid_raw.isdigit() else 0

                    def is_quoted_voice() -> bool:
                        if qtype == "34":
                            return True
                        return (qc == "[语音]") and bool(qsid_raw)

                    def is_quoted_image() -> bool:
                        if qtype == "3":
                            return True
                        return (qc == "[图片]") and bool(qsid_raw)

                    def is_quoted_link() -> bool:
                        if qtype == "49":
                            return True
                        return bool(re.match(r"^\[链接\]\s*", qc))

                    def get_quoted_link_text() -> str:
                        if not qc:
                            return ""
                        return re.sub(r"^\[链接\]\s*", "", qc).strip() or qc

                    quoted_voice = is_quoted_voice()
                    quoted_image = is_quoted_image()
                    quoted_link = is_quoted_link()

                    quote_voice_url = ""
                    if include_media and ("voice" in media_kinds) and quoted_voice and qsid:
                        arc, is_new = _materialize_voice(
                            zf=zf,
                            layout=layout,
                            conversation=conv_dir,
                            account_dir=account_dir,
                            media_db_path=media_db_path,
                            server_id=int(qsid),
                            media_written=media_written,
                        )
                        if arc:
                            quote_voice_url = rel_path(arc)
                            if is_new:
                                with lock:
                                    job.progress.media_copied += 1

                    quote_image_url = ""
                    if include_media and ("image" in media_kinds) and quoted_image and qsid and resource_conn is not None:
                        md5_hit = _lookup_resource_md5(
                            resource_conn,
                            resource_chat_id,
                            message_local_type=3,
                            server_id=int(qsid),
                            local_id=0,
                            create_time=0,
                        )

                        if md5_hit:
                            arc, is_new = _materialize_media(
                                zf=zf,
                                layout=layout,
                                conversation=conv_dir,
                                account_dir=account_dir,
                                conv_username=conv_username,
                                kind="image",
                                md5=str(md5_hit or "").strip().lower(),
                                file_id="",
                                media_written=media_written,
                                suggested_name="",
                                media_index=media_index,
                                checkpoint=lambda: _raise_if_job_cancelled(job, "image_decode"),
                            )
                            if arc:
                                quote_image_url = rel_path(arc)
                                if is_new:
                                    with lock:
                                        job.progress.media_copied += 1

                    qthumb_url = ""
                    if is_http_url(qthumb):
                        qthumb_local = maybe_download_remote_image(qthumb) if download_remote_media else ""
                        qthumb_url = qthumb_local if download_remote_media else qthumb

                    if qt or qc:
                        tw.write(
                            '                  <div class="mt-[5px] px-2 text-xs text-neutral-600 rounded max-w-[404px] max-h-[65px] overflow-hidden flex items-start bg-[#e1e1e1]">\n'
                        )
                        tw.write('                    <div class="py-2 min-w-0 flex-1">\n')
                        if quoted_voice:
                            seconds = get_voice_duration_in_seconds(msg.get("quoteVoiceLength"))
                            disabled = not bool(quote_voice_url)
                            btn_cls = "flex items-center gap-1 min-w-0 hover:opacity-80"
                            if disabled:
                                btn_cls += " opacity-60 cursor-not-allowed"
                            dis_attr = " disabled" if disabled else ""
                            tw.write('                      <div class="flex items-center gap-1 min-w-0" data-wce-quote-voice-wrapper="1">\n')
                            if qt:
                                tw.write(f'                        <span class="truncate flex-shrink-0">{esc_text(qt)}:</span>\n')
                            tw.write(
                                f'                        <button type="button" data-wce-quote-voice-btn="1" class="{esc_attr(btn_cls)}"{dis_attr}>\n'
                            )
                            tw.write(
                                '                          <svg class="wechat-voice-icon wechat-quote-voice-icon" viewBox="0 0 32 32" fill="currentColor">\n'
                            )
                            tw.write(
                                '                            <path d="M10.24 11.616l-4.224 4.192 4.224 4.192c1.088-1.056 1.76-2.56 1.76-4.192s-0.672-3.136-1.76-4.192z"></path>\n'
                            )
                            tw.write(
                                '                            <path class="voice-wave-2" d="M15.199 6.721l-1.791 1.76c1.856 1.888 3.008 4.48 3.008 7.328s-1.152 5.44-3.008 7.328l1.791 1.76c2.336-2.304 3.809-5.536 3.809-9.088s-1.473-6.784-3.809-9.088z"></path>\n'
                            )
                            tw.write(
                                '                            <path class="voice-wave-3" d="M20.129 1.793l-1.762 1.76c3.104 3.168 5.025 7.488 5.025 12.256s-1.921 9.088-5.025 12.256l1.762 1.76c3.648-3.616 5.887-8.544 5.887-14.016s-2.239-10.432-5.887-14.016z"></path>\n'
                            )
                            tw.write("                          </svg>\n")
                            if seconds > 0:
                                tw.write(f'                          <span class="flex-shrink-0">{esc_text(seconds)}"</span>\n')
                            else:
                                tw.write('                          <span class="flex-shrink-0">语音</span>\n')
                            tw.write("                        </button>\n")
                            if quote_voice_url:
                                tw.write(
                                    f'                        <audio src="{esc_attr(quote_voice_url)}" preload="none" class="hidden" data-wce-quote-voice-audio="1"></audio>\n'
                                )
                            tw.write("                      </div>\n")
                        else:
                            tw.write('                      <div class="min-w-0 flex items-start">\n')
                            if quoted_link:
                                link_text = get_quoted_link_text()
                                tw.write('                        <div class="line-clamp-2 min-w-0 flex-1">\n')
                                if qt:
                                    tw.write(f'                          <span>{esc_text(qt)}:</span>\n')
                                if link_text:
                                    ml = ' class="ml-1"' if qt else ""
                                    tw.write(f'                          <span{ml}>🔗 {esc_text(link_text)}</span>\n')
                                tw.write("                        </div>\n")
                            else:
                                hide_qc = quoted_image and qt and bool(quote_image_url)
                                tw.write('                        <div class="line-clamp-2 min-w-0 flex-1">\n')
                                if qt:
                                    tw.write(f'                          <span>{esc_text(qt)}:</span>\n')
                                if qc and (not hide_qc):
                                    ml = ' class="ml-1"' if qt else ""
                                    tw.write(f'                          <span{ml}>{esc_text(qc)}</span>\n')
                                tw.write("                        </div>\n")
                            tw.write("                      </div>\n")
                        tw.write("                    </div>\n")

                        if quoted_link and qthumb_url:
                            tw.write(
                                f'                    <a href="{esc_attr(qthumb_url)}" target="_blank" rel="noreferrer noopener" class="ml-2 my-2 flex-shrink-0 max-w-[98px] max-h-[49px] overflow-hidden flex items-center justify-center cursor-pointer">\n'
                            )
                            tw.write(
                                f'                      <img src="{esc_attr(qthumb_url)}" alt="引用链接缩略图" class="max-h-[49px] w-auto max-w-[98px] object-contain" loading="lazy" decoding="async" referrerpolicy="no-referrer" onerror="this.style.display=\'none\'" />\n'
                            )
                            tw.write("                    </a>\n")

                        if (not quoted_link) and quoted_image and quote_image_url:
                            tw.write(
                                f'                    <a href="{esc_attr(quote_image_url)}" target="_blank" rel="noreferrer noopener" class="ml-2 my-2 flex-shrink-0 max-w-[98px] max-h-[49px] overflow-hidden flex items-center justify-center cursor-pointer">\n'
                            )
                            tw.write(
                                f'                      <img src="{esc_attr(quote_image_url)}" alt="引用图片" class="max-h-[49px] w-auto max-w-[98px] object-contain" loading="lazy" decoding="async" referrerpolicy="no-referrer" onerror="this.style.display=\'none\'" />\n'
                            )
                            tw.write("                    </a>\n")

                        tw.write("                  </div>\n")
                elif rt == "chatHistory":
                    title = str(msg.get("title") or "").strip() or "聊天记录"
                    record_item = str(msg.get("recordItem") or "").strip()
                    record_item_b64 = ""
                    if record_item:
                        try:
                            record_item_b64 = base64.b64encode(record_item.encode("utf-8", errors="replace")).decode("ascii")
                        except Exception:
                            record_item_b64 = ""

                    if record_item and include_media and not privacy_mode and download_remote_media:
                        for remote_url in _CHAT_HISTORY_URL_TAG_RE.findall(record_item):
                            maybe_download_remote_image(remote_url)

                    lines = get_chat_history_preview_lines(msg)
                    sent_side_cls = " wechat-special-sent-side" if is_sent else ""
                    cls = f"wechat-chat-history-card wechat-special-card msg-radius{sent_side_cls} cursor-pointer"
                    tw.write(
                        f'                  <div class="{esc_attr(cls)}" data-wce-chat-history="1" role="button" tabindex="0" '
                        f'data-title="{esc_attr(title)}" data-record-item-b64="{esc_attr(record_item_b64)}">\n'
                    )
                    tw.write('                    <div class="wechat-chat-history-body">\n')
                    tw.write(f'                      <div class="wechat-chat-history-title">{esc_text(title)}</div>\n')
                    if lines:
                        tw.write('                      <div class="wechat-chat-history-preview">\n')
                        for line in lines:
                            tw.write(f'                        <div class="wechat-chat-history-line">{esc_text(line)}</div>\n')
                        tw.write("                      </div>\n")
                    tw.write("                    </div>\n")
                    tw.write('                    <div class="wechat-chat-history-bottom"><span>聊天记录</span></div>\n')
                    tw.write("                  </div>\n")
                elif rt == "transfer":
                    received = is_transfer_received(msg)
                    returned = is_transfer_returned(msg)
                    overdue = is_transfer_overdue(msg)
                    side_cls = "wechat-transfer-sent-side" if is_sent else "wechat-transfer-received-side"
                    cls_parts = ["wechat-transfer-card", "msg-radius", side_cls]
                    if received:
                        cls_parts.append("wechat-transfer-received")
                    if returned:
                        cls_parts.append("wechat-transfer-returned")
                    if overdue:
                        cls_parts.append("wechat-transfer-overdue")
                    cls = " ".join(cls_parts)
                    if returned:
                        icon = "wechat-returned.png"
                    elif overdue:
                        icon = "overdue.png"
                    elif received:
                        icon = "wechat-trans-icon2.png"
                    else:
                        icon = "wechat-trans-icon1.png"
                    amount = format_transfer_amount(msg.get("amount"))
                    status = get_transfer_title(msg, is_sent=is_sent)
                    tw.write(f'                  <div class="{esc_attr(cls)}">\n')
                    tw.write('                    <div class="wechat-transfer-content">\n')
                    tw.write(f'                      <img src="{esc_attr(wechat_icon(icon))}" class="wechat-transfer-icon" alt="" />\n')
                    tw.write('                      <div class="wechat-transfer-info">\n')
                    if amount:
                        tw.write(f'                        <span class="wechat-transfer-amount">¥{esc_text(amount)}</span>\n')
                    tw.write(f'                        <span class="wechat-transfer-status">{esc_text(status)}</span>\n')
                    tw.write("                      </div>\n")
                    tw.write("                    </div>\n")
                    tw.write('                    <div class="wechat-transfer-bottom"><span>微信转账</span></div>\n')
                    tw.write("                  </div>\n")
                elif rt == "redPacket":
                    received = False
                    cls_parts = ["wechat-redpacket-card", "wechat-special-card", "msg-radius"]
                    if received:
                        cls_parts.append("wechat-redpacket-received")
                    if is_sent:
                        cls_parts.append("wechat-special-sent-side")
                    icon = "wechat-trans-icon4.png" if received else "wechat-trans-icon3.png"
                    tw.write(f'                  <div class="{esc_attr(" ".join(cls_parts))}">\n')
                    tw.write('                    <div class="wechat-redpacket-content">\n')
                    tw.write(f'                      <img src="{esc_attr(wechat_icon(icon))}" class="wechat-redpacket-icon" alt="" />\n')
                    tw.write('                      <div class="wechat-redpacket-info">\n')
                    tw.write(f'                        <span class="wechat-redpacket-text">{esc_text(get_red_packet_text(msg))}</span>\n')
                    if received:
                        tw.write('                        <span class="wechat-redpacket-status">已领取</span>\n')
                    tw.write("                      </div>\n")
                    tw.write("                    </div>\n")
                    tw.write('                    <div class="wechat-redpacket-bottom"><span>微信红包</span></div>\n')
                    tw.write("                  </div>\n")
                elif rt == "text":
                    tw.write(f'                  <div class="{esc_attr(bubble_base_cls + " " + bubble_dir_cls)}">{render_text_with_emojis(msg.get("content") or "")}</div>\n')
                else:
                    content = str(msg.get("content") or "").strip()
                    if not content:
                        content = f"[{str(msg.get('type') or 'unknown')}] 消息"
                    tw.write(f'                  <div class="{esc_attr(bubble_unknown_cls + " " + bubble_dir_cls)}">{render_text_with_emojis(content)}</div>\n')

                if is_revoked:
                    tw.write('                    <span class="inline-flex items-center px-1.5 py-0.5 rounded text-[10px] font-medium bg-red-50 text-red-600 border border-red-200/60 dark:bg-red-950/40 dark:text-red-400 dark:border-red-800/50 flex-shrink-0 select-none">已撤回</span>\n')
                    tw.write('                  </div>\n')

                tw.write("                </div>\n")
                tw.write("              </div>\n")
                tw.write("            </div>\n")
                tw.write("          </div>\n")

                _mark_exported(msg)
                if ts:
                    prev_ts = ts

            if preview_session is not None and last_exported is not None:
                preview_session["previewScope"] = "exported"
                preview_session["previewText"] = _normalize_preview(last_exported["content"])
                preview_session["lastTimeText"] = _format_session_time(last_exported["createTime"])

            if page_size > 0:
                _close_page_fp()
                paged_total_pages = max(1, len(page_frag_paths))
                paged_pad_width = max(4, len(str(paged_total_pages)))
                if page_frag_paths:
                    paged_old_page_paths = list(page_frag_paths[:-1])
                    tw.set_target(hw)
                    tw.write(page_frag_paths[-1].read_text(encoding="utf-8"))
                else:
                    paged_old_page_paths = []
                    tw.set_target(hw)

            # Close message list + container
            tw.set_target(hw)
            tw.write("          </div>\n")
            tw.write("        </div>\n")

            if page_size > 0 and paged_total_pages > 1:
                page_meta = {
                    "schemaVersion": 1,
                    "pageSize": int(page_size),
                    "totalPages": int(paged_total_pages),
                    "initialPage": int(paged_total_pages),
                    "totalMessages": int(exported),
                    "padWidth": int(paged_pad_width),
                    "pageFilePrefix": quote(posixpath.relpath(f"{conv_dir}/pages/page-", posixpath.dirname(arcname) or ".")),
                    "pageFileSuffix": ".js",
                    "inlinedPages": [int(paged_total_pages)],
                }
                try:
                    page_meta_payload = json.dumps(page_meta, ensure_ascii=False)
                except Exception:
                    page_meta_payload = "{}"
                page_meta_payload = page_meta_payload.replace("</", "<\\/")
                tw.write(f'<script type="application/json" id="wcePageMeta">{page_meta_payload}</script>\n')

            tw.write("      </div>\n")
            tw.write("    </div>\n")
            tw.write("  </div>\n")
            tw.write("</div>\n")
            tw.write("</div>\n")
            tw.write(_html_export_attribution_html())

            try:
                media_index_payload = json.dumps(page_media_index, ensure_ascii=False)
            except Exception:
                media_index_payload = "{}"
            media_index_payload = media_index_payload.replace("</", "<\\/")
            tw.write(f'<script type="application/json" id="wceMediaIndex">{media_index_payload}</script>\n')

            tw.write("</body>\n")
            tw.write("</html>\n")
            tw.flush()
            _log_writer_progress(
                trace,
                export_format="html",
                job=job,
                conv_username=conv_username,
                scanned=scanned,
                exported=exported,
                force=True,
            )
            _safe_trace(
                trace,
                "messages_temp_written",
                scanned=scanned,
                exported=exported,
                pagedFragments=len(page_frag_paths),
            )

        phase_started = time.perf_counter()
        zf.write(str(tmp_path), arcname)
        _safe_trace(trace, "zip_entry_written", durationMs=_elapsed_ms(phase_started), arcname=arcname)

        if page_size > 0 and paged_old_page_paths:
            phase_started = time.perf_counter()
            for page_no, frag_path in enumerate(paged_old_page_paths, start=1):
                _raise_if_job_cancelled(
                    job,
                    "html.page_fragment_write",
                    trace,
                    conversation=conv_username,
                    page=page_no,
                    totalPages=len(paged_old_page_paths),
                )
                frag_text = frag_path.read_text(encoding="utf-8")
                frag_text = _minify_html_for_export(frag_text)


                num = str(page_no).zfill(int(paged_pad_width or 4))
                arc_js = f"{conv_dir}/pages/page-{num}.js"
                js_payload = _html_export_page_fragment_js(
                    export_id=str(
                        (getattr(job, "options", {}) or {}).get("_folderRuntimeId")
                        or getattr(job, "export_id", "")
                        or ""
                    ),
                    arc_js=arc_js,
                    page_no=int(page_no),
                    fragment_html=frag_text,
                )
                zf.writestr(arc_js, js_payload)
            _safe_trace(
                trace,
                "page_fragments_written",
                durationMs=_elapsed_ms(phase_started),
                fragments=len(paged_old_page_paths),
            )

    _safe_trace(trace, "writer_done", exported=exported)
    return exported


def _write_conversation_html_append(
    *,
    zf: zipfile.ZipFile,
    conv_dir: str,
    existing_snapshot: dict[str, Any],
    old_state: dict[str, Any],
    new_messages: list[dict[str, Any]],
    runtime_id: str,
    writer_options: dict[str, Any],
) -> int:
    """把旧内联末页转为历史分页，仅渲染并内联本轮新增消息。"""

    old_count = int(old_state.get("messageCount") or 0)
    if old_count <= 0 or not str(existing_snapshot.get("fragment") or "").strip():
        return _write_conversation_html(
            zf=zf,
            conv_dir=conv_dir,
            prepared_messages=new_messages,
            **writer_options,
        )

    temp_buffer = io.BytesIO()
    with zipfile.ZipFile(temp_buffer, mode="w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as temp_archive:
        added_count = _write_conversation_html(
            zf=temp_archive,
            conv_dir=conv_dir,
            prepared_messages=new_messages,
            **writer_options,
        )
    if added_count <= 0:
        return old_count

    temp_buffer.seek(0)
    arcname = document_path(writer_options["job"].options.get("directoryLayout"), conv_dir, "messages.html")
    with zipfile.ZipFile(temp_buffer, mode="r") as temp_archive:
        temp_html = temp_archive.read(arcname).decode("utf-8")
        delta_snapshot = _html_incremental_snapshot_text(temp_html)
        if delta_snapshot is None or not str(delta_snapshot.get("fragment") or "").strip():
            raise RuntimeError("新增 HTML 分页生成失败，无法安全追加。")
        for name in temp_archive.namelist():
            normalized = _zip_arcname(name)
            if not normalized or normalized == arcname or normalized.startswith(f"{conv_dir}/pages/"):
                continue
            zf.writestr(normalized, temp_archive.read(name))

    old_text = str(existing_snapshot.get("text") or "")
    content_start = int(existing_snapshot.get("contentStart") or 0)
    content_end = int(existing_snapshot.get("contentEnd") or 0)
    close_marker = str(existing_snapshot.get("closeMarker") or "")
    old_fragment = str(existing_snapshot.get("fragment") or "")
    new_fragment = str(delta_snapshot.get("fragment") or "")
    old_page_meta = dict(existing_snapshot.get("pageMeta") or {})
    old_total_pages = max(1, int(old_page_meta.get("totalPages") or 1))
    new_total_pages = old_total_pages + 1
    pad_width = max(4, int(old_page_meta.get("padWidth") or 4), len(str(new_total_pages)))

    old_page_number = str(old_total_pages).zfill(pad_width)
    old_page_arc = f"{conv_dir}/pages/page-{old_page_number}.js"
    zf.writestr(
        old_page_arc,
        _html_export_page_fragment_js(
            export_id=str(runtime_id or ""),
            arc_js=old_page_arc,
            page_no=old_total_pages,
            fragment_html=_minify_html_for_export(old_fragment),
        ),
    )

    merged_html = old_text[:content_start] + new_fragment + old_text[content_end:]
    page_meta = {
        "schemaVersion": 1,
        "pageSize": int(old_page_meta.get("pageSize") or writer_options.get("html_page_size") or 1000),
        "totalPages": new_total_pages,
        "initialPage": new_total_pages,
        "totalMessages": old_count + added_count,
        "padWidth": pad_width,
        "pageFilePrefix": quote(posixpath.relpath(f"{conv_dir}/pages/page-", posixpath.dirname(arcname) or ".")),
        "pageFileSuffix": ".js",
        "inlinedPages": [new_total_pages],
    }
    page_script = (
        '<script type="application/json" id="wcePageMeta">'
        + json.dumps(page_meta, ensure_ascii=False).replace("</", "<\\/")
        + "</script>"
    )
    page_pattern = re.compile(
        r'<script type="application/json" id="wcePageMeta">.*?</script>',
        flags=re.DOTALL,
    )
    if page_pattern.search(merged_html):
        merged_html = page_pattern.sub(lambda _match: page_script, merged_html, count=1)
    else:
        inserted_at = content_start + len(new_fragment) + len(close_marker)
        merged_html = merged_html[:inserted_at] + page_script + "\n" + merged_html[inserted_at:]

    merged_media = _merge_html_media_index(
        existing_snapshot.get("mediaIndex") or {},
        delta_snapshot.get("mediaIndex") or {},
    )
    media_script = (
        '<script type="application/json" id="wceMediaIndex">'
        + json.dumps(merged_media, ensure_ascii=False).replace("</", "<\\/")
        + "</script>"
    )
    media_pattern = re.compile(
        r'<script type="application/json" id="wceMediaIndex">.*?</script>',
        flags=re.DOTALL,
    )
    if media_pattern.search(merged_html):
        merged_html = media_pattern.sub(lambda _match: media_script, merged_html, count=1)

    zf.writestr(arcname, merged_html)
    return old_count + added_count


def _format_message_line_txt(*, msg: dict[str, Any]) -> str:
    ts = int(msg.get("createTime") or 0)
    time_text = _format_ts(ts)
    sender_username = str(msg.get("senderUsername") or "").strip()
    sender_display = str(msg.get("senderDisplayName") or "").strip()
    if sender_display and sender_username:
        sender = f"{sender_display}({sender_username})"
    else:
        sender = sender_display or sender_username or "未知"

    avatar_path = str(msg.get("senderAvatarPath") or "").strip()
    if avatar_path:
        sender = f"{sender} [avatar={avatar_path}]"

    rt = str(msg.get("renderType") or "text")
    content = str(msg.get("content") or "").strip()
    if msg.get("isRevoked"):
        if not content:
            content = str(_infer_message_brief_by_local_type(int(msg.get("type") or 1)))
        if not content.startswith("【已撤回】"):
            content = f"【已撤回】{content}"
    extra = ""
    if rt == "link":
        title = str(msg.get("title") or "").strip()
        url = str(msg.get("url") or "").strip()
        extra = f" {title} {url}".strip()
    elif rt == "transfer":
        amt = str(msg.get("amount") or "").strip()
        st = str(msg.get("transferStatus") or "").strip()
        extra = f" 金额={amt} 状态={st}".strip()
    elif rt == "file":
        title = str(msg.get("title") or "").strip()
        sz = str(msg.get("fileSize") or "").strip()
        extra = f" {title} size={sz}".strip()
    elif rt == "location":
        title = str(msg.get("locationPoiname") or msg.get("title") or "").strip()
        label = str(msg.get("locationLabel") or "").strip()
        lat = str(msg.get("locationLat") or "").strip()
        lng = str(msg.get("locationLng") or "").strip()
        details: list[str] = []
        if title:
            details.append(f"地点={title}")
        if label and label != title:
            details.append(f"地址={label}")
        if lat and lng:
            details.append(f"坐标={lng},{lat}")
        extra = (" " + " ".join(details)) if details else ""
    elif rt == "voice":
        transcript = str(msg.get("voiceTranscript") or "").strip()
        transcript_error = str(msg.get("voiceTranscriptError") or "").strip()
        if transcript:
            extra = f" 转写={transcript}"
        elif str(msg.get("voiceTranscriptStatus") or "") == "success":
            extra = " 转写=[未识别到文字]"
        elif transcript_error:
            extra = f" 转写失败={transcript_error}"

    media = msg.get("offlineMedia") or []
    media_desc = ""
    if isinstance(media, list) and media:
        paths: list[str] = []
        for m in media:
            try:
                p = str(m.get("path") or "").strip()
            except Exception:
                p = ""
            if p:
                paths.append(p)
        if paths:
            media_desc = " " + " ".join(paths)

    if rt == "system":
        return f"[{time_text}] [系统] {content}".rstrip()

    return f"[{time_text}] {sender}: {content}{extra}{media_desc}".rstrip()


def _privacy_scrub_message(
    msg: dict[str, Any],
    *,
    conv_is_group: bool,
    sender_alias_map: dict[str, int],
) -> None:
    sender_username = str(msg.get("senderUsername") or "").strip()
    is_sent = bool(msg.get("isSent"))

    if is_sent:
        alias = "我"
        pseudo_username = "me"
    else:
        if not conv_is_group:
            alias = "对方"
            pseudo_username = "other"
        else:
            idx = sender_alias_map.get(sender_username)
            if idx is None:
                idx = len(sender_alias_map) + 1
                sender_alias_map[sender_username] = idx
            alias = f"成员#{idx}"
            pseudo_username = f"member_{idx}"

    rt = str(msg.get("renderType") or "text").strip() or "text"
    content_map = {
        "text": "[文本]",
        "system": "[系统消息]",
        "image": "[图片]",
        "emoji": "[表情]",
        "video": "[视频]",
        "voice": "[语音]",
        "location": "[位置]",
        "link": "[链接]",
        "file": "[文件]",
        "transfer": "[转账]",
        "redPacket": "[红包]",
        "quote": "[引用消息]",
        "voip": "[通话]",
    }
    msg["content"] = content_map.get(rt, f"[{rt}]")

    msg["senderDisplayName"] = alias
    msg["senderUsername"] = pseudo_username
    msg["senderAvatarPath"] = ""
    msg["conversationUsername"] = ""

    # Remove potentially sensitive payload fields.
    for k in (
        "title",
        "url",
        "from",
        "fromUsername",
        "linkType",
        "linkStyle",
        "thumbUrl",
        "recordItem",
        "imageMd5",
        "imageFileId",
        "imageMd5Candidates",
        "imageFileIdCandidates",
        "imageUrl",
        "emojiMd5",
        "emojiUrl",
        "videoMd5",
        "videoThumbMd5",
        "videoFileId",
        "videoThumbFileId",
        "videoUrl",
        "videoThumbUrl",
        "voiceLength",
        "quoteUsername",
        "quoteServerId",
        "quoteType",
        "quoteThumbUrl",
        "quoteVoiceLength",
        "quoteTitle",
        "quoteContent",
        "amount",
        "coverUrl",
        "fileSize",
        "fileMd5",
        "paySubType",
        "transferStatus",
        "transferId",
        "voipType",
        "locationLat",
        "locationLng",
        "locationPoiname",
        "locationLabel",
        "voiceTranscript",
        "voiceTranscriptStatus",
        "voiceTranscriptError",
        "voiceTranscriptLanguage",
        "voiceTranscriptModel",
    ):
        if k in msg:
            msg[k] = ""

    msg.pop("offlineMedia", None)
    msg.pop("_mediaRefs", None)


def _attach_voice_transcript(
    *,
    account_dir: Path,
    msg: dict[str, Any],
    report: dict[str, Any],
    job: ExportJob,
) -> None:
    if not bool((job.options or {}).get("_transcribeVoiceActive")):
        return
    if str(msg.get("renderType") or "").strip() != "voice":
        return

    native_transcript = str(msg.get("voiceTranscript") or "").strip()
    if msg.get("voiceTranscriptStatus") == "success" and native_transcript:
        stats = report.setdefault(
            "voiceTranscription",
            {"success": 0, "failed": 0, "cached": 0, "native": 0},
        )
        stats["success"] = int(stats.get("success") or 0) + 1
        stats["native"] = int(stats.get("native") or 0) + 1
        return

    server_id = int(msg.get("serverId") or 0)
    _raise_if_job_cancelled(job, "voice_transcription.start", serverId=server_id)

    stats = report.setdefault(
        "voiceTranscription",
        {"success": 0, "failed": 0, "cached": 0},
    )
    try:
        result = get_voice_transcription_service().transcribe_voice(
            account_dir=account_dir,
            server_id=server_id,
            cancel_event=job.cancel_event,
            cache_generation=job.voice_cache_generation,
        )
        _raise_if_job_cancelled(job, "voice_transcription.done", serverId=server_id)
        msg["voiceTranscript"] = str(result.get("text") or "").strip()
        msg["voiceTranscriptStatus"] = "success"
        msg["voiceTranscriptError"] = ""
        msg["voiceTranscriptLanguage"] = str(result.get("language") or "").strip()
        msg["voiceTranscriptModel"] = str(result.get("model") or "").strip()
        stats["success"] = int(stats.get("success") or 0) + 1
        if result.get("cached"):
            stats["cached"] = int(stats.get("cached") or 0) + 1
    except _VoiceTranscriptionCancelled as exc:
        raise _JobCancelled() from exc
    except VoiceTranscriptionError as exc:
        logger.error("chat export voice transcription failed export_id=%s code=%s", job.export_id, exc.code)
        msg["voiceTranscript"] = ""
        msg["voiceTranscriptStatus"] = "error"
        msg["voiceTranscriptError"] = exc.user_message
        stats["failed"] = int(stats.get("failed") or 0) + 1


def _pending_media_local_repairability(
    *,
    account_dir: Path,
    conv_username: str,
    item: dict[str, Any],
    media_index: Optional[MediaPathIndex],
) -> tuple[bool, str]:
    """只在确认本地资源能生成有效产物时，才允许进入媒体修复流程。"""

    kind = str(item.get("kind") or "").strip().lower()
    ident = str(item.get("id") or "").strip()
    if not kind or not ident:
        return False, "SOURCE_ID_MISSING"
    if kind == "voice":
        # Voice blobs are resolved separately by server ID in the media database.
        return False, "SOURCE_NOT_FOUND"
    if kind not in {"image", "emoji", "video", "video_thumb", "file"}:
        return False, "SOURCE_FORMAT_UNSUPPORTED"
    md5 = ident.lower() if _is_md5(ident.lower()) else ""
    file_id = "" if md5 else ident
    source = _resolve_export_media_source(
        account_dir=account_dir, conv_username=conv_username, kind=kind,
        md5=md5, file_id=file_id, media_index=media_index,
    )
    if source is None or not source.is_file():
        return False, "SOURCE_NOT_FOUND"

    if kind == "file":
        with source.open("rb") as stream:
            encrypted = stream.read(6) in {b"\x07\x08V1\x08\x07", b"\x07\x08V2\x08\x07"}
        if not encrypted:
            return True, "LOCAL_SOURCE_READY"
    _read_and_maybe_decrypt_media(
        source, account_dir=account_dir, media_kind=kind, expected_md5=md5
    )
    return True, "LOCAL_SOURCE_READY"


def _classify_pending_media(
    *,
    account_dir: Path,
    conv_username: str,
    values: Any,
    media_index: Optional[MediaPathIndex],
) -> tuple[list[dict[str, Any]], bool]:
    normalized = normalize_pending_media(values)
    classified: list[dict[str, Any]] = []
    for raw in normalized:
        item = dict(raw)
        try:
            repairable, reason_code = _pending_media_local_repairability(
                account_dir=account_dir, conv_username=conv_username, item=item, media_index=media_index,
            )
        except (OSError, ValueError, sqlite3.Error) as exc:
            detail = _media_error(exc, "read")
            item["references"] = [{**ref, **detail} for ref in item["references"]]
            repairable, reason_code = False, detail["reasonCode"]
        item["repairable"] = repairable
        item["state"] = "recoverable_local" if repairable else "source_unavailable"
        item["reasonCode"] = reason_code
        classified.append(item)
    return classified, classified != normalized


def _attach_offline_media(
    *,
    zf: zipfile.ZipFile,
    conv_dir: str,
    account_dir: Path,
    conv_username: str,
    owner_username: str,
    msg: dict[str, Any],
    media_written: dict[str, str],
    report: dict[str, Any],
    media_kinds: list[MediaKind],
    allow_process_key_extract: bool,
    media_db_path: Path,
    media_index: Optional[MediaPathIndex],
    remote_written: Optional[dict[str, str]] = None,
    resource_conn: Optional[sqlite3.Connection] = None,
    lock: threading.Lock,
    job: ExportJob,
    message_seq: Optional[int] = None,
    media_ref_counter: Optional[Iterator[int]] = None,
) -> None:
    # Export uses saved media keys; obtain or enter keys before starting the export.
    _ = allow_process_key_extract
    layout = job.options.get("directoryLayout")
    media_refs: Optional[list[dict[str, Any]]] = [] if media_ref_counter is not None else None

    def next_ref_seq() -> Optional[int]:
        return next(media_ref_counter) if media_ref_counter is not None else None

    def materialize_media(*, ref_seq: Optional[int] = None, **options):
        try:
            return _materialize_media(layout=layout, conversation=conv_dir, **options)
        except (OSError, ValueError, sqlite3.Error) as exc:
            record_missing(options["kind"], options["md5"] or options["file_id"], exc, ref_seq=ref_seq)
            raise

    rt = str(msg.get("renderType") or "")
    _raise_if_job_cancelled(
        job,
        "attach_offline_media.start",
        conversation=conv_username,
        renderType=rt,
        messageId=msg.get("id"),
        serverId=msg.get("serverId"),
    )

    origin = {"conversation": conv_username, "messageId": msg.get("id"),
              "createTime": msg.get("createTime"), "serverId": str(msg.get("serverId") or "")}

    def record_missing(
        kind: str,
        ident: str,
        exc: Exception | None = None,
        *,
        ref_seq: Optional[int] = None,
    ) -> None:
        with lock:
            job.progress.media_missing_references += 1
            if str(job.options.get("outputMode") or "zip") == "folder":
                key = (str(kind or ""), str(ident or ""))
                if key not in job.missing_media_keys:
                    job.missing_media_keys.add(key)
                    job.progress.media_missing += 1
            else:
                # ZIP 全量保留原有按消息引用计数的行为。
                job.progress.media_missing += 1
            detail = {"stage": "resolve", "reasonCode": "SOURCE_NOT_FOUND" if ident else "SOURCE_ID_MISSING"}
            if exc is not None:
                detail = _media_error(exc, "write" if getattr(exc, "media_output", False) else "read")
            issue = {**origin, "kind": kind, "id": ident, **detail}
            if message_seq is not None:
                issue["messageSeq"] = message_seq
            if ref_seq is not None:
                issue["mediaRefSeq"] = ref_seq
            missing_index = len(job.media_issues)
            report["missingMedia"].append(issue)
            job.media_issues.append(issue)
        if media_refs is not None and ref_seq is not None:
            missing_ref: dict[str, Any] = {
                "refSeq": ref_seq,
                "kind": kind,
                "status": "missing",
                "path": None,
                "id": ident,
                "missingIndex": missing_index,
                "stage": detail["stage"],
                "reasonCode": detail["reasonCode"],
            }
            if detail.get("errorCode"):
                missing_ref["errorCode"] = detail["errorCode"]
            if detail.get("errorText"):
                missing_ref["errorText"] = detail["errorText"]
            media_refs.append(missing_ref)

    def record_archived(ref_seq: Optional[int], entry: dict[str, Any]) -> None:
        offline.append(entry)
        if media_refs is not None and ref_seq is not None:
            archived_ref: dict[str, Any] = {
                "refSeq": ref_seq,
                "kind": entry["kind"],
                "status": "archived",
                "path": entry["path"],
            }
            for opt_key in ("md5", "fileId", "title"):
                if entry.get(opt_key):
                    archived_ref[opt_key] = entry[opt_key]
            if entry.get("serverId"):
                archived_ref["serverId"] = str(entry["serverId"])
            media_refs.append(archived_ref)

    def try_remote_image(kind: str, ident: str, url: Any) -> tuple[str, bool]:
        if (
            str(job.options.get("outputMode") or "zip") != "folder"
            or remote_written is None
            or not bool(job.options.get("downloadRemoteMedia"))
        ):
            return "", False
        raw = str(url or "").strip()
        try:
            parsed = urlparse(raw)
        except Exception:
            parsed = None
        if parsed is None or parsed.scheme not in {"http", "https"} or not parsed.netloc:
            return "", False
        was_known = raw in remote_written
        arc = _download_remote_image_to_zip(
            zf=zf,
            url=raw,
            remote_written=remote_written,
            job=job,
            conversation=conv_dir,
        )
        if arc and ident:
            media_written[f"{kind}:{ident}"] = arc
        return arc, bool(arc and not was_known)

    offline: list[dict[str, Any]] = []

    if rt == "chatHistory" and str(msg.get("recordItem") or "").strip():
        for ref in _iter_chat_history_media_refs(str(msg["recordItem"])):
            kind = ref["kind"]
            if kind not in media_kinds:
                continue
            ref_seq = next_ref_seq()
            server_id = ref.get("serverId", "")
            if not ref["md5"] and server_id.isdigit() and resource_conn is not None:
                ref["md5"] = str(_lookup_resource_md5(resource_conn, None, 0, int(server_id), 0, 0) or "").lower()
            arc, is_new = materialize_media(
                ref_seq=ref_seq,
                zf=zf, account_dir=account_dir, conv_username=conv_username,
                kind=kind, md5=ref["md5"], file_id=ref["fileId"],
                media_written=media_written, suggested_name=ref["title"], media_index=media_index,
                checkpoint=lambda: _raise_if_job_cancelled(job, "video_validation" if kind == "video" else "image_decode"),
            )
            if arc:
                record_archived(ref_seq, {**ref, "path": arc})
                if is_new:
                    with lock:
                        job.progress.media_copied += 1
            else:
                record_missing(kind, ref["md5"] or ref["fileId"], ref_seq=ref_seq)

    if rt == "link" and "image" in media_kinds:
        thumbnail = str(msg.get("thumbUrl") or "").strip()
        # CDN 缩略图标识不是可访问的网址；优先查找该消息在会话附件目录中的本地图片。
        if thumbnail and not thumbnail.lower().startswith(("http://", "https://")):
            ref_seq = next_ref_seq()
            candidates: list[str] = []
            try:
                local_id, created = int(msg.get("localId") or 0), int(msg.get("createTime") or 0)
                if local_id > 0 and created > 0:
                    candidates.append(f"{local_id}_{created}")
            except (TypeError, ValueError):
                pass
            if re.fullmatch(r"[0-9a-fA-F]{32,512}", thumbnail):
                candidates.append(thumbnail)
            arc, is_new, used_id = "", False, ""
            for candidate in candidates:
                arc, is_new = materialize_media(
                    ref_seq=ref_seq,
                    zf=zf, account_dir=account_dir, conv_username=conv_username,
                    kind="image", md5=candidate if _is_md5(candidate) else "", file_id=candidate,
                    media_written=media_written, suggested_name="", media_index=media_index,
                    require_image=True, cache_namespace=conv_username,
                    checkpoint=lambda: _raise_if_job_cancelled(job, "image_decode"),
                )
                if arc:
                    used_id = candidate
                    break
            if arc:
                # 与 offlineMedia 一致，路径相对导出根目录；不写入用户机器的绝对路径。
                msg["thumbUrl"] = arc
                record_archived(ref_seq, {"kind": "image", "path": arc, "fileId": used_id})
                if is_new:
                    with lock:
                        job.progress.media_copied += 1
            else:
                record_missing("image", candidates[0] if candidates else thumbnail, ref_seq=ref_seq)

    if rt == "image" and "image" in media_kinds:
        ref_seq = next_ref_seq()
        primary_md5 = str(msg.get("imageMd5") or "").strip().lower()
        primary_file_id = str(msg.get("imageFileId") or "").strip()

        md5_candidates_raw = msg.get("imageMd5Candidates") or []
        file_id_candidates_raw = msg.get("imageFileIdCandidates") or []
        md5_candidates = md5_candidates_raw if isinstance(md5_candidates_raw, list) else []
        file_id_candidates = file_id_candidates_raw if isinstance(file_id_candidates_raw, list) else []

        md5s: list[str] = []
        file_ids: list[str] = []

        def add_md5(v: Any) -> None:
            s = str(v or "").strip().lower()
            if _is_md5(s) and s not in md5s:
                md5s.append(s)

        def add_file_id(v: Any) -> None:
            s = str(v or "").strip()
            if s and s not in file_ids:
                file_ids.append(s)

        add_md5(primary_md5)
        for v in md5_candidates:
            add_md5(v)

        add_file_id(primary_file_id)
        for v in file_id_candidates:
            add_file_id(v)

        arc = ""
        is_new = False
        used_md5 = ""
        used_file_id = ""

        # Prefer md5-based resolution first (more reliable), then fall back to file_id search.
        for md5 in md5s:
            arc, is_new = materialize_media(
                ref_seq=ref_seq,
                zf=zf,
                account_dir=account_dir,
                conv_username=conv_username,
                kind="image",
                md5=md5,
                file_id="",
                media_written=media_written,
                suggested_name="",
                media_index=media_index,
                checkpoint=lambda: _raise_if_job_cancelled(job, "image_decode"),
            )
            if arc:
                used_md5 = md5
                break

        if not arc:
            for file_id in file_ids:
                arc, is_new = materialize_media(
                    ref_seq=ref_seq,
                    zf=zf,
                    account_dir=account_dir,
                    conv_username=conv_username,
                    kind="image",
                    md5="",
                    file_id=file_id,
                    media_written=media_written,
                    suggested_name="",
                    media_index=media_index,
                    checkpoint=lambda: _raise_if_job_cancelled(job, "image_decode"),
                )
                if arc:
                    used_file_id = file_id
                    break

        if not arc:
            arc, is_new = try_remote_image(
                "image",
                primary_md5 or primary_file_id,
                msg.get("imageUrl"),
            )
            if arc:
                used_md5 = primary_md5
                used_file_id = primary_file_id

        if arc:
            # Keep primary fields in sync with what actually resolved.
            try:
                if used_md5:
                    msg["imageMd5"] = used_md5
                if used_file_id:
                    msg["imageFileId"] = used_file_id
            except Exception:
                pass

            record_archived(
                ref_seq,
                {"kind": "image", "path": arc, "md5": used_md5 or primary_md5, "fileId": used_file_id or primary_file_id},
            )
            if is_new:
                with lock:
                    job.progress.media_copied += 1
        else:
            record_missing("image", primary_md5 or primary_file_id, ref_seq=ref_seq)

    if rt == "emoji" and "emoji" in media_kinds:
        ref_seq = next_ref_seq()
        md5 = str(msg.get("emojiMd5") or "").strip().lower()
        file_id = str(msg.get("emojiFileId") or "").strip()
        arc, is_new = materialize_media(
            ref_seq=ref_seq,
            zf=zf,
            account_dir=account_dir,
            conv_username=conv_username,
            kind="emoji",
            md5=md5 if _is_md5(md5) else "",
            file_id=file_id,
            media_written=media_written,
            suggested_name="",
            media_index=media_index,
            checkpoint=lambda: _raise_if_job_cancelled(job, "image_decode"),
        )
        if not arc:
            arc, is_new = try_remote_image("emoji", md5 or file_id, msg.get("emojiUrl"))
        if arc:
            record_archived(ref_seq, {"kind": "emoji", "path": arc, "md5": md5, "fileId": file_id})
            if is_new:
                with lock:
                    job.progress.media_copied += 1
        else:
            record_missing("emoji", md5 or file_id, ref_seq=ref_seq)

    if rt == "video":
        if "video_thumb" in media_kinds:
            ref_seq = next_ref_seq()
            md5 = str(msg.get("videoThumbMd5") or "").strip().lower()
            file_id = str(msg.get("videoThumbFileId") or "").strip()
            arc, is_new = materialize_media(
                ref_seq=ref_seq,
                zf=zf,
                account_dir=account_dir,
                conv_username=conv_username,
                kind="video_thumb",
                md5=md5 if _is_md5(md5) else "",
                file_id=file_id,
                media_written=media_written,
                suggested_name="",
                media_index=media_index,
                checkpoint=lambda: _raise_if_job_cancelled(job, "image_decode"),
            )
            if arc:
                record_archived(ref_seq, {"kind": "video_thumb", "path": arc, "md5": md5, "fileId": file_id})
                if is_new:
                    with lock:
                        job.progress.media_copied += 1
            else:
                record_missing("video_thumb", md5 or file_id, ref_seq=ref_seq)

        if "video" in media_kinds:
            ref_seq = next_ref_seq()
            md5 = str(msg.get("videoMd5") or "").strip().lower()
            file_id = str(msg.get("videoFileId") or "").strip()
            arc, is_new = materialize_media(
                ref_seq=ref_seq,
                zf=zf,
                account_dir=account_dir,
                conv_username=conv_username,
                kind="video",
                md5=md5 if _is_md5(md5) else "",
                file_id=file_id,
                media_written=media_written,
                suggested_name="",
                media_index=media_index,
                checkpoint=lambda: _raise_if_job_cancelled(job, "video_validation"),
            )
            if arc:
                record_archived(ref_seq, {"kind": "video", "path": arc, "md5": md5, "fileId": file_id})
                if is_new:
                    with lock:
                        job.progress.media_copied += 1
            else:
                record_missing("video", md5 or file_id, ref_seq=ref_seq)

    if rt == "voice" and "voice" in media_kinds:
        server_id = int(msg.get("serverId") or 0)
        if server_id > 0:
            ref_seq = next_ref_seq()
            try:
                arc, is_new = _materialize_voice(
                    zf=zf,
                    layout=layout,
                    conversation=conv_dir,
                    account_dir=account_dir,
                    media_db_path=media_db_path,
                    server_id=server_id,
                    media_written=media_written,
                )
            except (OSError, ValueError, sqlite3.Error) as exc:
                record_missing("voice", str(server_id), exc, ref_seq=ref_seq)
                raise
            if arc:
                record_archived(ref_seq, {"kind": "voice", "path": arc, "serverId": server_id})
                if is_new:
                    with lock:
                        job.progress.media_copied += 1
            else:
                record_missing("voice", str(server_id), ref_seq=ref_seq)

    if rt == "file" and "file" in media_kinds:
        ref_seq = next_ref_seq()
        md5 = str(msg.get("fileMd5") or "").strip().lower()
        file_id = str(msg.get("fileFileId") or "").strip()
        arc, is_new = materialize_media(
            ref_seq=ref_seq,
            zf=zf,
            account_dir=account_dir,
            conv_username=conv_username,
            kind="file",
            md5=md5 if _is_md5(md5) else "",
            file_id=file_id,
            media_written=media_written,
            suggested_name=str(msg.get("title") or "").strip(),
            media_index=media_index,
        )
        if arc:
            record_archived(
                ref_seq,
                {"kind": "file", "path": arc, "md5": md5, "fileId": file_id, "title": str(msg.get("title") or "").strip()},
            )
            if is_new:
                with lock:
                    job.progress.media_copied += 1
        else:
            record_missing("file", md5 or file_id, ref_seq=ref_seq)

    msg["offlineMedia"] = offline
    if media_refs is not None:
        msg["_mediaRefs"] = media_refs
    if str(job.options.get("outputMode") or "") == "folder":
        owners_by_path = job.options.setdefault("_folderResourceOwners", {})
        owner = str(owner_username or "").strip()
        if isinstance(owners_by_path, dict) and owner:
            for item in offline:
                path = str(item.get("path") or "").strip()
                if not path:
                    continue
                job.media_targets.setdefault(path, []).append({**origin, "kind": item["kind"]})
                links = job.options.setdefault("_folderMediaLinks", {}).setdefault(owner, {})
                for value in (item.get("md5"), item.get("fileId"), item.get("serverId")):
                    key = f"{item['kind']}:{value}"
                    if value and media_written.get(key) == path:
                        links[key] = path
                owners = owners_by_path.setdefault(path, [])
                if isinstance(owners, list) and owner not in owners:
                    owners.append(owner)


def _materialize_avatar(
    *,
    zf: zipfile.ZipFile,
    head_image_conn: Optional[sqlite3.Connection],
    username: str,
    avatar_written: dict[str, str],
) -> str:
    started_at = time.perf_counter()
    u = str(username or "").strip()
    if not u or head_image_conn is None:
        return ""

    key = f"avatar:{u}"
    if key in avatar_written:
        return avatar_written[key]

    try:
        row = head_image_conn.execute(
            "SELECT image_buffer FROM head_image WHERE username = ? ORDER BY update_time DESC LIMIT 1",
            (u,),
        ).fetchone()
    except Exception:
        row = None

    if not row or row[0] is None:
        avatar_written[key] = ""
        return ""

    data = bytes(row[0]) if isinstance(row[0], (memoryview, bytearray)) else row[0]
    if not isinstance(data, (bytes, bytearray)):
        data = bytes(data)
    if not data:
        avatar_written[key] = ""
        return ""

    mt = _detect_image_media_type(data[:32])
    ext = "dat"
    if mt == "image/png":
        ext = "png"
    elif mt == "image/jpeg":
        ext = "jpg"
    elif mt == "image/gif":
        ext = "gif"
    elif mt == "image/webp":
        ext = "webp"

    safe = _safe_name(u, max_len=50) or "avatar"
    h = uuid.uuid5(uuid.NAMESPACE_DNS, u).hex[:8]
    arc = f"media/avatars/{safe}_{h}.{ext}"
    if len(arc) > 220:
        arc = f"media/avatars/avatar_{h}.{ext}"

    try:
        zf.writestr(arc, data)
    except Exception:
        avatar_written[key] = ""
        return ""

    avatar_written[key] = arc
    _log_export_slow_step(
        "materialize_avatar",
        started_at,
        username=u,
        arc=arc,
        bytes=len(data),
    )
    return arc


def _write_media(zf, arc, *, data=None, src=None):
    try:
        if src is None:
            zf.writestr(arc, data)
        else:
            zf.write(src, arcname=arc)
    except OSError as exc:
        exc.media_output = src is None or exc.filename != str(src)
        raise


def _materialize_voice(
    *,
    zf: zipfile.ZipFile,
    layout: DirectoryLayout | None,
    conversation: str,
    account_dir: Path,
    media_db_path: Path,
    server_id: int,
    media_written: dict[str, str],
) -> tuple[str, bool]:
    started_at = time.perf_counter()
    key = f"voice:{int(server_id)}"
    existing = media_written.get(key)
    if existing:
        return existing, False

    def coerce_blob(value: Any) -> bytes:
        if value is None:
            return b""
        if isinstance(value, bytes):
            return value
        if isinstance(value, bytearray):
            return bytes(value)
        if isinstance(value, memoryview):
            return value.tobytes()
        text = str(value or "").strip()
        if not text:
            return b""
        compact = re.sub(r"\s+", "", text)
        if compact.lower().startswith("0x"):
            compact = compact[2:]
        if len(compact) >= 2 and len(compact) % 2 == 0 and re.fullmatch(r"[0-9a-fA-F]+", compact):
            try:
                return bytes.fromhex(compact)
            except Exception:
                return b""
        return text.encode("utf-8", "replace")

    data = b""
    media_paths = (
        (sorted(path for path in media_db_path.parent.glob("media_*.db") if re.fullmatch(r"media_\d+\.db", path.name)))
    )
    for current_media_path in media_paths:
        if not current_media_path.exists():
            continue
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = sqlite3.connect(f"{current_media_path.resolve().as_uri()}?mode=ro", uri=True)
            row = conn.execute(
                "SELECT voice_data FROM VoiceInfo WHERE svr_id = ? ORDER BY create_time DESC LIMIT 1",
                (int(server_id),),
            ).fetchone()
            if row:
                data = coerce_blob(row[0])
        except Exception:
            raise
        finally:
            if conn is not None:
                conn.close()
        if data:
            break


    if not data:
        return "", False

    try:
        payload, ext, _media_type = _convert_silk_to_browser_audio(data, preferred_format="mp3")
    except Exception:
        raise
    if (not payload or ext == "silk"):
        raise ValueError(f"Voice media could not be decoded for server_id={server_id}")
    if not payload:
        payload, ext = data, "silk"

    arc = media_path(layout, conversation, "voices", f"voice_{int(server_id)}.{ext}")
    _write_media(zf, arc, data=payload)
    media_written[key] = arc
    _log_export_slow_step(
        "materialize_voice",
        started_at,
        serverId=server_id,
        arc=arc,
        bytes=len(payload),
    )
    return arc, True


def _resolve_export_media_source(
    *, account_dir: Path, conv_username: str, kind: str, md5: str, file_id: str,
    media_index: Optional[MediaPathIndex], require_image: bool = False,
) -> Optional[Path]:
    """Use the same local lookup sequence for export and pending-media probes."""
    started_at = time.perf_counter()
    ident = md5 or file_id
    src: Optional[Path] = None
    emoji_resolved = (kind == "emoji") and (bool(md5))
    if emoji_resolved:
        src = _resolve_media_path_for_kind(
            account_dir, kind=kind, md5=md5, username=conv_username, allow_fallback_scan=False
        )
    resolved_via_index = False
    backfill_index = False
    known_missing = False
    if media_index is not None:
        known_missing = media_index.is_known_missing(
            kind=str(kind),
            md5=str(md5 or "").strip().lower(),
            file_id=str(file_id or "").strip(),
            username=str(conv_username or "").strip(),
        )
    allow_fallback_scan = kind != "emoji"
    if media_index is not None and kind in {"image", "video", "video_thumb", "file"}:
        allow_fallback_scan = False
    if known_missing:
        allow_fallback_scan = False
    allow_file_id_fallback = bool(file_id) and not known_missing
    if media_index is not None and kind in {"image", "video", "video_thumb", "file"}:
        allow_file_id_fallback = False
    if src is None and md5 and _is_md5(md5):
        cache_lookup_started = time.perf_counter()
        src = _try_find_decrypted_resource(account_dir, md5)
        _log_export_slow_step(
            "materialize_media_cache_lookup",
            cache_lookup_started,
            kind=kind,
            ident=ident,
            conversation=conv_username,
            hit=bool(src),
        )

    if src is None and media_index is not None:
        index_lookup_started = time.perf_counter()
        src = media_index.resolve(
            kind=str(kind),
            md5=str(md5 or "").strip().lower(),
            file_id=str(file_id or "").strip(),
            username=str(conv_username or "").strip(),
        )
        resolved_via_index = bool(src)
        _log_export_slow_step(
            "materialize_media_index_lookup",
            index_lookup_started,
            kind=kind,
            ident=ident,
            conversation=conv_username,
            hit=bool(src),
            hasMd5=bool(md5 and _is_md5(md5)),
            hasFileId=bool(file_id),
            knownMissing=bool(known_missing),
        )

    if src is None and md5 and _is_md5(md5) and not emoji_resolved:
        resolve_started = time.perf_counter()
        src = _resolve_media_path_for_kind(
            account_dir,
            kind=kind,
            md5=md5,
            username=conv_username,
            allow_fallback_scan=False,
        )
        _log_export_slow_step(
            "materialize_media_resolve_md5",
            resolve_started,
            kind=kind,
            ident=ident,
            conversation=conv_username,
            hit=bool(src),
            fallbackScan=False,
        )

    if src is None and file_id and media_index is None:
        file_id_lookup_started = time.perf_counter()
        wxid_dir = _resolve_account_wxid_dir(account_dir)
        db_storage_dir = _resolve_account_db_storage_dir(account_dir)
        for r in [wxid_dir, db_storage_dir]:
            if not r:
                continue
            hit = _fallback_search_media_by_file_id(
                str(r),
                str(file_id),
                kind=str(kind),
                username=str(conv_username or ""),
            )
            if hit:
                src = Path(hit)
                break
        _log_export_slow_step(
            "materialize_media_resolve_file_id",
            file_id_lookup_started,
            kind=kind,
            ident=ident,
            conversation=conv_username,
            hit=bool(src),
        )

    if src is None and md5 and _is_md5(md5) and allow_fallback_scan:
        fallback_md5_started = time.perf_counter()
        src = _resolve_media_path_for_kind(
            account_dir,
            kind=kind,
            md5=md5,
            username=conv_username,
            allow_fallback_scan=True,
        )
        backfill_index = bool(src)
        _log_export_slow_step(
            "materialize_media_resolve_md5_fallback",
            fallback_md5_started,
            kind=kind,
            ident=ident,
            conversation=conv_username,
            hit=bool(src),
            fallbackScan=True,
        )

    if src is None and allow_file_id_fallback:
        file_id_lookup_started = time.perf_counter()
        wxid_dir = _resolve_account_wxid_dir(account_dir)
        db_storage_dir = _resolve_account_db_storage_dir(account_dir)
        for r in [wxid_dir, db_storage_dir]:
            if not r:
                continue
            hit = _fallback_search_media_by_file_id(
                str(r),
                str(file_id),
                kind=str(kind),
                username=str(conv_username or ""),
            )
            if hit:
                src = Path(hit)
                break
        backfill_index = bool(src)
        _log_export_slow_step(
            "materialize_media_resolve_file_id",
            file_id_lookup_started,
            kind=kind,
            ident=ident,
            conversation=conv_username,
            hit=bool(src),
            fallbackScan=True,
        )

    if src is not None and media_index is not None and backfill_index and not resolved_via_index:
        media_index.remember_path(
            kind=str(kind),
            path=src,
            username=str(conv_username or "").strip(),
        )

    if require_image and src is not None and re.fullmatch(r"\d+_\d+", file_id) and conv_username:
        # 同秒本地消息编号不是全局唯一键，禁止索引兜底命中另一会话的附件目录。
        parts = [part.lower() for part in Path(src).parts]
        if "attach" in parts:
            index = parts.index("attach")
            expected = hashlib.md5(conv_username.encode("utf-8")).hexdigest()
            if index + 1 >= len(parts) or parts[index + 1] != expected:
                return None

    if not src:
        if media_index is not None:
            media_index.mark_missing(
                kind=str(kind),
                md5=str(md5 or "").strip().lower(),
                file_id=str(file_id or "").strip(),
                username=str(conv_username or "").strip(),
            )
        _log_export_slow_step(
            "materialize_media_miss",
            started_at,
            kind=kind,
            ident=ident,
            conversation=conv_username,
            fallbackScan=bool(allow_fallback_scan),
            fileIdFallback=bool(allow_file_id_fallback),
            knownMissing=bool(known_missing),
            lookupMode=("md5" if md5 else "file_id"),
        )
        return None

    return src


def _materialize_media(
    *,
    zf: zipfile.ZipFile,
    layout: DirectoryLayout | None,
    conversation: str,
    account_dir: Path,
    conv_username: str,
    kind: MediaKind,
    md5: str,
    file_id: str,
    media_written: dict[str, str],
    suggested_name: str,
    media_index: Optional[MediaPathIndex],
    require_image: bool = False,
    cache_namespace: str = "",
    checkpoint: Optional[Callable[[], None]] = None,
) -> tuple[str, bool]:
    started_at = time.perf_counter()
    ident = md5 or file_id
    if not ident:
        return "", False
    if require_image:
        # local_id 与时间戳可能跨会话重复；缩略图缓存和文件名都按会话隔离。
        ident = "thumb_" + hashlib.sha256(f"{cache_namespace}\0{ident}".encode("utf-8")).hexdigest()[:32]

    key = f"{kind}:{ident}"
    if key in media_written:
        return media_written.get(key) or "", False

    src = _resolve_export_media_source(
        account_dir=account_dir, conv_username=conv_username, kind=kind,
        md5=md5, file_id=file_id, media_index=media_index, require_image=require_image,
    )
    if src is None:
        media_written[key] = ""
        return "", False

    if not src.exists() or (not src.is_file()):
        return "", False

    with open(src, "rb") as f:
        head = f.read(64)

    head_mt = _detect_image_media_type(head[:32])
    looks_like_mp4 = len(head) >= 8 and head[4:8] == b"ftyp"
    is_wechat_dat = head[:6] in {b"\x07\x08V1\x08\x07", b"\x07\x08V2\x08\x07"}

    ext = src.suffix.lstrip(".").lower()
    if kind == "file" and (not ext or ext == "dat"):
        title_ext = Path(str(suggested_name or "")).suffix.lstrip(".").lower()
        if title_ext:
            ext = title_ext
    if not ext:
        if head_mt.startswith("image/"):
            ext = head_mt.split("/", 1)[-1]
        elif looks_like_mp4:
            ext = "mp4"
        else:
            ext = "dat"

    if ext == "jpeg":
        ext = "jpg"

    folder = "misc"
    if kind == "image":
        folder = "images"
    elif kind == "emoji":
        folder = "emojis"
    elif kind == "video":
        folder = "videos"
    elif kind == "video_thumb":
        folder = "video_thumbs"
    elif kind == "file":
        folder = "files"

    nice = _safe_name(suggested_name, max_len=60)
    if nice and kind == "file":
        arc_name = f"{nice}_{ident}.{ext}" if ext else f"{nice}_{ident}"
    else:
        arc_name = f"{ident}.{ext}" if ext else ident
    if len(arc_name) > 160:
        arc_name = arc_name[:160]

    arc = media_path(layout, conversation, folder, arc_name)
    should_stream_copy = False
    if kind == "file":
        # Favorites store V1/V2 encrypted files under extensionless opaque names.
        should_stream_copy = not is_wechat_dat
    elif kind in {"image", "emoji", "video_thumb"}:
        should_stream_copy = (
            (ext == "jpg" and head_mt == "image/jpeg")
            or (ext == "png" and head_mt == "image/png")
            or (ext == "gif" and head_mt == "image/gif")
            or (ext == "webp" and head_mt == "image/webp")
        )
    elif kind == "video":
        should_stream_copy = ext == "mp4" and looks_like_mp4

    if should_stream_copy:
        if (kind in {"image", "emoji", "video_thumb", "video"}):
            data, _ = _read_and_maybe_decrypt_media(src, account_dir=account_dir, media_kind=kind, checkpoint=checkpoint, expected_md5=md5)
            _write_media(zf, arc, data=data)
        else:
            _write_media(zf, arc, src=src)
    else:
        data, mt = _read_and_maybe_decrypt_media(src, account_dir=account_dir, media_kind=kind, checkpoint=checkpoint, expected_md5=md5)

        mt = str(mt or "").strip()
        if require_image and _detect_image_media_type(data[:32]) not in {"image/png", "image/jpeg", "image/gif", "image/webp"}:
            return "", False
        if mt == "image/png":
            ext2 = "png"
        elif mt == "image/jpeg":
            ext2 = "jpg"
        elif mt == "image/gif":
            ext2 = "gif"
        elif mt == "image/webp":
            ext2 = "webp"
        elif mt == "video/mp4":
            ext2 = "mp4"
        elif kind == "file" and ext:
            ext2 = ext
        else:
            ext2 = "dat" if mt == "application/octet-stream" else (ext or "dat")

        if ext2 != ext:
            if nice and kind == "file":
                arc_name = f"{nice}_{ident}.{ext2}" if ext2 else f"{nice}_{ident}"
            else:
                arc_name = f"{ident}.{ext2}" if ext2 else ident
            if len(arc_name) > 160:
                arc_name = arc_name[:160]
            arc = media_path(layout, conversation, folder, arc_name)

        _write_media(zf, arc, data=data)

    media_written[key] = arc
    src_size = int(src.stat().st_size)
    _log_export_slow_step(
        "materialize_media",
        started_at,
        kind=kind,
        ident=ident,
        conversation=conv_username,
        src=str(src),
        arc=arc,
        bytes=src_size,
        streamed=bool(should_stream_copy or (kind not in {"image", "emoji", "video", "video_thumb"})),
    )
    return arc, True


CHAT_EXPORT_MANAGER = ChatExportManager()


def export_prepared_chat_archive(
    *,
    account_dir: Optional[Path] = None,
    account: Optional[str] = None,
    source: Literal["decrypted"],
    output_dir: Path,
    file_name: str,
    title: str,
    export_format: ExportFormat,
    conversations: list[dict[str, Any]],
    include_media: bool,
    media_kinds: list[MediaKind],
    message_types: list[str],
    encrypt: bool = False,
    content_key: bytearray | None = None,
) -> ExportJob:
    """Export pre-parsed messages through the standard chat archive pipeline."""
    resolved_account_dir = Path(account_dir) if account_dir is not None else _resolve_account_dir(account)
    return CHAT_EXPORT_MANAGER.run_prepared_archive(
        account_dir=resolved_account_dir,
        source=source,
        output_dir=Path(output_dir),
        file_name=file_name,
        title=title,
        export_format=export_format,
        conversations=conversations,
        include_media=include_media,
        media_kinds=media_kinds,
        message_types=message_types,
        encrypt=encrypt,
        content_key=content_key,
    )
