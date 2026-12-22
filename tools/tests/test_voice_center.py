"""Backend tests for Batch 7 Item 27: Voice Center, Voice Search, and Multi-Format Batch Export."""
from __future__ import annotations

from contextlib import closing
import hashlib
import io
import json
import sqlite3
import struct
import threading
import wave
import zipfile
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient
import pytest

from tools.seed_ui_search import A, B, EPOCH, OTHER, PEER, SECOND, anchor, seed, table
from wechat_decrypt_tool import attachment_service, media_helpers
from wechat_decrypt_tool.ai import service
from wechat_decrypt_tool.ai.storage import AIStore
from wechat_decrypt_tool.api import app
from wechat_decrypt_tool.chat_search_index import _build_worker, get_chat_search_index_status
from wechat_decrypt_tool.credential_vault import get_credential_vault
from wechat_decrypt_tool.voice_transcription import VoiceTranscriptionService


# 64-bit server IDs exceeding JS Number.MAX_SAFE_INTEGER (2^53 - 1)
VOICE_SID_1 = 9007199254741001
VOICE_SID_2 = 9007199254741002
VOICE_SID_3 = 9007199254741003
VOICE_SID_4 = 9007199254741004
VOICE_SID_5 = 9007199254741005
VOICE_SID_B = 9007199254742001


def _make_wav_bytes(duration_ms: int = 200, sample_rate: int = 8000) -> bytes:
    buf = io.BytesIO()
    nframes = max(1, int(sample_rate * duration_ms / 1000))
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(struct.pack("<" + "h" * nframes, *([0] * nframes)))
    return buf.getvalue()


def _encode_varint(value: int) -> bytes:
    out = bytearray()
    v = int(value)
    while True:
        byte = v & 0x7F
        v >>= 7
        if v:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            break
    return bytes(out)


def _encode_native_voice_packed_info(text: str, status: int = 2) -> bytes:
    """Build WeChat packed_info_data protobuf payload: field 5 -> { field 1: status=2, field 2: utf8 }."""
    text_bytes = text.encode("utf-8")
    nested = b"\x08" + _encode_varint(status) + b"\x12" + _encode_varint(len(text_bytes)) + text_bytes
    return b"\x2a" + _encode_varint(len(nested)) + nested


def _insert_voice_messages(root: Path) -> dict[str, Path]:
    wav_1 = _make_wav_bytes(300)
    wav_2 = _make_wav_bytes(400)
    wav_3 = _make_wav_bytes(500)
    wav_4 = _make_wav_bytes(250)
    wav_b = _make_wav_bytes(300)

    dir_a = root / "databases" / A
    dir_b = root / "databases" / B

    # Insert 5 voice messages across 2 sessions (PEER and OTHER) in Account A
    with closing(sqlite3.connect(dir_a / "message_0.db")) as db, db:
        rows_a = [
            # PEER: 3 voices (local ASR only, both local+native, native only)
            (PEER, 201, VOICE_SID_1, EPOCH + 101, 3000, None),
            (PEER, 202, VOICE_SID_2, EPOCH + 102, 12000, _encode_native_voice_packed_info("明早九点复盘原生文本")),
            (PEER, 203, VOICE_SID_3, EPOCH + 103, 25000, _encode_native_voice_packed_info("合同盖章扫描件已发")),
            # OTHER: 2 voices (untranscribed with audio, untranscribed missing audio)
            (OTHER, 204, VOICE_SID_4, EPOCH + 104, 8000, None),
            (OTHER, 205, VOICE_SID_5, EPOCH + 105, 45000, None),
        ]
        for user, lid, sid, ts, length_ms, packed in rows_a:
            sender_id = 2 if user == PEER else 3
            xml = f'<msg><voicemsg voicelength="{length_ms}" length="1024" voiceformat="4" /></msg>'
            db.execute(
                f"INSERT INTO {table(user)} VALUES (?,?,?,?,?,0,?,?,NULL,?)",
                (lid, sid, 34, ts, lid, sender_id, xml, packed),
            )

    with closing(sqlite3.connect(dir_a / "media_0.db")) as mdb, mdb:
        mdb.execute("CREATE TABLE VoiceInfo (svr_id INTEGER, voice_data BLOB, create_time INTEGER)")
        # Intentionally omit VOICE_SID_5 to test missing-audio failure isolation
        mdb.executemany(
            "INSERT INTO VoiceInfo VALUES (?, ?, ?)",
            [
                (VOICE_SID_1, wav_1, EPOCH + 101),
                (VOICE_SID_2, wav_2, EPOCH + 102),
                (VOICE_SID_3, wav_3, EPOCH + 103),
                (VOICE_SID_4, wav_4, EPOCH + 104),
            ],
        )

    # Local ASR cache for Account A (2 locally transcribed voices using 2 different models)
    cache_a = dir_a / "_cache" / "voice_transcripts.sqlite3"
    cache_a.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(cache_a)) as cdb, cdb:
        VoiceTranscriptionService._ensure_cache_schema(cdb)
        cdb.executemany(
            "INSERT INTO transcript (server_id, source_hash, model, language, text, detected_language, duration, updated_at, text_version) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    VOICE_SID_1,
                    hashlib.sha256(wav_1).hexdigest(),
                    "zipformer-small-ctc-int8@rev1:zipformer:v1",
                    "zh",
                    "季度预算审批已经通过，可以安排付款",
                    "zh",
                    3.2,
                    float(EPOCH + 201),
                    1,
                ),
                (
                    VOICE_SID_2,
                    hashlib.sha256(wav_2).hexdigest(),
                    "turbo",
                    "zh",
                    "明早九点项目复盘会议，请准备预算表",
                    "zh",
                    12.1,
                    float(EPOCH + 202),
                    1,
                ),
            ],
        )

    # Account B voice & local ASR cache for strict account isolation testing
    with closing(sqlite3.connect(dir_b / "message_0.db")) as db, db:
        xml_b = '<msg><voicemsg voicelength="6000" length="512" voiceformat="4" /></msg>'
        db.execute(
            f"INSERT INTO {table(SECOND)} VALUES (?,?,?,?,?,0,2,?,NULL,NULL)",
            (301, VOICE_SID_B, 34, EPOCH + 110, 301, xml_b),
        )
    with closing(sqlite3.connect(dir_b / "media_0.db")) as mdb, mdb:
        mdb.execute("CREATE TABLE VoiceInfo (svr_id INTEGER, voice_data BLOB, create_time INTEGER)")
        mdb.execute("INSERT INTO VoiceInfo VALUES (?, ?, ?)", (VOICE_SID_B, wav_b, EPOCH + 110))
    cache_b = dir_b / "_cache" / "voice_transcripts.sqlite3"
    cache_b.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(cache_b)) as cdb, cdb:
        VoiceTranscriptionService._ensure_cache_schema(cdb)
        cdb.execute(
            "INSERT INTO transcript (server_id, source_hash, model, language, text, detected_language, duration, updated_at, text_version) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                VOICE_SID_B,
                hashlib.sha256(wav_b).hexdigest(),
                "turbo",
                "zh",
                "账号B专属机密预算语音",
                "zh",
                6.0,
                float(EPOCH + 210),
                1,
            ),
        )

    # Rebuild search indexes so the 5+1 voice messages are indexed cleanly
    for path in (dir_a, dir_b):
        _build_worker(path, rebuild=True)
        assert get_chat_search_index_status(path)["index"]["ready"] is True

    return {"dir_a": dir_a, "dir_b": dir_b}


@pytest.fixture
def voice_env(tmp_path, monkeypatch):
    root = tmp_path / "output"
    monkeypatch.setenv("WECHAT_TOOL_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("WECHAT_TOOL_OUTPUT_DIR", str(root))
    seed(root)
    dirs = _insert_voice_messages(root)
    store = AIStore(root / "ai")
    monkeypatch.setattr(service, "_service", service.AIService(store=store))
    client = TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 8080))
    yield SimpleNamespace(client=client, root=root, store=store, **dirs)
    client.close()


def test_cross_session_voice_browsing_filters_provenance_and_readonly_source(voice_env):
    client = voice_env.client
    msg_db = voice_env.dir_a / "message_0.db"
    media_db = voice_env.dir_a / "media_0.db"
    before_hashes = (hashlib.sha256(msg_db.read_bytes()).hexdigest(), hashlib.sha256(media_db.read_bytes()).hexdigest())

    # Default kind=all must remain file/image/video only (no voice leakage)
    all_att = client.get("/api/attachments", params={"account": A, "kind": "all"}).json()
    assert all(item["kind"] != "voice" for item in all_att["items"])

    # Voice filters endpoint returns both sessions that have voice messages
    flt = client.get("/api/attachments/filters", params={"account": A, "kind": "voice"})
    assert flt.status_code == 200, flt.text
    assert {c["value"] for c in flt.json()["conversations"]} == {PEER, OTHER}

    # Browse all 5 voices across 2 sessions
    resp = client.get("/api/attachments", params={"account": A, "kind": "voice"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "success"
    assert len(body["items"]) == 5
    assert body["coverage"]["total_voices"] == 5
    assert body["coverage"]["local_transcribed"] == 2
    assert body["coverage"]["native_transcribed"] == 2
    assert body["coverage"]["untranscribed"] == 2

    by_anchor = {item["id"]: item for item in body["items"]}
    # Verify exact 64-bit stringified server_id and provenance labeling
    v1 = by_anchor[anchor(PEER, 201)]
    assert v1["voice"]["server_id"] == str(VOICE_SID_1)
    assert v1["voice"]["duration_seconds"] == 3
    assert v1["voice"]["transcript_source"] == "local_asr"
    assert v1["voice"]["has_local_transcript"] is True
    assert v1["voice"]["has_native_transcript"] is False
    assert v1["voice"]["local_transcript"]["model"] == "zipformer-small-ctc-int8"
    assert v1["voice"]["local_transcript"]["model_label"] == "Zipformer CTC"

    v2 = by_anchor[anchor(PEER, 202)]
    assert v2["voice"]["transcript_source"] == "both"
    assert v2["voice"]["has_local_transcript"] is True
    assert v2["voice"]["has_native_transcript"] is True
    assert v2["voice"]["local_transcript"]["model"] == "turbo"
    assert v2["voice"]["local_transcript"]["model_label"] == "Turbo"
    assert "明早九点复盘原生文本" in v2["voice"]["native_transcript"]["text"]

    v3 = by_anchor[anchor(PEER, 203)]
    assert v3["voice"]["transcript_source"] == "wechat_native"
    assert v3["voice"]["has_local_transcript"] is False
    assert v3["voice"]["has_native_transcript"] is True
    assert v3["voice"]["transcript_model"] == "wechat-native"
    assert "合同盖章" in v3["voice"]["native_transcript"]["text"]

    v4 = by_anchor[anchor(OTHER, 204)]
    assert v4["voice"]["transcript_source"] == "none"
    assert v4["voice"]["has_local_transcript"] is False
    assert v4["voice"]["has_native_transcript"] is False

    # Filter by session
    peer_only = client.get("/api/attachments", params={"account": A, "kind": "voice", "username": PEER}).json()
    assert len(peer_only["items"]) == 3
    assert all(item["username"] == PEER for item in peer_only["items"])

    # Filter by date range
    date_filtered = client.get(
        "/api/attachments",
        params={"account": A, "kind": "voice", "start_time": EPOCH + 102, "end_time": EPOCH + 104},
    ).json()
    assert {item["id"] for item in date_filtered["items"]} == {anchor(PEER, 202), anchor(PEER, 203), anchor(OTHER, 204)}

    # Filter by duration (10..30s -> 12s and 25s only)
    dur_filtered = client.get(
        "/api/attachments",
        params={"account": A, "kind": "voice", "min_duration": 10, "max_duration": 30},
    ).json()
    assert {item["id"] for item in dur_filtered["items"]} == {anchor(PEER, 202), anchor(PEER, 203)}

    # Filter by local ASR transcription presence
    local_only = client.get(
        "/api/attachments",
        params={"account": A, "kind": "voice", "has_local_transcript": True},
    ).json()
    assert {item["id"] for item in local_only["items"]} == {anchor(PEER, 201), anchor(PEER, 202)}

    no_local = client.get(
        "/api/attachments",
        params={"account": A, "kind": "voice", "has_local_transcript": False},
    ).json()
    assert {item["id"] for item in no_local["items"]} == {anchor(PEER, 203), anchor(OTHER, 204), anchor(OTHER, 205)}

    # Keyword filter in voice center hits both local ASR and WeChat native transcripts
    q_local = client.get("/api/attachments", params={"account": A, "kind": "voice", "q": "季度预算"}).json()
    assert [item["id"] for item in q_local["items"]] == [anchor(PEER, 201)]
    q_native = client.get("/api/attachments", params={"account": A, "kind": "voice", "q": "合同盖章"}).json()
    assert [item["id"] for item in q_native["items"]] == [anchor(PEER, 203)]

    # Entry boundary validation
    assert client.get("/api/attachments", params={"account": A, "kind": "voice", "min_duration": 20, "max_duration": 10}).status_code == 422
    assert client.get("/api/attachments", params={"account": A, "kind": "file", "min_duration": 5}).status_code == 422
    assert client.get("/api/attachments", params={"account": A, "kind": "file", "has_local_transcript": True}).status_code == 422

    # Source DBs strictly untouched
    after_hashes = (hashlib.sha256(msg_db.read_bytes()).hexdigest(), hashlib.sha256(media_db.read_bytes()).hexdigest())
    assert before_hashes == after_hashes


def test_unified_search_voice_source_exact_anchor_and_isolation(voice_env):
    client = voice_env.client

    # Default search source='chat' is unaffected
    chat_res = client.get("/api/search", params={"account": A, "q": "季度预算"}).json()
    assert chat_res["source"] == "chat"
    assert chat_res["items"] == []

    # Optional source='voice' searches completed local ASR caches across models
    res = client.get("/api/search", params={"account": A, "q": "预算", "source": "voice"})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["status"] == "ready"
    assert body["source"] == "voice"
    assert body["coverage"]["available"] == 5
    assert body["coverage"]["searched"] == 2
    assert body["coverage"]["counts"] == {"local_asr": 2, "no_text": 0, "not_transcribed": 3}
    assert [item["id"] for item in body["items"]] == [anchor(PEER, 202), anchor(PEER, 201)]

    hit = body["items"][1]
    assert hit["anchor"] == anchor(PEER, 201)
    assert hit["server_id"] == str(VOICE_SID_1)
    assert hit["matched_fields"] == ["voice_transcript"]
    assert hit["transcript_source"] == "local_asr"
    assert hit["transcript_model"] == "zipformer-small-ctc-int8"
    assert hit["transcript_model_label"] == "Zipformer CTC"
    assert hit["conversation_name"] == "林舟"
    assert "季度预算" in hit["snippet"]

    # Exact anchor jumps straight to the original voice message bubble
    around = client.get(
        "/api/chat/messages/around",
        params={"account": A, "username": hit["username"], "anchor_id": hit["anchor"], "before": 1, "after": 1},
    )
    assert around.status_code == 200, around.text
    around_body = around.json()
    bubble = around_body["messages"][around_body["anchorIndex"]]
    assert bubble["id"] == hit["anchor"]
    assert bubble["renderType"] == "voice"
    assert bubble["serverIdStr"] == str(VOICE_SID_1)

    # Native-only voice transcript is NOT mixed into local ASR voice search group
    native_only = client.get("/api/search", params={"account": A, "q": "合同盖章", "source": "voice"}).json()
    assert native_only["items"] == []

    # Account isolation: Account A cannot see Account B's voice cache and vice versa
    assert client.get("/api/search", params={"account": A, "q": "专属机密", "source": "voice"}).json()["items"] == []
    b_res = client.get("/api/search", params={"account": B, "q": "专属机密", "source": "voice"}).json()
    assert [item["id"] for item in b_res["items"]] == [anchor(SECOND, 301)]

    # Pagination works cleanly
    p1 = client.get("/api/search", params={"account": A, "q": "预算", "source": "voice", "limit": 1, "offset": 0}).json()
    assert len(p1["items"]) == 1 and p1["has_more"] is True and p1["next_offset"] == 1
    p2 = client.get("/api/search", params={"account": A, "q": "预算", "source": "voice", "limit": 1, "offset": 1}).json()
    assert len(p2["items"]) == 1 and p2["has_more"] is False and p2["items"][0]["id"] != p1["items"][0]["id"]

    # Boundary validation
    assert client.get("/api/search", params={"account": A, "q": "预算", "source": "voice", "images_only": True}).status_code == 422


def test_voice_audio_playback_endpoint_and_strict_format_errors(voice_env, monkeypatch):
    client = voice_env.client

    # Valid inline playback
    audio = client.get(
        "/api/attachments/voice/audio",
        params={"account": A, "username": PEER, "anchor": anchor(PEER, 201), "format": "wav"},
    )
    assert audio.status_code == 200, audio.text
    assert audio.content.startswith(b"RIFF")
    assert audio.headers["cache-control"] == "no-store"
    assert audio.headers["x-content-type-options"] == "nosniff"
    assert "inline;" in audio.headers["content-disposition"]

    # Missing audio blob returns explicit 404
    missing = client.get(
        "/api/attachments/voice/audio",
        params={"account": A, "username": OTHER, "anchor": anchor(OTHER, 205), "format": "wav"},
    )
    assert missing.status_code == 404

    # Non-voice message anchor returns 422
    non_voice = client.get(
        "/api/attachments/voice/audio",
        params={"account": A, "username": PEER, "anchor": anchor(PEER, 102), "format": "wav"},
    )
    assert non_voice.status_code == 422

    # MP3 requested without ffmpeg returns explicit 503 (never silent WAV bytes as .mp3)
    monkeypatch.setattr(media_helpers, "_convert_wav_to_mp3", lambda wav: b"")
    no_ffmpeg = client.get(
        "/api/attachments/voice/audio",
        params={"account": A, "username": PEER, "anchor": anchor(PEER, 201), "format": "mp3"},
    )
    assert no_ffmpeg.status_code == 503


def test_batch_audio_export_wav_mp3_partial_failure_isolation_and_account_isolation(voice_env, monkeypatch):
    client = voice_env.client
    snapshot = client.get("/api/attachments", params={"account": A, "kind": "voice"}).json()["snapshotGeneration"]

    # Export 5 items where item #2 (VOICE_SID_5) is missing audio -> fails without blocking the other 4
    items_payload = [
        {"username": PEER, "anchor": anchor(PEER, 201)},   # local ASR only
        {"username": OTHER, "anchor": anchor(OTHER, 205)}, # missing audio -> failure
        {"username": PEER, "anchor": anchor(PEER, 202)},   # local ASR + WeChat native
        {"username": PEER, "anchor": anchor(PEER, 203)},   # WeChat native only
        {"username": OTHER, "anchor": anchor(OTHER, 204)}, # untranscribed
    ]
    res = client.post(
        "/api/attachments/voice/export",
        params={"account": A},
        json={"format": "wav", "include_transcript": True, "items": items_payload, "snapshot_generation": snapshot},
    )
    assert res.status_code == 200, res.text
    report = res.json()
    assert report["status"] == "partial"
    assert report["exported"] == 4
    assert report["failed"] == 1
    assert report["aborted"] == 0
    assert report["transcripts_exported"] == 3
    assert report["items"][1]["status"] == "failed"
    assert "未找到" in report["items"][1]["error"]
    assert [it["status"] for it in report["items"]] == ["exported", "failed", "exported", "exported", "exported"]

    # Download ZIP and verify real .wav + .txt contents and explicit provenance
    dl = client.get(f"/api/attachments/voice/export/{report['export_id']}/download", params={"account": A})
    assert dl.status_code == 200, dl.text
    assert dl.headers["cache-control"] == "no-store"
    with zipfile.ZipFile(io.BytesIO(dl.content), "r") as zf:
        names = set(zf.namelist())
        assert "manifest.json" in names
        wav_names = [n for n in names if n.endswith(".wav")]
        txt_names = [n for n in names if n.endswith(".txt")]
        assert len(wav_names) == 4
        assert len(txt_names) == 3
        for wn in wav_names:
            assert zf.read(wn).startswith(b"RIFF")

        txt_v1 = zf.read(report["items"][0]["transcript_file"]).decode("utf-8")
        assert "本地 ASR（Zipformer CTC）" in txt_v1
        assert "季度预算审批已经通过" in txt_v1

        txt_v2 = zf.read(report["items"][2]["transcript_file"]).decode("utf-8")
        assert "本地 ASR（Turbo） + 微信原生转写" in txt_v2
        assert "明早九点项目复盘会议" in txt_v2
        assert "明早九点复盘原生文本" in txt_v2

        txt_v3 = zf.read(report["items"][3]["transcript_file"]).decode("utf-8")
        assert "微信原生转写" in txt_v3
        assert "合同盖章扫描件已发" in txt_v3

        assert report["items"][4]["transcript_file"] is None

    # Account isolation: Account B cannot download or append to Account A's export
    assert client.get(f"/api/attachments/voice/export/{report['export_id']}/download", params={"account": B}).status_code == 404
    assert client.post(
        "/api/attachments/voice/export",
        params={"account": B},
        json={"format": "wav", "include_transcript": True, "items": [{"username": SECOND, "anchor": anchor(SECOND, 301)}], "export_id": report["export_id"]},
    ).status_code == 404
    assert client.get("/api/attachments/voice/export/bad-id/download", params={"account": A}).status_code == 422

    # Snapshot drift rejection (HTTP 409) on fresh request AND unconditionally on continuation export_id even without snapshot_generation
    assert client.post(
        "/api/attachments/voice/export",
        params={"account": A},
        json={"format": "wav", "include_transcript": True, "items": [items_payload[0]], "snapshot_generation": "stale-gen"},
    ).status_code == 409
    with monkeypatch.context() as snap_patch:
        snap_patch.setattr(attachment_service, "snapshot_generation", lambda _dir: "second-generation")
        cont_drift = client.post(
            "/api/attachments/voice/export",
            params={"account": A},
            json={"format": "wav", "include_transcript": True, "items": [items_payload[2]], "export_id": report["export_id"]},
        )
        assert cont_drift.status_code == 409, cont_drift.text

    # MP3 batch export with valid encoder produces .mp3 + .txt and scrubs manifest.json + .txt under privacy_mode=True
    fake_mp3 = b"ID3\x03\x00\x00\x00\x00\x00\x00fake-mp3-frame"
    monkeypatch.setattr(media_helpers, "_convert_wav_to_mp3", lambda wav: fake_mp3)
    mp3_res = client.post(
        "/api/attachments/voice/export",
        params={"account": A},
        json={"format": "mp3", "include_transcript": True, "items": [items_payload[0]], "privacy_mode": True},
    )
    assert mp3_res.status_code == 200, mp3_res.text
    mp3_report = mp3_res.json()
    assert mp3_report["status"] == "completed"
    mp3_dl = client.get(f"/api/attachments/voice/export/{mp3_report['export_id']}/download", params={"account": A})
    assert mp3_dl.status_code == 200
    with zipfile.ZipFile(io.BytesIO(mp3_dl.content), "r") as zf:
        audio_name = mp3_report["items"][0]["audio_file"]
        txt_name = mp3_report["items"][0]["transcript_file"]
        assert audio_name.endswith(".mp3")
        assert "林舟" not in audio_name
        assert zf.read(audio_name) == fake_mp3
        txt_body = zf.read(txt_name).decode("utf-8")
        assert "已脱敏（隐私模式）" in txt_body
        assert "林舟" not in txt_body
        assert PEER not in txt_body
        assert A not in txt_body
        manifest_raw = zf.read("manifest.json").decode("utf-8")
        assert A not in manifest_raw
        assert PEER not in manifest_raw
        assert "林舟" not in manifest_raw
        manifest_obj = json.loads(manifest_raw)
        assert manifest_obj["privacy_mode"] is True
        assert manifest_obj["account"] == "redacted"
        assert manifest_obj["items"][0]["username"] == "redacted"
        assert manifest_obj["items"][0]["anchor"] == "redacted"


def test_batch_export_cancel_and_app_lock_423_immediately_abort_unstarted(voice_env, monkeypatch):
    from wechat_decrypt_tool.routers.attachments import AttachmentSource
    from wechat_decrypt_tool import voice_transcription

    client = voice_env.client
    sources = [
        AttachmentSource(username=PEER, anchor=anchor(PEER, 201)),
        AttachmentSource(username=PEER, anchor=anchor(PEER, 202)),
        AttachmentSource(username=PEER, anchor=anchor(PEER, 203)),
    ]

    # 1) Cooperative cancellation mid-item (before decode) aborts before transcoding & skips items 2..3
    cancel_flag = threading.Event()
    loaded_sids: list[int] = []
    real_load = voice_transcription.load_voice_data_strict
    real_decode = voice_transcription.decode_voice_audio_for_export

    def track_and_cancel_mid_load(account_dir, server_id):
        loaded_sids.append(server_id)
        data = real_load(account_dir, server_id)
        cancel_flag.set()
        return data

    monkeypatch.setattr(voice_transcription, "load_voice_data_strict", track_and_cancel_mid_load)
    cancelled_mid = attachment_service.export_voice_batch(
        A,
        items=sources,
        fmt="wav",
        include_transcript=True,
        is_cancelled=cancel_flag.is_set,
    )
    assert loaded_sids == [VOICE_SID_1]
    assert cancelled_mid["status"] == "aborted"
    assert cancelled_mid["exported"] == 0
    assert cancelled_mid["aborted"] == 3
    assert [it["status"] for it in cancelled_mid["items"]] == ["aborted", "aborted", "aborted"]

    # 1b) Cooperative cancellation after item 1 decodes keeps item 1 and immediately aborts unstarted items 2..3
    cancel_flag.clear()
    loaded_sids.clear()

    def track_load(account_dir, server_id):
        loaded_sids.append(server_id)
        return real_load(account_dir, server_id)

    def decode_then_cancel(raw_data, *, target_format):
        out = real_decode(raw_data, target_format=target_format)
        cancel_flag.set()
        return out

    monkeypatch.setattr(voice_transcription, "load_voice_data_strict", track_load)
    monkeypatch.setattr(voice_transcription, "decode_voice_audio_for_export", decode_then_cancel)
    cancelled_after_first = attachment_service.export_voice_batch(
        A,
        items=sources,
        fmt="wav",
        include_transcript=True,
        is_cancelled=cancel_flag.is_set,
    )
    assert loaded_sids == [VOICE_SID_1]
    assert cancelled_after_first["status"] == "aborted"
    assert cancelled_after_first["exported"] == 1
    assert cancelled_after_first["aborted"] == 2
    assert [it["status"] for it in cancelled_after_first["items"]] == ["exported", "aborted", "aborted"]
    monkeypatch.setattr(voice_transcription, "decode_voice_audio_for_export", real_decode)

    # 2) Mid-batch app lock (HTTP 423) aborts unstarted items and cleans up staging bundle
    vault = get_credential_vault()
    monkeypatch.setattr(voice_transcription, "load_voice_data_strict", real_load)
    lock_sids: list[int] = []

    def load_then_lock(account_dir, server_id):
        lock_sids.append(server_id)
        data = real_load(account_dir, server_id)
        # Simulate app lock epoch advancing while item 1 finishes
        vault._request_epoch += 1
        return data

    monkeypatch.setattr(voice_transcription, "load_voice_data_strict", load_then_lock)
    locked_res = client.post(
        "/api/attachments/voice/export",
        params={"account": A},
        json={"format": "wav", "include_transcript": True, "items": [s.model_dump() for s in sources]},
    )
    assert locked_res.status_code == 423, locked_res.text
    assert lock_sids == [VOICE_SID_1]

    # 3) Locked app rejects all voice center & voice search endpoints with HTTP 423 at middleware boundary
    monkeypatch.setattr(vault, "authorize_request", lambda: (vault._request_epoch, "APP_LOCK_LOCKED"))
    assert client.get("/api/attachments", params={"account": A, "kind": "voice"}).status_code == 423
    assert client.get("/api/search", params={"account": A, "q": "预算", "source": "voice"}).status_code == 423
    assert client.get("/api/attachments/voice/audio", params={"account": A, "username": PEER, "anchor": anchor(PEER, 201)}).status_code == 423
    assert client.post(
        "/api/attachments/voice/export",
        params={"account": A},
        json={"format": "wav", "items": [{"username": PEER, "anchor": anchor(PEER, 201)}]},
    ).status_code == 423


def test_corrupt_voice_cache_and_media_db_fail_explicitly(voice_env):
    client = voice_env.client

    # Corrupt local ASR cache row (negative duration) -> explicit 500, never silently empty
    cache_a = voice_env.dir_a / "_cache" / "voice_transcripts.sqlite3"
    with closing(sqlite3.connect(cache_a)) as cdb, cdb:
        cdb.execute("UPDATE transcript SET duration = -1 WHERE server_id = ?", (VOICE_SID_1,))
    assert client.get("/api/attachments", params={"account": A, "kind": "voice"}).status_code == 500
    assert client.get("/api/search", params={"account": A, "q": "预算", "source": "voice"}).status_code == 500

    # Completely corrupt SQLite header -> explicit 500
    cache_a.write_bytes(b"corrupt-sqlite")
    assert client.get("/api/attachments", params={"account": A, "kind": "voice"}).status_code == 500
    assert client.get("/api/search", params={"account": A, "q": "预算", "source": "voice"}).status_code == 500

    # Remove corrupt cache, corrupt media_0.db -> explicit playback 500 and explicit batch error
    cache_a.unlink()
    (voice_env.dir_a / "media_0.db").write_bytes(b"not-a-sqlite-db")
    audio_resp = client.get(
        "/api/attachments/voice/audio",
        params={"account": A, "username": PEER, "anchor": anchor(PEER, 201)},
    )
    assert audio_resp.status_code == 500
    batch_resp = client.post(
        "/api/attachments/voice/export",
        params={"account": A},
        json={"format": "wav", "include_transcript": False, "items": [{"username": PEER, "anchor": anchor(PEER, 201)}]},
    )
    assert batch_resp.status_code == 200
    assert batch_resp.json()["items"][0]["status"] == "failed"
    assert "media_0.db" in batch_resp.json()["items"][0]["error"]
