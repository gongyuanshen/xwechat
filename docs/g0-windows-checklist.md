# G0-4 notebook check: xwechat 1.7.0 for Windows x64

Use a disposable Windows session with **no daily profile or live WeChat account**. This is an unsigned local candidate. Extract the notebook kit once. Keep the small `wechat_archive_synthetic_demo.zip` **zipped**. It contains test data, not the application. Do not start the portable app before the clean installation test.

The PowerShell checker reads files, registration and shortcuts. It never starts Setup, uninstalls the app or edits profiles. JSON output describes only the named check. Record the visible results separately. If any step fails, stop and keep the error; do not clear data to get a pass.

**If Windows blocks Setup:** record the Windows build and exact message. Repeat `Clean` with a different output filename (for example, `after-block.json`). A second clean result means the installation is still untested. Start any [Windows Sandbox](https://learn.microsoft.com/en-us/windows/security/application-security/application-isolation/windows-sandbox/windows-sandbox-configure-using-wsb-file) run from step 1 with its own receipts, a local working copy of the kit and no live account. Save results before closing the disposable session. A sandbox result does not clear the host block.

## 1. Before Setup

Open **64-bit Windows PowerShell** in the extracted kit directory. Use the same Windows account, folder and installation path throughout. Choose a new local installation path outside both the kit and the data directory.

```powershell
$dir = Join-Path $env:LOCALAPPDATA 'Programs\xwechat'
$dir
Get-Content -LiteralPath .\SHA256SUMS.txt | ForEach-Object {
    $hash, $file = $_ -split '  ', 2
    if ((Get-FileHash -Algorithm SHA256 -LiteralPath $file -ErrorAction Stop).Hash -ne $hash) { throw "Mismatch: $file" }
    "Verified: $file"
}
.\verify_windows_installation.ps1 -Stage Clean -InstallDir $dir > clean.json
Get-Content .\clean.json
```

Continue only if you see the `Clean` receipt. The location fingerprint includes the install path. To use a custom directory, choose it **before** this check and select the exact same directory in Setup. If the installed path differs, repeat from a fresh snapshot instead of editing the receipt. It checks for the product's registrations, standard shortcuts, install directory, running application/backend and known profile directories. It does not prove that the whole OS is pristine. An existing source or ZIP profile is a **continuity test**, not a clean install.

## 2. Install, exercise and quit

1. Open `xwechat-1.7.0-Setup.exe`. Choose current-user installation, the exact path printed by `$dir` and the standard shortcuts. Open the installed shortcut, not a development copy.
2. Confirm an empty connection wizard. Return home and import `wechat_archive_synthetic_demo.zip` as an account archive once. Expect `wxid_c1bench`, three databases and no media. Stop if asked to replace an account.
3. Confirm that local reading works independently of sending. Open **Synthetic C1 peer** (601 messages) and **Synthetic B3 group** (4 messages, 2 members). Switch between a private quote draft and a group mention draft without sending. Do not run live checks or enable automatic replies. If Home immediately reopens chat in this kit, turn off the startup preference to open the wizard. The [source fix](g0-acceptance.md#startup-navigation) is not in the original installer.
4. On this disposable profile, enable the app lock with a temporary password. Verify lock, unlock and restart. Disable it with the same password before checking the sample files. Never use a real password.
5. Quit completely, including the tray. Reopen by shortcut and check the same account and output location. Quit again. Keep the profile, close behavior and sample unchanged until the next check.

```powershell
.\verify_windows_installation.ps1 -Stage Installed -InstallDir $dir -Previous .\clean.json > installed.json
Get-Content .\installed.json
```

Expect version `1.7.0` and 390 checked files. The script checks registered paths, shortcut targets, the uninstaller, every expected program file and the closed synthetic profile. It records hashes, not personal paths or message contents.

## 3. Default uninstall

**Uninstall the tested copy in Windows Installed Apps first. Keep application data.** The checker does not uninstall anything. Wait for the uninstaller to exit, then run:

```powershell
.\verify_windows_installation.ps1 -Stage Uninstalled -InstallDir $dir -Previous .\installed.json > uninstalled.json
Get-Content .\uninstalled.json
```

Expect no installation directory, standard shortcuts, registrations or running app/backend. The profile and output location, close behavior, account metadata and three synthetic databases must match the installation receipt.

## 4. Separate upgrade test

Use a separate disposable snapshot with a trusted **strictly earlier** xwechat release and the same synthetic account. A second 1.7.0 build is not an upgrade. If no earlier release is available, mark this check **not run**. Use the earlier release's actual installation path for `$dir`.

The original 1.7.0 notebook kit supports the default `tray` behavior for this test. For profiles using legacy `exit` or current `ask`, the original checker can report a false failure. Use the [corrected checker](../tools/verify_windows_installation.ps1) throughout that run with the original manifest and Setup; record its hash separately. Do not edit the profile to satisfy a checker.

- Fully quit the earlier release. In the new kit folder run:
  ```powershell
  .\verify_windows_installation.ps1 -Stage BeforeUpgrade -InstallDir $dir > old.json
  Get-Content .\old.json
  ```
- Run the new Setup in place. Check for overlapping backends during the transition separately; the checker only observes the closed state. Launch by shortcut and confirm the same account, profile settings, output location and chat history **without another import**. Quit fully.
  ```powershell
  .\verify_windows_installation.ps1 -Stage Upgraded -InstallDir $dir -Previous .\old.json > upgraded.json
  Get-Content .\upgraded.json
  ```
- After a normal uninstall, repeat step 3 with `-Previous .\upgraded.json`.

Record Windows version, the setup SHA-256, each JSON receipt and which manual steps passed, failed or were not run. Do not share passwords or personal profile contents. This checklist does not cover live WeChat actions.
