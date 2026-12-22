"""Tests for multi-phone remark contacts in VCF preview, validation, and split export."""
from __future__ import annotations

from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from wechat_decrypt_tool.routers import chat_contacts

ACCOUNT = "wxid_vcf_owner"


def _seed_contact_db(
    root: Path,
    *,
    phone_column: str = "remark_phone",
    rows: list[tuple[str, str, str, str | None, int, int]],
) -> Path:
    account_dir = root / "databases" / ACCOUNT
    account_dir.mkdir(parents=True, exist_ok=True)
    (account_dir / "account.json").write_text(
        json.dumps({"username": ACCOUNT, "nickname": "Owner"}),
        encoding="utf-8",
    )
    (account_dir / "_source.json").write_text('{"import_mode":"manual_import"}', encoding="utf-8")

    with closing(sqlite3.connect(account_dir / "session.db")) as db, db:
        db.execute(
            "CREATE TABLE SessionTable (username TEXT PRIMARY KEY, is_hidden INTEGER DEFAULT 0, "
            "sort_timestamp INTEGER DEFAULT 0, last_timestamp INTEGER DEFAULT 0)"
        )

    with closing(sqlite3.connect(account_dir / "contact.db")) as db, db:
        db.execute(
            f"CREATE TABLE contact ("
            f"username TEXT PRIMARY KEY, "
            f"nick_name TEXT DEFAULT '', "
            f"remark TEXT DEFAULT '', "
            f"{phone_column} TEXT, "
            f"local_type INTEGER DEFAULT 1, "
            f"verify_flag INTEGER DEFAULT 0, "
            f"flag INTEGER DEFAULT 3"
            f")"
        )
        db.executemany(
            f"INSERT INTO contact (username, nick_name, remark, {phone_column}, local_type, flag) "
            f"VALUES (?, ?, ?, ?, ?, ?)",
            rows,
        )
    return account_dir


def _unfold_vcard_lines(raw: bytes) -> list[str]:
    assert b"\r\n" in raw
    for line in raw.split(b"\r\n"):
        if line:
            assert len(line) <= 75, f"Line exceeds 75 UTF-8 bytes: {line!r}"
    unfolded = raw.decode("utf-8").replace("\r\n ", "")
    assert unfolded.endswith("\r\n")
    return unfolded[:-2].split("\r\n")


def _parse_vcards(raw: bytes) -> list[dict[str, object]]:
    """Minimal strict RFC 6350 vCard 4.0 parser for verifying exported cards."""
    cards: list[dict[str, object]] = []
    current: dict[str, object] | None = None
    for line in _unfold_vcard_lines(raw):
        if line == "BEGIN:VCARD":
            assert current is None
            current = {"tels": []}
        elif line == "END:VCARD":
            assert current is not None
            cards.append(current)
            current = None
        else:
            assert current is not None
            key, sep, value = line.partition(":")
            assert sep == ":", f"Malformed vCard line: {line!r}"
            if key == "TEL;VALUE=text":
                current["tels"].append(value)
            else:
                current[key] = value
    assert current is None
    return cards


@pytest.fixture
def vcf_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    output_dir = tmp_path / "output"
    monkeypatch.setenv("WECHAT_TOOL_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("WECHAT_TOOL_OUTPUT_DIR", str(output_dir))

    app = FastAPI()
    app.include_router(chat_contacts.router)
    client = TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 8080))
    try:
        yield client, output_dir
    finally:
        client.close()


@pytest.mark.parametrize(
    ("raw_phone", "expected_phones", "expected_invalid"),
    [
        ("", [], []),
        ("   \r\n  ", [], []),
        (None, [], []),
        ("13800138000", ["13800138000"], []),
        ("+1 202-555-0106", ["+1 202-555-0106"], []),
        ("13800138000,13900139000", ["13800138000", "13900139000"], []),
        ("13800138000， 13900139000", ["13800138000", "13900139000"], []),
        ("13800138000;13900139000", ["13800138000", "13900139000"], []),
        ("13800138000；13900139000", ["13800138000", "13900139000"], []),
        ("13800138000、13900139000", ["13800138000", "13900139000"], []),
        ("13800138000\n13900139000", ["13800138000", "13900139000"], []),
        ("13800138000\r\n13900139000\r13700137000", ["13800138000", "13900139000", "13700137000"], []),
        (
            "13900139000, 13800138000; 13900139000、+86 138-0013-8000\r\n13800138000,",
            ["13900139000", "13800138000", "+86 138-0013-8000"],
            [],
        ),
        ("13800138000, abc", ["13800138000"], ["abc"]),
        ("13800138000; 13900139000(公司)、wxid_foo", ["13800138000"], ["13900139000(公司)", "wxid_foo"]),
        ("13800138000\nEMAIL:evil@example.com", ["13800138000"], ["EMAIL:evil@example.com"]),
        ("13800138000, +-", ["13800138000"], ["+-"]),
        ("13800138000, ++13900139000", ["13800138000"], ["++13900139000"]),
        (",,,", [], [",,,"]),
        (" ; 、 ", [], ["; 、"]),
        ("13800138000/13900139000", [], ["13800138000/13900139000"]),
    ],
)
def test_parse_vcard_phones_splitting_dedup_and_validation(
    raw_phone: str | None,
    expected_phones: list[str],
    expected_invalid: list[str],
) -> None:
    phones, invalid = chat_contacts._parse_vcard_phones(raw_phone)
    assert phones == expected_phones
    assert invalid == expected_invalid


def test_multi_phone_delimiters_dedup_and_web_desktop_byte_parity(
    vcf_client,
    tmp_path: Path,
) -> None:
    client, output_dir = vcf_client
    _seed_contact_db(
        output_dir,
        phone_column="remark_phone",
        rows=[
            ("wxid_comma", "逗号好友", "备注A", "13800138000,13900139000", 1, 3),
            ("wxid_semi", "分号好友", "备注B", "13800138000; 13700137000；13800138000", 1, 3),
            ("wxid_ideo", "顿号好友", "", "13600136000、+86 135-0013-5000、13600136000", 1, 3),
            (
                "wxid_mixed",
                "换行混排好友",
                "含换行备注\r\n第二行",
                "010-88889999\r\n(021) 6666-7777\n139.0013.9000，010-88889999,",
                1,
                3,
            ),
            ("wxid_empty", "无电话好友", "仅备注", None, 1, 3),
        ],
    )

    preview_resp = client.post("/api/chat/contacts/export/vcf", json={"account": ACCOUNT})
    assert preview_resp.status_code == 200, preview_resp.text
    preview = preview_resp.json()
    cards_by_id = {card["username"]: card for card in preview["cards"]}

    assert cards_by_id["wxid_comma"]["phones"] == ["13800138000", "13900139000"]
    assert cards_by_id["wxid_comma"]["phone"] == "13800138000, 13900139000"
    assert cards_by_id["wxid_comma"]["invalidPhones"] == []
    assert cards_by_id["wxid_comma"]["phoneValid"] is True
    assert cards_by_id["wxid_comma"]["phoneError"] == ""

    assert cards_by_id["wxid_semi"]["phones"] == ["13800138000", "13700137000"]
    assert cards_by_id["wxid_ideo"]["phones"] == ["13600136000", "+86 135-0013-5000"]
    assert cards_by_id["wxid_mixed"]["phones"] == ["010-88889999", "(021) 6666-7777", "139.0013.9000"]
    assert cards_by_id["wxid_empty"]["phones"] == []
    assert cards_by_id["wxid_empty"]["phone"] == ""

    selected = ["wxid_comma", "wxid_semi", "wxid_ideo", "wxid_mixed", "wxid_empty"]
    web_payload = {
        "account": ACCOUNT,
        "source": "auto",
        "keyword": "",
        "preview_id": preview["previewId"],
        "selected_usernames": selected,
    }
    web_resp = client.post("/api/chat/contacts/export/vcf", json=web_payload)
    assert web_resp.status_code == 200, web_resp.text
    web_content = web_resp.json()["content"]
    web_bytes = web_content.encode("utf-8")

    # Verify browser seal round-trip preserves exact bytes and SHA-256 checksum.
    import base64

    seal_resp = client.post(
        "/api/chat/contacts/export/seal",
        json={
            "file_name": "contacts_web.vcf",
            "content_base64": base64.b64encode(web_bytes).decode("ascii"),
        },
    )
    assert seal_resp.status_code == 200, seal_resp.text
    sealed = seal_resp.json()
    sealed_bytes = base64.b64decode(sealed["protectedContentBase64"])
    assert sealed_bytes == web_bytes
    seal_manifest = json.loads(sealed["checksums"])
    assert seal_manifest["files"][0]["sha256"] == sha256(web_bytes).hexdigest()

    # Desktop export writes byte-for-byte identical VCF and matching checksum.
    export_dir = tmp_path / "desktop_export"
    desktop_resp = client.post(
        "/api/chat/contacts/export",
        json={
            **web_payload,
            "format": "vcf",
            "output_dir": str(export_dir),
        },
    )
    assert desktop_resp.status_code == 200, desktop_resp.text
    desktop_data = desktop_resp.json()
    assert desktop_data["count"] == len(selected)
    desktop_path = Path(desktop_data["outputPath"])
    desktop_bytes = desktop_path.read_bytes()
    assert desktop_bytes == web_bytes
    assert desktop_bytes == sealed_bytes

    desktop_manifest = json.loads(Path(desktop_data["integrityManifestPath"]).read_bytes())
    assert desktop_manifest["files"] == [
        {"path": desktop_path.name, "size": len(web_bytes), "sha256": sha256(web_bytes).hexdigest()}
    ]

    # Parse emitted vCards strictly and check separate TEL lines per valid number.
    parsed = _parse_vcards(desktop_bytes)
    assert [card["FN"] for card in parsed] == [
        "逗号好友",
        "分号好友",
        "顿号好友",
        "换行混排好友",
        "无电话好友",
    ]
    assert [card["tels"] for card in parsed] == [
        ["13800138000", "13900139000"],
        ["13800138000", "13700137000"],
        ["13600136000", "+86 135-0013-5000"],
        ["010-88889999", "(021) 6666-7777", "139.0013.9000"],
        [],
    ]
    assert parsed[3]["NOTE"] == r"含换行备注\n第二行"


def test_invalid_phone_fragment_surfaced_in_preview_and_rejected_on_export(
    vcf_client,
    tmp_path: Path,
) -> None:
    client, output_dir = vcf_client
    _seed_contact_db(
        output_dir,
        phone_column="remark_phone",
        rows=[
            ("wxid_valid", "正常好友", "", "13800138000,13900139000", 1, 3),
            ("wxid_mixed_bad", "含错号好友", "", "13800138000, bad-phone; wxid_fake", 1, 3),
            ("wxid_delim_only", "仅分隔符好友", "", " , ; 、 ", 1, 3),
        ],
    )

    preview_resp = client.post("/api/chat/contacts/export/vcf", json={"account": ACCOUNT})
    assert preview_resp.status_code == 200, preview_resp.text
    preview = preview_resp.json()
    cards = {card["username"]: card for card in preview["cards"]}

    # Preview explicitly flags invalid fragments without silently dropping them.
    assert cards["wxid_valid"]["phoneValid"] is True
    assert cards["wxid_valid"]["invalidPhones"] == []
    assert cards["wxid_valid"]["phoneError"] == ""

    assert cards["wxid_mixed_bad"]["phoneValid"] is False
    assert cards["wxid_mixed_bad"]["phones"] == ["13800138000"]
    assert cards["wxid_mixed_bad"]["invalidPhones"] == ["bad-phone", "wxid_fake"]
    assert "bad-phone" in cards["wxid_mixed_bad"]["phoneError"]
    assert "wxid_fake" in cards["wxid_mixed_bad"]["phoneError"]

    assert cards["wxid_delim_only"]["phoneValid"] is False
    assert cards["wxid_delim_only"]["phones"] == []
    assert cards["wxid_delim_only"]["invalidPhones"] == [", ; 、"]
    assert cards["wxid_delim_only"]["phoneError"]

    export_dir = tmp_path / "should_not_exist"

    # Selecting any invalid contact fails with HTTP 422 on both web and desktop endpoints
    # and writes nothing to disk.
    for bad_selection in (
        ["wxid_mixed_bad"],
        ["wxid_valid", "wxid_mixed_bad"],
        ["wxid_delim_only"],
    ):
        web_bad = client.post(
            "/api/chat/contacts/export/vcf",
            json={
                "account": ACCOUNT,
                "preview_id": preview["previewId"],
                "selected_usernames": bad_selection,
            },
        )
        assert web_bad.status_code == 422, web_bad.text
        assert "电话字段格式不正确" in web_bad.json()["detail"]

        desktop_bad = client.post(
            "/api/chat/contacts/export",
            json={
                "account": ACCOUNT,
                "preview_id": preview["previewId"],
                "selected_usernames": bad_selection,
                "format": "vcf",
                "output_dir": str(export_dir),
            },
        )
        assert desktop_bad.status_code == 422, desktop_bad.text
        assert "电话字段格式不正确" in desktop_bad.json()["detail"]
        assert not export_dir.exists()

    # Selecting only the valid friend succeeds even while invalid friends exist in the DB.
    valid_only = client.post(
        "/api/chat/contacts/export/vcf",
        json={
            "account": ACCOUNT,
            "preview_id": preview["previewId"],
            "selected_usernames": ["wxid_valid"],
        },
    )
    assert valid_only.status_code == 200, valid_only.text
    parsed = _parse_vcards(valid_only.json()["content"].encode("utf-8"))
    assert len(parsed) == 1
    assert parsed[0]["tels"] == ["13800138000", "13900139000"]


@pytest.mark.parametrize("phone_column", ["remark_phone", "phone_number", "mobile_phone", "phone"])
def test_explicit_phone_columns_split_and_never_infer_from_remark(
    vcf_client,
    phone_column: str,
) -> None:
    client, output_dir = vcf_client
    _seed_contact_db(
        output_dir,
        phone_column=phone_column,
        rows=[
            ("wxid_explicit", "显式多号", "备注13100131000", "13800138000,13900139000", 1, 3),
            ("wxid_note_only", "仅备注含号", "电话：13600136000,13700137000", None, 1, 3),
        ],
    )
    preview = client.post("/api/chat/contacts/export/vcf", json={"account": ACCOUNT}).json()
    export_resp = client.post(
        "/api/chat/contacts/export/vcf",
        json={
            "account": ACCOUNT,
            "preview_id": preview["previewId"],
            "selected_usernames": ["wxid_explicit", "wxid_note_only"],
        },
    )
    assert export_resp.status_code == 200, export_resp.text
    parsed = _parse_vcards(export_resp.json()["content"].encode("utf-8"))
    assert parsed[0]["tels"] == ["13800138000", "13900139000"]
    assert parsed[1]["tels"] == []
    assert parsed[1]["NOTE"] == r"电话：13600136000\,13700137000"


def test_mutating_multi_phone_after_preview_returns_409(vcf_client, tmp_path: Path) -> None:
    client, output_dir = vcf_client
    account_dir = _seed_contact_db(
        output_dir,
        phone_column="remark_phone",
        rows=[("wxid_friend", "张三", "", "13800138000,13900139000", 1, 3)],
    )
    preview = client.post("/api/chat/contacts/export/vcf", json={"account": ACCOUNT}).json()

    with closing(sqlite3.connect(account_dir / "contact.db")) as db, db:
        db.execute(
            "UPDATE contact SET remark_phone = '13800138000,13900139000,13700137000' WHERE username = 'wxid_friend'"
        )

    stale_payload = {
        "account": ACCOUNT,
        "preview_id": preview["previewId"],
        "selected_usernames": ["wxid_friend"],
    }
    assert client.post("/api/chat/contacts/export/vcf", json=stale_payload).status_code == 409
    assert client.post(
        "/api/chat/contacts/export",
        json={**stale_payload, "format": "vcf", "output_dir": str(tmp_path / "stale")},
    ).status_code == 409
    assert not (tmp_path / "stale").exists()

