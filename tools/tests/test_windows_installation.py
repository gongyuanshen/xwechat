"""Exercise the read-only notebook checker without changing Windows registrations."""

import hashlib
import json
import os
from pathlib import Path
import subprocess

import pytest


pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows PowerShell acceptance tool")
SCRIPT = Path(__file__).resolve().parents[1] / "verify_windows_installation.ps1"


@pytest.fixture
def payload(tmp_path):
    root = tmp_path / "sample payload"
    inventory = []
    for name in ("xwechat.exe", "resources/app.asar", "resources/backend/wechat-backend.exe", "resources/ui/index.html"):
        leaf = root / name
        leaf.parent.mkdir(parents=True, exist_ok=True)
        leaf.write_bytes(name.encode())
        inventory.append({"path": name, "sha256": hashlib.sha256(leaf.read_bytes()).hexdigest()})
    manifest = {
        "format": "nsis-x64", "guid": "8cc38c3a-7dc2-46cb-8c42-91289989b89d", "version": "1.0.0",
        "artifactSha256": "1" * 64, "payloadFiles": len(inventory), "inventory": inventory,
    }
    return root, manifest


def powershell(*args, **paths):
    # A Python child of pwsh can inherit PS 7 modules that shadow Windows PowerShell's Get-FileHash.
    environment = {key: value for key, value in os.environ.items() if key.casefold() != "psmodulepath"}
    environment.update({key: str(value) for key, value in paths.items()})
    return subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", *args],
                          capture_output=True, env=environment, timeout=30)


def run_check(payload, stage="Payload", *options):
    root, inventory = payload
    manifest = root.parent / "inventory.json"
    manifest.write_text(json.dumps(inventory), encoding="utf-8")
    return powershell("-File", str(SCRIPT), "-Stage", stage, "-InstallDir", str(root),
                      "-Manifest", str(manifest), *options)


def test_payload_cannot_substitute_for_installation(payload):
    result = run_check(payload)
    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout)
    assert report["stage"] == "Payload" and report["checkedFiles"] == 4
    assert report["installedVersion"] is None and report["sample"] is None
    assert b"sample payload" not in result.stdout
    previous = payload[0].parent / "previous.json"
    previous.write_bytes(result.stdout)
    rejected = run_check(payload, "Installed", "-Previous", str(previous))
    assert rejected.returncode and b"Wrong previous stage" in rejected.stderr


def test_notebook_default_manifest_is_next_to_checker_not_in_working_directory(payload, tmp_path):
    root, manifest = payload
    checker = tmp_path / SCRIPT.name
    checker.write_bytes(SCRIPT.read_bytes())
    (tmp_path / "setup-inventory.json").write_text(json.dumps(manifest))
    result = powershell("-File", str(checker), "-Stage", "Payload", "-InstallDir", str(root))
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["checkedFiles"] == 4


@pytest.mark.parametrize("change, expected", [
    ("changed", b"Missing or different"), ("missing", b"Missing or different"),
    ("outside", b"Invalid or duplicate"), ("duplicate", b"Invalid or duplicate"),
    ("truncated", b"Invalid NSIS manifest"),
])
def test_payload_rejects_invalid_evidence(payload, change, expected):
    root, manifest = payload
    entries = manifest["inventory"]
    if change == "changed":
        (root / "resources/app.asar").write_bytes(b"different")
    elif change == "missing":
        (root / "xwechat.exe").unlink()
    elif change == "outside":
        entries[1]["path"] = "../other"
    elif change == "duplicate":
        entries[1] = entries[0]
    else:
        entries.pop()
    result = run_check(payload)
    assert result.returncode != 0 and expected in result.stderr, result.stderr
    assert not result.stdout


@pytest.fixture
def sample_profile(payload, tmp_path):
    root, inventory = payload
    profile = tmp_path / "profile"
    account = profile / "output/databases/wxid_c1bench"
    account.mkdir(parents=True)
    (profile / "desktop-settings.json").write_text('{"closeBehavior":"quit","outputDir":""}')
    (account / "account.json").write_text('{"username":"wxid_c1bench"}')
    for name in ("contact.db", "session.db", "message_0.db"):
        (account / name).write_bytes(name.encode())
    manifest = tmp_path / "inventory.json"
    manifest.write_text(json.dumps(inventory))
    return dict(CHECK=SCRIPT, TARGET=root, INVENTORY=manifest, SAMPLE=profile, EDIT=account / "message_0.db")


def test_upgrade_fingerprint_recognizes_legacy_exit_without_overwriting_settings(sample_profile):
    result = powershell("-Command", r"""
        . $env:CHECK -Stage Payload -InstallDir $env:TARGET -Manifest $env:INVENTORY | Out-Null
        $file = Join-Path $env:SAMPLE 'desktop-settings.json'
        $quit = Get-SampleFingerprint $env:SAMPLE $env:TARGET
        Set-Content -LiteralPath $file -Encoding UTF8 -Value '{"closeBehavior":"exit","outputDir":""}'
        $hash = (Get-FileHash -LiteralPath $file).Hash
        $legacy = Get-SampleFingerprint $env:SAMPLE $env:TARGET -BeforeUpgrade
        if ($legacy -ne $quit) { throw 'Legacy exit did not migrate to quit' }
        if ((Get-FileHash -LiteralPath $file).Hash -ne $hash) { throw 'Modified the old profile' }
        Set-Content -LiteralPath $file -Encoding UTF8 -Value '{"closeBehavior":"tray","outputDir":""}'
        if ($quit -eq (Get-SampleFingerprint $env:SAMPLE $env:TARGET -BeforeUpgrade)) {
            throw 'A real close behavior change was missed'
        }
    """, **sample_profile)
    assert result.returncode == 0, result.stderr


def test_current_profile_recognizes_ask_as_distinct_from_quit(sample_profile):
    result = powershell("-Command", r"""
        . $env:CHECK -Stage Payload -InstallDir $env:TARGET -Manifest $env:INVENTORY | Out-Null
        $quit = Get-SampleFingerprint $env:SAMPLE $env:TARGET
        $file = Join-Path $env:SAMPLE 'desktop-settings.json'
        Set-Content -LiteralPath $file -Encoding UTF8 -Value '{"closeBehavior":"ask","outputDir":""}'
        if ($quit -eq (Get-SampleFingerprint $env:SAMPLE $env:TARGET)) { throw 'Lost ask behavior' }
    """, **sample_profile)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("value", ["exit", "invalid", ["tray"]])
def test_current_profile_rejects_unmigrated_or_invalid_behavior(sample_profile, value):
    (sample_profile["SAMPLE"] / "desktop-settings.json").write_text(json.dumps(
        {"outputDir": "", "closeBehavior": value}))
    result = powershell("-Command", r"""
        . $env:CHECK -Stage Payload -InstallDir $env:TARGET -Manifest $env:INVENTORY | Out-Null
        Get-SampleFingerprint $env:SAMPLE $env:TARGET
    """, **sample_profile)
    assert result.returncode != 0 and b"Invalid output directory or close behavior" in result.stderr
    assert not result.stdout


def test_profile_check_detects_data_changes_and_unsafe_install_location(sample_profile):
    result = powershell("-Command", r"""
        . $env:CHECK -Stage Payload -InstallDir $env:TARGET -Manifest $env:INVENTORY | Out-Null
        $before = Get-SampleFingerprint $env:SAMPLE $env:TARGET
        if ($before -notmatch '^[A-F0-9]{64}$') { throw 'Missing fingerprint' }
        if ($before -ne (Get-SampleFingerprint $env:SAMPLE $env:TARGET)) { throw 'Unstable fingerprint' }
        Add-Content -LiteralPath $env:EDIT -Value 'changed'
        if ($before -eq (Get-SampleFingerprint $env:SAMPLE $env:TARGET)) { throw 'Undetected edit' }
        try { Get-SampleFingerprint $env:SAMPLE $env:SAMPLE; throw 'Accepted overlapping paths' }
        catch { Write-Output $_.Exception.Message }
    """, **sample_profile)
    assert result.returncode == 0, result.stderr
    assert result.stdout.startswith(b"Stop: the profile or output is inside")
    assert sample_profile["EDIT"].read_bytes() != b"message_0.db"
