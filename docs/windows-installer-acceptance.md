# Windows installation gate (G0-4)

## G0 Windows candidate

**December 12, 2026 UTC · G0-4 passed in Windows Sandbox for the files below.** [The notebook host blocked Setup](#notebook-launch-and-profile-migration). No release was published. This unsigned Windows x64 1.7.0 candidate (Electron 45.2.1) supersedes the Phase B files. It predates the [status cache](g0-acceptance.md#running-client-check) and [startup navigation](g0-acceptance.md#startup-navigation) fixes. Paths below are relative to `tmp/g0-20261212-01a26a5f/`.

**Transfer only `xwechat-G0-1.7.0-notebook.zip`** for the [clean installation, upgrade and uninstall checks](g0-windows-checklist.md). This six-file kit contains Setup, a synthetic data archive, the installer inventory, a read-only PowerShell checker, checksums and the checklist. The standalone application ZIP is a separate artifact, not the notebook kit.

| Local file | SHA-256 |
| --- | --- |
| `xwechat-G0-1.7.0-notebook.zip` | `7b31a342f07b436861f14aa34a0f0422e27e846109d33e37d10602c87897950a` |
| `Windows-G0-1.7.0/xwechat-1.7.0-Setup.exe` | `3cb174d44dcd7a55b79eff8de12f43f1ed63828d1d941db06efbdfc202f693bf` |
| `final/zip/xwechat-1.7.0-Setup.zip` | `de94a759ddbbff512b4ace28362f667c4a477f26fa6ca747a956ea358b9a703e` |
| `candidate/backend/wechat-backend.exe` | `f7e65a4eecbfa9d62d4272e1294a097bed36bc43d35ccf5fc0465a2c20004f4d` |

### Build and checks

- **Backend.** Initial PyInstaller runs exited with code 1 without a traceback. The cause is undetermined. The successful build separated collection of the generated spec's inputs from a fresh analysis and assembly, using compression level 3. It did not reuse the Phase B executable. The entry point and embedded project modules matched **229** freshly compiled sources. The frozen runtime and isolated maintenance checks passed. Logs: `g04-collect-restart.log`, `g04-fresh-assembly.log`, `verified-bytecode.json` and `g04-backend-smoke.log`.
- **Packaging.** [Archive verification](../tools/verify_windows_package_payload.cjs) checked CRCs and hashed each file against the matching unpacked build. All 389 shared files matched; NSIS has one additional `resources/elevate.exe`. Both ASARs use `src/main.cjs`. Source comparisons covered 33 desktop files, 295 generated UI files, six extra icons, ten backend files and four media-tool files. See `final/{verified-exe,checked-zip}/verification.json` and the matching inventory reports.
- **Stock ZIP.** The original verified ZIP was extracted to a fresh local temp directory. Six launches across four isolated profiles exited normally with the original ASAR unchanged, no forced backend termination and no remaining backend listener. The synthetic account reopened with 601 private messages and four group messages. Private quote/emoji and group mention drafts stayed separate; no send request was made in that test. A controlled HTTP 502 in the wizard showed a failed send-status check while the imported archive remained readable. This was a deliberately failed response, not a WeChat check. The lock test exercised enable, password change, old-password rejection, unlock, disable and reopening. The four sample files retained their hashes. See `stock-{archive,drafts,wizard,lock}/launch.json` and screenshots.
- **Notebook check.** The first kit failed its default-manifest lookup under Windows PowerShell 5.1 and was rejected. The corrected kit passed archive integrity and file-by-file comparison after extraction. Its [checker](../tools/verify_windows_installation.ps1), using the adjacent manifest, verified 390 files in **Payload** mode. The result has no installed version. A second check correctly rejected the existing synthetic ZIP profile as a clean environment. See `g04-kit-recheck-final.log` and `checker-existing-profile.txt`.

No Setup or uninstaller was launched on the development machine. The [disposable Windows checks](#disposable-windows-checklist) ran separately on the notebook. An old executable carrying the same 1.7.0 version is not an upgrade baseline.

### Notebook launch and profile migration

- **Notebook: blocked before Setup.** Windows 11 Pro for Workstations x64 (10.0.26300) reported that Smart App Control could not verify the publisher. The notebook hashes of Setup, its inventory and the bundled checker matched the build machine. The matching Setup has no Authenticode signature. The two `Clean` receipts (16:17:23 and 16:22:23 UTC) have the same location and build, no installed version and zero checked files. Neither is an installation or uninstall result. An independent disposable Windows test cannot change the host result.
- **Windows Sandbox: separate installation check.** The first session checked the default user directory but installed to `C:\xwechat`. Its receipts are excluded. In a new session, the 16:41:38 UTC `Clean` check targeted `C:\xwechat`. The user then installed there. Explorer showed the executable, uninstaller and a desktop shortcut. Subsequent screenshots showed the three sample conversations, the private quote with draft `A`, and the group member mention with draft `B` and four group bubbles. These are draft views, not delivery evidence. See `fresh-clean.json`, `fresh-explorer.json`, `fresh-chat.json` and `fresh-drafts.json`.
- **Fresh installation and default uninstall: passed in the second sandbox.** The app confirmed lock migration. The user confirmed that reopening by shortcut required a password and the three sample conversations were still readable after unlocking. At 17:07:36 UTC the `Installed` check verified version 1.7.0, all 390 expected files, registration, shortcut targets, the uninstaller and the closed profile. At 17:10:17 UTC `Uninstalled` confirmed removal of the checked installation directories, entries and shortcuts with no running client or backend. Both stages matched the original location and Setup. The sample fingerprint was unchanged and independently matched the default test profile, output path, tray setting and four known fixture hashes. See `fresh-lock-enabled.json`, `fresh-lock-restart.json`, `fresh-installed.json` and `fresh-uninstalled.json`. The initial empty wizard screen was not captured.
- **In-place upgrade: passed in a third sandbox.** A new `Clean` check at 17:15:41 UTC preceded installation of the verified 1.6.1 release at `C:\xwechat`. `BeforeUpgrade` recorded 1.6.1 at 17:18:48. After installing 1.7.0 over it, all three conversations reopened without another import. The installed wizard showed the imported account as locally readable, with no live source and sending unchecked. At 17:30:05, `Upgraded` verified 1.7.0, all 390 files, the installation records and the unchanged sample fingerprint. The original UI returned to chat on manual Home visits; the [fix is in source](g0-acceptance.md#startup-navigation), not in this package.
- **Backend lifetime:** the desktop log recorded a stop request and exit code 1 for the legacy backend at 17:18:15.588 UTC. The new backend started 113.656 seconds later and exited with code 0 at 17:29:59.132. The two recorded process starts formed one parent–child chain. No process-stop events were returned, so exit times come from the desktop log. The upgrade check also required both app and backend to have stopped.
- **Default uninstall after upgrade: passed.** A premature check correctly rejected the still-installed app. After the operator uninstalled it, the 17:37:25 UTC check found no remaining installation, registration or shortcut, and the same profile fingerprint. All seven accepted checkpoints used the same target path and candidate hash. The location fingerprint does not uniquely identify a sandbox session.
- **Separate profile test: passed, not an in-place upgrade.** The 1.6.1 release Setup and ZIP matched the published SHA-256 list. The two packages shared 381 identical files; Setup had one additional elevation helper. Two isolated profiles each imported the synthetic account once in the extracted 1.6.1 application. The extracted 1.7.0 application reopened each profile twice without importing. The four sample hashes, 601 private messages and four group messages were preserved. The legacy `exit` setting became `quit`; `tray` stayed `tray`. The 1.6.1 backend was forcibly stopped (exit 1); both 1.7.0 runs per profile exited normally. Neither version left a backend process or listener.
- **Checker fix, not a new kit.** The original checker rejected the valid legacy `exit` value and the current `ask` setting, but accepted an array containing `tray`. The [working-tree checker](../tools/verify_windows_installation.ps1) now compares the migrated value only at `BeforeUpgrade`, recognizes all three current choices, and requires a string. The 13 checker tests passed. For each actual profile, the fingerprint stayed constant across all three launches. These extracted-profile tests used only `Payload` mode. The installation runs above used the original kit checker and the default `tray` setting.

Local records: `tmp/g0-manual-20261212-1600/` — `notebook-*.json`, `installer-signatures.json`, `legacy-setup/verification.json`, `fresh-*.json`, `upgrade-*.json`, `isolated-{tray,exit}-final/launch.json`, `checker-final.xml` and `summary.json`. The [checklist](g0-windows-checklist.md) distinguishes manual observations from the read-only file checks.

## Phase B Windows candidate

**2026-12-12 UTC · G0-4 remains open.** This older unsigned x64 working-tree build is `1.7.0` with Electron `45.2.1`. It is not a published release. Use the hashes below: an older local installer has the same version and filename. Paths here are relative to `tmp/phase-b-progress-01a26a5f/`; `Windows-B-1.7.0/` contains the files, `CHECKS.md` and `SHA256SUMS.txt`. The local `phase-b-checkpoint.json` summarizes the payload comparison and separate test results.

| File | Bytes | SHA-256 |
| --- | ---: | --- |
| `xwechat-1.7.0-Setup.exe` | 496,808,942 | `42e5d2bf22d8911c0505dda8f1d3670423e2e3338bff538a2f3fc0737a986ee4` |
| `xwechat-1.7.0-Setup.zip` | 537,415,440 | `6642b9236c1bc0827ed355f6bb3a0daabface0da7be682119c5c61c56aa51c7c` |
| `wechat_archive_synthetic_demo.zip` | 111,974 | `63746701f3a71f6dc18685f2cbd0843234d42f7d73b11321471740426f9fa3c1` |

### What ran

- **Frozen backend.** Two builds stopped with exit 1 and no Python traceback. The successful staged PyInstaller build reused the completed analysis, listed its implicit `__main__` exclusion explicitly and used compression level 3. No release build script was changed for this workaround. The executable passed startup, snapshot probing, invalid maintenance command rejection and synthetic seal, rekey and unseal. `verified-bytecode.json` checks the packaged discovery, lock and lifecycle modules against source. The disconnected message scheduler is absent. See `backend-staged.log` and `candidate/pyinstaller/backend-smoke-d4qucH/backend-smoke.json`. The [interpreter interruptions](#local-interpreter-interruptions) are not attributed to a particular program.
- **Payloads.** Separate NSIS and ZIP builds used the same frozen backend and generated UI. The [payload verifier](../tools/verify_windows_package_payload.cjs) checked CRCs and every file against the matching unpacked build. The 389 shared files match byte for byte; only NSIS adds `resources/elevate.exe`. The uninstaller entry is present. Both ASARs use `src/main.cjs`. Both outputs matched 33 desktop source files, 295 generated UI files, six additional icons, ten backend resources and four media-tool files. See `final/{verified-exe,checked-zip}/verification.json` and `final/{verified-exe,checked-zip}-inventory.json`.
- **Stock ZIP.** The first candidate could not launch from the checkout volume under the Chromium sandbox. A separately extracted and reverified copy under the Windows temporary directory ran without changing ACLs or disabling the sandbox. The final ZIP used that method. With a new profile and then the same profile, the landing page appeared in 6,982 and 6,308 ms. The close preference persisted. Both quits closed the backend process and loopback port, both processes exited with code 0 and the ASAR was unchanged. The [earlier shutdown failure](#stock-zip-lifecycle-initial-failure) did not recur in this check. See `stock-final-zip/launch.json` and [desktop workflows](phase-b-handoff.md#stock-zip-and-extracted-setup-checks).
- **Reminder timing.** In a separate headless Edge run with the extracted Setup backend, the advance event appeared at the 15-minute boundary and the due event replaced it without manual refresh. See the [full-window test](phase-b-handoff.md#stock-zip-and-extracted-setup-checks). Native Windows delivery remains unverified.

### First installation versus a clean profile

An installation on a development PC tests first installation and **profile continuity**, not independence from development tools or existing data. The [profile selector](../desktop/src/desktop-identity.cjs) chooses `%APPDATA%\wechat-data-analysis-desktop` for source Electron. If that profile has state and `%APPDATA%\xwechat` does not, the packaged app uses the former. A populated `xwechat` profile takes precedence. The configured output folder may be separate. Exit both the source app and its backend and back up the active profile and output before testing. Do not erase a working profile to simulate first use.

The stock ZIP opened one synthetic account from the legacy profile and its custom output folder. After a separate packaged profile was configured, the ZIP opened that profile and showed zero accounts. Six source and profile files were byte-identical across both runs; opening the second profile also left the first profile’s settings unchanged. See `stock-profiles-resolved/launch.json`. This is not an in-place installer upgrade.

The small demo ZIP contains just `account.json`, three synthetic SQLite databases and the archive checksum manifest. The stock backend previewed and imported it into an empty test profile. Before and after restart the GUI showed **601 private messages and four group messages**. The second preview detected an existing account; there was no second import. The app reported no saved database or image key. This exercised the real import APIs and drawer, not the Windows file picker. See `sample-01/sample.json` and `stock-archive/launch.json`.

Use a separate Windows environment for the [installation checks](#disposable-windows-checklist). The following sections are historical evidence, not results for the hashes above.

## Local isolation and early exit reporting

**December 12, 2026 · G0-4 remains open.** The user chose local isolation because no disposable Windows installation was available. No daily profile, installed application or published release was replaced. Evidence here is relative to `tmp/acceptance-20261212-1055/`.

The [desktop verifier](../tools/verify_snapshot_chat_browser.cjs) previously asked Playwright for the process after the application had exited. On an early B6 failure this produced an unrelated `_object` error during cleanup. It now keeps the child handle from each launch, checks the backend log even after early exit, rejects an unexpected exit and reports both verification and cleanup errors. The exit test failed against the original verifier and passed after the change (`b6-closed-{red,green}`). An actual subsequent migration check caught two backend exits with code 0 and a third with code 1 on reopen. See `c2-switch-final/browser.json` and `desktop.log`; the closed port was not counted as success.

Two separate source checks completed on fresh synthetic profiles. The password-lock run (`b6-recheck`) recorded three clean backend exits. The directory move (`c2-reopen-qa`) took 4,480 ms and reopened a verified 602-message ZIP after a cold restart. The failures remain recorded separately. None of these tests started an installer.

The UI copy script ran in a fresh staging tree. The unsigned Electron 45.2.1 x64 shell used `src/main.cjs`; byte comparisons matched all **33** desktop source files, **295** generated UI files and **6** additional export icons. The byte checks passed again after the renderer suspension change. See `shell-{copy,static,audit}-run.log`, `static-audit-inventory.json`, `shell-session-{copy,static,audit}-run.log` and `session-audit-inventory.json`. The [latest desktop checks](phase-b-handoff.md#notification-and-lock-regressions) loaded the second staged UI with source components. Neither shell contained a **frozen backend** and neither executable was launched. Earlier stock ZIP shutdown failure, a current full bundle, clean install, upgrade, uninstall and installed-app acceptance are still open.

The interrupted test runs left 15 disposable fixture directories in this evidence folder. The local cleanup request was blocked. `local-footprint.json` counts 8.76 GiB of allocated space in these directories, accounting for hard links. They are not the daily profile or part of the staged application.

## December 12 source and static recheck

**Gate still open.** The [previous stock ZIP](#stock-zip-lifecycle-initial-failure) failed backend shutdown. The following results are not a retest of that ZIP or an installation. Evidence is under `tmp/acceptance-20261212-0736/`.

- Source Electron moved a [completed 602-message archive](phase-c-handoff.md#c2-output-migration-and-cold-restart) in 4,215 ms and preserved it across restart. The two successful [large-fixture display runs](phase-c-handoff.md#c1-display-latency-after-the-snapshot-read-change) each closed both backends with code 0. The separate `c1-display-after2` run ended with a nonzero second exit and is not counted.
- After the [browser save fixes](phase-c-handoff.md#c2-browser-save-status-and-progress-ownership), the project UI copy script ran in a disposable staging tree. The unsigned x64 Electron 45.2.1 shell used `src/main.cjs`. Byte comparisons against the working tree passed for 33 archived desktop files, 295 generated frontend files and 6 extra export icons. See `shell-save-final.log`, `shell-save-final-inventory.json` and `shell-save-final-check.log`. This static check included **no backend** and the shell was not launched.
- The [source checkpoint](engineering-roadmap.md#source-checkpoint--2026-12-12-utc) and [B1–B6 checks](phase-b-handoff.md#december-12-isolated-acceptance) do not qualify an updated frozen payload, stock ZIP, clean install, upgrade or uninstall. No release was changed.

## Shutdown investigation

The desktop now closes its streams before draining the backend in Electron's [cancellable `will-quit` event](https://www.electronjs.org/docs/latest/api/app#event-will-quit). A signed acknowledgement is not proof of process exit. The acceptance harness checks the backend exit log as well as Electron's exit code and the closed listener. This covers application quit, not a Windows shutdown, restart or sign-out.

The source lock flow produced three clean backend exits, including credential maintenance and a cold restart. The short local minutes run also exited cleanly. Two further two-revision runs ended with code 1 even after the server logged completion; their Python harnesses exited before collecting the browser report. The next traced run completed twice with code 0, but the backend still took about ten seconds to exit after the last service stopped. A repeat passing does not explain the two interrupted runs.

Both snapshot streams left a worker waiting for its ten-second heartbeat after cancellation. Two failing regressions now pass: only the cancelled worker returns, without advancing the snapshot or emitting an event to the other subscriber. With the fix, the two-revision source run closed in **1,076 and 1,026 ms**, and the application-lock run in **1,034 and 1,157 ms**. All five backend processes (including maintenance shutdown) exited with code 0. A separate queue test blocked a real ZIP writer before checksum publication. Shutdown rejected new jobs and waited for that worker. After restart, both jobs were paused; only the explicitly resumed one produced a verified archive.

**Unpacked shell check, not a new ZIP:** before the settings changes, electron-builder produced an unwrapped Electron entry and UI. All 33 desktop source files, 295 generated UI files and 6 icons matched that working tree. This test temporarily paired them with the previous verified frozen backend; its 10 files were returned to the disposable extraction and rechecked. The empty home and connection wizard opened twice. Close behavior persisted, both parent and child exited with code 0, no forced stop was logged, and both ports closed. This does not cover the new Python code in a frozen binary. Local evidence under `tmp/g0-4-stock-launch-20261212/`: `cold-quit-v5/browser.json`, `lock-quit-v6/browser.json`, and `shell-qa-v1/launch.json` with screenshots.

The Python server used to return success after Uvicorn logged a failed lifespan shutdown. It now exits nonzero for failed lifespan or forced shutdown. The service cleanup stack runs the remaining callbacks even when one fails, waits for maintenance to finish and propagates the error. Four regressions in `tests/test_lifecycle_shutdown.py` failed before the fix and passed after it. This source change is not in either earlier package.

After this change, [the 785 MiB source run](phase-c-handoff.md#c1-stream-cancellation-and-cold-restart) closed both backend processes normally. The application-lock rerun (`lock-quit-v9/browser.json`) recorded **993 and 1,480 ms** for two quits, three backend exits with code 0 including maintenance, and no open listener. Earlier interrupted Python runs do not count as passes.

## Settings changes and writer shutdown

Output migration, port changes and the network access setting now request shutdown at the **old** address. They wait up to 45 seconds for a clean exit before changing settings or moving files. An invalid acknowledgement, timeout or nonzero exit aborts the operation before writing a pending migration. If a newly saved setting fails to start, the app reports failures to restore the original backend alongside the original error. Quit waits for ongoing maintenance. Close separate session windows before changing the port; a window on the old origin must not keep polling it.

The first run reproduced a forced stop (child code 1). A separate Windows rename failure came from the fixture's own log file: a seed-only process reproduced it without Electron, and closing its logger released the directory. After the move completed, two background reads reached the new backend **before** desktop approval and correctly received HTTP 423. The fix pauses chat status polling and snapshot subscriptions during the change. It leaves the approval gate intact. Desktop notification streams also disconnect during maintenance, preserving the account's cursor. This reduced the measured source move from 14,916 to 4,906 ms on the same fixture.

The [queued ZIP and cold restart check](phase-c-handoff.md#c2-output-migration-and-cold-restart) covers the real directory switch. The settings failure, port and network access cases are automated tests, not changes to the machine's network configuration. Neither this check nor the earlier unpacked shell includes a current frozen distribution.

**Static checks after settings and window changes:** the unsigned Windows x64 shell used Electron 45.2.1 and the normal `src/main.cjs` entry. All 33 desktop files, 295 generated UI files and 6 icons matched each build's working tree. These temporary directories had no backend and were removed without being launched. The inventories and resource hashes remain under `tmp/g0-4-settings-20261212/` as `shell-inventory.json`, `shell-window-inventory.json` and their `-files.csv` reports.

### Local interpreter interruptions

In the later isolated run the Edge fixture and an independent standard-library clock returned 1 at 10:56:29.182 and 10:56:29.185 UTC, respectively. Two separate clock-only runs also ended before their normal exit callbacks. See `tmp/acceptance-20261212-1055/b4-control.json` and `clock-{1,2}/result.json`. The interruption also occurred outside the application; its cause remains unknown. A later uninterrupted two-stage reminder check does not establish overnight reliability.

The `lock-window-1` backend stopped before readiness. A fresh lock test passed on a separate profile. Two invocations of the project interpreter with `-I -S -X faulthandler` ran only a standard-library clock loop. Both stopped with code 1 and no traceback at 23:08:49 and 23:09:49 local time on December 11. A concurrent Node timer completed. This reproduces the interruption without loading the app, but does not identify its cause or explain the earlier explicit forced shutdown in the stock ZIP. Evidence under `tmp/g0-4-settings-20261212/`: `python-stdlib-only-1.log`, `python-stdlib-only-2.log`, `node-only-1.log`, `lock-window-1/desktop.log` and `lock-window-2/browser.json`.

On December 12 the [reminder recheck](phase-b-handoff.md#b4-interrupted-runs-and-recovery) ran alongside a separate `-I -S -X faulthandler` process importing only `time`. The Node parent observed the clock exit at 10:25:25.403 UTC and the app at 10:25:25.405 UTC. Both returned 1 with empty stderr. The clock had printed 40 of its planned 100 samples. See `tmp/acceptance-20261212-0736/{observe-two.cjs,b4-control.json,b4-clock-control.log,b4-edge-control.log}`. The observed exit notifications were 2 ms apart; that does not establish who or what caused them. Three separate reminder database copies subsequently passed recovery. This is not evidence of a successful uninterrupted or installed run.

## Stock ZIP lifecycle: initial failure

The earlier refreshed ZIP below was extracted and compared with all 389 files in its unpacked baseline. The first launch under the repository inherited an ACL that Electron reported as incompatible with its Windows sandbox. A fresh extraction in the normal Windows temporary directory worked without changing permissions or disabling the sandbox. A separate preflight confirmed that the temporary profile, session, cache and application paths stayed outside the daily profile. The stock ASAR entry was not replaced.

The home screen and empty connection wizard loaded twice. The application retained the selected close behavior and both backend listeners closed. However, both Electron exits with code 0 concealed **backend exit code 1**. The normal quit handler called the same process-tree terminator used for an emergency stop. The ZIP lifecycle check therefore failed. See `tmp/g0-4-stock-launch-20261212/base-gui-v1.log` and `base-gui-v2/home/AppData/Roaming/xwechat/desktop-main.log`.

For the next stock ZIP, repeat the two launches and verify authenticated shutdown, a zero exit code from the actual backend and no remaining listener. Cleanup must wait for accepted writers. Closing to the tray is not a quit. Separate desktop tests cover rejected receipts, a slow backend and repeated quit requests. They do not replace the clean installation, upgrade or uninstall checks.

## Refreshed Windows candidate

The Windows x64 **1.7.0** candidates were rebuilt in a new staging directory with Electron **45.2.1**, electron-builder **26.18.0**, and PyInstaller **6.22.3**. They include the later B3 [counts and navigation](phase-b-handoff.md#b3-message-counts-and-unfiltered-conversation-navigation), [portraits](phase-b-handoff.md#b3-conversation-portrait-states), and [group-video attribution](phase-b-handoff.md#b3-native-group-video-sender-counts) changes; C1 [search-index retirement and status](phase-c-handoff.md#c1-whole-profile-storage-with-active-search); and C2 browser [picker errors](phase-c-handoff.md#c2-edge-directory-picker-and-baseline-errors), [save isolation](phase-c-handoff.md#c2-immediate-browser-save-isolation), and [confirmation retry](phase-c-handoff.md#c2-immediate-incremental-save-acknowledgement). They predate the [WeClone CSV fixed-layout correction](phase-c-handoff.md#weclone-csv-fixed-layout-and-upstream-import) and the [minutes decision and source-attribution correction](phase-c-handoff.md#c2-minutes-with-real-local-inference).

| Candidate | SHA-256 | Verified payload |
| --- | --- | --- |
| `tmp/g0-4-refreshed-candidate-20261211/nsis/xwechat-1.7.0-Setup.exe` | `8b68086a7a7e1b1b457cf9fe2871104e4b52f14a113ca4590c17b90ee3e6ece2` | 390 files |
| `tmp/g0-4-refreshed-candidate-20261211/zip/xwechat-1.7.0-Setup.zip` | `5d416cf558437de338fbd1d3184f7d4723bea98192e1c2273517eaeec141738d` | 389 files |

Each extracted inventory matched its own unpacked baseline. The **389** shared files were byte-identical; only NSIS includes `resources/elevate.exe`. Verification also compared all **295** regenerated Nuxt files, **6** stable WeChat icons, **33** desktop source files in the ASAR, **23** frozen Python modules, and **8** offline HTML assets with current inputs. The stock ASAR retains `src/main.cjs`. Both formats carry the same frozen backend (`2e3858eff57d45627200dd7869eda474f71f4bf52a8722e4c5a6a56a280f2902`). The build's frozen smoke passed the native snapshot probe and private seal, rekey, and unseal operations. The NSIS bootstrap is x86; the desktop and backend are x64. All three executables returned `NotSigned`; the hashes identify the artifacts, not their publisher.

Edge **159.0.4402.55** loaded the **extracted NSIS UI** from its matching frozen backend. Two exports each wrote **601** synthetic messages: in one case the backend committed before the reply was lost; in the other case the first commit never reached it. Both explicit retries sent only the original bodyless confirmation, without another download or changes to file hashes or modification times. This used real origin-private browser files and deliberately intercepted the first confirmation; it was not a native folder-picker run. The frozen backend denied protected access before signed startup approval and closed its loopback port after an authenticated shutdown.

A separate frozen-backend HTTP run checked B3 and C1 on another synthetic profile. In a group with four messages and two videos, the statistics attributed two messages to each sender and the peer filter returned only the peer's text and video. Three verified WAL changes advanced to revision 4; the settled snapshot and full-text index counts were both **1 → 2 → 3 → 3**, and the first generation's index no longer existed. The backend again exited cleanly and closed its port. This checked the frozen endpoints and on-disk retention, not the installed B3 drawer or long-running production storage.

Inventory and source receipts are in `tmp/g0-4-refreshed-verify-20261211/` (`verification-nsis/verification.json`, `verification-zip/verification.json`, `verified-current-sources.json`, `verified-frozen-sources.json`, and `verified-pe-metadata.json`). Build logs, staging configs, and the local freeze-test driver are under `tmp/g0-4-refreshed-candidate-20261211/`. See `frozen-c2-immediate-confirmation/` for browser and lifecycle receipts, and `frozen-b3-c1-r2/` for `snapshot-and-details.json` and the second lifecycle receipt.

No existing installation was changed and nothing was released. The new packages have not passed clean install, upgrade, uninstall, stock ZIP launch, or antivirus acceptance. The previous B6 test used a wrapped package and is not acceptance of this stock candidate.

## Earlier C2 layouts candidate

This earlier Windows x64 `1.7.0` pair is superseded by the refreshed candidate above. It first included all three C2 export layouts and explicit queue settings recovery. It was built with Electron **45.2.1** and PyInstaller **6.22.3**. The isolated staging directory used the production resource filters and UI copy order: **295** generated Nuxt files plus **6** stable WeChat assets, including icons needed by standalone HTML exports. No installed program or release was replaced. This pair predates the later B3 repairs to [message counts and navigation](phase-b-handoff.md#b3-message-counts-and-unfiltered-conversation-navigation), [conversation portraits](phase-b-handoff.md#b3-conversation-portrait-states), and [group-video sender counts](phase-b-handoff.md#b3-native-group-video-sender-counts), and the C1 [search-index retention and status repair](phase-c-handoff.md#c1-whole-profile-storage-with-active-search).

They also predate the C2 [browser directory-picker error handling](phase-c-handoff.md#c2-edge-directory-picker-and-baseline-errors), [immediate browser save isolation](phase-c-handoff.md#c2-immediate-browser-save-isolation), and [confirmation-only retry](phase-c-handoff.md#c2-immediate-incremental-save-acknowledgement).

| Earlier artifact | SHA-256 | Verified payload |
| --- | --- | --- |
| `tmp/g0-4-c2-candidate-20261211/nsis/xwechat-1.7.0-Setup.exe` | `e18bc29d466ebe890827a81d22696516b9868d0fe28a3363d754b5b129dac838` | 390 files from the embedded Windows x64 payload |
| `tmp/g0-4-c2-candidate-20261211/zip/xwechat-1.7.0-Setup.zip` | `6d2514e1496d6a8f686b38f2fd0bc2ca674c5d33282ef0fe4cb2a15f390040e7` | 389 files in the standalone archive |

Each artifact's complete extracted inventory matches its own unpacked output. The **389** shared files match byte for byte; only NSIS adds `resources/elevate.exe`. Both packages contain the same frozen backend (`e58af2c386471df487db10e98de005c22fafefd9549be8901223027649ff0dfa`). All staged UI files, six key ASAR modules, twelve frozen Python modules, and the bundled offline HTML runtime match the current source or freshly generated assets. The stock ASAR retains `src/main.cjs`. The installer bootstrap is x86; its packaged app and backend are x64. Setup, Electron and the backend are not Authenticode-signed.

Edge opened the UI **from the extracted NSIS payload**, served by its matching frozen backend. Malformed settings rejected submission with HTTP **409** and left no job behind. The user-selected limit persisted, and the browser then downloaded a **By file type** JSON export and a **Root documents** HTML export. Both contain **601** synthetic messages and passed checksum verification. The HTML ZIP includes all **13** required icons, and a separate offline Edge run opened its index and conversation without failed resources or JavaScript errors. The frozen backend enforced startup approval and exited cleanly after signed shutdown; its port closed. The same extracted binary separately passed the B4 reminder receipt regression with a fixture presenter, not a native Windows banner.

Evidence under `tmp/g0-4-c2-candidate-20261211`: `verification-nsis/verification.json`, `verification-zip/verification.json`, `verified-current-sources.json`, `verified-frozen-bytecode.json`, `verified-frozen-html-runtime.json`, `verified-pe-metadata.json`, `frozen-c2/browser.json`, `frozen-c2/archive-check.json`, `frozen-c2/offline-edge.json`, `frozen-c2/frozen-lifecycle.json`, and `frozen-b4/receipt-backend.json`. The build and current package tests did not launch the stock Setup, uninstaller, or standalone ZIP desktop program.

## Earlier refreshed candidate (before C2 layouts)

The refreshed `1.7.0` Windows x64 builds include the source changes made after the first candidate: C1 account handoff, C2 type-only minutes, and B4 receipt-bound acknowledgement. Nuxt regenerated 45 routes. PyInstaller rebuilt the backend and passed the native snapshot probe and private seal, rekey and unseal smoke. No release or installed directory was replaced.

These artifacts predate the later C2 chat export layouts and queue settings recovery. They are not evidence that those changes work from an installed application.

| Current artifact | SHA-256 | Verified payload |
| --- | --- | --- |
| `tmp/g0-4-current-candidate/nsis/xwechat-1.7.0-Setup.exe` | `496028f076b77cc3ac1f36ad1b61ad259c9e237156e3e2599c8a561e5e4fb9cd` | 384 files, x64 payload within the NSIS bootstrap |
| `tmp/g0-4-current-candidate/zip/xwechat-1.7.0-Setup.zip` | `45e7c07cd7a880c7b0987571ef84ee7d8999428ed8319d63112b2c505b2ba5cf` | 383 files, standalone archive |

Each extracted payload matched its own unpacked baseline. The 383 shared files matched between formats; `resources/elevate.exe` was NSIS-only. All 295 UI files matched the freshly generated Nuxt output, critical desktop ASAR modules matched source, and the two bundled backend hashes matched the smoke-tested executable. The extracted backend's B4, C1 and C2 modules matched bytecode compiled from current source, including the changed ACK and minutes routes; `win32timezone` was present. The stock ASAR did not include the fixture entry. Setup, desktop and backend were not Authenticode-signed.

The backend extracted from the NSIS payload passed the actual B4 queue and ACK flow against one synthetic account. It denied protected HTTP before signed startup approval and exited with code zero after signed shutdown. The desktop consumer used a fixture OS presenter: a rejected reminder stayed queued, and both stages were retired only after acceptance. A separate scratch B6 package with the same backend passed password enable, wrong-password rejection, tray relock, automatic WAL recovery in both windows and locked cold restart. Its only ASAR differences were the disposable test entry and the `main` field pointing to it. Neither test executed the stock installer, uninstaller or ZIP GUI or showed a native Windows reminder.

Evidence under `tmp/g0-4-current-candidate`: `verification-nsis/verification.json`, `verification-zip/verification.json`, `verified-current-sources.json`, `verified-frozen-bytecode.json`, `verified-pe-metadata.json`, `frozen-matter-receipts/receipt-backend.json` and `wrapped-b6-gui/browser.json`. The wrapped ASAR comparison is `tmp/b6-packaged-current-candidate/verification.json`.

To rerun the frozen reminder check against the already inspected NSIS payload, use a new output directory:

```powershell
$root = (Resolve-Path tmp/g0-4-current-candidate).Path
$backend = Join-Path $root 'verification-nsis/payload/resources/backend/wechat-backend.exe'
.venv\Scripts\python.exe tools/verify_matter_restart.py --native-receipts --frozen-backend $backend `
  --output (Join-Path $root 'frozen-matter-recheck')
```

## Previous candidate and inspection procedure

The preceding `xwechat` 1.7.0 Windows x64 candidates used the production packaging rules, Electron 45.2.1, and the UI and backend from that round. Their evidence remains under `tmp/g0-4-current-nsis`. Those binaries do not contain the later C1, C2 and B4 changes.

| Artifact | SHA-256 | Verified payload |
| --- | --- | --- |
| `tmp/g0-4-current-nsis/dist/xwechat-1.7.0-Setup.exe` | `479cc1bcc2602c474cd8cdcfca3620898fd5744168200cc8009488307df63104` | NSIS-3 Unicode wrapper, embedded uninstaller entry and x64 `app-64.7z`. All 384 files matched `win-unpacked` by path and SHA-256. |
| `tmp/g0-4-current-nsis/portable/xwechat-1.7.0-Setup.zip` | `31fbbc338895ec2b02f605a37c392eff55c2a4080397d7421120560a00323945` | Standalone ZIP. All 383 files matched its `win-unpacked` by path and SHA-256. |

Both archives passed integrity checks. Their shared files were byte-identical; the NSIS payload alone includes `resources/elevate.exe`. Both ASARs use `src/main.cjs`; no fixture bootstrap or known profile paths were found. The Setup metadata reads 1.7.0; its NSIS bootstrap is x86 while both the app and backend in the payload are x64. The Windows Authenticode result for Setup, desktop and backend was `NotSigned`. The hash verifies artifact identity, not publisher identity.

The backend **extracted from the NSIS installer** also passed an isolated loopback run: health 200, cold protected access 423, wrong key 403, accepted key 200, relock 423, and authenticated shutdown with a clean exit. No staged process was left running. This run did not execute Setup, the uninstaller or the unmodified desktop GUI. The [wrapped package GUI check](phase-b-handoff.md#b6-wrapped-package-gui-and-live-snapshot) remains separate.

Evidence: `tmp/g0-4-current-nsis/build.log`, `portable-build.log`, `verification-nsis/verification.json`, `verification-zip/verification.json`, `inspection-final/pe-metadata.json`, and `frozen-backend-lifecycle-Jg2Lmz/frozen-backend-lifecycle.json`, all under the same staging root.

The verifier takes the matching `win-unpacked` directory and writes its evidence to a new inspection directory. It fails on a payload mismatch, missing required files, the fixture entry or known profile paths; it never launches the candidate. With 7-Zip installed, run it from the repository root:

```powershell
$root = (Resolve-Path tmp/g0-4-current-nsis).Path
$sevenZip = Join-Path $env:ProgramFiles '7-Zip\7z.exe'
node tools/verify_windows_package_payload.cjs $sevenZip (Join-Path $root 'dist/xwechat-1.7.0-Setup.exe') `
  (Join-Path $root 'dist/win-unpacked') (Join-Path $root 'nsis-recheck')
node tools/verify_windows_package_payload.cjs $sevenZip (Join-Path $root 'portable/xwechat-1.7.0-Setup.zip') `
  (Join-Path $root 'portable/win-unpacked') (Join-Path $root 'zip-recheck')
```

To rebuild instead of reinspecting, reuse the staged configuration from `electron-builder.staging.json` or `electron-builder.portable.json`, set `directories.output` to a fresh directory, and run the local `electron-builder` CLI with `--win nsis` or `--win zip`, `--x64 --publish never`. Keep the frozen backend and generated UI paths pointed at the same revision.

## Disposable Windows checklist

1. Install the NSIS candidate in a disposable Windows session. Check the installed version and launch from the installed shortcut; confirm the backend, connection wizard, chat and application lock with synthetic data.
2. In a separate test, upgrade from a trusted earlier version (not a second copy of `1.7.0`) with a synthetic profile. Confirm that the upgrade preserves the profile and output location and that the two backend processes do not overlap.
3. Run the default uninstall. Check that program files, shortcuts and installation records are removed, the backend has exited, and the synthetic profile/output data are retained. Do not select app-data deletion for this test.
4. Extract and launch the standalone ZIP from a separate disposable run. Verify its first launch and normal exit independently of Setup.

**Completed for the [G0 candidate](#g0-windows-candidate) only.** See [the installation and upgrade receipts](#notebook-launch-and-profile-migration) and the separate [stock ZIP check](#build-and-checks). A new build needs its own results.
