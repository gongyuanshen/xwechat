# G0 development and acceptance

**December 13, 2026 UTC · G0 complete (4/4).** The operator accepted the [in-app self-check](#live-retest-after-restart) for G0-1. Cases 01–07 passed within their stated scope. The Windows result applies only to the earlier candidate.

| Gate | Verified scope | Remaining limits |
| --- | --- | --- |
| G0-1 · Channel status | **Complete by operator sign-off.** The [post-restart self-check](#live-retest-after-restart) confirmed a matching account, supported ABI and friend capability on WeChat 4.1.15.13. | One profile. The operator accepted the in-app result in place of a separate command-line report and cleanup trace for this round. |
| G0-2 · Results and review | **Passed for the tested source.** Private text, quote, group mention, switching accounts with drafts, friend approval, and [owner interruption after segment one of five](#live-retest-after-restart). The [quote repair](#quote-receipts) passed live retesting without manual review. | The live interruption was by the owner. It does not test a peer interruption or enable scheduled or batch delivery. |
| G0-3 · Controlled reply | **Passed for controlled use.** One [single-segment reply](#two-account-check) and one [owner-interrupted reply](#live-retest-after-restart) matched history and ledger records. [Two local models](#local-models) ran separately on synthetic messages. | No claim about prolonged unattended use or which model ran in the live tests. |
| G0-4 · Windows | **Passed for the [tested candidate](windows-installer-acceptance.md#notebook-launch-and-profile-migration).** A fresh install and a separate 1.6.1 → 1.7.0 upgrade each matched 390 files. Both default uninstalls preserved the synthetic profile. The installed wizard distinguished readable history from unchecked sending. | Smart App Control blocked Setup on the notebook host. This result does not certify the host, a public release or the later source changes. |

## Live retest after restart

**December 13, 2026 UTC · 09:32–09:42.** The source application restarted after the receipt changes. The operator ran the tests. The verifier read application status and checked recorded events for the test pair from 09:37:30 to 09:42:03 without retrieving message bodies.

- **04 — passed.** The five-segment attempt started at 09:38:44. The first segment's operation and server IDs matched the ledger. Both archives had one copy with that server ID. One outgoing plain-text message from the owner followed. At 09:39:15 the attempt finished with `interrupted=true`, reason `owner_message`, and **one of five** segments confirmed. The UI showed the same count. No operation for the remaining four segments or retry appeared in the test window. The full text shown in history is the planned draft, not five sends. Interruption by a peer was tested only in isolation.
- **02 — passed.** The new private quote was submitted at 09:41:10. The outgoing type 49/57 row matched both ledger IDs. At 09:41:32 the result was `local_outgoing_observed`, with no manual review, error or retry. The operator confirmed that the application reported success automatically. The receiving profile's archive had no matching row at the check. This is evidence of local submission and confirmation, not a server acknowledgment or a read receipt. The original manually reviewed operation remains unchanged.
- **G0-1 — application check verified for one profile.** At 09:34 neither profile had a cached match. At 09:42 the application reported WeChat 4.1.15.13, a supported ABI, matching account, ready channel and friend capability for the profile used in 04. The other profile's identity was unknown, not mismatched. This result is new since the restart. The operator closed G0-1 on this evidence. No separate command-line probe was run for sign-off, and its zero-action counters and cleanup trace were not independently verified.

Local evidence before sign-off: `tmp/g0-recheck-20261213-0942/summary.json`. The saved report records the checks performed, not the subsequent acceptance decision. Run `node tmp/g0-recheck-20261213-0942/verify.cjs` to check the saved status and receipt projections without contacting either account. This is source acceptance, not a new installer test.

## Two-account check

**December 13, 2026, 07:58–08:34 UTC.** The operator performed the live actions. The audit used account-scoped application status and local receipt and archive metadata. It did not submit, retry or resolve any operation. Times below are UTC. The archive lookup used the selected chat, direction, non-revoked status and a window from two seconds before to four seconds after the operation's creation. A timestamp alone was not a delivery receipt.

| Case | Result | Evidence |
| --- | --- | --- |
| 01 · Private text | Passed | 08:07:10. Server accepted. The outgoing row matched both ledger IDs. |
| 02 · Private quote | Sent; manual confirmation | 08:08:38. One outgoing type 49/57 row with a server ID at +2 s. The ledger had no returned IDs, only a local queue acknowledgment followed by an unknown outcome. The operator saw it in WeChat and recorded `reviewed_sent` / `observed_sent`. Zero retries. The archive row corroborates that review; it is not an exact ledger ID match. |
| 03 · Group mention | Passed | 08:12:04. Server accepted. Both IDs matched the outgoing row. The operator verified the mention. |
| 04 · Mid-reply interruption | Not covered in this first run | The only automatic reply in this window had one segment. The [later owner-interruption test](#live-retest-after-restart) passed. |
| 05 · Account switch | Passed for drafts | The operator switched accounts and confirmed the drafts survived. Status showed both profiles with snapshots. Both clients being logged in does not mean both archives refresh concurrently. |
| 06 · Friend approval | Passed | 08:26:42. One server-accepted operation. The operator confirmed the new friend. |
| 07 · Controlled reply | Passed once | 08:28:53–08:29:14. One incoming trigger, one submission, one completed segment, no interruption or retry. The saved operation and server IDs matched the ledger. The same server ID appeared once on each side. The result was `local_outgoing_observed`, not a separate server acknowledgment. |

The [status reader](../src/wechat_decrypt_tool/native_send/service.py) returned a cached positive application self-check for the account used in 06 and 07, not just window detection. The other account's current match was unknown, not a mismatch. At 08:35 and 08:45 the selected refresh worker changed with the active profile. The reply account was paused at the last check. No second reply was requested.

## Quote receipts

The original [snapshot reader](../src/wechat_decrypt_tool/native_send/service.py) could inherit the request's pre-send generation. It also interpreted byte-valued SQLite column names as strings with a byte prefix, missing the sender column, and compared a whole quote payload with the visible reply. Isolated SQLite fixtures reproduced both a stale generation and a missed quote. The historical ledger cannot tell us when the newer generation became available.

The read now pins the latest published generation without changing the caller's view. Without a returned outgoing ID, a quote needs one outgoing record in the right account, conversation and time window with positive IDs, the exact quoted message ID and matching reply text. Ambiguous records stay unresolved. Neither the wait limit nor the retry policy changed. A confirmed manual review also clears the [composer's stale error](../frontend/components/chat/MessageInputWorkspace.vue) and the [second window's old error code](../frontend/composables/chat/useChatMessages.js) without altering the original ledger.

**Regression:** 161 focused Python cases (including nine isolated application checks), 96 frontend Node tests and 1,646 Vitest tests passed. The [snapshot cases](../tools/tests/test_g0_receipts.py), [manual review](../frontend/tests/chat-send-receipt-review.test.js) and [separate window](../frontend/tests/chat-popout.test.js) use test data. The three UI failures were reproduced before repair. The [live retest](#live-retest-after-restart) used the updated source; no new installer was built.

Local evidence: `tmp/g0-receipts-20261213-0833/summary.json`. Recheck the saved metadata and test results with `node tmp/g0-receipts-20261213-0833/verify.cjs`. This does not contact either account.

## Live profile and startup recovery

**December 13, 2026 UTC · Source build.** The operator opened one existing profile without reimporting it. After restart, the backend was ready in 3.3 seconds. At 07:39 it had been running for 38 minutes, refresh was enabled and the archive matched revision 333. Windows identified a responsive WeChat 4.1.15.13 window. The passive status still reported an unknown account match and ABI. Neither the window nor a readable archive verifies outbound identity or friend capability.

**Incoming messages and drafts.** A read-only count first matched the private marker only. The operator then sent the group marker from the cooperating account. The final check found one non-revoked incoming row with a server ID in each expected chat type, with no duplicate of either marker. The operator reported that the private quote and group mention survived switching conversations. This was a draft check, not a send or a switch between live accounts. Between 06:07 and 07:42 UTC, the local ledgers recorded zero new message intents, zero new friend operations and zero updated automatic-reply attempts. Automatic replies stayed off.

**Two different failures:**

- In the first launch the backend exited with code 1 **480 ms before** the window appeared. A separate Windows trace identified a media player terminating two Python timer processes, not the original backend. After the player exited, the same timer completed 135 seconds normally. [Electron](../desktop/src/main.cjs) now reports unexpected loss of its current, confirmed backend. The [connection wizard](../frontend/pages/connection.vue) and [account loader](../frontend/stores/chatAccounts.js) stop waiting after 15 seconds. A late request cannot overwrite a newer selection, and a malformed list is not an empty profile. In Edge the original controls were still disabled at 21.6 seconds. With the fix, closed and unresponsive endpoints both produced explicit errors and enabled manual retry in about 15.1 seconds.
- The first run with the existing profile stopped refreshing at revision 300. Windows denied replacement of the snapshot pointer during a [concurrent timing check](phase-c-handoff.md#c1-real-account-timing). A separate reader in a synthetic profile reproduced the same error, but no handle was traced to the original failure. The old pointer stayed intact. A new publication succeeded after the reader closed. With the other test stopped, the live watcher progressed to revisions 303, 306 and 333. The storage and retry policies are unchanged.

**Isolated verification.** The current run passed 134 focused Python, 277 desktop Node, 96 frontend Node and 1,645 Vitest tests. A clean build generated 45 routes. With an empty profile, Electron refreshed the account list and both Electron and the backend exited normally. Four Edge runs repeated the seven synthetic account switches and the interruption and manual review checks [described below](#account-switching-and-interruption-recovery). Two fresh Qwen2.5-1.5B-Instruct CPU runs on synthetic input retained their drafts as `interrupted` and `needs_review`. Four restarts served 72 read-only test requests without a live sender.

Local evidence: `tmp/g0-joint-20261213-01a26ddc/joint-summary.json`. Run `node tmp/g0-joint-20261213-01a26ddc/verify-joint.cjs --source` on the build machine to check the saved records, seven changed code and test files, and the 614-file frontend snapshot. Omit `--source` to check historical evidence only. The checks do not rerun live operations or certify a new installer.

## Running client check

**December 12, 2026 UTC · Source follow-up, not a new installer.** Windows reported one responsive WeChat 4.1.15.13 main window. The passive endpoint in source and the original ZIP agreed on the process and window. It reported no verified account, no confirmed ABI and no ready channel. That is not a failed login. When the main window was later hidden, Win32 still confirmed the same window and process. A separate stock ZIP run between two visibility checks again reported an unverified account. The selected profile was synthetic. No client attachment, message, friend approval or live reply was attempted.

- **G0-1:** The old status cache reused a process ID, even after the window disappeared. Isolated before/after checks reproduced four false ready states (missing window, new window, new thread and recycled PID). The [source](../src/wechat_decrypt_tool/native_send/service.py) now checks the selected account, process creation time, window and thread. A check for another owner of that window invalidates the previous result. A passive read alone cannot detect an account change with unchanged window metadata.
- **G0-2 and G0-3:** Three fresh ZIP profiles exercised the connection wizard and the private quote/group mention drafts. All three exited normally. The synthetic ledger remained empty. The two local models ran again on synthetic input; all four owner interventions cancelled the attempt with zero submissions.
- **Regression:** 285 scoped Python tests (including 10 cache cases) and 81 frontend tests passed. An earlier focused Python run stopped without a result; its 90-test rerun passed and is not added to the total. The patched source also passed seven read-only API requests on first launch and again on restart. The original ZIP, Setup and notebook kit predate the cache change. This source check verified the five kit hashes only. The installation runs are recorded separately above.

Local evidence: `tmp/g0-live-20261212-1534/summary.json`. Recheck with `node tmp/g0-live-20261212-1534/check-passive.mjs` on the build machine.

## Account switching and interruption recovery

**G0-1 · Live window, unverified account.** The operator confirmed a test login. Windows reported one responsive 4.1.15.13 window. Four passive reads with an empty status cache agreed on the visible window and its owner process. The application returned no verified version or account match, an unknown ABI and no ready channel. This proves neither a mismatch nor a lack of friend capability. The default source output had no send ledger and zero automatic-reply attempts. The check read counts, not message content.

**G0-2 · Account switching.** In two Edge runs, switching A → B → A lost A's unsent text and private quote. Loading the next account temporarily removes the selected contact and unmounts the composer. The [chat page's editing state](../frontend/composables/chat/useChatEditing.js) now owns the in-memory drafts. The [composer](../frontend/components/chat/MessageInputWorkspace.vue) restores the current account and conversation on mount. It also ignores a late AI suggestion after leaving and returning to the same conversation. No draft text is written to disk by this change.

The rebuilt UI used two synthetic accounts with the same peer and message IDs but different text. Across seven account switches, private quotes, group mentions and pending-review banners stayed with the correct owner and chat. Reply history showed 1, 0 and 1 entries for A, B and A. Removing A from the available profiles and adding it back cleared A's drafts but preserved B's. A manually cleared draft stayed empty. These were local profile changes, not switches in the official client.

**G0-2 · Interrupted work.** Each of three synthetic profiles contained six operations across two accounts. After an abrupt exit, four operations marked submitted remained unresolved and required review; two queued operations became `not_attempted`. A second startup preserved the same ledger content. Across the six startups, 104 read-only API requests checked account and conversation isolation, review states and history. No live transport was connected.

**G0-3 · Model and UI.** Qwen2.5-1.5B-Instruct Q4_K_M ran twice on CPU with synthetic input. Server counters matched application usage in both runs (728 input and 24 output tokens each). Interrupting before the local submission marker produced `interrupted`; interrupting after it produced `needs_review`. Both retained the draft and neither had delivery evidence. The marker was not a WeChat submission. After an uncertain manual review, restarting the same profile preserved its timestamp and unresolved state. Automatic replies stayed off.

**Verification.** The source snapshot passed 64 focused Python tests, 93 Node tests and 1,643 Vitest tests, including the [draft regressions](../frontend/tests/chat-phase-a-messaging.test.js). The 251 Vitest cases repeated in the working tree are a subset. Nuxt generated 45 routes. The final four UI launches used the existing public model catalog cache with outbound connections disabled in the test server. All four exited normally. Incomplete runs, including two earlier nonzero server exits during shutdown, were excluded. These results are separate from the installer totals.

Local evidence: `tmp/g0-verification-20261213-0449/summary-final.json`. Run `node tmp/g0-verification-20261213-0449/verify-final.cjs` to check the saved evidence; its optional source comparison applies to that earlier snapshot, before the connection fixes. The existing 1.7.0 ZIP and Setup do not contain the draft changes.

## Automated checks

Run from the repository root with the existing dependencies. The original packaged candidate, before the cache change, passed **2,779** tests. Focused regression runs are included, not added again. The production frontend generated 45 routes.

| Suite | Command | Passed |
| --- | --- | ---: |
| Backend | `.venv\Scripts\python.exe -m pytest -q tests` | 468 |
| Tools and G0 contracts | `.venv\Scripts\python.exe -m pytest -q tools/tests` | 355 |
| Desktop | `node --test desktop/tests/*.test.cjs` | 276 |
| Frontend | `npm --prefix frontend test` | 91 Node + 1,589 Vitest |

The [receipt tests](../tools/tests/test_g0_receipts.py) cover incomplete status reports, corrupt ledger confirmations and result identity. The [controlled-reply tests](../tools/tests/test_g0_auto_reply.py) cover mismatched and incomplete receipts, restart and retained review state. These tests have no live sender. The [Windows checker tests](../tools/tests/test_windows_installation.py) distinguish payload inspection from installation, reject modified inventories and exercise profile consistency.

## Startup navigation

The original 1.7.0 UI reopened chat on every visit to Home when an account existed. [Home](../frontend/pages/index.vue) now applies the preference only on the initial render and cancels the redirect when the user leaves. Returning to Home neither runs another startup query nor changes the preference. The [app shell](../frontend/app.vue) also uses the same setup layout for `/connection` and `/connection/`. Previously a direct load of the latter added a sidebar and triggered a hydration mismatch.

Both issues were reproduced using the original UI. In an isolated source snapshot, [navigation](../frontend/tests/startup-navigation.test.mjs) and [shell](../frontend/tests/app-account-hydration.test.js) regressions failed before the fixes and passed afterward. **93 Node and 1,640 Vitest tests passed** in that snapshot; these are not additional tests for the packaged build. The generated frontend (45 routes) passed six Edge scenarios against the local API: empty profile, default preference, explicitly enabled, disabled, leaving during a delayed account lookup and opening the wizard directly. Both enabled cases covered repeated manual returns to Home, the wizard, local reading and a fresh load. This was not a new installer run.

## Local models

Qwen2.5-Instruct **1.5B and 7B** (Q4_K_M) ran separately with llama.cpp b12977, Vulkan, 8,192-token context, temperature 0 and seed 42. Each run used a new synthetic store and one loopback model request. Both drafts identified Friday and the Songzhen meeting room rather than the earlier Tuesday meeting. This is one factual example per model, not an accuracy score.

For each model, an owner message **before inference** prevented generation; another **after inference, before submission** cancelled the saved draft. All four attempts recorded `AUTO_REPLY_MANUAL_REPLY`, zero submissions and no accepted evidence. There were no pending workers or open model listeners at the end. The test endpoint was a local model; the conversation and the owner interventions were synthetic.

### Packaged history after interruption

On December 12 (UTC), fresh runs produced 24 and 16 output tokens for 1.5B and 7B respectively. Each model's history was copied into its own disposable profile for the original 1.7.0 ZIP. On first open and restart, the history API and screen showed the same two cancelled attempts, including the single draft generated before interruption. Pagination returned 1, 1 and 0 records. Another conversation showed none; a missing account returned HTTP 404. Automatic replies stayed off, with no ledger submissions or review items. This tested reading and displaying saved history, not sending from the packaged app.

The model receipts are in `tmp/g0-manual-20261212-1600/run-model-{small,large}/`. The stock ZIP records are `history-small2/launch.json` and `history-large1/launch.json` in the same working directory.

## Evidence location

The follow-up directory is `tmp/g0-manual-20261212-1600/`. Run `node tmp/g0-manual-20261212-1600/verify-run.cjs` and `node tmp/g0-manual-20261212-1600/verify-acceptance.cjs` from the repository root to cross-check the saved results. See `summary.json`, `nav-final-snapshot.json` and `nav-check-a9/results.json`. The Sandbox receipts are transcribed from the operator's PowerShell output; the scripts do not reinstall the app.

The private working directory is `tmp/g0-20261212-01a26a5f/`. Its `g0-evidence.json` summarizes the checks. Recheck its counts, artifact hashes and run records with `node tmp/g0-20261212-01a26a5f/check-evidence.cjs` on the build machine. The source test logs are `backend-all.log`, `tools-final.log`, `desktop-full.log` and `frontend-all.log`. The two model runs have separate `runtime.json` and `interruption.json` files in `run-g0-small-v2/` and `run-g0-large-v2/`. Do not copy that working directory to the notebook; use the notebook kit only.
