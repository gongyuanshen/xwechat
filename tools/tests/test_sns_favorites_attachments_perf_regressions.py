from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import xml.etree.ElementTree as ET
from contextlib import closing
from datetime import datetime
from pathlib import Path

import pytest

from wechat_decrypt_tool import attachment_service, runtime_caches
from wechat_decrypt_tool.chat_search_index import _create_message_meta_indexes, _init_index_db
from wechat_decrypt_tool.routers import favorites as favorites_router
from wechat_decrypt_tool.routers import sns as sns_router


SRC_DIR = str(Path(__file__).resolve().parents[2] / "src")


def _check_cold_import_excludes(target_module: str, forbidden_modules: list[str]) -> dict[str, bool]:
    script = (
        "import json, sys\n"
        f"sys.path.insert(0, {SRC_DIR!r})\n"
        f"__import__({target_module!r})\n"
        f"print(json.dumps({{m: (m in sys.modules) for m in {forbidden_modules!r}}}))\n"
    )
    out = subprocess.check_output([sys.executable, "-c", script], text=True)
    return json.loads(out.strip().splitlines()[-1])


def test_router_cold_imports_avoid_heavy_optional_dependencies():
    att = _check_cold_import_excludes(
        "wechat_decrypt_tool.routers.attachments",
        ["wechat_decrypt_tool.routers.ai", "numpy"],
    )
    assert att == {"wechat_decrypt_tool.routers.ai": False, "numpy": False}

    fav = _check_cold_import_excludes(
        "wechat_decrypt_tool.routers.favorites",
        [
            "wechat_decrypt_tool.routers.chat_media",
            "wechat_decrypt_tool.routers.general",
            "wechat_decrypt_tool.voice_transcription",
            "wechat_decrypt_tool.chat_export_service",
            "requests",
            "httpx",
        ],
    )
    assert fav == {
        "wechat_decrypt_tool.routers.chat_media": False,
        "wechat_decrypt_tool.routers.general": False,
        "wechat_decrypt_tool.voice_transcription": False,
        "wechat_decrypt_tool.chat_export_service": False,
        "requests": False,
        "httpx": False,
    }

    sns = _check_cold_import_excludes(
        "wechat_decrypt_tool.routers.sns",
        ["httpx"],
    )
    assert sns == {"httpx": False}


def test_favorites_snapshot_cache_invalidates_on_db_write_and_app_lock(tmp_path: Path):
    db_path = tmp_path / "favorite.db"
    with closing(sqlite3.connect(db_path)) as db, db:
        db.execute(
            "CREATE TABLE fav_db_item ("
            "local_id INTEGER, server_id INTEGER, type INTEGER, update_time INTEGER, "
            "content TEXT, source_id TEXT, sync_status INTEGER, upload_status INTEGER, "
            "fromusr TEXT, realchatname TEXT)"
        )
        db.execute(
            "INSERT INTO fav_db_item VALUES (1, 1001, 1, 1700000100, ?, '', 0, 0, 'wxid_a', '')",
            ("<favitem type='1'><desc>alpha-one</desc></favitem>",),
        )

    runtime_caches.clear_runtime_caches(reason="test_setup")
    rows1, blobs1, _tags1, _counts1 = favorites_router._read_favorite_snapshot_cached(
        str(db_path), *favorites_router._fav_file_version(db_path), "acc_test"
    )
    assert len(rows1) == 1
    assert rows1[0]["summary"] == "alpha-one"
    assert "alpha-one" in blobs1[0]
    assert favorites_router._read_favorite_snapshot_cached.cache_info().currsize == 1

    # Second read hits cache.
    rows2, _, _, _ = favorites_router._read_favorite_snapshot_cached(
        str(db_path), *favorites_router._fav_file_version(db_path), "acc_test"
    )
    assert rows2 is rows1
    assert favorites_router._read_favorite_snapshot_cached.cache_info().hits >= 1

    # Same-length in-place update + forced identical mtime still invalidates via SQLite file_change_counter.
    st_before = db_path.stat()
    with closing(sqlite3.connect(db_path)) as db, db:
        db.execute(
            "UPDATE fav_db_item SET content = ? WHERE local_id = 1",
            ("<favitem type='1'><desc>bravo-two</desc></favitem>",),
        )
    os.utime(db_path, ns=(st_before.st_atime_ns, st_before.st_mtime_ns))

    rows3, blobs3, _, _ = favorites_router._read_favorite_snapshot_cached(
        str(db_path), *favorites_router._fav_file_version(db_path), "acc_test"
    )
    assert rows3 is not rows1
    assert rows3[0]["summary"] == "bravo-two"
    assert "bravo-two" in blobs3[0]

    # App lock clears the cache.
    runtime_caches.clear_runtime_caches(reason="app_lock")
    assert favorites_router._read_favorite_snapshot_cached.cache_info().currsize == 0


def test_attachment_meta_summary_cache_invalidates_on_index_change_and_app_lock(tmp_path: Path):
    index_path = tmp_path / "chat_search_index.db"
    with closing(sqlite3.connect(index_path)) as db, db:
        _init_index_db(db)
        _create_message_meta_indexes(db)
        db.execute(
            "INSERT INTO message_meta ("
            "rowid, text, username, render_type, create_time, sort_seq, "
            "local_id, server_id, local_type, db_stem, table_name, "
            "sender_username, is_hidden, is_official, is_sent, mentions_self"
            ") VALUES (1, 'contract.pdf', 'wxid_peer', 'file', 1700000100, 1, "
            "1, 101, 49, 'message_0', 'Msg_peer', 'wxid_peer', 0, 0, 0, 0)"
        )

    runtime_caches.clear_runtime_caches(reason="test_setup")
    s1 = attachment_service._get_attachment_meta_summary(index_path)
    assert any(rt == "file" and cnt == 1 for rt, _u, _s, cnt in s1)
    assert not any(rt == "image" for rt, _u, _s, _cnt in s1)
    assert attachment_service._load_attachment_meta_summary_cached.cache_info().currsize == 1

    s2 = attachment_service._get_attachment_meta_summary(index_path)
    assert s2 is s1

    st_before = index_path.stat()
    with closing(sqlite3.connect(index_path)) as db, db:
        db.execute("UPDATE message_meta SET render_type = 'image' WHERE rowid = 1")
    os.utime(index_path, ns=(st_before.st_atime_ns, st_before.st_mtime_ns))

    s3 = attachment_service._get_attachment_meta_summary(index_path)
    assert not any(rt == "file" for rt, _u, _s, _cnt in s3)
    assert any(rt == "image" and cnt == 1 for rt, _u, _s, cnt in s3)

    runtime_caches.clear_runtime_caches(reason="app_lock")
    assert attachment_service._load_attachment_meta_summary_cached.cache_info().currsize == 0
    assert attachment_service._load_attachment_filters_cached.cache_info().currsize == 0
    assert attachment_service._load_fallback_extraction_rowids_cached.cache_info().currsize == 0


def test_sns_calendar_batched_expat_matches_et_on_edge_cases():
    ts = int(datetime(2025, 5, 10, 12, 0).timestamp())
    valid_post = (
        f"<TimelineObject><id>1</id><username>u1</username><createTime>{ts}</createTime>"
        "<contentDesc>hello &amp; world</contentDesc><ContentObject><type>1</type></ContentObject></TimelineObject>"
    )
    cover_post = (
        f"<TimelineObject><id>2</id><username>u1</username><createTime>{ts}</createTime>"
        "<ContentObject><type>7</type></ContentObject></TimelineObject>"
    )
    comment_only_time = (
        "<TimelineObject><id>3</id><username>u1</username>"
        "<ContentObject><type>1</type></ContentObject>"
        f"<commentList><comment><createTime>{ts}</createTime></comment></commentList></TimelineObject>"
    )
    corrupt_post = "<TimelineObject><id>4</id><broken"
    entity_ampersand_unquoted = (
        f"<TimelineObject><id>5</id><username>u1</username><createTime>{ts}</createTime>"
        "<contentDesc>A & B</contentDesc><ContentObject><type>1</type></ContentObject></TimelineObject>"
    )

    sample_rows = [
        (valid_post,),
        (cover_post,),
        (comment_only_time,),
        (corrupt_post,),
        (entity_ampersand_unquoted,),
    ]

    # Compare fast batched path against direct ElementTree reference for both empty and keyword queries.
    for kw in ("", "hello & world", "a & b", "nonexistent"):
        fast_out = list(sns_router._iter_calendar_xml_records(sample_rows, kw))
        ref_out = []
        for (raw,) in sample_rows:
            root = sns_router._timeline_xml_root(sns_router._decode_sns_text_blob(raw))
            if root is None:
                ref_out.append(("unreadable", 0))
            elif sns_router._timeline_type(root) != 7 and sns_router._matches_timeline_keyword(root, kw):
                ref_out.append(("ok", sns_router._timeline_create_time(root)))
        assert fast_out == ref_out, f"Mismatch for keyword={kw!r}: {fast_out} != {ref_out}"


def test_sns_covers_cache_clears_on_app_lock(tmp_path: Path):
    sns_db = tmp_path / "sns.db"
    with closing(sqlite3.connect(sns_db)) as db, db:
        db.execute("CREATE TABLE SnsTimeLine (tid INTEGER, user_name TEXT, content TEXT)")
        db.execute(
            "INSERT INTO SnsTimeLine VALUES (1, 'wxid_self', ?)",
            (
                "<TimelineObject><id>1</id><username>wxid_self</username><createTime>1700000000</createTime>"
                "<ContentObject><type>7</type><mediaList><media><id>m1</id><type>2</type>"
                "<url>https://example.com/c.jpg</url></media></mediaList></ContentObject></TimelineObject>",
            ),
        )

    runtime_caches.clear_runtime_caches(reason="test_setup")
    covers1 = sns_router._get_sns_covers(tmp_path, "wxid_self")
    assert len(covers1) == 1
    assert sns_router._load_sns_covers_cached.cache_info().currsize == 1

    runtime_caches.clear_runtime_caches(reason="app_lock")
    assert sns_router._load_sns_covers_cached.cache_info().currsize == 0


def test_sns_calendar_and_timeline_keyword_parity_on_adversarial_xml():
    ts = int(datetime(2025, 5, 10, 12, 0).timestamp())
    adversarial_cases = [
        ("dup_empty_type_before_7", "", f"<TimelineObject><id>1</id><createTime>{ts}</createTime><ContentObject><type></type><type>7</type></ContentObject></TimelineObject>"),
        ("dup_empty_createTime", "", f"<TimelineObject><id>2</id><createTime></createTime><createTime>{ts}</createTime><ContentObject><type>1</type></ContentObject></TimelineObject>"),
        ("dup_invalid_createTime", "", f"<TimelineObject><id>3</id><createTime>bad</createTime><createTime>{ts}</createTime><ContentObject><type>1</type></ContentObject></TimelineObject>"),
        ("nested_type_child", "", f"<TimelineObject><id>4</id><createTime>{ts}</createTime><ContentObject><type><span>7</span></type></ContentObject></TimelineObject>"),
        ("type_text_then_child", "", f"<TimelineObject><id>5</id><createTime>{ts}</createTime><ContentObject><type>7<span>9</span></type></ContentObject></TimelineObject>"),
        ("createTime_text_then_child", "", f"<TimelineObject><id>6</id><createTime>123<x/>456</createTime><ContentObject><type>1</type></ContentObject></TimelineObject>"),
        ("createTime_nested_child", "", f"<TimelineObject><id>7</id><createTime><span>{ts}</span></createTime><ContentObject><type>1</type></ContentObject></TimelineObject>"),
        ("attr_tab_keyword", "foo bar", f'<TimelineObject><id>8</id><createTime>{ts}</createTime><location poiName="foo\tbar"/><ContentObject><type>1</type></ContentObject></TimelineObject>'),
        ("crlf_keyword", "hello\nworld", f"<TimelineObject><id>9</id><createTime>{ts}</createTime><contentDesc>hello\r\nworld</contentDesc><ContentObject><type>1</type></ContentObject></TimelineObject>"),
        ("cdata_split_keyword", "hello world", f"<TimelineObject><id>10</id><createTime>{ts}</createTime><contentDesc>hello<![CDATA[ world]]></contentDesc><ContentObject><type>1</type></ContentObject></TimelineObject>"),
        ("ctrl_char_sanitized_keyword", "foobar", f"<TimelineObject><id>11</id><createTime>{ts}</createTime><contentDesc>foo\x0bbar</contentDesc><ContentObject><type>1</type></ContentObject></TimelineObject>"),
        ("real_wechat_photo_post", "", f"<TimelineObject><id>12</id><username>u</username><createTime>{ts}</createTime><contentDesc>hi</contentDesc><appInfo><id/><version/><appName/></appInfo><ContentObject><contentStyle>1</contentStyle><title/><description/><mediaList><media><id>m1</id><type>2</type></media></mediaList></ContentObject></TimelineObject>"),
        ("xmlns_root", "", f'<TimelineObject xmlns="http://example.com/ns"><id>13</id><createTime>{ts}</createTime><ContentObject><type>7</type></ContentObject></TimelineObject>'),
    ]

    for name, kw, xml_text in adversarial_cases:
        fast = list(sns_router._iter_calendar_xml_records([(xml_text,)], kw))
        root = sns_router._timeline_xml_root(xml_text)
        if root is None:
            ref = [("unreadable", 0)]
        elif sns_router._timeline_type(root) != 7 and sns_router._matches_timeline_keyword(root, kw):
            ref = [("ok", sns_router._timeline_create_time(root))]
        else:
            ref = []
        assert fast == ref, f"Calendar mismatch on {name}: {fast} != {ref}"
        if kw and ref:
            kw_has_space = any(ch.isspace() for ch in kw)
            assert not sns_router._can_prereject_timeline_keyword(xml_text, kw, kw_has_space), (
                f"Timeline pre-reject falsely dropped matching XML on {name}"
            )


def test_sns_covers_does_not_cache_transient_sqlite_errors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    sns_db = tmp_path / "sns.db"
    with closing(sqlite3.connect(sns_db)) as db, db:
        db.execute("CREATE TABLE SnsTimeLine (tid INTEGER, user_name TEXT, content TEXT)")
        db.execute(
            "INSERT INTO SnsTimeLine VALUES (1, 'wxid_self', ?)",
            (
                "<TimelineObject><id>1</id><username>wxid_self</username><createTime>1700000000</createTime>"
                "<ContentObject><type>7</type><mediaList><media><id>m1</id><type>2</type>"
                "<url>https://example.com/c.jpg</url></media></mediaList></ContentObject></TimelineObject>",
            ),
        )

    runtime_caches.clear_runtime_caches(reason="test_setup")
    real_open = sns_router.open_sqlite_readonly
    calls = {"n": 0}

    def flaky_open(path):
        calls["n"] += 1
        if calls["n"] == 1:
            raise sqlite3.OperationalError("database is locked")
        return real_open(path)

    monkeypatch.setattr(sns_router, "open_sqlite_readonly", flaky_open)
    assert sns_router._get_sns_covers(tmp_path, "wxid_self") == []
    assert sns_router._load_sns_covers_cached.cache_info().currsize == 0

    covers = sns_router._get_sns_covers(tmp_path, "wxid_self")
    assert len(covers) == 1
    assert sns_router._load_sns_covers_cached.cache_info().currsize == 1


def test_sqlite_wal_restart_same_size_same_mtime_invalidates_file_versions(tmp_path: Path):
    db_path = tmp_path / "wal_test.db"
    writer = sqlite3.connect(db_path)
    reader = None
    try:
        writer.execute("PRAGMA journal_mode=WAL")
        writer.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, val TEXT)")
        writer.execute("INSERT INTO t VALUES (1, 'aaa')")
        writer.commit()

        reader = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        reader.execute("SELECT * FROM t").fetchall()

        writer.execute("PRAGMA wal_checkpoint(RESTART)")
        v_att_1 = attachment_service._db_file_version(db_path)
        v_fav_1 = favorites_router._fav_file_version(db_path)
        v_sns_1 = sns_router._sns_file_version(db_path)

        wal_path = Path(f"{db_path}-wal")
        st_wal = wal_path.stat()
        writer.execute("UPDATE t SET val = 'bbb' WHERE id = 1")
        writer.commit()
        os.utime(wal_path, ns=(st_wal.st_atime_ns, st_wal.st_mtime_ns))

        assert attachment_service._db_file_version(db_path) != v_att_1
        assert favorites_router._fav_file_version(db_path) != v_fav_1
        assert sns_router._sns_file_version(db_path) != v_sns_1
    finally:
        if reader is not None:
            reader.close()
        writer.close()


def test_voice_shard_cache_uses_pk_lookup_non34_compatible_and_no_thrash_over_256_tables(tmp_path: Path):
    acc = tmp_path / "acc_voice"
    acc.mkdir()

    # Table without local_type column + non-34 local_type must still resolve by local_id PK.
    shard0 = acc / "message_0.db"
    tbl0 = "Msg_" + "a" * 32
    with closing(sqlite3.connect(shard0)) as db, db:
        db.execute(f"CREATE TABLE {tbl0} (local_id INTEGER PRIMARY KEY, local_type INTEGER, message_content TEXT)")
        db.execute(f"INSERT INTO {tbl0} VALUES (7, 99, '<msg><voicemsg voicelength=\"4200\" /></msg>')")
    runtime_caches.clear_runtime_caches(reason="test_setup")
    d0 = attachment_service._read_voice_source_details_batch(
        acc, [{"db_stem": "message_0", "table_name": tbl0, "local_id": 7}]
    )
    assert d0[("message_0", tbl0, 7)]["voicelength"] == "4200"

    # 300 tables across 2 shards must NOT thrash the bounded LRU cache.
    rows = []
    for s_idx in (1, 2):
        spath = acc / f"message_{s_idx}.db"
        with closing(sqlite3.connect(spath)) as db, db:
            for t_i in range(150):
                tname = f"Msg_{s_idx:02x}{t_i:030x}"
                db.execute(f"CREATE TABLE {tname} (local_id INTEGER PRIMARY KEY, local_type INTEGER, message_content TEXT)")
                db.execute(f"INSERT INTO {tname} VALUES (1, 34, '<msg><voicemsg voicelength=\"3100\" /></msg>')")
                rows.append({"db_stem": f"message_{s_idx}", "table_name": tname, "local_id": 1})

    runtime_caches.clear_runtime_caches(reason="test_setup")
    res1 = attachment_service._read_voice_source_details_batch(acc, rows)
    assert len(res1) == 300
    assert len(attachment_service._VOICE_SHARD_CACHE) == 300
    # Second read must hit cache without reopening any shards.
    res2 = attachment_service._read_voice_source_details_batch(acc, rows)
    assert res2 == res1
    assert len(attachment_service._VOICE_SHARD_CACHE) == 300


def test_voice_filters_does_not_import_voice_transcription_or_httpx(tmp_path: Path):
    acc_dir = tmp_path / "output" / "databases" / "wxid_voice_filter"
    acc_dir.mkdir(parents=True)
    with closing(sqlite3.connect(acc_dir / "contact.db")) as db, db:
        db.execute(
            "CREATE TABLE contact ("
            "username TEXT PRIMARY KEY, nick_name TEXT, remark TEXT, alias TEXT, "
            "big_head_url TEXT, small_head_url TEXT)"
        )
    with closing(sqlite3.connect(acc_dir / "session.db")) as db, db:
        db.execute("CREATE TABLE SessionTable (username TEXT PRIMARY KEY)")
    index_path = acc_dir / "chat_search_index.db"
    with closing(sqlite3.connect(index_path)) as db, db:
        _init_index_db(db)
        _create_message_meta_indexes(db)
        db.execute(
            "INSERT INTO message_meta ("
            "rowid, text, username, render_type, create_time, sort_seq, "
            "local_id, server_id, local_type, db_stem, table_name, "
            "sender_username, is_hidden, is_official, is_sent, mentions_self"
            ") VALUES (1, 'voice', 'wxid_peer', 'voice', 1700000100, 1, "
            "1, 101, 34, 'message_0', 'Msg_peer', 'wxid_peer', 0, 0, 0, 0)"
        )
    script = (
        "import json, os, sys\n"
        f"os.environ['WECHAT_TOOL_DATA_DIR'] = {str(tmp_path)!r}\n"
        f"sys.path.insert(0, {SRC_DIR!r})\n"
        "from wechat_decrypt_tool import attachment_service\n"
        "res = attachment_service.browse_attachments(None, 'wxid_voice_filter', kind='voice', filters=True)\n"
        "print(json.dumps({'status': res['status'], 'convs': len(res['conversations']), "
        "'vt': 'wechat_decrypt_tool.voice_transcription' in sys.modules, 'httpx': 'httpx' in sys.modules}))\n"
    )
    out = subprocess.check_output([sys.executable, "-c", script], text=True)
    payload = json.loads(out.strip().splitlines()[-1])
    assert payload == {"status": "success", "convs": 1, "vt": False, "httpx": False}


def test_voice_transcription_defers_httpx_import_and_classifies_errors():
    script = (
        "import json, sys\n"
        f"sys.path.insert(0, {SRC_DIR!r})\n"
        "import wechat_decrypt_tool.voice_transcription as vt\n"
        "httpx_before = 'httpx' in sys.modules\n"
        "import httpx\n"
        "proxy_msg = vt._voice_model_download_error_message(httpx.ProxyError('proxy fail'))\n"
        "timeout_msg = vt._voice_model_download_error_message(httpx.ReadTimeout('timed out'))\n"
        "net_msg = vt._voice_model_download_error_message(httpx.ConnectError('net fail'))\n"
        "print(json.dumps({'httpx_before': httpx_before, 'proxy': '代理' in proxy_msg, 'timeout': '超时' in timeout_msg, 'net': '无法连接' in net_msg}))\n"
    )
    out = subprocess.check_output([sys.executable, "-c", script], text=True)
    payload = json.loads(out.strip().splitlines()[-1])
    assert payload == {"httpx_before": False, "proxy": True, "timeout": True, "net": True}


def test_library_router_does_not_import_ai_router():
    script = (
        "import json, sys\n"
        f"sys.path.insert(0, {SRC_DIR!r})\n"
        "import wechat_decrypt_tool.routers.library as lib_router\n"
        "print(json.dumps({"
        "'ai_router_loaded': 'wechat_decrypt_tool.routers.ai' in sys.modules, "
        "'numpy_loaded': 'numpy' in sys.modules, "
        "'sqlite_vec_loaded': 'sqlite_vec' in sys.modules, "
        "'langchain_core_loaded': 'langchain_core' in sys.modules, "
        "'prefix': lib_router.router.prefix}))\n"
    )
    out = subprocess.check_output([sys.executable, "-c", script], text=True)
    payload = json.loads(out.strip().splitlines()[-1])
    assert payload == {
        "ai_router_loaded": False,
        "numpy_loaded": False,
        "sqlite_vec_loaded": False,
        "langchain_core_loaded": False,
        "prefix": "/api/library",
    }


def test_non_ai_lazy_routers_do_not_import_ai_router():
    modules = (
        "wechat_decrypt_tool.routers.biz",
        "wechat_decrypt_tool.routers.time_machine",
        "wechat_decrypt_tool.routers.storage",
        "wechat_decrypt_tool.routers.data_backup",
        "wechat_decrypt_tool.routers.matters",
        "wechat_decrypt_tool.routers.unified_search",
        "wechat_decrypt_tool.routers.local_acceleration",
        "wechat_decrypt_tool.routers.local_search",
    )
    for mod in modules:
        script = (
            "import importlib, json, sys\n"
            f"sys.path.insert(0, {SRC_DIR!r})\n"
            f"importlib.import_module({mod!r})\n"
            "print(json.dumps({"
            "'ai_router_loaded': 'wechat_decrypt_tool.routers.ai' in sys.modules, "
            "'numpy_loaded': 'numpy' in sys.modules, "
            "'sqlite_vec_loaded': 'sqlite_vec' in sys.modules, "
            "'langchain_core_loaded': 'langchain_core' in sys.modules}))\n"
        )
        out = subprocess.check_output([sys.executable, "-c", script], text=True)
        payload = json.loads(out.strip().splitlines()[-1])
        assert payload == {
            "ai_router_loaded": False,
            "numpy_loaded": False,
            "sqlite_vec_loaded": False,
            "langchain_core_loaded": False,
        }, f"{mod} unexpectedly pulled heavy AI modules: {payload}"


def test_sns_prereject_does_not_drop_processing_instruction_split_keyword():
    from wechat_decrypt_tool.routers import sns as sns_router

    xml_text = "<TimelineObject><createTime>1700000000</createTime><contentDesc>he<?pi?>llo</contentDesc></TimelineObject>"
    assert sns_router._can_prereject_timeline_keyword(xml_text, "hello", False) is False
    root = sns_router._timeline_xml_root(xml_text)
    assert root is not None
    assert sns_router._matches_timeline_keyword(root, "hello") is True
    assert list(sns_router._iter_calendar_xml_records([(xml_text,)], "hello")) == [("ok", 1700000000)]
