# UI and search regression guide

Use one new portable Windows build with the synthetic accounts. Never install it over a regular copy or point it at an existing data directory. This guide concerns local UI behavior, not model quality, live messaging or installer upgrades.

## Reproduce

Start at the repository root on Windows x64 with the project's Python environment (including PyInstaller), installed frontend and desktop dependencies, Playwright and 7-Zip. Use a commit that includes the complete change. The build checks out that commit into a fresh directory under `tmp`, links only installed dependencies, generates the UI, freezes the QA backend, packages Electron and compares every file from the ZIP against `win-unpacked`. Its temporary Node dependency junctions point at the author's dependency trees, not copies.

```powershell
$ErrorActionPreference = 'Stop'
$run = [guid]::NewGuid().ToString('N')
$sha = git rev-parse HEAD
$build = Join-Path $PWD "tmp\ui-$run"
$check = Join-Path $env:TEMP "xwechat-ui-$run"
$sevenZip = 'C:\Program Files\7-Zip\7z.exe'
New-Item -ItemType Directory -Force (Split-Path $build) | Out-Null
node tools/ui_search_qa/build.cjs $sha $build $sevenZip
if ($LASTEXITCODE) { throw 'QA build failed' }
$zip = Join-Path $build "xwechat-ui-search-qa-$($sha.Substring(0,10)).zip"
node tools/verify_windows_package_payload.cjs --ui-search-qa $sevenZip $zip "$build\electron\win-unpacked" $check
if ($LASTEXITCODE) { throw 'QA payload mismatch' }
node tools/ui_search_qa/verify.cjs $check
if ($LASTEXITCODE) { throw 'Desktop regression' }
```

Pass the absolute path of the Playwright module as the last argument if it is not in Node's module search path. The second verification creates a clean extraction outside the repository so Chromium can use the standard Windows sandbox. The runner requires an unused profile, exercises both entry points and 26 round trips, saves screenshots under `steps`, and checks the attachment text width with a 520 px session list. For manual checks, extract **the same ZIP** to a separate empty writable folder under the user profile, run `xwechat-ui-search-qa.exe` and keep that directory in place. Close the automated run before opening the manual one.

- QA identity: `com.xwechat.uisearchqa`, loopback port `21783`, separate `QA-profile/desktop` and `QA-profile/data/output` next to the executable. Only use synthetic data. The application is not a general-purpose installer.
- `resources/qa/build.json` records the source commit and fixture digest. Compare the extracted inventory, ASAR identity and synthetic oracle with `verification.json` and `resources/qa/expected.json`. The sample SQLite stores and media are created locally at first launch. The old R2 fixture is not used or changed.
- The QA backend disables external provider calls and real sends. Network, startup and data-location changes are blocked. The supported local workflows include search and navigation, extraction of the designated TXT, and one selected conversation in a ZIP. A blocked capability is not a successful send, inference or backup. The OCR row is a precomputed, source-bound fixture; no recognition model is shipped for this check.
- For source regression, run `.venv\Scripts\python.exe -m pytest -q tests tools/tests`, `npm.cmd --prefix frontend test`, `node --test desktop/tests/*.test.cjs` and `npm.cmd --prefix frontend run generate`. Use a new private data root, its own output directory and env file. The root `tests` suite is local and may not exist on a clean checkout. Do not silently omit it from reported coverage.

## Checks

1. **U0–U1, files.** In A, open Files. Search `青杉`, choose file, and set both dates to 2025-06-18. The first two filenames are identical but refer to different originals. Open ranks 12 and 13; go to the second 40-item page for ranks 42 and 43. The expected local IDs are 88, 87, 58 and 57 respectively, alternating between `wxid_design` and `wxid_linzhou`. Compare the full anchors, not the suffix alone. Each original must be visible and highlighted. Return to the same filters, row, relative scroll offset and focused action.
2. **U2, combined matching.** Before extraction, `青瓦` finds the TXT by name, while `青瓦 白桦` does not. Extract its text explicitly, view the full text and query both words again. The file now matches once across name and body. Neither search nor pagination should start extraction or OCR. Check both a recognized image and an unrecognized image.
3. **U3, layout.** In A move Files to position two, remove Moments, add Matters and Annual summary, then search. Switch to B and restart. The same order should remain, but not the query. Open Annual summary from its new position and return. Restore defaults in B and check A. Also save an empty list and a fully pinned list. More, account, privacy and settings must remain reachable. Invalid preference data and write failures are errors, not first launch.
4. **U4, all groups.** Search `松针` from chat and from All Content. Compare all seven identities and matched fields with the oracle. The contact has a namesake; the favorite and Moments post lie beyond the initial page. The post ID is the string `9007199254740993`. The saved note and favorite open separate records. Repeat the date-and-file walk from step 1 using Files only; three preview rows expand to 20, then 40 and 45. Returning must not fetch page one. B has its own same-named file. The materials-only account can access its note without a chat database.
5. **U5, actions.** Check Ctrl+F, Ctrl+K, Shift+Enter, right-click, date and type filters, first message and first message in a shard. Check a pop-out with failed statistics; it cannot switch accounts. Check Agent history, tools, return and AI settings. Simulate approval and needs-review notification inputs separately; verify the focused record filter. Do not resend an uncertain operation. In the design conversation, choose Details → Export selected chats → JSON → add to background queue. Check More → Export jobs and the actual ZIP: only A's `wxid_design` and 25 messages.
6. **U6, narrow windows and failures.** Check Chat, Contacts, Local Folders, Matters, Search and Settings in both themes at 980×700 and 1200×800. Include 1001 and 1051 px widths, a long list and 300/520 px session columns. Check media and Agent panels, the message composer and attachment text, including after image layout. Exercise lock and restore invalidation, stale responses, privacy, missing databases, an index rebuild, unreadable data, no matches and an original removed after search. Only the affected group should retry. Use disposable copies for destructive negative fixtures. Record the build, steps, expected and observed result, evidence, and retest for each failure.
