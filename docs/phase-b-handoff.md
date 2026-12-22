# Phase B development handoff

## Resume point

See the [roadmap](./engineering-roadmap.md#current-execution-order), [B1, B2 and B6 Windows acceptance](#b1-b2-and-b6-windows-acceptance), [B3 walkthrough](#b3-a4-and-a5-source-walkthrough), [B4 scheduled messages, ordered batches and reminders](#b4-scheduled-and-multi-part-sends) and [B5 source checks](#b5-source-acceptance).

### B1, B2 and B6 Windows acceptance

**2026-12-13 UTC · Development acceptance passed.** The three features ran together on Windows with generated Nuxt assets, synthetic accounts and disposable profiles. All packaged results here use the same r3 build. Its [test wrapper](../tools/build_packaged_lock_fixture.cjs) changed the entry point and added a profile launcher; 153 files matched the stock archive. The wrapper is not an installed build. No real WeChat messages were read or sent, no model ran and the daily desktop process stayed running.

- **B1 — filters and popups.** The old filter remained effective without exposing either list. Import was explicit. Unconfigured accounts still inherited the original rules; a fresh rule applied only to the selected account. The packaged run checked five positions, then unmasked and masked live previews. All 28 native window samples were visible, topmost and non-focusable. Privacy withdrew the original preview in 18 ms. The tray tooltip, menu and overlay API reported 1 → 2 → 0 unread messages.
- **B1 — Windows notifications.** The settings test and two fixture messages received native acceptance. Windows history showed only `xwechat` and `有新消息` for the two messages. Changing privacy removed the first entry. A late activation of its recorded tag did not navigate. Activating the second tag restored the minimized app from Search to the correct chat at revision 3. The test called the [Windows notification callback](https://learn.microsoft.com/en-us/windows/win32/api/notificationactivationcallback/nf-notificationactivationcallback-inotificationactivationcallback-activate), not the shell's click gesture. One test entry remained after callback activation. Cleanup removed it from the QA identity only and verified an empty history.
- **B2 — controls and windows.** The real tray menu showed the new mute checkmark and opened Settings with the corresponding banner. The native close dialog exercised Cancel, remember Tray, and Quit; the process exited with code 0. Group and private windows kept separate drafts, themes and pinned identities through A → B → A. Reopening the group did not duplicate its window. Neither window issued refresh commands. Guarded Windows input checked shortcut conflict, replacement, release and silent restart.
- **B6 — lock and recovery.** Tray locking removed a 30-second, non-focusable topmost preview in 61 ms. The matching Windows history entry was gone at the 852 ms check. Requests returned HTTP 423; both windows were hidden. Wrong-password rejection, rotation, locked startup, disable and restart passed. The source run observed the real Windows idle transition: access remained open at 300 seconds and was locked at 301 seconds with no input resets. Both drafts and the published message survived unlocking.

#### Defects fixed during acceptance

- **Window stacking.** In the affected shell state a blank Electron window reproduced the loss of the native topmost flag. On the same non-focusable window, `floating → pop-up-menu → floating` produced `off → on → off`. Electron's [Windows implementation](https://github.com/electron/electron/blob/v45.2.1/shell/browser/native_window_views.cc#L1103-L1123) positions the default level behind the taskbar. The Windows popup now selects the explicit popup level before `showInactive()`. Work-area bounds, privacy revocation and the original topmost assertion are intact.
- **Port selection.** The OS allocated 6679. HTTP health succeeded but Fetch rejected the lock handshake. The desktop, acceptance proxy and fixture now share the [Fetch restricted ports](https://fetch.spec.whatwg.org/#port-blocking). Automatic selection skips them. The packaged settings IPC rejected 6679 without changing the running backend.
- **Repeatability.** The standard `--popouts` route now includes a group, opens it twice and checks both independently bound windows through the account round-trip. The [existing private-window checks](#source-electron-dual-window-acceptance) still run.

#### Evidence and scope

The run index is `tmp/b126-live-01a27076/verified-runs.json`. It records the SHA-256 of each of nine reports (four source and five packaged), with 16 clean backend exits. No page or protocol errors or manual refresh requests were recorded. Browser HTTP errors were limited to missing synthetic avatars. The following paths are relative to that evidence directory:

| Area | Evidence |
| --- | --- |
| B1 | `b1-source-corrected/browser.json`, `b1-packaged-tray-r3/{browser.json,tray.json,*.sample.json}`, `b1-packaged-os-r3/native.json` |
| B2 | `b2-source-dual/browser.json`, `b2-packaged-dual/browser.json`, `b2-packaged-r3/extended.json`, `b2-os-shortcut-final/browser.json` |
| B6 | `b6-packaged-cross-r3/browser.json`, `b6-os-idle-final/browser.json` |
| Reproductions | `b1-source-recheck/desktop.log` (port), `b1-packaged-tray-2/top-left.sample.json` and `tests/test-style8.json` (layer) |
| Regression | `desktop-final.log` (297), `ui-node.log` (96), `ui-vitest.log` (1,696), `final-python.log` (189 focused Python tests) |

The tests used a separate notification identity. Electron still changed a per-user shortcut and activation path. Both were restored to their pretest values and checked (`restored-shell.json`). The pre-existing shortcut already targeted a missing temporary executable; restoration did not repair or replace it. No installer ran.

### B1, B2 and B6 development checks

**2026-12-13 UTC.** The source runs used generated Nuxt, Electron 45.2.1, a loopback backend, synthetic message databases and disposable profiles. Paths in this section are relative to `tmp/b124-01a27076/`. No real WeChat account, message send, friend operation or model inference was used.

| Feature | Observed result | Local evidence |
| --- | --- | --- |
| B1 | The old blacklist was hidden until explicit import. The picker saved both lists. Five positions showed non-focusable popups. Privacy mode withdrew the original preview in 14 ms; the next preview contained neither name nor text. Clicking opened revision 3. The real tray tooltip, menu and overlay calls recorded 1 → 2 → 0. Mute, hide, Settings and unmute used menu callbacks, not physical clicks. | `b1-source-r2/browser.json`, `legacy-hidden.png`, `filters.png`, `masked.png` in that directory |
| B2 | Ctrl+K, arrows, filtering and Enter selected the requested chat. Across A → B → A the old lists stayed hidden, fresh rules stayed separate and stale reads and writes failed. The pinned window retained its draft, matched the main window's message ID and generation and made zero watcher commands. Footers fit at 420 and 560 px. | `b2-source-r2/browser.json` |
| B2 Windows shortcut | Guarded, software-generated Windows input exercised conflict rejection, hide/show on the same renderer, replacement, release and silent startup. The test checked the foreground witness before sending each fixed shortcut. | `b2-hotkey-r2/browser.json` |
| B6 password | Wrong password, tray lock and cold startup denied access (HTTP 423). The lock withdrew a 30-second B1 popup in 48 ms. Both windows were hidden and content-protected. The old password failed after rotation; the new password restored both drafts. After disable, restart recovered the same revision-2 message without a password. Six backend exits were clean. | `b6-source-r3/browser.json` |
| B6 Windows policy | Normal taskbar minimization kept access open. A guarded Windows shortcut locked the app. With that shortcut cleared and tray lock off, the real idle counter rose from 0 without a reset. The last HTTP 200 was at 300 s; at 301 s Windows reported **idle**, not locked, and the API returned 423 `APP_LOCK_LOCKED`. Unlock restored both drafts. | `b6-idle-2/browser.json`, `b6-idle-2/app-lock-idle-policy.png` |

The first nine-minute observation (`b6-idle-1.log`) did not observe a lock. It is not counted as a pass. The repeat recorded peak idle seconds, resets, session state and the HTTP transition. The desktop test also checked 299/300, 899/900 and 1,799/1,800 seconds with a controlled idle counter. Only the five-minute threshold was measured on the Windows clock.

**Automated checks: 3,060 passed.** 518 default Python, 458 tools plus three separately rerun Windows symlink checks, 295 desktop Node, 96 frontend Node and 1,690 Vitest tests passed. The three skips were reproduced with WinError 1314 and rerun only on temporary fixtures. See `backend-default.log`, `backend-tools.log`, `backend-link-checked.log`, `desktop-b126-last.log`, `front-node-all.log` and `front-vit-final.log`. The isolated frontend generated 45 routes. Nine invalid CLI combinations or non-fixture executables were rejected before launch (`cli-guards.log`).

**Packaging.** A local Windows x64 QA build used the current desktop and generated UI with a hash-checked copy of the frozen backend from `tmp/b4-01a27075/frozen-r1/backend/`. It excludes the native sidecar directory and is not a deployment candidate. The ZIP matched all 374 files of the directory build. Setup matched all 375 files of its own build. The first comparison used the post-NSIS tree for the ZIP and correctly rejected the extra `resources/elevate.exe`; a direct hash comparison confirmed that was the only difference. All 33 desktop source files matched the Setup ASAR. Neither archive contained the test entry. See `package-v1/matched.json`, `package-v1/inputs.json` and `package-v1/inventory-{zip,exe}/verification.json`. Setup was extracted, not installed.

**Packaged desktop.** The test entry restricts the app to a disposable profile. It changed only the ASAR entry point and added its loader; 152 other files were byte-identical to stock (`../b6-packaged-b126-01a27076-r1/verification.json`). The first launch failed before a window opened because Electron rejected the checkout's inherited AppContainer permissions. A fresh Windows Temp copy kept the sandbox enabled and permissions unchanged. The first copied harness lacked the benchmark import path; it stopped before launch. The rerun used the checkout's Python and Node dependencies. All 374 payload files and eight harness inputs matched before and after testing. Only the three expected output-location helpers were created beside the executable; each pointed to a disposable output. The temporary copy was removed. See `package-v1/temporary-copy.json`.

- **B1:** `b1-packaged-3/browser.json` verified explicit import, both filters, five popup positions, privacy withdrawal in 15 ms, generic text, click-through to revision 3 and the 1 → 2 → 0 unread cycle.
- **B2:** `b2-packaged-1/browser.json` verified Ctrl+K, one window per chat, synchronized updates and independent rules across A → B → A. The pinned draft survived; the popout sent no watcher commands.
- **B6:** `b6-packaged-3/browser.json` verified tray lock, HTTP 423, password rotation, locked restart, disable and restart. The 30-second popup closed in 44 ms. Both drafts and the revision-2 message survived. All six backend exits were clean.

**Cross-check.** `verified-runs.json` indexes the five source runs and three packaged runs above by report hash. All 20 backend exits were clean. No page errors, protocol errors or failed requests outside cancellation and shutdown were recorded. The only HTTP errors in browser logs were 404s for missing synthetic avatars. No manual refresh was used.

### Stock ZIP and extracted Setup checks

**2026-12-12 UTC.** This [Windows candidate](windows-installer-acceptance.md#phase-b-windows-candidate) used Electron 45.2.1 and the bundled backend. The stock ZIP was extracted and verified before launch. A local test driver supplied disposable profile directories and invoked the existing scenario checks; it did not replace the application entry point or service responses. All paths below are relative to `tmp/phase-b-progress-01a26a5f/`. The local `phase-b-checkpoint.json` ties the test receipts to the three file hashes.

| Check | Observation | Evidence |
| --- | --- | --- |
| A1 / A4 / A5 | Edge ran the generated UI against an isolated backend. The stock ZIP repeated the same checks after importing the synthetic sample. Both passed private quotes, emoji, group mentions, draft restoration, the ten-item thread, member counts and sender filters. Both recorded zero send attempts. | `a-final/browser.json`, `stock-drafts/launch.json` |
| B1 | Privacy mode withdrew an existing popup in 17 ms. Its replacement omitted sender and body. A click opened revision 3 in the intended conversation. This was the application popup, not Windows notification history. | `final-b1/browser.json` |
| B2 | The popout retained its draft during A → B → A and made zero watcher requests. Both 420 and 560 px footers fit. Close-to-tray kept the backend available. Silent startup loaded a hidden renderer, and the activation event restored that same window. No physical shortcut or tray click was simulated as a pass. | `final-b2/browser.json`, `stock-tray-restored/launch.json` |
| B3 | The drawer displayed 601 private messages, blocked a mismatched generation and reached 603 on retry. The four group rows included both native video messages. Cancellation, portrait failures, common groups and clearing sender and kind filters passed. | `final-b3/browser.json` |
| B4 | Headless Edge used the UI and backend extracted from Setup. The date picker and scheduler passed both an in-window reschedule and a full 15-minute wait. Both runs finished with zero pending events and a clean shutdown. These checks did not display native Windows notifications. | `frozen-matters-final/report.json`, `frozen-matters-window/report.json` |
| B5 | One **live directory** was explicitly selected for a path-only check. Separately, the **synthetic** saved-key check left five files and the generation unchanged. Continuous sync stayed off and the send channel stayed unchecked. | `stock-final-zip/launch.json`, `final-b5/browser.json` |
| B6 | Wrong-password refusal, hidden main and chat windows, HTTP 423 while locked, draft restoration, revision 2 after unlock and locked cold start passed. Two separate sample runs verified password rotation, disable and restart. | `final-b6-fresh/browser.json`, `stock-rekey-observed/launch.json`, `stock-rekey-minimized/launch.json` |

The passing ZIP runs recorded **26 clean backend exits**: seven across B1, B2, B3, B5 and B6, eight from the fresh/warm, profile selection, tray and sample pairs, one from the draft check and ten from the password-change checks. The [sample import](windows-installer-acceptance.md#first-installation-versus-a-clean-profile) was repeated only as a **preview** after restart. These interactive results are separate from **2,679 automated tests** (468 default Python, 290 tools, 91 frontend Node, 1,554 Vitest, 276 desktop Node) and 45 generated routes. The older counts below are not cumulative.

**Full reminder window.** After rescheduling, the queue was empty 42.9 seconds before the advance boundary. The backend enqueued the advance event 542 ms after 22:14:00 local time. It was the only pending event 18 seconds before the deadline. The due event replaced it 737 ms after 22:29:00. The details view updated automatically within 853 ms of the deadline. Completing the matter cleared the queue. See `frozen-matters-window/matter-advance.png` and `frozen-matters-window/matter-due.png`. The earlier short run observed the due event after 2,487 ms.

**Password changes.** In two separate profiles the stock ZIP retained the 30-minute idle setting across rotation, denied the old password, returned HTTP 423 until the new password was accepted, and disabled the lock with the new password. Neither the new nor the rotated vault contained a platform key. After disable and restart, the vault and pending marker were absent, the sample account and three databases were byte-identical, and the drawer showed 601 private and four group messages. One run kept the confirmation visible. The other explicitly minimized the settings window during migration and restored it after confirmation. Both returned to the main window. These tests used synthetic accounts with no saved keys.

**Earlier ZIP idle attempt.** A separate ZIP run saved the five-minute policy on a disposable profile with tray locking off. The Windows idle clock did not reach 300 seconds during the 335-second observation. The test exited 1 without observing an idle lock. Both backends exited normally. See `stock-idle/launch.json`, `stock-idle.log` and `stock-idle/home/AppData/Roaming/xwechat/desktop-main.log`. This attempt is excluded from the counts above. The [subsequent source run](#b1-b2-and-b6-development-checks) observed a five-minute idle lock.

Excluded attempts: `final-b6.log.json` recorded an early exit before Electron launched, `stock-profile-continuity.log` attempted to hash a source marker before the fixture resolved its account, and `final-tray.log` timed out capturing a hidden window. The passing profile check used the normal account resolver. The passing tray check verified visibility first and captured screenshots after restoring the window. In two earlier rotation attempts, `stock-rekey.log` recorded a screenshot timeout and `stock-rekey-confirm/launch.json` recorded a minimized confirmation window. The cause of the earlier minimization is unknown. No installation, live send, friend approval or model inference was included.

During [desktop backend changes](windows-installer-acceptance.md#settings-changes-and-writer-shutdown), the main and session windows suspend snapshot updates and the chat toolbar stops polling. Ending maintenance does not unlock the app or repeat a pending write. A late reply to a stop request cannot submit a settings change to the replacement backend. Desktop notifications reconnect with the existing account cursor; a planned pause does not acknowledge a reminder.

After the settings changes, source Electron passed masked notification, two-account popout, private and group details, and password-lock checks on disposable profiles. All six backend processes exited with code 0, including lock maintenance. See `tmp/g0-4-settings-20261212/{post-popup2,post-popouts,post-details,post-lock}/browser.json`. The interrupted `post-popup/` run is not counted.

After the window layout change, `lock-window-1` stopped before the initial health check with code 1 and no Python traceback. The cause is unresolved. A fresh disposable profile (`lock-window-2/browser.json`) passed password and cold-restart checks with three clean backend exits and no open listener.

### Notification and lock regressions

**December 12, 2026.** Paths here are relative to `tmp/acceptance-20261212-1055/`. These are synthetic profiles, not the installed app. The staged UI was loaded by the source Electron runner or Edge, not by a stock executable.

- **B1 / B5.** A cross-account event could occupy the deduplication key of a valid message. The desktop now checks ownership first. Popup avatars must match the account, peer and local avatar endpoint. A late fetch cannot populate the cache after the presentation is revoked. Chat and reminder navigation consume the main process's pending target once. A rejected route or a late answer cannot replace or clear a newer choice. Locking, a backend change or a failed handoff retires the old target. Diagnostic events omit exception text, account names and chat targets. The regression tests use private marker strings, not real messages.
- **B1 popup.** In `b1-staged/browser.json` and `b1-session/browser.json`, privacy mode withdrew the original preview in 21 and 17 ms respectively. The next popup omitted both sender and body. Clicking it opened the correct conversation at revision 3. This tests the **application popup**, not the native Windows banner or notification history.
- **B2 / B3.** In `b2-session/browser.json`, the main window switched A → B → A, the popout kept its draft and issued zero watcher commands, and the footer fit at 420 and 560 CSS pixels. The drawer reached 603 messages and counted both group videos before and after the lock-polling change (`b3-final/browser.json`, `b3-session/browser.json`).
- **B4.** A selected reminder previously waited for a 30-second page timer. The page now reads only the selected pending milestone on the dispatcher's two-second cadence. The account, item, source and mutation revision are checked at the boundary. An older read is cancelled on a switch or edit; a failed read stays visible. Creating a new item from the reschedule dialog selects it immediately. An interrupted save is unconfirmed, never replayed on unlock.
- **B4 real clock.** `b4-milestones/browser.json` and `b4-staged/browser.json` each reached the advance and due stages in one uninterrupted Edge session. The staged run observed a replacement due event **1,584 ms** after the deadline, one item read per stage and zero pending events after completion at revision 4. The item was scheduled inside the 15-minute window, not left running for 15 minutes. These are queue observations, not delivery receipts. See [interrupted controls](windows-installer-acceptance.md#local-interpreter-interruptions).
- **B4 restart on the final UI.** Three subsequent attempts (`b4-session`, `b4-repeat`, `b4-generated`) stopped between the advance warning and deadline. All reported `fetch failed` and exit 1. These are not continuous passes. After the deadline, a new disposable profile used a copy of the first interrupted synthetic reminder database. The hash of the source was unchanged. On restart, due event 3 replaced advance event 2 and remained the only event at the next check. One completion write in Edge produced revision 4. A second cold start showed no pending event. Both backends exited with code 0. See `cold-b4-session/{verified,recovered-browser}.json`.
- **B4 continuous service and staged Edge UI.** The existing local API accepted a reschedule 16 seconds ahead. Edge showed the advance event before the deadline and updated the selected item automatically **1,001 ms** after it. The browser read the item once at that point. The pending queue contained only due event 3, not advance event 2. One click completed revision 4; a cold start found nothing pending. The two backend processes exited cleanly. This used the real clock, not a mock timer. It tests the API, queue and page, not the minute-resolution date picker or a native Windows banner. See `second-b4-clock/verified.json` and `advance.png`, `due.png` and `completed.png` there.
- **B6.** The lock workflow completed in `b6-network`, but network instrumentation exposed **16 refused GET requests** from the main and session windows during maintenance. Eight requested settings and eight requested status. The toolbar and matter views now pause until both the lock and backend switch have ended. Late writes cannot trigger another save. The verifier rejects non-cancelled request failures outside shutdown. Both `b6-session` and `b6-cold` recorded **zero refusals** and six cancellations each. The missing fixture avatars returned 404. Wrong-password rejection, tray relock, draft preservation, revision 2 and locked cold startup passed. All six backend exits were clean. The four desktop quits took 1,065, 1,068, 961 and 1,056 ms.

The [earlier launch failure](windows-installer-acceptance.md#local-isolation-and-early-exit-reporting) is separate. No live WeChat operation, physical shortcut, native save dialog or installed build was exercised in that follow-up.

### Phase A browser acceptance and member counts

The headless Edge [interaction check](../tools/verify_chat_interactions.cjs) uses the generated UI and a disposable backend. Run [the chat driver](../tools/serve_snapshot_chat_acceptance.py) with `--browser`, `--interactions` and `--revisions 1`. It checks the message IDs, sender and time, a ten-entry sign-up thread, emoji insertion at the selection, and quote and mention drafts across a private chat and a group. It also searches two group members, selects one, applies the sender filter and clears it. The test rejects any send attempt.

The first count check reproduced an A4 discrepancy: the filtered view showed text and a video, but the member panel counted only the text. The panel joined only mapped sender IDs, whereas the B3 drawer could identify an unmapped video sender from its XML. [Both now use one query path](../src/wechat_decrypt_tool/routers/chat_contacts.py). Known mappings take precedence, both system types are excluded, and only unmapped videos inside the requested window need decoding. An unidentifiable video fails the requested statistics rather than returning a partial count. The names-only request still works. [Route tests](../tools/tests/test_session_detail_message_kind.py) cover these cases and the inclusive 30-day boundary.

The rerun counted two messages each for the peer and the account. The peer filter showed one text and one video, and the drawer reported four total, two by the account and 50% by the peer. Zero sends, manual refreshes or page exceptions occurred. The eight HTTP 404s were missing fixture avatars. Evidence under `tmp/acceptance-20261212-0736/`: `a4-count-red-ui/browser.json`, `a4-count-green/{browser.json,group-filter.png,message-info.png,private-draft.png}`, `a4-count-red.log` and `a4-green.log`. This checks composition and display, not delivery or account switching in WeChat.

### B3, A4 and A5 source walkthrough

**Source Electron · 17/17 manual checks passed.** The operator passed B3 (7/7), A4 (4/4) and A5 (6/6). The first walkthrough on 2026-12-13 UTC covered all but A5-03. In the follow-up, the operator confirmed that A5-03 (message inspector) passed and that selecting **Chat and privacy** no longer jumped back to an earlier section.

**Settings navigation.** Edge reproduced the original jump: smooth scrolling activated Storage and Local acceleration on the way, and those sections grew as their data arrived. The view stopped at Local acceleration. [Sidebar clicks](../frontend/components/SettingsDialog.vue) now go directly to the selected section and track layout changes until user input. Completing a pending settings request no longer replays the opening target.

The [Edge check](../tools/verify_chat_interactions.cjs) now measures the heading and position before interacting with any setting. On both opens the section stayed 10 CSS pixels below the scroll area’s top as the layout changed. The frontend suite passed (96 Node and 1,648 Vitest), including [two navigation regressions](../frontend/tests/privacy-whitelist.test.js). Nuxt generated 45 routes. Evidence: `tmp/b3-a45-01a26b69/nav-check/` (`before/`, `after/`, `final-after/browser.json`). The source walkthrough and Edge checks do not establish installed-app acceptance.

### B3, A4 and A5 isolated checks

**2026-12-12 UTC.** These runs used synthetic accounts and disposable profiles. The evidence paths below are relative to `tmp/b3-a45-01a26b69/`. The word “packed” in those directory names refers to the output of [copy-ui.cjs](../desktop/scripts/copy-ui.cjs), not an installed app.

| Check | Result | Local evidence |
| --- | --- | --- |
| B3 · [Source Electron](../tools/verify_chat_session_details.cjs) | The drawer rendered the profile before statistics, rejected mixed generations and refreshed from 601 to 603 messages. Clicking **My messages** returned two of four group rows, including a video with an XML-only sender. Opening the first message in a shard and returning restored that filter. Changing conversations cancelled the previous request. The backend exited with code 0. | `b3-ui-packed/browser.json` |
| B3 · [Loopback timing](../tools/benchmark_session_detail_latency.py) | 800,000 target rows in four indexed shards plus 200,000 unrelated rows. All 51 fast requests took under 100 ms. First connection: 15.02 ms; next 50: p95 7.72 ms, maximum 7.80 ms. Deep statistics took 676.18 ms uncached and 4.74 ms cached. The fixture had already touched the disk pages. | `b3-million.json` |
| A4 · [Edge](../tools/verify_chat_interactions.cjs) | The owner and administrator badges matched the two accounts. Searching for the peer returned one result. Mentioning the peer focused the composer. The peer filter returned text and video, then cleared. Both 30-day counts matched the drawer on this recent-only sample. | `a45-ui-packed/group-filter.png`, `a45-ui-packed/browser.json` |
| A5 · Edge | Decoded 134 local emoji across four categories and inserted one between two characters. Private quotes and group mentions survived switching chats. The allowlisted preview stayed clear while another was masked. Both quote orders rendered, and changing the fold threshold from 8 to 20 and back changed the ten-item thread. The inspector matched message identity and the local PNG path. The downloaded 77 bytes matched the source digest. | `a45-ui-packed/browser.json`, `a45-ui-packed/privacy-quote.png`, `a45-ui-packed/message-info.png` |

[Sender regression tests](../tools/tests/test_session_detail_message_kind.py) cover private videos, exclusion of system events from sender counts and filters, and 52 matching videos behind 50 other XML-only senders. The member panel caches verified generations for 120 seconds and reads mutable legacy databases without caching. Clearing a search cancels outstanding results. A generation change during pagination requires an explicit reload.

The [inspector](../tools/tests/test_message_media_path.py) requests local media metadata only when opened. It checks the account, conversation and original message. It distinguishes an absent local copy from unreadable metadata. [Media tests](../frontend/tests/chat-media-actions.test.js) distinguish videos from their posters and preserve emoji identity in the lightbox. The [settings tests](../frontend/tests/privacy-whitelist.test.js) cover account changes and ensure a render during editing cannot overwrite the unfinished threshold.

1. **Automated:** 2,890 passes: 882 Python across `tests` and `tools/tests`, 93 frontend Node, 1,639 Vitest and 276 desktop Node (`python-current.log`, `frontend-final.log`, `desktop-all.log`). Node syntax checks passed. Both UI runs had zero page or protocol errors. HTTP 404s were missing fixture portraits.
2. **Offline:** Nuxt generated 45 routes. The copied static UI passed in Edge and source Electron. Build warnings included chunk size, plugin timing and server-side BigInt targeting. No native agent or version profile changed in this work.
3. **Online read-only:** No live WeChat probe.
4. **Live operations:** No WeChat action. The Edge verifier recorded zero send attempts. **Model inference:** none.
5. **Windows installation:** No new installer was built or run for these checks. Native clipboard and save dialogs were not operated. The user reserved the installed B3 check: on a build containing these changes, compare a private chat and a group with known history, check message counts and filters, open a shard and return, then switch conversations during refresh. The earlier ZIP evidence does not cover the new controls.

### December 12 isolated acceptance

The following checks used synthetic accounts under `tmp/acceptance-20261212-0736/`. The source Electron runs preceded the final logging changes. They did not use an installed app or a live WeChat account.

| Task | Observation | Evidence |
| --- | --- | --- |
| B1 | Real snapshot events drove the popup. It showed both display modes, withdrew private text after a privacy change and opened the expected revision on click. | `b1-popup/browser.json` |
| B2 | Two session windows retained the draft through reopen and A → B → A. The child did not control the watcher. The footer fit at both 560 and 420 px. | `b2-windows/browser.json` |
| B3 | Counts changed from 601 to 603. The drawer handled a stale generation, cancellation, video attribution and missing or broken portraits. | `b3-drawer/browser.json` |
| B3 | After sharing sender attribution with A4, all 51 fast calls on the indexed million-row fixture (800,000 target messages) still took under 100 ms: first 13.06 ms, warm p95 7.23 ms, warm maximum 7.46 ms. Deep analysis took 552.99 ms uncached and 4.62 ms cached. The fixture measures indexed lookup, not mass XML decoding. | `b3-million-current.json` |
| B4 | Three backend processes exited with code 0. The unacknowledged advance reminder survived restart. Only the due reminder remained after the deadline passed offline. A separate real backend and desktop consumer test retained a failed presentation and accepted both receipts through a **fixture presenter**. | `b4-restart/restart.json`, `b4-receipts/{receipt-backend,native-receipts}.json` |
| B5 | The wizard checked a selected synthetic key. Five source files stayed unchanged, continuous sync stayed off and the send channel was not tested. | `b5-connection/browser.json` |
| B6 | Wrong password, tray relock, HTTP 423, draft recovery, revision 2 and locked cold startup passed with three clean backend exits. | `b6-password/browser.json` |

### B4 deadline and backend identity

The [desktop consumer](../desktop/src/ai-notifications.cjs) rechecks the advance deadline at dispatch, presentation and click. A stale warning cannot acknowledge the due reminder or navigate to the matter. A backend change invalidates the pending receipt destination. Only a replay with matching account, event ID and key can bind the receipt to the replacement backend. Two [regressions](../desktop/tests/ai-notifications.test.cjs) failed before the change and passed after it (`b4-red.log`, `b4-green.log`). Neither an accepted fixture presentation nor a queue entry proves Windows displayed a banner.

The first browser attempt (`b4-edge`) lost the backend before the due status was visible. It is not a pass. A fresh headless Edge run (`b4-edge-recheck/browser.json`) used the real clock and the same workflow. Rescheduling revoked the original warning. At revision 3 the due event replaced the pending advance event; the detail view updated without a manual refresh. Completing the item advanced it to revision 4 with zero pending events. Both screenshots were inspected. The synthetic avatar returned 404; there were no page exceptions.

### B4 interrupted runs and recovery

After the C2 save changes, three browser runs reached the revision 3 advance stage but **did not finish**. In `b4-edge-save`, `b4-edge-save-r2` and `b4-edge-control`, the local backend exited with code 1 before the due time. Each browser reported `fetch failed`. In the [paired control](windows-installer-acceptance.md#local-interpreter-interruptions), a Python clock without application imports exited at nearly the same instant. The cause is unresolved. The earlier continuous pass does not qualify the last build.

For each interrupted run, only the synthetic `output/ai/ai.sqlite3` was copied into a fresh fixture with the same synthetic account and source message. Integrity checks passed. At restart after the deadline, each copy replaced advance event 2 with a single due event 3. Reading from the beginning after another scheduler tick still returned just that event. The rebuilt UI in headless Edge showed the due stage. One click marked each copied item complete at revision 4 and cleared the queue. A second backend start per copy preserved completion and zero pending reminders. Six backend exits were zero, all listeners closed, and the three original database hashes were unchanged.

See `b4-control.json`, `cold-b4.py`, `cold-b4.cjs` and `cold-b4-{first,second,control}/{verified.json,recovered-browser.json,recovered.png,completed.png}`. This tests recovery of a persisted reminder after interruption. It does not test uninterrupted operation, Windows banner delivery or sending a WeChat message.

### B5 search term privacy

The main search used `q`, but the sender filter repeated it as `message_q`. The [shared log filter](../src/wechat_decrypt_tool/request_logging.py) now treats both as sensitive, including normalized field names in nested data. [Client error reports](../src/wechat_decrypt_tool/routers/admin.py) use the same query redaction. Search failures retain their visible UI errors without copying the query, backend detail or full exception into renderer diagnostics.

Two local backend tests in `tests/test_security_boundaries.py` and three [frontend](../frontend/tests/chat-api-performance.test.js) [regressions](../frontend/tests/saved-search-apply.test.js) failed before the repair. After the Nuxt rebuild, headless Edge sent a synthetic marker to both search routes on a disposable backend. Both returned HTTP 200. The marker was absent from console output and access logs; the request fields contained `<redacted>`. See `tmp/acceptance-20261212-0736/b5-edge-1/`. This check covers those request and logging paths, not every possible diagnostic field.

A second pass found that the `debug:log` IPC handler wrote renderer events even when the packaged application had not opted into debugging. [The handler](../desktop/src/main.cjs) now uses the same debug policy as console logging. Neither the preload nor the bootstrap plugin attaches the page URL. [Search traces](../frontend/composables/chat/useChatSearch.js) use counts, flags and a navigation version instead of account, chat, sender, contact name and message IDs. The request log filter also removes identity and ticket fields.

A [desktop regression](../desktop/tests/desktop-failures.test.cjs) exercised the handler in a Node VM with packaged defaults and explicit debug opt-in. It observed zero default writes and a diagnostic count without the URL when enabled. This is not an installed-app run. In the rebuilt UI, headless Edge checked 56 search events across two page loads and 11 search access records. The synthetic query and account markers were absent. Both routes returned 200. A separate type-only search selected one result; a scripted provider produced a DOCX whose source was checked. That file is **not** one of the 12 real-inference outputs. See `tmp/acceptance-20261212-0736/b5-edge-privacy/{edge.json,access.log}`. These changes do not rewrite historical logs or certify unrelated debug channels.

### B5 member and model logs

The member filter exposed identifiers outside search. In `b5-members-logs/backend.json`, four of 194 access records contained test identifiers: the chat page, the filtered message request and both drawer routes. All 67 timing traces and 12 of 130 other records also contained private fields. The latter included local paths in startup diagnostics.

The [request filter](../src/wechat_decrypt_tool/request_logging.py) masks the chat identifiers in paths and the sender and anchor fields in queries. [Renderer timings](../frontend/lib/chat/perf-logger.js) and [backend timings](../src/wechat_decrypt_tool/perf_trace.py) retain measurements rather than URLs, media metadata or raw errors. [Error reporting](../frontend/lib/server-error-logging.js) strips identifiers and query strings without replacing the error shown to the user. Local diagnostics no longer copy the selected account paths into these records.

In `b5-members-current/{renderer,backend}.json`, no marker appeared in 358 renderer events or 384 backend records (193 access, 67 timing, 124 other). Timing fields were still present. A separate run with the rebuilt UI repeated the [draft, member and drawer checks](#phase-a-browser-acceptance-and-member-counts) without sends, manual refreshes or page exceptions. The nine HTTP 404s were missing fixture avatars. See `a4-ui-current/browser.json` and its three screenshots.

A search and export run still found the account marker in four of 285 records (`b5-search-current/summary.json`). [Model diagnostics](../src/wechat_decrypt_tool/ai/diagnostics.py) no longer admit account, username or ticket fields, and the [local search cache event](../src/wechat_decrypt_tool/local_search/service.py) omits the ticket. The marker was absent from all 285 records in the repeat, including 11 search access records. Two page loads produced 57 search events, both routes returned 200, and the listener closed. See `b5-search-clean/{summary,edge}.json`. The scripted export is separate from the [real model checks](phase-c-handoff.md#c2-eight-unseen-cases). No historical logs were rewritten. These checks cover the exercised routes and markers only.

After the C2 save changes the generated UI passed the same marker checks: 358 renderer events, 385 backend records in the member flow and 286 in the search and export flow. The search listener closed. The A1/A4/A5 rerun had no sends or page exceptions and eight missing-avatar 404s. See `b5-members-save/{renderer,backend}.json`, `b5-search-save/{summary,edge}.json` and `a4-ui-save/browser.json`.

## B1: desktop new-message notifications

Ordinary snapshot subscribers receive change signals and keep-alives, not message previews. On the same endpoint, the desktop client requests `include_messages=true`; opting in or supplying a message cursor requires a loopback client, Host and permitted Origin, even when LAN access is enabled.

On first subscription the desktop records the stream ID and current sequence without replaying old notifications. Reconnects include both values, including sequence zero. The server announces a reset or an expired replay window and replays only the retained tail. It does not recover events already evicted. Error frames advance the cursor for their own account. Messages with an unassigned server ID (`"0"`) use a local message identity for deduplication.

The detector rejects rows older than the previous generation's observation start, even when that generation contains no messages. It includes the observation's starting second because source timestamps have second precision. An incoming row needs an explicit receive flag or a resolved sender distinct from the verified self row; a guessed display name is not proof.

The Electron main process now owns the notification subscription, privacy state, Windows lock signal and unread hint. Only the trusted main frame can manage settings or take a click target. The renderer subscribes only after account validation. Account and privacy changes dismiss tracked notifications and invalidate asynchronous popup delivery; click routing rechecks the active account before selecting a chat.

The mode, whitelist and blacklist belong to one account. Accounts without an override still use the original unscoped filter for delivery. The settings view gets the mode and an inheritance flag, never the old IDs. Import copies both lists to the current account. Choosing a mode instead starts with empty lists. Neither action changes another account or the original filter. Mute, quiet hours and presentation settings remain shared. A rejected write keeps the last confirmed selection and typed ID.

Unread counts track eligible messages by conversation before burst grouping. Selecting a hidden chat, showing a different account or testing a notification does not mark a chat read. A visible, focused main or pinned chat clears its own count. Popup avatars use a 64-entry in-memory LRU cleared on revocation; no legacy disk cache is read or deleted.

Native notification submission errors and asynchronous Electron `failed` receipts record one `notification.failed` event in the existing scrubbed diagnostics queue. The event contains no OS error text, message content, account, or recipient. A stale or duplicate receipt is ignored; a failed notification does not retry or change the message unread count. The [Windows Electron implementation](https://github.com/electron/electron/blob/v45.2.1/shell/browser/notifications/win/windows_toast_notification.cc#L427-L451) can report a [later platform failure](https://github.com/electron/electron/blob/v45.2.1/shell/browser/notifications/win/windows_toast_notification.cc#L852-L860) after submission.

### Explicit Settings test receipts

The Settings test waits for `show` or `failed` on the native channel; calling `show()` is no longer enough. Five seconds without a receipt means the outcome is unknown, not that Windows definitively rejected or cancelled the toast. A late receipt still goes through normal tracking and revocation. When both channels are selected, the test waits for both and reports failures rather than accepting either channel alone. Scope changes invalidate the test. The Settings message distinguishes native API acceptance from opening the app's popup. Neither success message claims a visible Windows banner, and a platform failure after acceptance can still be logged. Ordinary chat delivery does not wait for this test receipt.

The desktop Node suite passed 242 cases, including delayed acceptance, failure, timeout, scope changes, pending overflow and both-channel completion. These cases control the Electron events rather than attempting OS toasts. In a non-MSIX build, even checking native support initializes the presenter, which can [register a Start menu shortcut and COM activator](https://github.com/electron/electron/blob/v45.2.1/shell/browser/notifications/win/windows_toast_activator.cc#L321-L345) in the current Windows user. Use a separate Windows user or a VM for native banner, activation and history verification; a disposable app profile alone does not isolate these writes.

### Windows chat notification revocation

On Windows the chat service retains accepted notifications after their banners leave the screen. Dismissal [does not confirm removal from Action Center](https://learn.microsoft.com/en-us/uwp/api/windows.ui.notifications.toastdismissedeventargs.reason), so lock, account switch and privacy changes call `close()` on still-tracked notifications, including faded or manually dismissed banners. A valid history click still routes to its conversation in the current presentation scope. Revoked, failed and duplicate clicks cannot navigate.

If that scope changes before Electron reports `show`, the chat service keeps the reference until the OS callback; a late acceptance closes that exact notification, and a late failure only releases its reference. The pinned Electron [show path](https://github.com/electron/electron/blob/v45.2.1/shell/browser/notifications/win/windows_toast_notification.cc#L427-L451) calls WinRT before emitting the receipt, and an early [close](https://github.com/electron/electron/blob/v45.2.1/shell/browser/api/electron_api_notification.cc#L317-L332) detaches the delegate without cancelling the scheduled show. The app retains up to 20 accepted records, matching the documented [Windows per-app history capacity](https://learn.microsoft.com/en-us/windows/apps/develop/notifications/app-notifications/app-notifications-headers#additional-details), and closes the oldest before releasing it. There is a separate 20-record pending limit: excess submissions record a scrubbed overflow event without dropping an existing receipt or retrying.

This validates application tracking, activation and the close calls, not physical removal from Windows history. For an accepted toast whose dismissal has not arrived, [Electron `close()`](https://github.com/electron/electron/blob/v45.2.1/shell/browser/api/electron_api_notification.cc#L317-L332) takes the platform hide path, not its history removal path. A late `show` is already past WinRT acceptance and may have been briefly visible. The quit path does not await pending receipts after stopping the chat service; receipt handling after process exit is not guaranteed.

| Automated check | Result |
| --- | --- |
| Backend notification source, stream and access-control suites, isolated runtime directories | 125 passed |
| Desktop Node suite, including trusted-frame IPC, notification-window lifecycle fakes, scrubbed failures, history activation and revocation, stale acceptances, and bounded tracking | 238 passed |
| Frontend Node and Vitest suites | 85 and 1296 passed |

### Windows notification history content boundary

Windows native chat toasts now receive only fixed text. Contact, sender, preview, and avatar information stay in the in-app popup; the same filtering, blur setting and lock rules continue to govern that popup. Selecting both styles does not send the popup content to Windows. The explicit native test uses its own fixed text. The app still keeps the click target and scope checks in process; it does not put account, chat or message identifiers in the native notification options.

Native AI reminders likewise submit fixed text on Windows. Matter advance and due messages retain their existing distinct fixed labels and the existing action to open the matter panel. The separate unused scheduler alert prototype was [removed](#b4-prototype-isolation-and-late-responses). Native behavior for chat and matter notifications on other platforms is unchanged.

Filtering happens before delivery because [hiding a toast does not guarantee erasing it from Action Center](https://learn.microsoft.com/en-us/dotnet/api/microsoft.toolkit.uwp.notifications.toastnotifiercompat.hide?view=win-comm-toolkit-dotnet-7.1). This change prevents new notifications from writing the private text to the Windows payload; it does not clear entries sent by an older build.

All **245 desktop tests** passed, including exact Windows notification constructor options, rich popup content in both mode, history click routing, test receipts, AI and matter text, and the scheduled status payload. Nuxt generated **45 routes**. In the separate source-Electron B1 run the real Settings page showed the new explanation, the in-app popup still showed the preview when allowed, and masking and click-through passed. A separate B6 lock/unlock and cold-start run also passed. Local evidence: `tmp/b1-windows-toast-private-boundary/browser.json` and `tmp/b6-after-windows-toast-private-boundary/browser.json`. These source runs did not call the Windows native toast API and do not verify physical banners, Action Center, shell activation or legacy entry removal.

### Source Electron popup acceptance

Two runs used Electron **45.2.1**, the generated Nuxt UI, the source desktop main process and a disposable synthetic profile. The fixture exposed two authenticated synthetic WAL revisions to the real watcher, using a fresh timestamp for each revision. Normal snapshot publication and desktop SSE supplied both notifications; no popup, IPC, response or SSE frame was injected. The fixture selected a second, distinct conversation before leaving chat for Search, so simply restoring the previous conversation could not satisfy the click assertion.

Both runs confirmed a visible, non-focusable, always-on-top popup contained in the primary display's top-right work area. The first popup showed the correct peer and first message. The actual sidebar privacy toggle immediately closed it; the second popup contained only `xwechat` and `有新消息` as its title and body, with no contact image or original preview. It left the main window minimized until clicked. Clicking the real popup restored the window, opened the intended peer rather than the decoy, and displayed a message ID matching the normal chat API on verified snapshot revision 3. Both runs closed the source backend listener and removed the disposable profile. Ordinary C1 acceptance still passed in Edge and source Electron with two changes each after fixture reuse.

The Settings receipt follow-up regenerated 45 Nuxt routes and repeated this flow. It clicked the actual Settings test button in popup-only mode, verified the visible popup and the popup-only confirmation, dismissed it, then repeated both synthetic message notifications, privacy retraction and click-through. Local evidence: `tmp/b1-settings-receipt-popup/browser.json` and the three popup screenshots. This run did not call the native notification API.

```powershell
$playwright = Join-Path $env:USERPROFILE '.cache\codex-runtimes\codex-primary-runtime\dependencies\node\node_modules\playwright'
.\.venv\Scripts\python.exe tools/serve_snapshot_chat_acceptance.py --notifications --cold-mib 8 --revisions 2 `
  --temp-parent (Resolve-Path tmp) --output tmp/b1-popup-recheck --playwright $playwright `
  --electron desktop/node_modules/electron/dist/electron.exe
```

The output directory must be new and contains `browser.json`, screenshots of the test popup and both message popups, and the desktop log. This is the app's popup-only path; it does not verify the native Windows notification banner, Action Center, tray or taskbar rendering, packaged app, or a real WeChat writer.

## B2: desktop window controls

The main process now uses one tray manager in development and packaged modes. It shows the unread count, can mute notifications, opens Settings, toggles the main window and uses the existing shutdown flow. The same close handler supports Ask, Tray and Quit; it preserves the old `exit` preference as Quit. A missing tray must leave the main window reachable. An explicit reveal during silent startup takes precedence over hiding the window.

Account changes, navigation, backend replacement and locking cancel unfinished popout opens without destroying existing draft windows. A stale close dialog cannot quit or persist a preference after locking. Retired and rolled-back shortcut callbacks cannot toggle a window, even if the same key is registered again.

The optional system show/hide accelerator is empty by default. A rejected or unsaved replacement leaves a previously registered shortcut in place. Ctrl+K opens the renderer's session switcher from any desktop page; arrow keys and Enter select the current account's session without treating IME confirmation as a selection.

Independent conversation windows open from the chat header, session context menu or quick switcher. The main renderer can open a window only for its current account. The receiving window gets its assigned account and session from main-process IPC, not from URL parameters or the shared last-account preference. Each account/session pair has one window; closing it hides the same renderer so its draft and in-flight state survive reopening during the app session. System lock hides visible pop-outs. App exit still ends the in-memory draft session.

Each window listens to snapshot publications for messages. For send receipts, only an intent ID goes over the conversation-scoped channel. The receiver reads the authoritative ledger for that account, session and intent, and cannot send or retry from a hint. Both manual review resolutions and missed hints on re-entry are covered. An ambiguous initial response keeps the original intent and draft pending; sending the same pending draft again is disabled. Native desktop administration and media file-export IPC stay in the main window.

| Automated check | Result |
| --- | --- |
| Desktop Node suite: window lifecycle, dedicated preload, trusted frame and attachment boundary | 174 passed |
| Frontend Node and Vitest suites, including switcher, account-detail request identity, fixed account, watcher ownership, session-selection races, receipt synchronization and ambiguous send responses | 91 and 1396 passed |
| Windows Electron hidden-window smoke with an isolated profile and synthetic local page | Passed: dedicated preload marker, narrowed IPC bridge, bound account, close/reopen identity |

### Group chat popout regression

**2026-12-13 UTC · Found during the B5 walkthrough.** Opening a group in a separate window reproduced both `window:getSessionContext` and `window:setTitleBarTheme` denials. Nuxt dev changed `%40` to `@` during navigation. The sender, top frame and origin were correct, but Electron compared the encoded path literally. The generated static UI kept `%40`; neither it nor a private chat reproduced the original failure.

The main process now checks one decoded chat segment against the username pinned at window creation. It still owns the account. Tests reject a different session, nested path, malformed or double encoding, wrong frame, sender or origin, and locked access. A popout still cannot use main-window diagnostics. The mounted native title bar applies the theme once, reports a rejected request or negative result inline and ignores stale completions.

Hidden Electron 45.2.1 tests used disposable accounts, the project window manager, preload and IPC handlers. Group and private messages rendered in both dev and generated UI. All four valid cases returned the pinned identity, one successful theme receipt and HTTP 200 for messages. In both modes, a separate unregistered window was denied both operations, displayed both errors inline and issued zero API requests. The only recorded HTTP failures were missing synthetic avatars. Nuxt dev warned about the conditional page mount while awaiting identity. The test did not operate the user's desktop or reopen their real conversation.

Local evidence: `tmp/b5-real-01a27076/evidence/` contains `B5-popout-verified.json`, the `render-control-*` baseline and `render-final-*` screenshots. Regression: 296 desktop Node, 96 frontend Node and 1,696 Vitest tests passed; Nuxt generated 45 routes. Restart the source Electron process to pick up the main-process fix.

The [Windows development run](#b1-b2-and-b6-windows-acceptance) then held an actual group and private popout open at the same time through A → B → A in both source and packaged builds. The standard popout runner now checks this case on every run.

### Source Electron dual-window acceptance

At 560 px the footer notice squeezed the button label onto two lines. At 420 px the footer took the entire draft area (0 px available). The notice now takes the remaining width, the button keeps its natural width and the composer reserves its intrinsic minimum height. Both windows kept 46 px of editable space, including after a drag to minimum height with 30 lines of unsent text. See `tmp/g0-4-settings-20261212/{popout-before,popout-compact-1}/`.

Shrinking the window also hid the newest message. Chromium adjusted scroll position before the resize observer ran, so the list lost its previous end position. The fix keeps the pre-resize position until the new pane size is measured and accounts for [changes in estimated row heights](phase-c-handoff.md#c2-browsing-improvements). At 420 px the measured gap dropped from 97.7 to 0.3 px. The latest message and unsent draft were both visible. See `tmp/g0-4-settings-20261212/popout-anchor-3/{browser.json,popout-minimum.png,popout-reopened.png}`; `popout-trace-1/reflow.json` records the original event order.

Two source Electron **45.2.1** runs used the generated Nuxt UI and the normal backend on disposable synthetic profiles. The actual chat header opened the fixed conversation window. The window obtained its account and conversation via desktop IPC, did not display a session list, and had no main-window account selection or desktop administration methods. Main and fixed windows independently received the same account SSE sequence, then each rendered the same message ID from its own HTTP read of the same verified generation.

The fixed window's **Refresh messages** action reread its published view without starting, stopping, or triggering a one-shot source refresh. Closing the window hid it. A second WAL was published while it was hidden and while the main window selected a separate conversation. Reopening from the target's session context menu preserved the same window and `webContents` IDs, bound conversation and unsent draft, and displayed the second message from revision 3. The main window stayed on the separate conversation. No message was sent. The launcher closed the backend listener and deleted the disposable profile.

The initial two-window runs exposed a selection race: a late session-list response could restore the previously selected conversation after the user moved, leaving the URL and displayed conversation out of sync. List refresh now updates the conversation selected when the response arrives. A second fix makes the main renderer own the single source watcher; fixed windows observe and reread their own published snapshots.

```powershell
.\.venv\Scripts\python.exe tools/serve_snapshot_chat_acceptance.py --popouts --cold-mib 8 --revisions 2 `
  --temp-parent (Resolve-Path tmp) --output tmp/b2-popouts-recheck --playwright $playwright `
  --electron desktop/node_modules/electron/dist/electron.exe
```

Use the Playwright path from the B1 example and a new output directory. The run writes `browser.json`, `popout-reopened.png`, and the desktop log. The existing B1 Electron popup and C1 Edge modes also passed on the new frontend build. This run did not cover the tray, system shortcuts, locking, installed builds or native send receipts.

### Source Electron account switch

The same `--popouts` acceptance continued through **A → B → A** in two final runs using the actual account picker and two independently verified synthetic profiles. Both accounts have a conversation with the same peer username and can produce the same local message ID; their snapshot generations and message bodies are distinct. The source maps each profile to its own `db_storage`. No real account, image key or outbound send was used.

The main renderer handed the single watcher to B, received B's ordinary account SSE event, and rendered B's new message after B's WAL advanced to revision 2. The still-open A window reread its own previously published revision 3 on manual refresh, did not show B's message, and issued no watcher commands. Switching back enabled A's watcher again, and the same A window retained its bound conversation and unsent draft. The source backend listener closed and the temporary profile was removed. The reports record the two generations rather than treating a matching message ID or URL as proof of isolation.

The account picker shows key badges only when the backend reports their presence; the two database-only fixtures did not show the image-key badge. Account details cancel superseded reads and reject a success response with the wrong account. Automated regressions reproduced the old late-response overwrite and wrong-account acceptance; the source run also checked that B's and A's own data paths appeared on the corresponding dialog selection. This does not verify two live WeChat accounts, packaged Windows behavior, or concurrent watchers.

The [C1 handoff regression](phase-c-handoff.md#c1-single-worker-account-handoff) reruns this scenario and also challenges the active watcher with real competing HTTP requests from the other synthetic account.

### Source Electron Windows shortcut and silent startup

On Windows, the generated Settings page registered the first show/hide chord through real desktop IPC. A second disposable Electron process held a different chord using [Electron's OS-level global shortcut API](https://www.electronjs.org/docs/latest/api/global-shortcut). Trying that occupied chord produced a visible error, while the first registration and its saved setting remained intact.

For the actual trigger, a native helper verified the exact foreground witness window, its PID, the active Windows session/desktop, and the modifier state before calling [Win32 `SendInput`](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-sendinput). With the separate process in the foreground, the first shortcut hid and revealed the original main window and renderer without losing the draft. Replacing it freed the old chord at the OS level. After a cold restart in the same disposable profile, the main window loaded hidden and the persisted new chord revealed it. Clearing the preference let the witness register that chord, proving Windows had released it. The isolated backend listener closed at the end.

The verification is opt-in and turns no shortcut on in the installed or normal development profile. It deliberately uses software-generated Windows input, not Playwright page events or direct callback invocation for the trigger. It does not prove a physical keypress, a system tray click, B6's separate lock shortcut, or installed-app startup.

```powershell
.\.venv\Scripts\python.exe tools/serve_snapshot_chat_acceptance.py --shell-hotkey --cold-mib 8 --revisions 1 `
  --temp-parent (Resolve-Path tmp) --output tmp/b2-windows-hotkey-recheck --playwright $playwright `
  --electron desktop/node_modules/electron/dist/electron.exe
```

Use the Playwright path from the B1 example, an interactive Windows desktop, and a new output directory. Evidence: `tmp/b2-windows-system-hotkey-check/browser.json` and `shortcut-conflict.png` in the same directory. The native helper refuses to send anything if the witness is not the foreground window. All 249 desktop Node tests passed, and the B6 source Electron cold-restart regression passed after sharing the verifier's restart path (`tmp/b2-windows-hotkey-b6-reopen-regression/browser.json`).

## B3: two-stage conversation details

The chat header, session context menu and contact card open the same drawer under the selected account. The drawer can open conversation-only search, return to the unfiltered conversation from the total, jump to the first message, filter by message kind or group sender and navigate to a shared group. A fixed conversation window cannot change accounts or open a different conversation in place. The personal count and share filter by the account’s sender ID. Selecting a shard jumps to its first message and returning restores the previous filters. A shard without a stable message anchor displays its counts without a jump action. See [the isolated checks](#b3-a4-and-a5-isolated-checks).

Basic details are shown before the deep statistics. Closing the drawer or changing account or conversation cancels the requests and prevents stale results from updating the UI. During refresh, retained statistics from a different generation are hidden while the new result is pending. If the two completed reads span different generations, the drawer asks for a refresh rather than displaying incompatible totals. The fast endpoint uses the time index available on integer-timestamp shards. Statistics are cached only for verified generations and are scoped to the resolved database source; the legacy source stays uncached so SQLite WAL commits are visible. Shared-group results require a membership row for both people.

| Automated check | Result |
| --- | --- |
| Targeted backend regression, including route identity, timestamp index use, shared groups, WAL visibility, scoped refresh, disconnect cancellation, and text app-message classification | 432 passed |
| Frontend Node and Vitest suites, including drawer actions, cancellation and generation mismatch | 91 and 1397 passed |
| Nuxt production build | 45 routes generated |

### B3 loopback timing

On Windows / NTFS, a **257.46 MiB** verified synthetic snapshot held **1,000,000** messages across five indexed shards: 800,000 in the target group across four shards and 200,000 unrelated. The running FastAPI app answered its normal routes through Uvicorn and the real HTTP middleware on loopback. Background services were off. Snapshot creation and app startup were outside request timing; the first request opened a new TCP connection, but the fixture already warmed filesystem pages.

| Real HTTP measurement | Result |
| --- | ---: |
| Fast, first request | 12.27 ms |
| Fast, 50 serial keep-alive requests | p50 6.81 ms; p95 11.33 ms; max 11.66 ms |
| Fast requests strictly below 100 ms | 51 / 51 |
| Extra, uncached / cached | 884.85 ms / 7.16 ms |

Each response matched the account, conversation and snapshot generation. The fast route verified group metadata and first/last message timestamps without returning deferred totals. The extra route verified all 800,000 target messages, the 400,000 self messages, sender ranking, category counts and all four target shard ranges. It excluded the unrelated shard. This is source API performance, not an installed drawer, real account or cold-disk result.

```powershell
.\.venv\Scripts\python.exe tools/benchmark_session_detail_latency.py --temp-parent tmp `
  --output tmp/b3-session-detail-latency-recheck.json
```

The output path must be new. The harness writes individual timings and exits nonzero if any fast request reaches 100 ms. The recorded run is `tmp/b3-session-detail-latency-20261211.json`.

### Source Electron drawer acceptance

Two source Electron **45.2.1** runs exercised the generated Nuxt screen and real FastAPI backend on disposable synthetic profiles. The fixture had a private conversation with 601 messages, a separate one-message conversation, and a shared group with messages from both members. The Playwright fixture delayed only selected outbound deep-statistics requests; it did not substitute a response. This established display order, not latency. The private drawer showed basic identity while statistics were pending and then rendered the verified totals and shard. The text count included an application message that the conversation renders as text, and the text filter included it while excluding the system row.

Two real WAL revisions tested generation consistency. At refresh, the new basic information arrived before new statistics: the drawer showed pending instead of an error. A later, completed mismatch hid the totals and offered retry. Retry showed 603 messages from the same generation. Switching to the one-message conversation aborted the previous browser request and showed its own total; backend disconnect handling is a separate regression.

The actual controls opened conversation-scoped search, selected the shared group, and filtered it by sender. The first-message action displayed the real anchor in an unfiltered context without the sender-filter banner; returning to latest restored the original filter. Both runs closed the backend listener and removed the temporary profiles. The fixture has no portraits. The installed drawer, real account data, and cold-disk performance remain separate acceptance.

```powershell
.\.venv\Scripts\python.exe tools/serve_snapshot_chat_acceptance.py --details --cold-mib 8 --revisions 2 `
  --temp-parent (Resolve-Path tmp) --output tmp/b3-drawer-recheck --playwright $playwright `
  --electron desktop/node_modules/electron/dist/electron.exe
```

Use the Playwright path from the B1 example and a new output directory. The run writes `browser.json`, `private-drawer.png`, and the desktop log. The C1 Edge, B1 popup, and B2 two-account modes also passed against this build.

### B3 message counts and unfiltered conversation navigation

Application share records encoded as subtype 4, 5, or 68 now use the same content parser as the normal message list to distinguish a real link from a text record without a URL. The fast endpoint is unchanged. Clicking **Total messages** returns to the current conversation, leaves an anchored view if needed, and clears the kind and sender filters together. The separate search button still opens conversation-only search. A pending navigation from another account cannot clear filters in the new account, even if both accounts have the same conversation ID.

Three synthetic SQLite cases verified drawer counts against the real Link and Text filter endpoints. The actual generated UI in source Electron showed **601 messages**, including **599 text** and **one link**. The Link chip returned only the record with a URL; clicking the total restored the private conversation's system row, and the group total restored both senders. Two synthetic WAL revisions used the existing Windows publication receipt, and the transition, stale result and retry checks still passed. The backend port closed. Full regressions: **663 Python**, **91 frontend Node**, and **1,448 Vitest** tests; **45** Nuxt routes generated. Evidence: `tmp/b3-card-filter-accepted-20261211/browser.json` and `private-drawer.png`.

That recorded run used a fixture without portraits; its avatar requests returned 404. The installed drawer and real account data were not used. The currently inspected Windows candidates predate this B3 change.

### B3 conversation portrait states

The conversation header, top senders and shared groups in the drawer use the portrait URL returned by the local API, not the raw contact/CDN URL. A valid image is rendered normally. If the API did not supply a URL, the existing initial or group symbol represents an unavailable portrait. If the supplied image fails to load or decode, the drawer shows the symbol with a distinct failure indicator and a retry hint on the existing Refresh action. It does not claim that every failed image is absent, change the avatar endpoint's status, or retry automatically.

The actual generated UI in source Electron **45.2.1** used an authenticated, synthetic `head_image.db`. The private portrait and the same person's sender-row portrait were decoded from the verified **2×3 PNG**. The group returned an actual HTTP **404**; the separate contact returned HTTP **200** containing a deliberately truncated PNG, which the browser could not decode. Both failures were visible without a broken image. The fixture kept remote portrait fields empty; the generic avatar endpoint's existing remote behavior is unchanged. The message-count, filter, and two-WAL-generation regressions passed in the same run, and the backend listener closed. Full regressions passed **663 Python**, **91 frontend Node**, and **1,450 Vitest** tests. Evidence: `tmp/b3-portrait-source-20261211/browser.json` and `private-drawer.png`.

No installed application or real-account portraits were tested. The [refreshed Windows candidate](windows-installer-acceptance.md#refreshed-windows-candidate) includes this UI change; inclusion is not installed-app acceptance.

### B3 native group-video sender counts

The group sender ranking and **My messages** count use the same native video sender metadata as the message list when `Name2Id` has no sender. Known mappings still use the SQL aggregation and take precedence over XML. Only unmapped native video rows are decoded. Unreadable or missing video sender metadata surfaces an error through the existing statistics error state; the drawer does not present a silently incomplete ranking. System messages remain outside the ranking, and the basic-detail endpoint is unchanged.

The route regression uses two native video rows that share an unmapped row ID but identify different people, and a third row whose mapped sender conflicts with the XML. The unfiltered message list, both sender filters, ranking and self count agree. Malformed XML and missing sender fields both fail explicitly.

Generated Nuxt in source Electron used a fresh verified synthetic account. The group drawer showed **4** total messages, **2** sent by the account owner and **2** by the other participant. Clicking the other participant's row returned exactly their text message and unmapped video; the video row rendered in the filtered chat. The same run verified two WAL generations, portrait states, first-message navigation, and restoring the unfiltered list.

The million-row synthetic source benchmark rechecked the indexed fast path. All **51** HTTP requests came in below **100 ms**: first **12.13 ms**, keep-alive p95 **6.31 ms**. This is a warm-file loopback result, not end-to-end cold-disk latency or an estimate for large numbers of unmapped videos. All **670 Python tests** passed. Evidence: `tmp/b3-group-video-sender-20261211-evidence/browser.json`, `group-video-ranking.png` in the same directory, `tmp/b3-group-video-performance-20261211.json`, and `tmp/b3-group-video-regression-20261211-final.log`. The installed drawer and real account data were not tested.

## B4: scheduled and multi-part sends

**2026-12-13 UTC · Source acceptance passed; installation is separate.** In a conversation, open **定时 / 连发**. The editor accepts up to 20 text bubbles. A private quote or group mention travels with its bubble when reordered. Use a preset (10 seconds, 1 minute, 10 minutes, 1 hour, 20:00, tomorrow at 09:00 or daily at 09:00) or a local date and time. Recurrence supports daily, selected weekdays, or Monday–Friday. **排程队列** lists this account and conversation only. A confirmed creation can clear the matching draft; a changed draft, an unconfirmed response or a scope change cannot.

The [local-only API](../src/wechat_decrypt_tool/routers/scheduled_send.py) and [scheduler](../src/wechat_decrypt_tool/native_send/scheduler.py) share the application's native sender, account checks, exclusive queue and pacing. The worker recovers after the native ledger and drains before the sender stops. Jobs persist under `native_send/scheduled_send.sqlite3` in the selected output directory. Changes require the last observed account, conversation, state, run and version. Two edits in the same clock tick cannot reuse a version.

| Queue state | What happens next |
| --- | --- |
| Missed while closed | No catch-up burst. Choose a manual send, reschedule or cancel. |
| Account mismatch, unavailable client, quarantine or lock change | The job stays blocked. A confirmed prefix permits only an explicit continuation of the unsent suffix, never replay of the whole batch. |
| Uncertain result or interrupted process | Later bubbles stop. Check WeChat and record the outcome. Review ends the old job, retains its original receipts and does not send anything. |
| Rejected or stale action | An error is visible. Reload the queue before acting on the latest state. No write is retried automatically. |

The desktop uses independent event streams for schedules and AI/matter notifications. Schedule events contain routing information, not message text, display names or error details. The Windows presenter uses fixed wording. It acknowledges only after Electron reports `show` and the receipt is saved. A click opens the matching chat and queue; it does not execute a job.

### B4 live delivery

**2026-12-13 UTC · File Transfer only.** After C1 released the account, the operator authorized one scheduled text and a scheduled pair. The running source API listed two profiles. Its current login, global account and one profile’s self identifier agreed. The conversation lookup matched that profile and `filehelper`. Its queue and unresolved-operation list were empty. The passive status cache had no match yet; the evidence below comes from the actual delivery records, not that cache.

| Job | Due (UTC) | Start after deadline | Executions | Evidence |
| --- | --- | ---: | ---: | --- |
| One text | 18:31:01 | 240 ms | 1 | One `server_accepted` receipt and one outgoing text. The local ID matched first; a later read also matched the server ID. |
| Two texts | 18:31:39 | 1,066 ms | 1 | Two `server_accepted` receipts, in order. Both local and server IDs matched the conversation. |

A final read found exactly three outgoing markers, three distinct local IDs, three distinct server IDs, no retries and nothing awaiting review. Both jobs were completed. The two requests used the regular scheduling endpoint, not direct sends. The live backend was already running before the last notification pagination change. The rebuilt UI and backend were checked separately below. The run did not contact other recipients or exercise live quotes, mentions, repeating deliveries or model inference. Redacted results: `tmp/b4-01a27075/filehelper/single.json` and `pair.json` in the same directory.

### B4 acceptance evidence

Local evidence: `tmp/b4-01a27075/acceptance.json`. Run `python tmp/b4-01a27075/audit.py` from the checkout for an offline check of the saved receipts, test logs and retained R2 binaries. It does not contact WeChat. The R2 Setup and ZIP are in `artifacts-r2/` under that directory. Test profiles and launcher wrappers are not part of either artifact.

- **Automated: 3,064 passed.** 519 backend, 458 tools plus three Windows symlink tests rerun separately, 96 frontend Node, 1,693 Vitest and 295 desktop Node tests. The focused scheduler and navigation runs (71 Python and 44 Vitest) are included, not additional. The first desktop run reported two failures in concurrent chat-notification work; subsequent runs passed. Nuxt generated 45 routes. See `fullpy-2.log`, `fulltools-2.log`, `links-r2.log`, `frontend-2.log`, `desktop-3.log` and `generate-4.log`.
- **Browser and source:** Edge exercised the generated UI, HTTP API, wall clock, scheduler, native service and SQLite ledger with a synthetic driver. The two-bubble quote was dragged into second position, blocked at its deadline and sent only after an explicit action. A three-bubble job recorded one confirmation, an unknown result and an unattempted tail. Manual review did not replay it. The group mention, weekly rule, pause, resume, reschedule, cancel and delete also passed. The fixture recorded five submissions, not five confirmed deliveries. See `web-04/result.json` and its screenshots.
- **Cold start:** both source and frozen startup preserved a paused job, marked an expired job missed and an interrupted job for review. Two redacted notifications survived reconnect until acknowledged. Foreign acknowledgements and stale actions returned 409. A second process read back the final state with no replay. See `cold-src/verified.json` and `cold-frozen-r2/verified.json`.
- **Notification routing:** the first integrated click switched conversations but did not open the queue. The plugin and the active chat both changed route. The first navigation was cancelled, clearing the target. The chat now owns that transition. A scoped query places the requested job first before pagination. Tests from the same chat, a different chat and the matters page focused the right card and closed it on lock. The 101-job case checked both pages without a duplicate or send. See `route-4-{same,decoy,matter}/notification.json`. The click and IPC bridge here are fixtures.
- **Windows x64 artifacts:** both rebuilt artifacts passed extraction and byte verification. Setup had 390 files, the ZIP 389; all shared hashes matched. Only NSIS included `resources/elevate.exe`. The comparison used the same desktop source snapshot throughout. Edge loaded each artifact’s unmodified UI and backend and passed the notification route, missed-job recovery, a workday pair with a quote, a second client’s pause, HTTP 409 for stale cancellation and cold readback with zero sends. See `verified-r2-{exe,zip}/verification.json` and `package-r2-{exe,zip}/`. No installer was run.
- **Windows click-through:** the isolated Electron launcher changed the entry point and added the test loader; 152 stock ASAR files matched. The checkout’s inherited AppContainer permissions prevented the first launch. The temporary launch copy matched all 389 files without changing permissions or disabling the sandbox. The first run recorded `show` only (`windows-2/acceptance.json`). On the rebuilt package, Windows accepted the missed-job alert at 18:33:00 UTC. A manual click 77 seconds later opened the correct chat, queue and focused card. The job stayed missed with zero runs. No alerts remained pending. Electron and the backend exited normally. See `windows-r2/acceptance.json` and `windows-r2/clicked-queue.png`. This is an isolated packaged run, not a stock installation.
- **Matter reminders:** the browser observed advance and due stages, then zero pending after completion. Three cold processes preserved the same advance event and replaced it with the due event. Against the frozen backend a fixture presenter retained a failed display, then acknowledged both stages. See `matter-web/browser.json`, `matter-cold/restart.json` and `matter-frozen/native-receipts.json`. A separate silent packaged run used Windows, not a fixture presenter. The advance and due receipts for revision 1 were observed 1.600 s and 2.657 s after eligibility, respectively, over the full 15-minute interval. These are sampled receipt times, not banner latency. Both stages were acknowledged, no job ran and both processes exited normally. See `windows-matter-1/acceptance.json`.
- **Scope:** the [live run](#b4-live-delivery) used the source API. This candidate was not installed, published or substituted for the operator’s app. The native agent and ABI profiles were unchanged.

## B4: local matter reminders

A matter with a confirmed deadline and reminders enabled uses one durable backend notification queue. The advance stage becomes eligible 15 minutes before the deadline and expires at the deadline; if created or discovered within that window, it says the matter is due soon without claiming a full 15 minutes remain. At the deadline, the existing due-only event key and catch-up behavior are preserved. Each stage is queued at most once for a reminder revision. Rescheduling, turning reminders off or completing the matter removes its pending events; changing the title alone does not reschedule them.

The reminder loop starts and stops with the backend and is not blocked by a pending AI summary read. The existing Electron notification stream receives the two stages without an open Matters page. Windows notification text never includes the matter title or source message; the click target contains only the account and matter ID. The Matters page reports whether each stage was queued, not whether Windows displayed it. Its existing clock tick now rereads an eligible selected matter whose queue mark is still missing, without hiding the open detail. Changing the account, selection or deadline, submitting a status update, or leaving the page aborts that read. A pending advance event can be backed up and restored; this build accepts old due-only backups, while earlier builds may reject a backup containing a pending advance event.

| Automated check | Result |
| --- | --- |
| Targeted pytest: SQLite queue timing, expiry, rescheduling, account isolation, backup round-trip, notification stream and lifecycle | 47 passed |
| Desktop Node suite: distinct stages, persisted deduplication, expiry and generic notifications | 174 passed |
| Frontend Node and Vitest suites: independent milestone state and existing account-scoped navigation | 88 and 1310 passed |
| Nuxt production build | Passed |

### Browser reminder queue acceptance

Generated Nuxt in Edge used a disposable verified chat profile and the real backend lifecycle. The user action saved a matter from its real source message, confirmed a deadline and enabled reminders. The scheduler queued the first advance event. Moving the deadline outside its advance window removed that event; moving it into the advance window produced a new event for the new reminder revision. While the details remained open, the advance label changed from eligible to queued without a manual refresh. At the real deadline, the due event replaced the unacknowledged advance event and the second label updated too. Completing the matter removed the remaining pending event and hid the milestones.

Fresh loopback SSE subscriptions read each pending queue state through its first heartbeat, without acknowledging or sending a notification. Both event bodies contained generic text and a target with only the account and matter ID. The due event's recorded creation time was not before the deadline. The run used a deadline already within its advance window; the exact 15-minute boundary is covered by automated backend tests. This does not test Windows banner display or click-through. The backend restart is covered separately below.

```powershell
.\.venv\Scripts\python.exe tools/serve_snapshot_chat_acceptance.py --matters --cold-mib 1 `
  --temp-parent (Resolve-Path tmp) --output tmp/b4-matters-recheck --playwright $playwright `
  --browser 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'
```

Use the Playwright path from the B1 example and a new output directory. The artifacts are `browser.json`, `matter-advance.png`, and `matter-due.png`. The follow-up passed 26 targeted Python tests, 91 Node tests and 1,399 Vitest tests; Nuxt generated 45 routes and the original Edge snapshot acceptance still passed.

### Pending reminders across cold backend restart

Three distinct Windows backend processes ran the stock application lifecycle against one disposable verified profile. The second process reopened the same unacknowledged advance event, including its event ID, timestamp, and reminder revision. Both processes completed shutdown before the deadline. After the deadline elapsed offline, the third process queued exactly one due event with a new ID and removed the expired advance event. The stored matter and reminder revision were unchanged. A fresh SSE subscription after another scheduler cycle still returned only that same due event. No notification was acknowledged or displayed.

```powershell
.\.venv\Scripts\python.exe tools/verify_matter_restart.py --output tmp/b4-restart-recheck
```

Use a new output directory. `restart.json` records the actual backend PIDs, the offline interval, and the queue entries; separate logs record each process's lifecycle. This covers orderly cold restart, not forced termination or installed Windows delivery. The reminder, lifecycle shutdown, and diagnostics regression tests passed (26 tests).

### Desktop reminder acceptance receipts

The desktop consumer previously acknowledged reminders immediately after calling `show()`, and even when native notifications were unsupported. It now records a reminder as accepted only after [Electron's native `show` event](https://www.electronjs.org/docs/latest/api/notification#event-show) and a successful local receipt write. An unsupported or rejected submission is left pending. A timeout means acceptance is unknown: the same consumer does not resubmit it while the callback is outstanding. The just-confirmed receipt can survive an ACK failure so a replay retries the ACK, not the notification. Legacy keys were saved before the native receipt and are not used to acknowledge pending work. Events that the older implementation already acknowledged are not restored.

The backend accepts only a matching event ID, account, unique key and notification kind. It returns a conflict for a stale or mismatched receipt and permits a repeated matching ACK. Locking invalidates navigation and closes accepted notifications. A pending Windows notification is closed if its acceptance arrives after invalidation; the app does not detach it before the callback. Leaving the banner on Windows does not by itself prove that its item has left Action Center, so the consumer retains a bounded set of accepted handles. An expired advance reminder is not displayed or acknowledged as accepted; the scheduler retires stale pending entries.

An isolated run used the real backend, durable reminder scheduler, SSE, desktop consumer, state file and ACK endpoint. The test presenter rejected the first advance notification. A new subscription replayed the **same** event; the receipt retired it and its click delivered the expected matter target to navigation. The due event then arrived independently and was retired after its own receipt. No notification content contained the matter title or source. The backend completed graceful shutdown with an empty pending queue. The Python route and lock tests also verify that a wrong account/key or a non-notification row cannot be acknowledged.

```powershell
.\.venv\Scripts\python.exe tools/verify_matter_restart.py --native-receipts --output tmp/b4-native-receipt-recheck
```

Evidence: `tmp/b4-native-receipt-integration/native-receipts.json` and `receipt-backend.json` in the same directory. **253 desktop Node tests and 25 focused Python tests passed.** The original offline catch-up scenario and B6 source Electron restart passed again (`tmp/b4-native-receipt-restart-regression/restart.json` and `tmp/b4-native-receipt-lock-regression/browser.json`). The presenter was a fixture, not a real Windows banner. An acceptance receipt is not proof that a user saw a banner, and a crash between platform acceptance and saving the receipt can leave delivery unconfirmed. Installed Windows banner, history and click-through checks remain open.

The [refreshed Windows candidate](windows-installer-acceptance.md#refreshed-windows-candidate) also passed this receipt test using the actual backend extracted from the installer.

## B4: scheduled-message prototype admission and recovery

This section records the earlier offline prototype. The later [application integration](#b4-scheduled-and-multi-part-sends) supersedes the original wiring limitations.

The stored result of the last incomplete run now blocks editing or requeuing an entire task when any segment already has a receipt. Changing the job to paused does not erase that evidence. A fully completed earlier recurrence does not block changes to a later occurrence. A job that requires review cannot be cancelled from the prototype panel, and a missing or unrecognized state does not make a job actionable. Queue rows must match the requested account and conversation before the panel displays them.

Reopening an isolated SQLite profile marked an overdue pending job missed and an interrupted running job as needing review. Repeating recovery did not duplicate the records or events. The test suite fails if it reaches the delivery boundary. The focused checks passed **36 Python tests** and **22 Vitest tests**; Nuxt generated **45** routes. No delivery, background worker, Windows notification, or installed-app acceptance was performed for scheduled messages.

### B4 prototype isolation and late responses

The shared API client no longer advertises twelve methods for missing scheduled-message routes. The unused desktop scheduler stream acknowledged notifications immediately after submission, before Windows accepted them. It had no production caller or server route. That stream, its import, state and prototype-only test were removed. The working chat and matter notification consumers are separate and unchanged. No SQLite store or user data was removed.

The isolated editor now requires its caller to supply the queue interface. A creation receipt must identify a new pending job in the same account and conversation before the editor can consume a draft. Closing the panel or switching scope invalidates earlier responses, including after switching back. Unconfirmed operations require a fresh queue read, never an automatic retry. Nine new failing cases reproduced incorrect success, cross-scope state or repeat actions before the repair. All 18 editor checks and 22 targeted desktop notification checks then passed. That test did not enable scheduling or delivery. The later [G0-2 pass](g0-acceptance.md#live-retest-after-restart) did not exercise scheduled delivery.

### B4 receipt and scheduling integrity

The [scheduler](../src/wechat_decrypt_tool/native_send/scheduler.py) rechecks a due row under the write transaction before claiming it or marking it missed. An edit made while another item is awaiting a result must win. A late response cannot overwrite startup recovery. Cancellation records uncertainty and still propagates to the caller.

Only a confirmed, correctly ordered prefix counts. A conflicting sender, recipient, intent, operation or outcome, or an incomplete result, cannot complete the job or schedule its next occurrence. An explicit interruption preserves the confirmed prefix and blocks replay of the entire batch. A corrupt count, index or confirmation in SQLite raises a storage error on read rather than discarding evidence or treating a segment as unsent.

The [31 offline checks](../tests/test_scheduled_send_safety.py) include nine corrupt-storage cases that originally failed and assert that the affected rows remain byte-for-byte unchanged in the checked fields. Evidence: `b4-red.log`, `b4-corrupt-red.log`, `b4-conflict-red.log` and `b4-storage-final.log` in `tmp/phase-b-progress-01a26a5f/`. These checks never submit real messages. At this checkpoint the prototype had no production route, worker or chat control. The [G0-2 pass](g0-acceptance.md#live-retest-after-restart) does not change this separation.

## B5 source acceptance

**2026-12-13 UTC · Passed in source.** The generated Nuxt UI ran in Windows development Electron 45.2.1 with the project backend and disposable synthetic profiles. This run did not use an installed package.

| Check | Observed result |
| --- | --- |
| Connection and data preparation | The four steps started pending. One explicit check verified both encrypted fixture roles, leaving the five files unchanged, continuous sync off and the send step unchecked. Account-list recovery no longer repeats the read. With only a directory in the handoff, the page consumed it once, put no path in the URL and made no credential request. The masked field opened on empty or invalid input and blocked submission. |
| Help and privacy | A controlled discovery denial opened the exact local entry without copying the private message. Searching two other codes and closing with Escape made zero API calls and returned focus. The diagnostics button brought the export control into view without a spurious lock error. Setup request and progress errors no longer log raw request or event details in the tested paths. |
| Performance | The opt-in capture recorded two process samples and a 145.3 ms long frame on the visible chat page in the final integration run. The stopped report matched all 14 in-window stages and excluded the next publication. A regression test rotated the 128-row backend buffer after stop and verified repeat exports still contained the captured timings. |
| Files | Both real Windows save dialogs wrote the selected files. The ZIP passed CRC with exactly `manifest.json`, `desktop-events.json` and `backend-diagnostics.json`. Its 36 stages included the later publication. Neither export contained the checked fixture identifiers, text, credential or path markers. Both backends exited cleanly. The diagnostics fixture lacked avatars; its only HTTP errors were 12 avatar 404s. |

**Automated checks.** Default pytest: 511 passed. B5-specific and related Python tests: 148 passed. Frontend: 96 Node and 1,685 Vitest tests passed, including 87 focused cases. Desktop: 291 Node tests passed. Automated cancellation checks covered both desktop exports and removal of the previous ZIP receipt. Focused suites overlap the full runs. Nuxt generated 45 routes; the build still warns about large chunks. No native agent or ABI profile changed.

**Live and installed boundaries.** The denial was injected only in the test browser, and the path-only input was synthetic. The [earlier read-only directory check](#b5-running-directories) remains separate. There was no live WeChat attachment, send, friend action or real model inference in this run. The observations above concern source behavior, not operator sign-off or installed performance.

Local evidence: `tmp/b5-source-01a27076/evidence/` contains `wizard-7/`, `diag-3/`, screenshots and test logs. `B5-runtime-sha256.json` identifies the 13 runtime sources at handoff, not a package. `B5-integration.json` records the final export hashes. After further lock and notification edits to the shared desktop entry, `B5-handoff-check.json` confirmed the diagnostics IPC and sampler references still matched, and all seven focused desktop tests passed again.

To reproduce, generate the frontend, point the [diagnostics command](#source-electron-diagnostics-and-native-save-acceptance) at that output with `--ui`, and run the [connection check](#b5-explicit-saved-key-verification) in a separate fresh output directory.

### B5 live account and export checks

**2026-12-13 UTC · Source, not an installation.** A private browser context ran the generated wizard against the running source backend. The operator exported the two files from development Electron.

- **Wizard:** Of two readable accounts, only the nondefault account was prepared. One explicit saved-key check verified both message and session databases. The account remained readable and the database count stayed at 23. The snapshot generation, revision, saved-key timestamp, account binding and active sync were unchanged. The separate channel status correctly showed an unconfirmed identity, not send readiness. All seven wizard requests were reads. No send, friend action or active channel probe ran.
- **Discovery:** One live candidate was returned with caching disabled. Both views masked the path. The one-time handoff requested only platform information, left the key field empty and kept the foreground account selected.
- **Files:** The 4,421-byte ZIP passed CRC and contained exactly the three expected entries, including 28 successful backend stages. The 28,859-byte report covered 67.603 seconds, 34 samples and one 68.6 ms long frame. Recomputed summaries matched. Its 14 backend timings matched the ZIP rows in that interval exactly. Both files passed field and value allowlists; no chat text, account identifiers, paths or key material were found.
- **Capture state:** Both exports were made while sampling was on. The persisted setting was off at review. The [earlier synthetic run](#b5-source-acceptance) verified export after stop; these two live files do not establish that result.

Local evidence under `tmp/b5-real-01a27076/evidence/`: `wizard-1/result.json` and `B5-real-verified.json`. Keep the operator's files local. See the separate [group popout fix](#group-chat-popout-regression) for the two IPC errors encountered during navigation.

## B5: privacy-safe diagnostics and performance capture

Settings can export a ZIP with three fixed entries: a manifest, desktop runtime and event counts, and backend snapshot-stage timings. It does not read or copy raw logs. The export includes no chat text, account data, correlation IDs, exception text or path strings. If backend data is unavailable or malformed, the export and Settings show that explicitly rather than reporting an empty healthy backend.

Performance capture is off by default and follows the desktop setting. The main process samples CPU and memory; the main renderer supplies only the duration of observed long animation frames. The trusted main process reduces the URL to a fixed route category before storing any sample. Both exports require an unlocked trusted main frame and a file selected through the native save dialog. When stopped, the capture window is frozen and remains exportable until a new capture or app exit. The backend keeps at most 128 process-local completed stage samples, which the performance report filters to the capture window. It does not start a refresh to gather data.

| Automated check | Result |
| --- | --- |
| Targeted pytest: snapshot timing projection and bounds, strict loopback, snapshot notification and backend lifecycle | 34 passed |
| Desktop Node suite: synthetic privacy markers, trusted-frame IPC, export and sampler lifecycle | 178 passed |
| Frontend Node and Vitest suites; Nuxt production build | 88 and 1312 passed; build passed |
| Isolated Windows Electron | Three real process-metric samples, including renderer Working Set. A blank hidden window did not produce a frame; a painted offscreen fixture produced one real long animation frame (119.7 ms) through the renderer observer. |

### Source Electron diagnostics and native save acceptance

Development Electron 45.2.1 ran the generated UI and stock backend against a disposable synthetic chat profile. The Settings switch started real sampling. A bounded workload on the visible chat window produced a 129.10 ms Chromium long animation frame, recorded through the normal observer and desktop IPC. The export recorded three process samples and reduced the long-frame route to `/chat` without the conversation path.

The first synthetic WAL change completed a normal build, publish and archive while capture was running. After Settings turned sampling off, a second WAL change still refreshed chat, but the stopped report stayed frozen and excluded that second publication. Its 17 stage records matched the real backend rows inside the capture interval. The separate diagnostics ZIP included the later publication and passed its CRC check with exactly three JSON entries. Neither export contained the checked synthetic account, conversation, message, or profile markers.

Both files were saved through the actual Windows save dialogs and the Settings panel confirmed their paths. This was source Electron, not the installer; it did not use live WeChat data. The focused regression passed 40 Python tests, five desktop tests, seven Vitest tests, and the ordinary Edge snapshot flow with two revisions.

```powershell
.\.venv\Scripts\python.exe tools/serve_snapshot_chat_acceptance.py --diagnostics --cold-mib 8 --revisions 2 `
  --temp-parent (Resolve-Path tmp) --output tmp/b5-diagnostics-recheck --playwright $playwright `
  --electron desktop/node_modules/electron/dist/electron.exe
```

Use the Playwright path from the B1 example. In each Windows save dialog, select the exact path printed by the runner. It writes `browser.json`, `performance.json`, `diagnostics.zip`, `archive-verified.json`, and a Settings screenshot in the new output directory.

## B5: built-in error reference

Settings, inline errors and the expanded send receipt open the same locally bundled reference. It contains 46 distinct codes and three symptom topics without a fixed code. The source check covers all 15 native and friend codes, seven saved-key codes and four directory errors. The guide accepts a known code, a well-formed unknown code for a no-match result, or an empty query. It never copies exception text, usernames or paths into search. Search supports plain keywords and categories; an uncatalogued code shows a no-match state. The guide does not call a backend and cannot retry a request or send a message.

Snapshot refresh now carries the same code through its HTTP error response and its background failure status, while keeping the original stage and message. Closing the guide restores focus to the opener, and keyboard input inside the modal does not trigger underlying application shortcuts.

| Automated check | Result |
| --- | --- |
| Targeted pytest including the shared snapshot failure code and existing snapshot/lifecycle tests | 35 passed |
| Frontend Node and Vitest suites; Nuxt production build | 88 and 1317 passed; build passed |
| Earlier Windows Electron run with the Nuxt production build and backend API blocked | Passed: opened from Settings, listed the then-current 28 entries, found `snapshot_refresh_failed` exactly, and restored focus after Escape. 22 attempted API calls were blocked. |

## B5: connection and data preparation wizard

The home page, empty-chat prompt and idle database preparation screen link to a four-stage status page. Select an existing account to check its evidence, or [discover a directory](#b5-running-directories) to prefill the preparation page. A path never identifies an account. Switching accounts cancels prior checks and clears their results.

The wizard separates a configured local source, a saved key, usable local data, a recorded snapshot publication, and active continuous sync. A saved key is not presented as revalidated. Imported data can be browsed without a live source or a published generation. A failed sync is visible even when earlier local data remains readable. The independent send card reads existing client/status metadata only when requested; an account match, unlocked window and unquarantined ready state are required before it reports readiness. That status is not evidence of a successful send.

The original wizard did not start sync, collect credentials, discover process handles, run a new native self-check, or send messages. It links to the existing backup import workflow. The legacy database preparation transport was not changed in this slice.

| Automated check | Result |
| --- | --- |
| Frontend Node and Vitest suites; Nuxt production build | 88 and 1323 passed; build passed |
| Desktop Node suite | 178 passed |
| Windows Electron with the production build and synthetic import metadata | Initially no account selected. Archive became readable without a live source. Send stayed unchecked until requested. Observed four GET requests and no writes or probes. |

### B5 explicit saved-key verification

The wizard offers a manual check only for the selected account with a configured local source and a saved key. The loopback-only endpoint accepts just the account, enforces local client/Host/Origin even with LAN enabled, and uses the ordinary app-lock boundary. It reads one representative encrypted database's first page for each of the message and session roles and checks the existing page authentication. It validates the stored binding and file identity before reading and rechecks both before reporting a result. It does not open a running WeChat process, request a new key, follow source links, persist source metadata, or write a snapshot.

The reply contains only the selected account, a fixed result and the verified roles. Missing roles, unsupported/plaintext pages and a page authentication mismatch are distinguished from operational errors such as a read failure, corrupt store, or a changed binding. No response contains a key, source path or authentication digest. Success is sample evidence at check time, not a claim about every shard, full database integrity, live sync or sending. Opening already-readable chat does not require a successful key check. Account change, rereading status or leaving the page cancels the old check; late results cannot appear on another account.

The generated wizard passed in source Electron with real encrypted synthetic message and session databases. Selecting the account did not request verification; clicking requested it once, displayed both roles as verified, and kept sending unchecked. Source files, credential file, source metadata and pointer retained identical bytes, the watcher stayed off, and the temporary profile and listener were removed. **23 endpoint cases** and **63 related backend regressions** passed, along with **76 focused Vitest cases**; Nuxt generated **45 routes**. Local evidence: `tmp/b5-saved-key-source-final/browser.json`. To reproduce with the source-Electron fixture command from B1, replace that section's mode flags with `--connection-key --cold-mib 8 --revisions 1` and use a new output directory. This does not verify runtime handle discovery, an installed package or a live account.

## B6: backend lock and credential-control boundary

The backend now registers the app-lock controller. The desktop child receives a new control secret on each launch. Electron uses the secret for loopback control without sending it or following redirects. Control rejects browser origins, and invalid payload errors do not repeat submitted credentials. Electron validates the backend's acknowledged lock state and key identity rather than treating any successful HTTP status as an unlock. Built-in windows validate their sender frame before accepting credential IPC.

The backend rejects new API and MCP access while locked, corrupt or interrupted during migration. Static UI and the health check remain available. Protected responses are not cacheable. A lock changes the request epoch, so already-admitted streams cannot send subsequent protected chunks even after immediate unlock. Chunked streams use the [ASGI response-body end](https://asgi.readthedocs.io/en/latest/specs/www.html#response-body-send-event); a declared-length response is interrupted instead of being reported complete. This does not cancel work that was already accepted or recall bytes already transmitted.

Isolated loopback HTTP verification used the actual Node lock manager and Python app, with only a synthetic credential file. It confirmed seal, lock, rejection of protected reads, health availability, termination of an already-open stream, authenticated unlock, and explicit unseal. No desktop profile, real credential or installed app was involved.

| Automated check | Result |
| --- | --- |
| Targeted backend pytest: control authentication, lock/corruption, stream revocation, network boundaries and lifecycle | 127 passed |
| Desktop Node suite including trusted-frame registration and verified backend acknowledgments | 182 passed |
| Frontend Node and Vitest suites | 88 and 1323 passed |

### B6 desktop startup and lock ordering

Each desktop backend opens its health and authenticated status endpoints first. For an unsealed profile, approval starts services once, and normal requests remain blocked until those services are ready. A corrupt, inconsistent or unreachable backend does not open the main window. A replacement process is checked from disk and receives no old key. The standalone backend keeps its original startup path.

Locking publishes the desktop state before contacting the backend. A queued lock supersedes delayed password authentication or an old unlock acknowledgment. If the backend cannot confirm the lock or unlock, the desktop stays locked and the owned child is stopped rather than treating the response as success. Output moves are blocked before copying if either directory contains a vault state, migration journal or vault backup marker.

Ordinary unsealed startup does not submit an unlock key or change the credential vault.

| Automated check | Result |
| --- | --- |
| Targeted backend pytest: approval and lifecycle, API/MCP boundary, and standalone regressions | 130 passed |
| Desktop Node suite: delayed unlock, false receipts, output safety, and main-window refusal | 189 passed |
| Frontend Node and Vitest suites, including the unavailable settings state | 89 and 1323 passed |
| Actual Node manager against loopback Uvicorn with isolated data | Fresh and replacement backend: blocked before approval, available after approval. Corrupt backend: blocked throughout. |

### B6 authenticated control and sealed startup

The desktop encrypts every control request using AES-GCM, with the method, exact route, and increasing request number as associated data. Each authenticated reply binds the request, status code, and actual response bytes. The backend rejects outdated request numbers and browser origins; the desktop rejects missing, changed, or wrong-process receipts. No plaintext compatibility mode remains. Electron disables backend reload under the same secret so that a new server cannot reset the replay counter without a new secret. These checks authenticate the per-launch secret holder and protect control payloads in transit. A local relay can still forward encrypted traffic; the proof does not authenticate the ordinary HTTP renderer or protect against a process that can read the desktop or backend memory.

The manager and backend support a matched sealed profile as a distinct startup state. Both sides stay locked until password verification supplies a fresh key, and the backend admits no protected request until its services have started. If startup fails, the backend clears that unlock's key. If a lock supersedes it during startup, the unlock is rejected.

| Verification | Result |
| --- | --- |
| Targeted backend pytest: replay, altered requests, wrong key, failed cold startup, and re-lock | 133 passed |
| Desktop Node suite: forged, changed, and replayed receipts, plus the production renderer guard | 194 passed |
| Node manager against real loopback Uvicorn with isolated profiles | Normal startup and replacement, corrupt-vault refusal, cold sealed startup, wrong-password refusal, unlock and re-lock passed. A separate unsigned HTTP listener received no approval. |

### B6 bundled desktop password window

The password form opens only for a matched sealed profile. It is loaded from bundled files in a dedicated, non-persistent Electron session and cannot navigate or load remote resources. The preload exposes only lock status and password submission. The main process validates the current window, session, top frame, and exact file URL before accepting either call. The regular renderer is not created on cold startup until the authenticated backend has approved access. A wrong password never loads chat.

The tray can re-lock a sealed profile. On re-lock, the main and session windows are hidden rather than destroyed to preserve in-memory drafts and attachments. The app closes its transient child windows and DevTools, invalidates notification content/navigation, and revokes new ordinary IPC. A lock-generation check rejects late IPC results, and prevents a stale media operation from writing to the clipboard or promoting a temporary export. The operating-system clipboard and completed exports are not recalled. A request that reaches the vault just after lock now returns an explicit 423 instead of a generic 500.

| Verification | Result |
| --- | --- |
| Targeted backend pytest: lock admission, in-flight request transition, lifecycle and network boundaries | 134 passed |
| Desktop Node suite: exact frame/partition, window handoff, IPC and media revocation, stale notification clicks | 199 passed |
| Frontend Node and Vitest suites | 89 and 1323 passed |
| Actual Electron sandbox, unpacked and ASAR-packed unlock assets | Styles, password form and popup denial worked; the same file in another window could not submit; wrong password stayed locked and cleared the input. |
| Source Electron main process and actual isolated Python backend | Cold boot requested no ordinary renderer before password success. Tray re-lock denied HTTP and ordinary IPC; re-authentication reused the same renderer and synthetic draft. The ordinary renderer was a fixture, not the production Nuxt UI. |

### B6 generated chat recovery after unlock

The continuous snapshot worker no longer turns an actual locked credential vault into an ordinary key failure. It stops when a protected credential read reports the lock, including the final publication recheck, without confirming an interrupted request. A separate one-shot still reports `app_locked`, and corruption or unrelated key and I/O errors stay terminal. This does not postpone revocation, undo an already committed publication or change what the HTTP app-lock epoch protects.

The Electron main process sends only the actual Boolean lock transitions to the main and independent session windows. Retained chat/SNS snapshot readers cancel their outstanding status reads and close subscriptions on lock. After authenticated unlock they fetch fresh status and reattach to SSE. They do not replay a hand-triggered request or clear unrelated errors; a generic disconnect without a proved lock remains visible rather than being silently retried. This is a resume signal, not the permission boundary: the existing protected API and ordinary IPC checks still determine access.

Source Electron **45.2.1**, generated Nuxt, the regular Python backend, and the real credential-maintenance process were exercised together on disposable synthetic data. The flow enabled the lock from the actual Settings page, showed the bundled password window, and refused the wrong password without opening protected data. Actual close-to-tray policy then hid both chat windows and kept HTTP at 423 and ordinary IPC denied. After verified unlock both existing windows and the unsent draft were retained. The next committed WAL appeared without a manual refresh: SSE, the actual chat API, and both rendered windows reported the same message ID and revision 2. A cold process restart produced only the local unlock window before authentication, then reopened the generated chat and the same persisted revision. The profile was removed and the backend listener closed.

**144 backend tests**, **242 desktop Node tests**, and **66 targeted Vitest tests** passed; Nuxt generated **45 routes**. Local evidence: `tmp/b6-real-chat-unlock/browser.json` and the wrong-password and restored-tray screenshots. Reproduce with the source-Electron fixture described in the B1 section, using `--app-lock --cold-mib 8 --revisions 1` in place of the B1 flags and a new output directory. This run did not exercise physical shortcut or idle timing, real WeChat, or an installed package.

### B6 credential migration recovery

The backend records its stage before writing backup data or changing any live credential store. An interruption during staging discards only that transaction's workspace. An interruption while applying restores the prior state after verifying the entire rollback manifest and its file hashes. A committed or rolled-back transaction can resume backup cleanup without restoring files again. The journal is removed last; an unrecognized journal, damaged rollback copy, wrong vault identity, or unclassified backup blocks startup without deleting the evidence.

The desktop stages the old and new password-wrapped records against the resolved output directory before sending the migration. It never sends an inverse migration on an unknown result. After the previous process has exited, a replacement backend recovers its journal before starting services, and its authenticated, healthy vault identity selects which wrapped desktop record to retain. Unknown identities leave the pending record intact. Recovered sealed profiles remain locked and require the appropriate password.

AI credential migration covers both the working SQLite database and the known `before-deepagents-v3.sqlite3` backup. Rollback uses the [SQLite backup API](https://docs.python.org/3/library/sqlite3.html#sqlite3.Connection.backup); it does not delete live WAL sidecars to force recovery. Sealing also rebuilds SQLite pages and checks that the [WAL checkpoint](https://sqlite.org/pragma.html#pragma_wal_checkpoint) completed. The verified scope is the application-owned files and known backup, not filesystem-level secure erase, external backups, or sudden power-loss durability.

| Verification | Result |
| --- | --- |
| Targeted backend pytest | 155 passed, including hard process exits across staging, apply, rollback and cleanup; corrupted evidence; WAL-only committed data; and raw plaintext markers in live, retired and deleted-row fixtures. |
| Desktop Node suite | 208 passed, including lost replies before and after each of the three migration modes, incomplete desktop cleanup, and an unrelated authenticated key ID. |
| Actual Node manager and freshly spawned Python backend with synthetic data | An abrupt exit after replacing vault metadata rolled both sides back. An exit after the verified backend commit promoted the staged desktop wrapper, cleared both journals, and required the new password before the data API reopened. |

### B6 offline credential maintenance

The regular backend no longer performs credential migrations over HTTP, including authenticated requests. The desktop stages its wrapped records and waits for the old backend to exit. It starts a one-shot worker that does not load FastAPI or start background services. Commands and keys pass through private stdin; stdout is limited to a small receipt. The desktop does not treat a worker receipt as startup approval. It waits for the [worker to exit and its pipes to close](https://nodejs.org/api/child_process.html#event-close), then launches a fresh regular backend and verifies the expected vault state before promoting the staged record or reopening data access. A failed or uncertain receipt leaves the recovery record in place.

The regular backend and worker hold the same exclusive, OS-managed lock for the resolved output directory. The regular backend holds it before startup until shutdown. A second participating process cannot mutate that output while the first still owns it; older builds and external writers that do not use the lock are outside this guarantee. The build script requires a [functional smoke check against the frozen backend](#b6-frozen-windows-backend-and-unpacked-layout).

| Verification | Result |
| --- | --- |
| Targeted backend pytest | 162 passed. The source worker handled all three modes, rejected malformed input, and refused a profile owned by a real running backend. |
| Desktop Node suite | 213 passed. Tests cover exit/pipe ordering, missing and stale receipts, timeout, and rejection when the old backend handle is still active. |
| Node manager, real private worker, and real Python server processes | Seal, password change, unseal, fresh startup confirmation, and old-password refusal all passed using isolated synthetic credentials. |

### B6 frozen Windows backend and unpacked layout

The build now requires a structured runtime receipt identifying a frozen executable, not just exit code zero. In fresh isolated profiles it rejects a malformed maintenance command without changing files, then runs actual private-pipe seal, rekey and unseal operations. The synthetic token is absent in sealed state, the envelope matches the requested key identity, and unseal restores the token. No fixture keys, token, or raw worker output are included in the smoke report. `--staging-root` requires a new absolute directory, puts PyInstaller outputs and its cleanup cache there, and leaves the checked-in source and previous packaging directories alone.

A current Windows x64 build passed the frozen smoke and was bundled with the freshly generated Nuxt site in a separate electron-builder `--dir` output. The bundled backend SHA-256 matched the smoke-tested executable. Seven ASAR entry files, including the bundled lock/settings files, and two UI route documents matched their source inputs byte-for-byte. FFmpeg and the desktop executable were present. The packaged desktop executable was not launched.

The **bundled** frozen child was then started over isolated loopback. The health endpoint responded, but protected API requests returned 423 before authentication. The signed control protocol rejected the wrong key, accepted the correct key and allowed the empty isolated account API, then re-locked it to 423. Authenticated shutdown was accepted and the worker exited cleanly with code zero. **249 desktop Node tests passed.** Evidence: `tmp/b6-frozen-maintenance-current/pyinstaller/backend-smoke-5Ce5gx/backend-smoke.json`, `tmp/b6-frozen-maintenance-current/unpacked-assets.json`, `tmp/b6-frozen-maintenance-current/verified-backend-sha256.txt`, and `tmp/frozen-backend-lifecycle-muakkY/frozen-backend-lifecycle.json`.

With the Windows build dependencies already installed, use a new staging path to reproduce the frozen build without overwriting the release directory:

```powershell
$env:UV_NO_SYNC = '1'
$env:UV_OFFLINE = '1'
$env:UV_NO_ENV_FILE = '1'
node desktop/scripts/build-backend.cjs --staging-root 'G:/xwechat/tmp/frozen-build-recheck'
```

For the directory package, copy the normal electron-builder configuration, point `directories.output` at a new directory, and point the existing UI/backend resource entries at the generated `frontend/.output/public` and the staged `backend` directory. The run used the checkout's Electron 45.2.1 distribution and `npmRebuild: false`, then invoked `electron-builder --projectDir <desktop> --config <staging-json> --win dir --x64 --publish never`. Run `node tools/verify_frozen_backend_lifecycle.cjs <absolute-packaged-backend-exe> <absolute-scratch-parent>` for the isolated HTTP check. Use a separate Windows user or VM to test the unmodified GUI or installer; the current packaged program resolves its own desktop profile early in startup.

### B6 wrapped package GUI and live snapshot

The first GUI run opened the packaged credential dialogs and locked and unlocked both windows, but the frozen backend failed to publish a real synthetic WAL update. The failure was reported during the disk-capacity stage; the actual cause was a missing `win32timezone` import made by pywin32's native file-attribute conversion. The Windows freeze now includes the module, and the build smoke runs the real snapshot link capability probe in a disposable directory before it accepts the frozen runtime receipt. The slower packaged restart also exposed repeated renderer diagnostic sends and desktop fallback attempts during the lock transition. The diagnostic queue now pauses, cancels its in-flight request without replaying an unknown result, and resumes only unsent pending events on unlock.

The rebuilt Windows x64 package passed the GUI sequence with an isolated synthetic profile: the bundled form enabled the lock, rejected the wrong password, and the correct password restored the same main window, chat popout and draft. Hiding to the tray denied new protected HTTP calls and the renderer's backend-port IPC. After unlock, both windows displayed the same message from the new WAL revision (1 → 2), with no manual refresh. A cold restart exposed only the bundled unlock window and returned HTTP 423 until the correct password restored the same archived revision. No unexpected HTTP or snapshot protocol error was recorded; the fixture has no avatars, so those requests produced the expected 404 placeholders. The backend port closed and no fixture processes survived.

The scratch package runs the production code from `app.asar`, the bundled Nuxt output and the actual frozen backend. Its only ASAR differences are one fixture-only entry and the package's `main` field; 152 other ASAR files were identical. The test entry requires the synthetic profile and redirects storage before the application loads. It is never part of the stock package. The run used the current Windows desktop for transient tray and shortcut registration; it did not press a physical shortcut or click the tray icon. This run did not test the stock GUI, the NSIS installer or actual OS idle.

Evidence: `tmp/b6-packaged-lock-verified/verification.json`, `tmp/b6-packaged-lock-verified-gui/browser.json`, `tmp/b6-frozen-snapshot-probe/pyinstaller/backend-smoke-45XiHD/backend-smoke.json`, and the earlier failure `tmp/b6-packaged-lock-gui-final/browser.json`. The same GUI sequence also passed against source Electron (`tmp/b6-packaged-lock-source-regression/browser.json`). Regression suites: 249 desktop Node tests, 91 frontend Node tests, 1,433 Vitest tests, and 50 focused Python snapshot tests passed.

With the staged stock package from the preceding build, use a new `b6-packaged-*` name under `tmp`:

```powershell
$config = (Resolve-Path tmp/b6-frozen-snapshot-probe/electron-builder.staging.json).Path
$fixture = Join-Path (Resolve-Path tmp).Path 'b6-packaged-lock-repeat'
node tools/build_packaged_lock_fixture.cjs $config $fixture
$package = Join-Path $fixture 'electron/win-unpacked'
$playwright = Join-Path $env:USERPROFILE '.cache\codex-runtimes\codex-primary-runtime\dependencies\node\node_modules\playwright'
.venv\Scripts\python.exe tools/serve_snapshot_chat_acceptance.py --packaged-fixture (Join-Path $package 'xwechat.exe') `
  --app-lock --revisions 1 --cold-mib 8 --temp-parent (Resolve-Path tmp) `
  --output tmp/b6-packaged-lock-gui-repeat --playwright $playwright
```

If Electron reports an incompatible inherited [Windows sandbox ACL](https://raw.githubusercontent.com/electron/electron/v45.2.1/shell/browser/win/install_dir_access.cc), use a clean Windows temporary directory for the QA checkout, keep the verified paths under its `tmp/b6-packaged-*` directory and compare the copied files before launch. The [current run](#b1-b2-and-b6-development-checks) did not require a permission change or a sandbox switch.

### B6 local credential settings

The regular Settings dialog exposes only a parameterless desktop action. It opens a separate bundled app-lock settings window, and the regular renderer no longer has password IPC. The local window sends only the required password fields for enable, disable, or password change. The desktop checks the window, session and top-level file URL, excludes competing lifecycle changes, and rechecks authorization before writing the pending record. Settings is separate from the unlock window; an OS lock revokes in-flight authorization before migration staging.

The old backend now stops gracefully for credential maintenance. It refuses new API admission and suppresses further protected responses, while keeping the existing key until admitted backend work ends. The desktop requires a valid shutdown receipt and a clean process exit before launching the maintenance worker. If that cannot be verified, it does not force a migration. Enable and password change require a new unlock; disabling resumes the existing in-memory renderer only after an authenticated fresh backend confirms.

| Verification | Result |
| --- | --- |
| Targeted backend and complete desktop suites | 163 backend tests and 214 desktop tests passed. |
| Frontend Node/Vitest and Nuxt generation | 89 Node and 1323 Vitest tests passed; generated 45 static routes. |
| Generated Nuxt in actual Electron with an isolated backend | The real Settings action opened the bundled local form; only that form could submit passwords. |
| Actual Electron main, regular backend and maintenance subprocess with a synthetic renderer/data | Enable, wrong-current-password refusal without starting a worker, password change, old-password refusal, and disable passed. Each maintenance operation followed a clean ordinary exit; the same main renderer and synthetic draft survived. |
| Actual Electron with an interrupted maintenance subprocess | An exit after backend commit but before receipt showed an unresolved result and did not retry. A fresh desktop startup recovered matching records and loaded no ordinary renderer until password unlock. |

### B6 automatic locking policy

The bundled settings window configures system-idle locking (off, 5, 15, or 30 minutes), locking when the main window is hidden to the tray, and an optional global lock shortcut. A normal taskbar minimization does not count as hiding to the tray. An encrypted profile always starts locked; there is no bypass setting. Saving a policy does not restart the backend or migrate credentials.

The two desktop global shortcuts reserve each other's configured keys as well as built-in combinations. The lock shortcut checks the platform registration before saving, keeps the existing shortcut on write failure, and ignores callbacks from rejected or retired registrations. The Electron idle probe is authoritative; a read error is logged and locks the app rather than substituting time elapsed since opening the window.

Malformed saved accelerators such as `Control++L` report a shortcut error after unlocking instead of silently binding a different key. System lock also blocks protected IPC. Late subscribers receive the current lock and maintenance flags; one failed listener cannot prevent the others from suspending. A window failure does not stop the remaining concealment steps. Diagnostics omit titles and chat content.

| Verification | Result |
| --- | --- |
| Complete desktop Node suite | 216 passed, including trusted policy IPC, conflict and write-failure rollback, stale callbacks, idle thresholds and probe failure, tray policy, and cold startup from a legacy record. |
| Source Electron with a real loopback backend and isolated synthetic credentials | Policy persisted and reopened without a backend restart or another maintenance worker. Both shortcut conflict directions were rejected. Taskbar minimization kept the API available; hiding to the tray, invoking the registered shortcut callback, and injecting system idle at the threshold locked it. Unlock restored the original renderer and draft. The test did not press a physical shortcut or wait for actual OS idle. |

### B5 running directories

The connection page requests `GET /api/wechat/discover` only on demand. This local-only, non-cacheable route checks open file names for the current Windows user and session. The same process must have both a numbered message database and the session database open under one storage directory. Detection does not open a database, read credentials, select a user or perform a native send check. [Windows file lists may be incomplete](https://psutil.readthedocs.io/stable/#psutil.Process.open_files); a running process without a match is not proof of logout. The wizard distinguishes this case from no process, access denial and a changed process. Selecting a candidate prefills only the storage path for review.

The user-approved read-only Windows check returned one candidate with an existing storage directory through an isolated ASGI route in 579 ms. No account or path is in the measurement (`tmp/phase-b-progress-01a26a5f/b5-windows.json`). This does not prove native identity, G0-1, G0-2 or installed behavior. The focused backend suites passed 32 tests; the wizard, handoff and error-reference suites passed 26 tests.

In the final stock ZIP the same read-only check found one candidate. The empty-profile wizard no longer requires an existing account. Both pages applied the privacy blur to the path. Choosing the directory prefilled the expected storage folder and consumed the session handoff once. No path appeared in the URL or observed console output. The check made no credential, decryption, sending or friend request. No real account was loaded. The synthetic saved-key check was a separate run. See `stock-final-zip/launch.json` and `final-b5/browser.json` under the same root.

The preparation page consumes the selection before awaiting platform detection. A delayed reply cannot take the next selection, overwrite a manual edit or request keys for a changed selection. Malformed handoffs are removed and reported without logging the rejected text. Four regressions were reproduced; the two affected UI suites passed 24 tests (`b5-privacy-red.log`, `b5-privacy-confirm.log`).

### B6 password-only lock

The application password is the only unlock method. New records contain only the password wrapper. An existing v1 record retains its old metadata for pending-migration equality and rollback. Reading a record does not rewrite it. After a confirmed password change the data key rotates and the new record omits the obsolete metadata. External backups are unchanged. The credential vault does not encrypt chat databases or media.

The lock suites passed 31 desktop and 42 backend tests. They cover authenticated control, lost receipts, password changes, wrong passwords, locked reads and recovery.

## Remaining acceptance and next development

- **B3:** The real loopback fast endpoint met the 100 ms target on the large synthetic indexed snapshot. Source Electron and the stock ZIP verified the generated drawer, native-video attribution and sender filtering, local portrait rendering and failures, cancellation and generation mismatch/recovery. The operator passed [all seven source checks](#b3-a4-and-a5-source-walkthrough). Verify the installed drawer separately with representative account data.
- **B4:** [Source acceptance passed](#b4-live-delivery). The [isolated Windows run](#b4-acceptance-evidence) verified both timed receipts and a real missed-job click. Check banner visibility, history and click-through on the installed candidate without repeating the live sends.

The only live WeChat checks in this pass were read-only process, window and directory observations. There were no live sends, friend actions or model calls. [C2 minutes](phase-c-handoff.md#c2-cited-minutes-and-classification) and the [owner-intervention check](phase-d-prerequisite-review.md#owner-intervention-and-local-inference) used real local models on synthetic input, without sending. The [earlier Windows packages](windows-installer-acceptance.md#stock-zip-lifecycle-initial-failure) predate the quit repair. Neither was installed or released.
