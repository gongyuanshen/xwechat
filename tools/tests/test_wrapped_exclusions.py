"""End-to-end report scopes against real FTS5 and message shards in temporary profiles."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime
from hashlib import md5, sha256
import json
import sqlite3

from fastapi import FastAPI, HTTPException
import httpx
import pytest

from test_chat_export_formats import ACCOUNT, PEER, PEER_NAME, ROOM, SECOND, rig
from wechat_decrypt_tool.chat_search_index import _build_worker, get_chat_search_index_db_path, get_chat_search_index_status
from wechat_decrypt_tool.routers import wrapped
from wechat_decrypt_tool.unified_search import search_source
from wechat_decrypt_tool.wrapped import service, exclusions
from wechat_decrypt_tool.wrapped.detail import build_wrapped_annual_detail

OMITTED = "红枫秘密计划"
KEPT = "银杏公益计划"
GROUP = "留在群里"
YEAR = 2025
DAY = "2025-10-02"


@pytest.fixture
def report(rig):
    directory = rig[0]
    with closing(sqlite3.connect(directory / "session.db")) as db, db:
        db.executemany("INSERT INTO SessionTable VALUES (?,?,1,1)",
                       [(ROOM, 0), (ACCOUNT, 0), ("gh_official", 0), ("wxid_hidden", 1), ("filehelper", 0)])
    base = int(datetime(2025, 10, 2, 11).timestamp())
    with closing(sqlite3.connect(directory / "message_0.db")) as db, db:
        db.execute("INSERT INTO Name2Id VALUES (?)", (ROOM,))
        for seq, (user, count, text) in enumerate(((PEER, 60, OMITTED), (SECOND, 30, KEPT), (ROOM, 10, GROUP))):
            table = "Msg_" + md5(user.encode()).hexdigest()
            db.execute(f"DELETE FROM {table}")
            db.executemany(f"INSERT INTO {table} VALUES (?, ?, 1, ?, ?, ?, ?, NULL)", [
                (i, seq * 100 + i, i, 2 if user == ROOM and i == 1 else 1, base + seq * 100 + i, text)
                for i in range(1, count + 1)
            ])
    _build_worker(directory, rebuild=True)
    index = get_chat_search_index_status(directory)["index"]
    assert index["ready"] and index["upToDate"], index
    return directory


def change(directory, *names):
    return exclusions.save_exclusions(directory, exclusions.ExclusionChange(
        version=exclusions.read_exclusions(directory).version, usernames=list(names)))["exclusionVersion"]


def annual():
    result = service.build_wrapped_annual_response(account=ACCOUNT, year=YEAR)
    assert result["status"] == "ok"
    return result


def activity(result):
    overview = next(card for card in result["cards"] if card["id"] == 0)["data"]
    return overview["annualHeatmap"]["totalMessages"]


def test_report_filters_before_fts_and_raw_scans_without_touching_search_or_group(report):
    path = get_chat_search_index_db_path(report)
    original = sha256(path.read_bytes()).hexdigest()
    assert activity(annual()) == 100
    version = change(report, PEER)
    after = annual()
    assert after["exclusionVersion"] == version and after["excludedCount"] == 1
    assert activity(after) == 40
    replies = next(card["data"] for card in after["cards"] if card["id"] == 3)
    assert PEER not in {row["username"] for row in replies["allContacts"] + replies["topTotals"]}
    assert after["availableYears"] == [YEAR]
    assert OMITTED not in json.dumps(after, ensure_ascii=False)
    assert KEPT in json.dumps(after, ensure_ascii=False)
    assert activity(annual()) == 40
    for card_id in range(8):
        card = service.build_wrapped_annual_card(account=ACCOUNT, year=YEAR, card_id=card_id, exclusion_version=version)
        assert card["status"] == "ok" and card["exclusionVersion"] == version
        assert OMITTED not in json.dumps(card, ensure_ascii=False)
        if card_id == 0:
            assert card["data"]["annualHeatmap"]["totalMessages"] == 40
        if card_id == 6:
            assert KEPT in json.dumps(card, ensure_ascii=False)
    page = build_wrapped_annual_detail(account=ACCOUNT, year=YEAR, kind="day", value=DAY, exclusion_version=version)
    assert page["total"] == 40 and len(page["items"]) == 40
    assert {row["username"] for row in page["items"]} == {SECOND, ROOM}
    assert GROUP in json.dumps(page, ensure_ascii=False)
    for kind, value in (("phrase", OMITTED), ("contact", PEER), ("night", PEER)):
        assert build_wrapped_annual_detail(account=ACCOUNT, year=YEAR, kind=kind, value=value)["total"] == 0
    assert sha256(path.read_bytes()).hexdigest() == original
    search = search_source(None, ACCOUNT, source="chat", q=OMITTED)
    assert search["items"] and all(row["username"] == PEER for row in search["items"])
    assert all(PEER not in str(file.name) for file in (report / "_wrapped").rglob("*"))
    assert change(report) != version
    assert activity(annual()) == 100


def test_corrupted_session_source_cannot_count_as_empty_or_replace_settings(report):
    version = change(report, PEER)
    with closing(sqlite3.connect(report / "session.db")) as db, db:
        db.execute("ALTER TABLE SessionTable RENAME COLUMN username TO bad_name")
    for action in (lambda: exclusions.exclusion_settings(report, choices=True), lambda: change(report)):
        with pytest.raises(HTTPException) as exc:
            action()
        assert exc.value.status_code == 500 and "session.db" in exc.value.detail
    assert exclusions.read_exclusions(report).version == version


def test_settings_validate_candidates_and_reject_stale_or_corrupt_selections(report):
    options = exclusions.exclusion_settings(report, choices=True)
    assert {item["username"] for item in options["items"]} == {PEER, SECOND}
    for invalid in ([ROOM], ["wxid_other_account"], ["wxid_hidden"], [ACCOUNT], ["gh_official"], [PEER, PEER]):
        with pytest.raises(HTTPException) as exc:
            change(report, *invalid)
        assert exc.value.status_code == 422
    version = change(report, PEER)
    with pytest.raises(HTTPException) as stale:
        exclusions.save_exclusions(report, exclusions.ExclusionChange(version=options["exclusionVersion"], usernames=[]))
    assert stale.value.status_code == 409
    assert exclusions.read_exclusions(report).version == version
    path = exclusions._settings_path(report)
    body = json.loads(path.read_text())
    for invalid in ("{", "null", json.dumps({**body, "usernames": []}), json.dumps({**body, "account": "other"}), None):
        if invalid is None:
            path.unlink()
        else:
            path.write_text(invalid)
        with pytest.raises(HTTPException) as exc:
            service.build_wrapped_annual_meta(account=ACCOUNT, year=YEAR)
        assert exc.value.status_code == 500 and "排除设置" in exc.value.detail


def test_routes_bind_version_and_account(report):
    async def run():
        app = FastAPI()
        app.include_router(wrapped.router)
        url = "/api/wrapped/annual"
        query = dict(account=ACCOUNT)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1") as client:
            setting = (await client.get(url + "/exclusions", params=query)).json()
            assert "items" not in setting
            old = setting["exclusionVersion"]
            save = await client.post(url + "/exclusions", params=query, json={"version": old, "usernames": [PEER]})
            assert save.status_code == 200, save.text
            version = save.json()["exclusionVersion"]
            for suffix in ("", "/meta", "/cards/0", "/detail"):
                params = dict(query, year=YEAR, exclusion_version=old, kind="day", value=DAY)
                stale = await client.get(url + suffix, params=params)
                assert stale.status_code == 409, stale.text
                params["exclusion_version"] = version
                result = await client.get(url + suffix, params=params)
                assert result.status_code == 200 and result.json()["exclusionVersion"] == version, result.text
                assert "usernames" not in result.json()
    asyncio.run(run())


def test_raw_year_discovery_obeys_exclusions_before_any_index_exists(rig):
    directory = rig[0]
    with closing(sqlite3.connect(directory / "message_0.db")) as db, db:
        for seq, user in enumerate((PEER, SECOND, ROOM)):
            ts = int(datetime(2020 + seq, 3, 1).timestamp())
            table = "Msg_" + md5(user.encode()).hexdigest()
            db.execute(f"UPDATE {table} SET create_time=?", (ts,))
        db.execute("ALTER TABLE Msg_" + md5(PEER.encode()).hexdigest() + " RENAME TO Chat_" + md5(PEER.encode()).hexdigest()[:24])
    change(directory, PEER)
    meta = service.build_wrapped_annual_meta(account=ACCOUNT, year=2020)
    assert meta["availableYears"] == [2022, 2021] and meta["year"] == 2022
    assert not get_chat_search_index_db_path(directory).exists()
    change(directory)
    assert service.build_wrapped_annual_meta(account=ACCOUNT, year=2020)["availableYears"] == [2022, 2021, 2020]


def test_account_isolation_empty_report_and_cache_only_mcp(report):
    from shutil import copyfile
    from wechat_decrypt_tool.mcp.tools import _wrapped_annual, _wrapped_card_cache_path

    other = report.with_name("wxid_test_neighbor")
    other.mkdir()
    for filename in ("message_0.db", "session.db", "contact.db"):
        copyfile(report / filename, other / filename)
    (other / "account.json").write_text(json.dumps({"username": ACCOUNT}))
    (other / "_source.json").write_text('{"import_mode":"manual_import"}')
    _build_worker(other, rebuild=True)
    assert activity(annual()) == 100
    prior = _wrapped_card_cache_path(report, YEAR, 0, service)
    change(report, PEER)
    assert _wrapped_card_cache_path(report, YEAR, 0, service) != prior
    assert not _wrapped_annual(dict(account=ACCOUNT, year=YEAR), None).get("cards")
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(service.build_wrapped_annual_response, account=name, year=YEAR) for name in (ACCOUNT, other.name)]
        assert [activity(f.result()) for f in futures] == [40, 100]
    assert activity(_wrapped_annual(dict(account=ACCOUNT, year=YEAR), None)) == 40
    with closing(sqlite3.connect(report / "message_0.db")) as db, db:
        db.execute("DELETE FROM Msg_" + md5(ROOM.encode()).hexdigest())
    _build_worker(report, rebuild=True)
    change(report, PEER, SECOND)
    assert service.build_wrapped_annual_meta(account=ACCOUNT, year=YEAR)["availableYears"] == []
    assert activity(annual()) == 0
    assert activity(service.build_wrapped_annual_response(account=other.name, year=YEAR)) == 100


def test_cache_only_calls_do_not_leak_an_obsolete_report_during_a_write(report, monkeypatch):
    from wechat_decrypt_tool.mcp import tools
    args = dict(account=ACCOUNT, year=YEAR)
    version = change(report, PEER)
    annual()
    assert tools._wrapped_meta(args, None)["exclusionVersion"] == version
    first = tools._wrapped_card(dict(args, card_id=0), None)
    assert first["exclusionVersion"] == version and first["data"]["annualHeatmap"]["totalMessages"] == 40
    read = tools._read_json_file

    def switch(path):
        result = read(path)
        change(report)
        return result

    monkeypatch.setattr(tools, "_read_json_file", switch)
    with pytest.raises(HTTPException) as exc:
        tools._wrapped_annual(args, None)
    assert exc.value.status_code == 409


def test_setting_change_during_report_does_not_return_mixed_version(report, monkeypatch):
    original = service.build_card_00_global_overview

    def switch(**params):
        data = original(**params)
        change(report, PEER)
        return data

    monkeypatch.setattr(service, "build_card_00_global_overview", switch)
    with pytest.raises(HTTPException) as failure:
        annual()
    assert failure.value.status_code == 409
    monkeypatch.setattr(service, "build_card_00_global_overview", original)
    assert activity(annual()) == 40


def test_hidden_or_missing_excluded_contacts_retain_display_names(report):
    change(report, PEER, SECOND)
    with closing(sqlite3.connect(report / "session.db")) as db, db:
        db.execute("UPDATE SessionTable SET is_hidden=1 WHERE username=?", (PEER,))
        db.execute("DELETE FROM SessionTable WHERE username=?", (SECOND,))
    options = exclusions.exclusion_settings(report, choices=True)
    by_user = {item["username"]: item for item in options["items"]}
    assert by_user[PEER] == {
        "username": PEER,
        "displayName": PEER_NAME,
        "selected": True,
        "available": False,
    }
    assert by_user[SECOND] == {
        "username": SECOND,
        "displayName": "Fixture Second",
        "selected": True,
        "available": False,
    }


def test_save_exclusions_cleans_obsolete_cache_dirs_scoped_to_account(report):
    from shutil import copyfile

    # Create a neighbor account with its own exclusion cache that must never be touched.
    neighbor = report.with_name("wxid_neighbor_keep")
    neighbor_cache = neighbor / "_wrapped" / "cache" / ("a" * 64)
    neighbor_cache.mkdir(parents=True)
    (neighbor_cache / "global_2025.json").write_text("{}", encoding="utf-8")

    # Build report under initial version v0 -> populates _wrapped/cache/<v0>.
    v0 = exclusions.read_exclusions(report).version
    assert activity(annual()) == 100
    v0_dir = report / "_wrapped" / "cache" / v0
    assert v0_dir.is_dir()

    # Also place a non-version marker file and a superseded snapshot-generation cache dir.
    non_version_file = report / "_wrapped" / "cache" / "keep-note.txt"
    non_version_file.write_text("keep", encoding="utf-8")
    snap_old = report / "_snapshot_cache" / "generation-old" / "_wrapped" / "cache" / v0
    snap_old.mkdir(parents=True)
    (snap_old / "card.json").write_text("{}", encoding="utf-8")

    # Save v1 -> v0 cache dirs (legacy & snapshot) are removed, settings & neighbor untouched.
    v1 = change(report, PEER)
    assert not v0_dir.exists()
    assert not snap_old.exists()
    assert non_version_file.is_file()
    assert neighbor_cache.is_dir()
    assert exclusions._settings_path(report).is_file()

    # Build report under v1 -> creates v1 cache dir; saving v2 deletes v1 and keeps settings valid.
    assert activity(annual()) == 40
    v1_dir = report / "_wrapped" / "cache" / v1
    assert v1_dir.is_dir()

    v2 = change(report, SECOND)
    assert not v1_dir.exists()
    assert neighbor_cache.is_dir()
    assert exclusions.read_exclusions(report).version == v2
    assert activity(annual()) == 70
    assert (report / "_wrapped" / "cache" / v2).is_dir()
