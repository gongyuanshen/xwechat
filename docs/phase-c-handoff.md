# Phase C development and acceptance

> Historical acceptance record. For current model selection, recipient permissions and the exceptions to the old loopback-only rules, see [AI services](unified-ai-services.md).

## C1 acceptance decision

**December 13, 2026 UTC — accepted by the operator.** C1 is complete in source. The operator accepted the occasional delays above one second and requested no further testing or tuning unless latency affects daily use.

The [daily source retest](#c1-source-retest-with-the-daily-watcher) archived all 40 markers once and retained three generations. Six of the last eight messages appeared within one second. The mean upper bound was 0.972 s; the two late samples measured 1.874 s and 1.256 s. The subsequent cold archive change passed isolated checks only. This decision closes C1 without claiming every sample passed or that a new installer was tested.

## C1 sustained refresh and storage

**December 12–13, 2026 UTC.** The 1,594 MiB fixture now meets the one-second visible-text target. The [earlier five-sample failure](#c1-unobstructed-timing-and-the-larger-fixture) is a baseline, not a current result. [Two live measurements](#c1-real-account-timing) missed the target. See the [operator decision](#c1-acceptance-decision) for the final status. The filenames in this section identify temporary runs under `tmp/c1-01a26b67/`, not permanent artifacts. Only aggregate results are retained.

### Continuous verification and publication

- The baseline took 1,005–1,152 ms just to publish (`baseline.json`). Two full-source reads and verification of materialized outputs dominated. [The builder](../src/wechat_decrypt_tool/independent_snapshot.py) still reads and hashes every byte and checks both source observations. For database files of at least 128 MiB, a continuous worker retains SHA-256 states at 32 MiB boundaries. Independent readers verify file identity and recompute ranges. The first mismatched prefix invalidates all dependent predictions; the suffix is then hashed sequentially. The final digest is ordinary SHA-256. WAL files still use the original committed-prefix rules.
- A worker remembers successful unchanged-page authentication by source path and a tag over the exact key and observed header, not by size or time. A changed input requires authentication. The in-memory verification state ends with the worker; it never migrates to another account, a restart or a manifest. Tests cover the wrong key, short or changed headers, same-size changes with preserved timestamps, changed reader identity and damaged outputs.
- An Edge recheck stopped after eight samples when a replacing writer and the probe tried to open the same WAL (`range-edge/`). A native Windows sharing test reproduced the generic permission error. [Read-only handles](../src/wechat_decrypt_tool/snapshot_file_protection.py) now preserve native error codes. The continuous worker reports a sharing or lock conflict as `source_busy`, keeps the last publication and resumes verification after release. Access denial remains a failure. In the Electron SQLite lock check, revision 1 stayed visible and unacknowledged during contention; revision 2 appeared 324 ms after release (`contention/browser.json`).
- Publication no longer waits for a recursive inventory of old generations. The worker measures the settled logical size after retention, reporting an unknown size in the interim. A failed inventory surfaces as a retention failure; the next successful unchanged check recovers the count without publishing again.

### Windows fixture measurements

Each display sample requires an actual chat response, the matching generation and message ID, a change event, and visible bubble text in the generated frontend, with no manual refresh. The threshold is **strictly below 1,000 ms for every sample**. These are source runs, not installed builds. Percentiles use nearest rank. The start is the fixture's first WAL commit receipt, not the start of a manual refresh or the arrival of a server event.

| Synthetic source and viewer | Under 1 s | Min / median / p95 / max (ms) | Evidence |
| --- | ---: | ---: | --- |
| 1,594.16 MiB, source Electron 45.2.1 | 120/120 | 434 / 550 / 642 / 652 | `disk-120/browser.json`, 190.6 s, reopened at revision 121 |
| 1,594.16 MiB, source Electron after the inventory fix | 5/5 | 512 / 627 / 632 / 632 | `settled-large-5/browser.json`, reopened at revision 6 |
| 1,594.16 MiB, Edge 159 after the sharing fix | 60/60 | 428 / 529 / 636 / 646 | `range-edge-replacement/browser.json` |
| 77.50 MiB, 21 databases, source Electron | 60/60 | 646 / 759 / 843 / 852 | `mixed-60/browser.json`, 142.7 s, reopened at revision 61 |

The mixed fixture changed a 22.04 MiB message database and its session database together on every update. All 19 unchanged outputs were hard links in every new generation. Each completed Electron run recorded two successful backend exits. The five-update recheck used fresh source and output directories, with private copies of the two previously generated synthetic inactive databases. None of these fixtures contain the user's data.

| Allocated storage (MiB) | Revision 3 | Last revision after reopen | Snapshot portion only |
| --- | ---: | ---: | ---: |
| Large desktop fixture | 1,609.570 | 1,611.873 | 1,595.451 → 1,595.474 |
| Mixed desktop fixture | 136.239 | 138.052 | 122.165 → 122.181 |

The `disk.jsonl` files sample settled generations and count file identities once, including backend output and Electron profile/cache data but excluding the writer and test artifacts. Both runs kept three generations from revision 3. These are observations, not quotas or peak-space measurements.

Separate runs of [the profile benchmark](../tools/benchmark_snapshot_profile.py) rebuilt or inherited a complete search index after each publication. The 120 individual commits reached publication in 434–727 ms, median 474 ms. A second run grouped 120 commits into ten bursts of twelve. The **first** commit of each burst reached publication in 482–525 ms. Both finished with 720 distinct messages in the current database and archive, matching archive generation and SQLite integrity checks. Three snapshots and the same three indexes remained from revision 3. In the individual run allocated profile space grew from 1,610.272 to 1,613.245 MiB, including indexes from 14.043 to 16.656 MiB (`profile-120.json`, `profile-burst.json`). Publication timings exclude rendering.

### Cleanup and account scope

The storage page reads directory names, current pointers and historical publication records under one publication lock, then measures files outside that lock. In `storage-settled/`, Edge showed five completed generations. Cleanup deferred the oldest tracked generation while a real reader held it. After release, confirmation removed only that generation. The three latest publications, an untracked standalone snapshot and the current pointer survived. Untracked entries have an explicit label and count.

A concurrent settings scan reproduced a false ownership error when the manifest still lived in staging but already referred to its final location. The builder now registers both directories at creation. Only those specific paths are excluded from the inventory until the build exits, including on cleanup failure. Stale directories remain visible and subject to all ownership checks. [The regressions](../tools/tests/test_incremental_snapshot.py) inspect this exact handoff and a failed cleanup. In a separate run, 73 concurrent inventory requests observed 37 distinct heads across 36 updates, with exactly one active generation per scan and three retained at the end (`staging-stress.log`).

The [single-worker handoff](#c1-single-worker-account-handoff) was rerun in Electron (`handoff/browser.json`). A → B → A preserved the pinned window's draft and kept alternate starts and one-offs out of the active account. The pinned window issued no watcher commands. Keep the single owner: a future pool would need separate stop/wake events, work leases, request and event identities, lock shutdown, and a shared I/O and disk budget before enabling a second worker. No concurrent monitoring was enabled. The isolated output migration also reopened and verified a 602-message ZIP (`move/archive-verified.json`).

### Recovery and acceptance boundaries

A later repeat (`desktop-final-120/`) lost the backend after the eighth visible update. The next cold open found revision 9 with 609 distinct messages in both the published database and the archive. Subsequent runs reopened the same synthetic source and output, checked the last published generation and continued only from unused WAL files. One startup (`cold-19/`) exited before a write and another run (`cold-53/`) exited during the second shutdown. All three runs remain failures. A separate Python standard-library timer also exited with code 1 without a traceback while a Node timer finished normally. These observations do not establish the cause.

The final cold open verified revision 121, 721 distinct messages in each database (601 initial rows plus 120 additions), matching archive generation, both SQLite integrity checks and three retained generations. All 120 commit receipts matched unique message IDs and revisions across the segments. This is **recovery evidence**, not another uninterrupted pass. See `recovery-results.json` for outcomes by segment and `verified-metrics.json` for the separate continuous tests.

| Acceptance category | Evidence and limits |
| --- | --- |
| Automated and fixture tests | 478 default Python tests, 412 tool tests across 23 files, 93 frontend Node tests, 1,640 Vitest tests and 276 desktop tests passed. The last full tools process was interrupted. Counts use the latest seven-file snapshot group (119), two files rerun together (25) and 14 completed files (268), without double counting. The 142 focused checks overlap these suites. The frontend suite passed after generating 45 Nuxt routes in an isolated copy. The long runs predate the inventory change. Post-change tests included the five large updates above and 10/10 visible in 179–324 ms on a 16.99 MiB Electron fixture, including restart (`staging-ui-10/`). |
| Offline checks | Twelve Python files compiled and five JavaScript files passed `node --check`. C1 did not change native agents, ABI profiles or manifests. No process attachment was used. |
| Read-only observation | The existing bound source had 21 databases (77.57 MiB). A separate output profile used per-database committed prefixes. Initial refresh including archive took 7,269 ms; unchanged builds took 108 and 104 ms. During 750.37 seconds **no new message or session commit** was observed. One generation and 166,032,312 allocated profile bytes remained stable. The daily pointer was unchanged and the temporary account profile was removed (`bound-long.log`). The 299 historical directories without publication records were left intact. |
| Live operations and model inference | The user sent the controlled messages from their phone. The test service did not send messages or accept friend requests. No model inference. See [real-account timing](#c1-real-account-timing) for the separate live observations. |
| Frozen Windows build | Source Electron and Edge only. No C1 installer build, installation or release was performed. |

### C1 real-account timing

**December 13, 2026, UTC. Initial timing target missed. See the [subsequent source recheck](#c1-mixed-refresh-after-the-live-misses).** The user sent short text markers to File Transfer Assistant from their phone. A separate output directory used the existing account binding and source backend with the generated UI in headless Edge. The first four markers arrived outside the timed windows. Each was later found once in the current database and once in the archive. They provide consistency evidence only.

Two timed windows each displayed **one** new marker, not four. The timer sampled the message WAL index about every 8 ms. The bounds below bracket the change between successive reads and end when the matching text was visible and hit-testable. This measures local commit to browser display, not phone-to-server delivery. Both samples matched an account change event, the chat response, visible message ID and archived row. Neither run issued a manual refresh. Both lower bounds exceed the strict 1,000 ms target.

| Window | Published revision | Commit to publication, upper bound | Commit to visible text | Retained generations | Allocated test profile, ready → end (bytes) |
| --- | ---: | ---: | ---: | ---: | ---: |
| First | 5 | 831.92 ms | 1,001.52–1,009.52 ms | 3 | 194,394,160 → 194,435,120 |
| Second | 9 | 993.98 ms | 1,174.33–1,182.33 ms | 3 | 199,133,232 → 218,114,112 |

Both measured publications reused 19 of 21 databases. Three older generations were retired during each measurement window. Snapshot allocation at the settled revisions ranged from 95,974,600 to 124,343,496 bytes. These short windows do not establish sustained storage growth or include an installed desktop cache. At revision 10 both the active message database and archive passed SQLite integrity checks, the archive pointed to the active generation, and all six observed markers had distinct server IDs with no duplicates.

The second window used a 40 ms session SHM hint between regular 200 ms probes. It only wakes the full probe and never authorizes a publication. The focused suite passed 143 checks, including a live SQLite transaction, an uncommitted spill, wake cancellation and SHM removal. This did **not** establish a latency improvement. The measured second build took 901.32 ms, with a further 188 ms between observed publication and visible text.

**Coordination:** The initial timed update overlapped G0's daily-profile publication failure at 06:08:44 UTC. The test harness repeatedly opened the daily pointer for a read-only check; that could have interfered with Windows replacement. No specific handle was established as the cause. G0's watcher was already off during the second window. The C1 helper remained active after the first bubble but the user saw no next short code. No additional messages were assumed sent.

**Cleanup:** After the offline consistency check, the two rounds of C1 test data, disposable account copies, helper scripts and raw logs were removed. The temporary directory contained 3,248 file entries, 3,164 unique files and 3,894,987,272 allocated bytes. There were no external file hard links. The two directory junctions were detached without following their targets. The C1 directory was confirmed absent, the shared frontend dependency marker was unchanged, and the G0 working directory remained present.

**Follow-up:** The [daily watcher retest](#c1-source-retest-with-the-daily-watcher) used ordinary owner-approved sync after package acceptance, without polling the daily pointer. An idle interval, cold replay or manual refresh does not count as a live sample.

### C1 mixed refresh after the live misses

**December 13, 2026 · source only.** G0 is [complete](g0-acceptance.md). The user is testing a separately packaged build. This round used no daily profile, running installation, native interaction or real message. The two earlier live misses remain failures.

- [Snapshot builds](../src/wechat_decrypt_tool/independent_snapshot.py) now keep an in-memory receipt for the exact base page validated during a successful rebuild. The next unchanged reuse checks the same key and page without repeating expensive authentication. WAL page one, timestamps and serialized diagnostics are not receipts. Stopping the watcher discards the cache. Source hashing, output verification, SQLite integrity checks and publication guards remain in place.
- A continuous incremental batch of two or more changed databases totaling at most 32 MiB including sidecars can use two independent workers after source capture. The owner consumes results in order and waits for both workers before cleaning staging. Larger batches and initial builds remain serial. Per-database timings can overlap; use total build time for latency.
- In a 21-database synthetic build comparison, the two active files were touched on each iteration. Two auxiliary base headers changed on alternate iterations. Across five samples per case, median build time fell from 767.1 to 424.6 ms for two rebuilds and from 768.9 to 540.8 ms for four. These timings exclude polling, publication and rendering. The earlier unmeasured time on the real profile cannot be attributed to any one cause.
- Chat refresh previously scanned all archived messages twice. A [partial index](../src/wechat_decrypt_tool/anti_revoke.py) covers confirmed non-system originals, including legacy rows without usernames. Both query plans changed from scans to indexed searches. On 100,000 synthetic rows the median pair of reads fell from 36.24 to 1.70 ms over ten samples. This fixture used one additional SQLite page.

**Browser and storage.** The [mixed fixture](../tools/serve_snapshot_chat_acceptance.py) uses 21 synthetic databases (77.38 MiB), including a 22.04 MiB active shard. Each update replaces the message WAL and then the session WAL. Time starts at the first commit, not the second. In headless Edge 159.0.4402.55 the generated UI displayed **60/60** matching, hit-testable bubbles in **507.7 / 636.3 / 710.0 / 735.7 ms** (min / median / p95 / max, nearest rank), over 117 seconds with no manual refresh. Revision 8 had one native sharing conflict during fixture publication. The only HTTP errors were the expected missing synthetic portraits. The original single-WAL fixture also passed 3/3.

Every mixed update rebuilt exactly the two active databases and hard-linked 19 others. Session summaries matched the new text. At revision 61 both the active database and the matching archive contained 661 messages with 661 distinct server IDs. From revision 3 onward three generations remained. Between revisions 3 and 61 the snapshots grew from 127,706,600 to 127,722,984 allocated bytes (+16 KiB). The whole output directory grew from 128,949,072 to 129,641,296 bytes (+676 KiB), counting hard links once. This excludes browser caches and fixture inputs. Neither figure is a peak or a long-term quota.

**Regression checks.** 212 focused Python tests passed, including cancellation, damaged input, incorrect key, output fingerprint failure, memory budget, archive migration, storage, exports and notification regressions. A separate [whole-profile run](../tools/benchmark_snapshot_profile.py) grouped 120 synthetic commits into ten bursts of twelve. First commit to publication took 192–345 ms; all 720 distinct messages, archive generation and integrity checks passed. Three snapshots and three matching indexes remained. This is not a display measurement.

Reproduce the browser check from the repository root with an existing generated UI and a new output path. The runner creates and removes its own synthetic profile; `browser.json` and `mixed.jsonl` go to the requested report directory.

```powershell
$pw = Join-Path $env:USERPROFILE '.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright'
$edge = Join-Path ${env:ProgramFiles(x86)} 'Microsoft/Edge/Application/msedge.exe'
$report = Join-Path (Resolve-Path tmp) ("c1-mixed-" + [guid]::NewGuid().ToString('N'))
.\.venv\Scripts\python.exe tools/serve_snapshot_chat_acceptance.py --browser $edge --playwright $pw `
  --mixed --cold-mib 27 --revisions 60 --temp-parent (Resolve-Path tmp) --output $report
```

### C1 source retest with the daily watcher

**December 13, 2026, UTC.** After the other acceptance checks ended, the owner enabled ordinary sync in the source desktop app. A headless Edge tab displayed the generated chat UI from that same backend. There was one active account, one watcher and no manual refresh. The owner sent two waves of four distinct markers from a phone. Timing used the live message shard's matching committed frame, sampled about every 8 ms, through the first hit-testable text on an animation frame. Each sample also matched the change stream, generation, chat response, message ID and a distinct server ID. The threshold applies to **each** upper bound, not the mean. This is neither phone delivery latency nor installed Electron rendering.

**Before the archive change:** 23 databases, six message shards and 149.33 MiB of database files. All eight markers appeared and had exactly one matching archive row at revision 861. Only **1/8** met the target. Upper bounds in send order were 1,120.55 / 1,191.95 / 3,870.57 / 6,420.21 / 960.03 / 6,830.35 / 2,859.06 / 1,445.29 ms. For the slowest update, 6,550.95 ms elapsed before publication and 279.40 ms after. Publishing signaled the UI promptly, but the same worker then spent 410–652 ms detecting new messages and 3,969–5,239 ms archiving changed shards before its next probe.

**Change:** [Notification detection](../src/wechat_decrypt_tool/snapshot_refresh.py) retains cross-shard conversation names but queries previous watermarks only for the affected shards. [Archive replay](../src/wechat_decrypt_tool/snapshot_archive.py) hashes every row in each changed shard, including SQLite storage types, sender mappings and account identity. Only an exact conversation match to the last completed generation skips parsing and writing. Resource changes invalidate reuse. At this stage digests and counts were worker-local and discarded on stop; see the cold archive follow-up below. [Verification](../src/wechat_decrypt_tool/independent_snapshot.py) now overlaps reads when at least two files reach 8 MiB each. No source or output digest check was removed.

**Storage before the change:** At every settled reading there were three generations and no pending retirements. The selected account's tracked snapshots occupied 133,784,776 bytes at revision 844, 185,992,392 at 852 and 186,004,680 at 861 (+12 KiB over the last nine revisions). The archive held at 181,436,416 bytes. A 166,805,504-byte matching index aged out; that is not a snapshot saving. Figures use NTFS allocation, counting hard links once, and exclude untracked history, other accounts, the source and browser caches.

**After the archive change:** All eight new markers matched eight separate revisions and were archived once each at revision 882. **5/8** met the target; upper bounds were 870.53 / 801.29 / 804.25 / 1,153.69 / 785.56 / 821.40 / 2,099.24 / 1,945.19 ms. Every measured generation rebuilt two databases and hard-linked 21. The first archive pass took 4,990.51 ms. The next seven took 466.70–636.71 ms. Commit to publication still reached 1,896.95 ms when work from a preceding revision overlapped a new commit. Three generations remained throughout, with no pending retirements. Snapshot allocation was 144,397,512 bytes at revision 865 and 186,016,968 at both 872 and 882. The archive stayed at 181,436,416 bytes.

**Overlapping work:** The [watcher](../src/wechat_decrypt_tool/snapshot_refresh.py) can prepare one new candidate while the current generation is archived and expired history is reclaimed. It still finishes detection first and waits for both jobs before the next publication or worker release. The unpublished candidate stays out of the previous inventory. A failed job blocks publication; the last good pointer remains available. The [regressions](../tools/tests/test_snapshot_archive_receipts.py) exercise a blocked archive, a blocked inventory, stop during either operation, simultaneous errors, late historical rows, revocation in place, changes to sender mappings, equal bytes with different SQLite storage classes and incomplete commits. The focused suite passed 221 tests.

**After overlapping work:** In the first attempt, a publication changed during a storage inventory. The observer stopped and rejected the unstable inventory. Only the first marker had display timing (886.79–895.78 ms). At revision 906 all eight markers were present once in the archive. Moving disk measurement outside the timing loop allowed a complete retest without a restart.

With two chat views, **5/8** then met the target. Upper bounds were 985.49 / 1,102.67 / 923.78 / 875.69 / 770.33 / 1,032.50 / 1,670.92 / 818.15 ms. One late sample took 398.89 ms from the change event to the message response. Another spanned two builds and waited 1,532.42 ms for publication. All eight markers matched separate revisions and were archived once. From revision 907 to 920, tracked snapshot allocation changed from 186,016,968 to 159,761,608 bytes, the archive grew by 4 KiB to 181,440,512 bytes and no matching index was present. The mix of rebuilt shards varies; a decrease is not a storage guarantee. Both endpoints had three generations and zero retirements in progress.

**Changes before the last live test:** The next capture reuses its triggering probe rather than immediately repeating it. For bounded parallel rebuilds with multiple large source files, workers can process private copies verified against the first read while the second read is running. Source drift or cancellation discards the candidate. Neither job holds live handles while waiting for output verification. Single-conversation reads now ask SQLite only for table names containing the shortest supported digest prefix, preserving exact and legacy precedence.

The focused Python suite passed **226 tests**. A disposable denser variant of the mixed Edge fixture used 153,886,720 input bytes, 129 conversation tables in the active shard, three indexes per extra table and 44,234 initial rows in that shard. **24/24** paired updates displayed within one second (535.4 / 621.9 / 739.7 / 748.4 ms, minimum / median / p95 / maximum). Revision 25 had 625 distinct target messages in both the snapshot and archive. From revision 3 to 25, three generations remained; snapshot allocation grew 16 KiB and the whole output grew 276 KiB. This uses generated data, not a replay of private messages.

**Single chat view on the daily source backend.** The owner restarted the source app and left its desktop window on Search. One generated Edge chat view remained. An initial page-readiness check ran before the first bubble rendered; no markers were requested then. With the observer waiting for the first render, all eight new markers matched distinct revisions. Each rebuilt two databases, reused 21 protected files and had one corresponding archive row at revision 937. **6/8 were under one second. Two samples missed the original per-message target.**

| Revision | Local commit to visible text (ms) | Publication to visible text (ms) |
| ---: | ---: | ---: |
| 923 | 678.48–687.48 | 111.50 |
| 925 | **1,866.14–1,874.14** | 110.70 |
| 927 | 946.35–955.35 | 185.90 |
| 929 | 990.08–998.18 | 346.30 |
| 932 | 670.38–679.37 | 115.40 |
| 933 | 648.40–657.40 | 106.70 |
| 935 | 661.03–669.03 | 103.70 |
| 937 | **1,247.19–1,256.18** | 226.60 |

An 8,491.43 ms first message archive was still running when the next candidate finished. The worker correctly waited for the archive commit. Revision 925 followed that queued publication. Revision 937 spanned two builds (465.77 and 637.47 ms); publication alone took up to 1,029.58 ms from the observed commit. The single-view test and code changes occurred together, so the timing difference cannot be attributed to either alone.

At revisions 921 and 937 there were three retained generations, zero pending retirements and 181,440,512 archive bytes. Snapshot allocation rose from 136,893,640 to 186,029,256 bytes as active shards rotated. Compared with the same high-allocation mix at revision 872, this is +12 KiB over 65 revisions. These are settled samples, not peak allocation or a guarantee for other accounts. Across all five daily test sequences **40/40** markers were found once in the archive. Only 33 had valid display timings. The installed package was not retested.

**Cold archive follow-up, isolated only.** [Archive proofs](../src/wechat_decrypt_tool/snapshot_archive.py) now commit in the same transaction as the archive generation. Only the last completed set for that account remains. Each entry holds the account, generation, shard and versioned digest, without another copy of the messages. A missing or stale set requires a full pass on the changed shard. Reverting to a build that does not write proofs cannot make stale entries authoritative. A test interrupted the state update after the proof replacement and verified rollback of both.

In separate Python processes on a synthetic account, the first pass without proofs took 1,659.86 ms. The next five archive passes took 232.22 / 239.16 / 231.22 / 256.06 / 241.43 ms. All six checks retained exactly 129 current-generation proofs and three snapshots, verified SQLite integrity and counted distinct archived IDs, ending at 44,244. These are archive times, not commit-to-display times.

After the cold archive change, **226 focused tests passed**. A fresh dense Edge run displayed **24/24** updates in 519.6 / 674.7 / 855.2 / 884.1 ms (minimum / median / p95 / maximum). Three snapshots remained at revision 25 and the target conversation had 625 distinct messages in both stores. From revision 3 to 25 the snapshots grew by 16 KiB and the complete synthetic output by 232 KiB. Cold startup and closely spaced commits were not retested on a live account after this change. The [acceptance decision](#c1-acceptance-decision) retains both late samples.

**Cleanup:** The temporary C1 directory was removed and verified absent after the tests. Its 9,969 files represented 635,964,691 logical bytes, not a measurement of space freed. All 509 hard-link names pointed inside that directory. No daily profile, user-sent marker or unrelated test directory was a cleanup target.

## C1 Windows replacement and burst writes

**December 12, 2026.** Evidence in this section is under `tmp/acceptance-20261212-1055/`. A 25-update search-index run stopped before revision 10. On Windows, the source probe listed a temporary file created while replacing a WAL, then asked for its metadata by name after Windows had removed it (`c1-steady-25.err`). The regression in `tools/tests/test_incremental_snapshot.py` reproduced the race without a running chat client.

The [inventory](../src/wechat_decrypt_tool/independent_snapshot.py) now uses [Windows directory entry attributes](https://docs.python.org/3.11/library/os.html#os.DirEntry.stat) for unrelated files. It still rejects reparse points, checks directories before descent and reads current metadata by name for each database, WAL and rollback journal. Missing tracked files, permission errors and path collisions are errors, not empty snapshots. The focused inventory, live-WAL and publication suite passed 67 tests.

| Run on the 823,287,808-byte synthetic source | Result |
| --- | --- |
| `c1-edge-twenty/browser.json`, before the inventory change | 20/20 commits visible within one second, maximum 800.2 ms. |
| `c1-electron-inventory/browser.json`, after the change | 12/12 within one second, maximum 731.1 ms. Reopen recovered revision 13. Both backends exited normally. |
| `c1-serial20.json`, index and archive enabled | 20 individual publications and 20 updates, 600 → 620 distinct messages. |
| `c1-burst120.json`, index and archive enabled | 120 WAL publications in ten groups of 12, 6–9 ms from first to last publication in each group. Ten updates, not 120 index rebuilds. Snapshot and archive both ended with 720 distinct messages. |

[The profile benchmark](../tools/benchmark_snapshot_profile.py) accepts `--burst-size` (positive integer, default 1). For the burst run use `--cold-mib 384 --revisions 10 --burst-size 12` and a fresh output path. The size is per inactive database, not the combined source size. From revisions 3 through 11 it retained three generations and three complete indexes. Over that interval allocated snapshot storage went from 786.44 to 786.45 MiB and the measured profile from 801.30 to 803.89 MiB. These are allocated bytes, not the sum of logical file sizes. The source itself is outside the profile.

The additional 25-update attempts (`c1-steady-25-inventory`, `c1-steady-25-full`, `c1-single25`) ended with status 1 without a traceback. They are not passes. The completed runs do not establish a long-term storage limit or a production latency guarantee.

### C1 unobstructed timing and the larger fixture

A follow-up set `--cold-mib 780`, which creates **two** inactive databases of that payload size. The resulting UI fixture measured 1,671,602,176 bytes (1,594.16 MiB), not 785 MiB. The first attempt (`c1-session`) exited before producing a report. In `c1-staged-ten`, revision 2 took 1,084.9 ms and revision 3 took 38,140.2 ms to become visible. The second message had already been returned by HTTP after 1,149 ms. The backend exited with code 1 before the run completed. The timing alone does not identify what obscured the row.

The smaller diagnostic run (`c1-trace-light.log` and `c1-trace-light/failure.png`) showed a contact card covering the second message. The center point hit a contact field instead of the text bubble. The [browser verifier](../tools/verify_snapshot_chat_browser.cjs) now parks the test pointer off the avatars and waits for the card to close **before** publishing the measured changes. It still checks the hit target, visible DOM, message identity and the strict one-second limit. No application hover behavior changed. The two interrupted controls (`c1-hover-intent`, `c1-controlled-hover`) are excluded. The startup error dialog in the former was closed on the disposable Electron process.

| Source Electron and staged UI | Visible in under 1 s | Commit to visible text | Cold reopen |
| --- | ---: | ---: | --- |
| `c1-hover-final`, 8.82 MiB, card deliberately opened first | 10/10 | 163.7–257.9 ms | Revision 11 |
| `c1-staged-384`, 785.15 MiB, same size as the previous comparison | 10/10 | 556.1–686.6 ms | Revision 11 |
| `c1-unobstructed`, 1,594.16 MiB | **0/5** | **1,092.6–1,250.4 ms** | Revision 6 |

Each of the three runs closed both backends cleanly. The last run **failed**: even the account change events took 1,049.0–1,205.4 ms. The larger source is a separate failed measurement, not an average with the smaller passes.

The [in-process benchmark](../tools/benchmark_snapshot_refresh.py) now resolves its temporary root before building the fixture. A relative `--temp-parent` previously failed the absolute-source check on Python 3.11 (`c1-profile-current.err`). A subsequent run stopped with status 1 (`c1-build-stages`). In the completed `c1-large-trace.log`, using `--continuous --cold-mib 780 --revisions 5`, the two full source reads took 447–457 ms and 460–464 ms. Reuse verification overlaps the second read. Total build time was 936–949 ms before publishing, notification and rendering. The verifier has not skipped any hashes or changed its threshold.

## C1 display latency after the snapshot read change

**December 12, 2026 · synthetic source, not an installed build.** Files in this section are relative to `tmp/acceptance-20261212-0736/`. Counting change events alone hid display failures. The same 823,287,808-byte fixture produced the following source Electron results, measured from commit to visible message text without manual refresh:

| Run | Events under 1 s | Visible under 1 s | Visible min / median / max (ms) | Cold reopen |
| --- | ---: | ---: | --- | --- |
| `c1-display-before4` | 10/10 | 5/10 | 900.1 / 984.8 / 1,044.1 | Revision 11 |
| `c1-display-after1` | 15/15 | 15/15 | 538.1 / 654.6 / 757.1 | Revision 16 |
| `c1-display-after3` | 10/10 | 10/10 | 592.3 / 707.2 / 846.6 | Revision 11 |

Each row retained three generations, closed both listeners and recorded two zero backend exits. See each run's `browser.json` and `c1-updated.json`. The last run enforced the new visible-text check in [the browser runner](../tools/verify_snapshot_chat_browser.cjs): a single sample at or above 1,000 ms fails the dedicated C1 timing run. Output migration is a separate check. Headless Edge 159.0.4402.55 independently showed all ten updates in 549.7–705.6 ms (`c1-edge-recheck/browser.json`) and all 15 after the search-log change in 544.0–667.7 ms (`c1-edge-privacy/browser.json`, median 615.8 ms). After the member-log changes all ten updates appeared in 595.1–735.8 ms (`c1-edge-members/browser.json`, median 669.6 ms). After the browser save fixes a fourth run displayed all ten in 539.3–703.8 ms (`c1-edge-save/browser.json`, median 619.5 ms). All four runs used the same source size and no manual refresh. Replaying the baseline fails this threshold (`c1-threshold.log`). The intervening `c1-display-after2` run is excluded: the second backend exited with code 1 despite fast display.

- [Snapshot reads](../src/wechat_decrypt_tool/independent_snapshot.py) reuse a 256 KiB buffer for hashing and copying. Full SHA-256 comparisons, pinned WAL lengths, cancellation and short-read errors remain in force. In two 15-change in-process runs, median build time fell from 755.28 to 467.69 ms and median commit-to-event time from 861.44 to 573.51 ms (`c1-baseline2.json`, `c1-speed15.log`). These measurements exclude rendering.
- A first WAL appearing during the idle inventory check used to stop the worker (`c1-display-before3/desktop.log`). [Change detection](../src/wechat_decrypt_tool/snapshot_refresh.py) now treats a new WAL for an already inventoried database as a change, not as verified data. Normal snapshot verification still runs. [Regression tests](../tools/tests/test_incremental_snapshot.py) cover the race, inconsistent inventories, hash boundaries and truncated input.
- In `c1-contention/browser.json` a real Windows SQLite lock on a smaller 8 MiB fixture kept revision 1 visible. Revision 2 appeared 384.6 ms after unlock, the archive caught up and the busy notice cleared.
- With active search, `c1-profile18.json` verified 618 distinct rows after 18 commits. From revision 3 through 19 the profile retained three generations and three indexes. Allocated space grew from 801.303 to 803.667 MiB, including snapshots from 786.435 to 786.447 MiB and indexes from 14.043 to 16.266 MiB. Interrupted 22-, 30- and 120-change attempts do not count as completed runs. The [earlier 120-change measurement](#c1-whole-profile-storage-with-active-search) predates this change.

### Cold recovery and 120 additional writes

The uninterrupted rerun (`c1-profile120-recheck-run.log`) ended with code 1 and no traceback. The last published revision was 23, with 622 distinct records. The following check reused **only that interrupted synthetic profile**, not the daily profile. The working tree's watcher, fixture publisher, archive and search-index builder processed 120 **additional** commits across seven separate processes. Each process reopened the previous generation before making changes. This is not a continuous 120-change pass.

- Revisions 23 → 35 → 53 → 68 → 88 → 103 → 123 → 143. Each boundary matched on revision, generation and row count. SQLite integrity checks passed on each opening and closing snapshot and archive. Both ended with 742 rows and 742 distinct server IDs.
- All 121 sampled revisions retained three snapshots and the same three index generations. Allocated profile space increased from 803.663 to 804.995 MiB. Snapshots grew from 786.447 to 786.458 MiB, indexes from 16.270 to 16.727 MiB and logs from 0.180 to 1.000 MiB. The profile excludes the synthetic writer and uses file identities to avoid counting shared data twice.
- Local evidence: `restart-profile.py`, the seven reports from `restart-23-35.json` through `restart-123-143.json`, `verify-restarts.cjs` and `restart-verified.json` in the same evidence directory.

These checks do not establish sustained latency or disk growth for a representative production writer. Concurrent monitoring of multiple accounts remains off.

## C2 source completion and installation handoff

**2026-12-12 UTC.** C2 is complete in source. See [installed QA acceptance](#c2-installed-qa-acceptance) for the later Windows results. These checks used disposable profiles and synthetic conversations. Local evidence: `tmp/c2-01a26b68/`.

### Fixes in this checkpoint

- ZIP manifests identify only the exporting account, or `hidden` in privacy mode. Export diagnostics keep timing, counts and error types without logging the full job options, paths or conversation identifiers. The job still exposes the actual failure to the caller.
- HTML sidebars use the last message actually exported, not the latest message in the database. No matches or privacy mode leaves the preview and time blank. Incremental updates keep unchanged conversations in the shared catalog. A legacy filtered HTML baseline with unscoped previews requires an explicit full rebuild or a new folder. **Switching privacy modes always requires a new folder**, even on reset. Regenerate older exports before sharing: completed or staged files are not rewritten.
- Recent and selected minutes preserve the source order of messages within the same second. A model response with an overview but no cited point now fails before a document is published.
- Moments matches decoded text and attribute values, not XML tag names. Escaped characters and CDATA survive parsing. Resetting the timeline, including an account switch, closes the old post menu.

### Verification before installation

| Check | Observed result |
| --- | --- |
| Automated regression | **2,890 passed** across separate runs: 478 default Python, 404 tools, 93 frontend Node, 1,639 Vitest and 276 desktop Node. The first frontend copy was incomplete during parallel edits. The refreshed, isolated tree passed and Nuxt generated 45 routes. Build warnings included chunk size, plugin time, an annotation and an external server cache driver. See `python-final.log`, `tools-final.log`, `frontend-refresh.log`, `desktop.log` and `nuxt-refresh.log`. |
| Exports and queue | Edge saved 601 rows in each new format. WeClone 1.0.5 read all 601 CSV rows. A three-chat fixture exported 12,288 rows per job at five concurrent jobs; pause, cancellation, manager restart and explicit resume were also checked. See `formats/`, `reader/reader.json` and `volume.json`. |
| Recovery and privacy | Edge verified account switching, a save conflict, explicit retry and lost acknowledgements using browser-private test directories. Offline HTML readback checked filtered, private and appended previews. The migrated 602-message ZIP passed verification after a source Electron restart. See `zip-refreshed/`, `ack/`, `html-readback.json` and `move/`. |
| Browsing and rendering | Edge mounted 15 of 400 sessions initially and 12 of 200 messages at the newest end. Search reached an unmounted message. Moments returned three matches including both date boundaries. On this RX 6750 GRE the annual report drew 124 frames in about eight seconds by default and 1,361 with GPU opt-in, without context loss. Keep the [existing default](#c2-annual-report-gpu-assessment). See `browse-refreshed/` and `gpu-{default,enabled}/`. |
| Real local inference | Qwen2.5 Instruct 1.5B and 7B each completed 30 llama.cpp calls. All six DOCX and six PDF files passed scope, content and source-row readback for the short, undecided and 18,368-character cases. See `real-{small,large}-{short,undecided,long}/`. The separate [classification results](#c2-cited-minutes-and-classification) still warrant human review. |
| Native, live and packaged checks | No native agent or profile changed; no ABI probe, live discovery or WeChat operation ran. No installer, upgrade, uninstall, Office launch or release was part of this checkpoint. |

### C2 source walkthrough

**2026-12-13 · 14/14 passed on the source desktop app after retests.** The user ran the checks with representative data. The first nine used local exports and task status; the user reported success for checks 10–14. No chat text or account identifiers are recorded here.

| Checks | Result |
| --- | --- |
| 01–02 · Export formats | WeClone CSV and compact JSON each contained 348 messages from the same selection. |
| 03 · Background jobs | Download, pause across restart, explicit resume and cancellation passed. |
| 04–06 · Incremental export and layouts | All three layouts reported 316 messages, 26 copied media files and one unavailable item. Repeating the unchanged export reused the conversation with no new messages or media copies. The missing source item remained visible. |
| 07 · Privacy | The first HTML ZIP exposed a stable contact hash in its paths. The [new ZIP naming rule](#c2-local-chat-export-formats) passed on a fresh export. The original ZIP still contains the hash. |
| 08–09 · Filters | The exported messages and HTML sidebar previews matched the selected message type and date range. |
| 10–11 · Local minutes | Recent-chat Word generation passed after the [8,192-token merge fix](#c2-dense-recent-messages-on-an-8192-token-model). PDF generation from loaded search results also passed. This does not certify every model judgment. |
| 12–14 · Browsing | Long-history navigation, session filters and menus, search jumps, Moments keyword and date filters, and annual-report navigation, motion and resizing passed. This was not a cross-driver test. |

The original `1.7.0-qa.20261213` package predates the fixes in checks 07 and 10. The [installed checks](#c2-installed-qa-acceptance) used R2. The source walkthrough does not count as Windows installation acceptance.

### C2 Windows QA R2

**2026-12-13 UTC · Windows QA R2 accepted for C2.** The private, unsigned x64 kit is `tmp/qa-c2-1213-r2/xwechat-QA-1.7.0-qa.20261213.2-win-x64.zip` (400,600,539 bytes). The original combined QA ZIP is unchanged. R2 keeps its offline restrictions, separate QA identity and two synthetic samples. It is not a production release.

| File | SHA-256 |
| --- | --- |
| R2 ZIP | `62d7df5b6b7445c6f6b5271bdb542641c29bdf3fb17ac81b8fc76ea3732f939d` |
| R2 Setup | `59df85582e8b4e21f750223372d740d8e1e5d7107c8f967f14d23584f1bc4ff2` |

**What changed.** Among 249 tracked staging inputs, only the export and minutes services differed from the original combined QA. The frozen modules matched their staged code. The privacy ZIP fix removes stable identifiers from conversation paths. The first rebuild still failed on Sample A's latest 80 messages: the model turned repeated acknowledgements into tasks, and the merger forced another extraction for more than four fragments. That build was not distributed. [The merger](../src/wechat_decrypt_tool/chat_minutes.py) now measures the complete request first, omits duplicate source lists and keeps each point's citations. It uses intermediate groups only if necessary. Citation errors and requests that cannot fit still fail.

**Regression evidence.** All 96 focused minutes, DOCX and export-format tests passed. With a real local Qwen2.5 7B model and an 8,192-token window, Sample A took five fragment calls and one final merge. The separate dense 80-message case retained all ten assignments and three decisions with their expected sources; one assignment also cited an unrelated row. These checks do not certify model accuracy. See `tmp/qa-c2-1213-r1/experiments/` (`test-both.log`, `source-baseline-trace.jsonl` and `candidateC-*-trace.jsonl`).

**Checks on the extracted R2 payload, not an installation:**

- All 381 files matched the build before and after running the desktop app. All six files in the outer ZIP's checksum list matched after extraction. The installed checker correctly rejected a machine without QA registration.
- The frozen backend imported both samples. WeClone CSV and compact JSON contained 601 messages each. Each of six privacy formats exported 605 messages across two chats. The archives passed checksum checks, used only `chat_0001` and `chat_0002` under `conversations/`, and contained no media or tested identity and text markers. The Moments keyword returned two matches.
- The packaged desktop app started and exited cleanly twice in one isolated profile. A 601-message private HTML ZIP queued through the UI remained downloadable after restart. Local-model Word output for the most recent 80 messages cited row 79 for the decision and assignment. The single system-message result produced Word and PDF citing row 1. The keyword-only PDF passed a separate readback. No Office application, live account or installer was used.

Local evidence under `tmp/qa-c2-1213-r2/`: `inputs.json`, `check/verification.json`, `results-final.log`, `verify-0bvxxgri/r2-verification.json` and `verify-stock-0oAybi/launch.json`. The desktop test ran a verified copy from the system temporary folder because Electron's sandbox could not read the executable under the workspace ACL. No permissions were changed.

### C2 installed QA acceptance

**2026-12-13 UTC · C2 closed.** The user accepted all five items for Windows x64 `1.7.0-qa.20261213.2`. Four items were exercised on R2. For queue controls the user accepted earlier representative-data results instead of repeating the test on the small sample.

The user installed R2 and imported Sample A. The packaged verifier returned `Installed`, not `Payload`. Registration, uninstaller, shortcut targets and all **381 files** matched the R2 kit. The running backend belonged to that installation and used the separate QA profile. The installed app used local Qwen 7B with an 8,192-token context. The recent-chat Word document matched the downloaded bytes and cited row 79 of 80 for both the decision and assignment.

| Final check | Result and evidence |
| --- | --- |
| 1. Search-result PDF | The user generated a one-page PDF from one keyword hit. The meeting is a system message, so a text-only search excluded it. Both the decision and the assignment, including the owner and Friday deadline, cite row 1. Text extraction and a rendered-page check passed. |
| 2. Private HTML ZIP | All 173 payload checksums and ZIP CRCs passed. The single conversation used `conversations/chat_0001/`. All 601 message bodies were type placeholders; account and contact identifiers, sidebar previews, avatars and chat media were absent in the checked output. Message timestamps and send/receive direction remain visible. |
| 3. Queue controls | **Accepted on prior evidence.** The R2 job finished before the user could pause or cancel it. The user accepted the [earlier walkthrough](#c2-source-walkthrough) covering pause, restart, explicit resume and cancellation. No fresh installed run of those controls is claimed. |
| 4. Incremental folder | The user confirmed an unchanged second export. The final folder contained one chat and 601 rows. All 175 managed files matched the recorded sizes and SHA-256 hashes. No missing media or pending repairs were reported. |
| 5. Browsing | The user confirmed scrolling, search navigation, session filters, Moments and the annual report. The installed API returned 601 unique messages over seven pages. Keyword and system-only searches matched the same row. Both Moments matches passed inclusive date-boundary and exclusion checks. |

Local evidence: `tmp/qa-c2-1213-r2/installed-checks/` contains `installation.json`, `word.json`, `browse.json`, `acceptance.json` and `selected-readback.png`. This sign-off covers the agreed C2 checks, not a production release, cross-driver testing or a live messaging workflow. The offline QA toolbar still queries two omitted auto-reply routes (HTTP 404); the minutes service was verified separately.

### Installed checks for the user

The following is the broader reproduction checklist. The [five final checks](#c2-installed-qa-acceptance) above record what was actually tested or accepted on prior evidence.

Close any earlier QA instance. Extract the [R2 kit](#c2-windows-qa-r2) and run its Setup using the separate QA installation folder. This updates the earlier combined QA and reuses its QA profile, not the daily app's profile. Use a clean Windows test account or reuse an existing synthetic sample without overwriting it. Import `Sample-A.zip` intact; use `Sample-B.zip` for account switching. Use fresh export folders. A local OpenAI-compatible model is required for minutes and is not included. The kit README lists the model settings and expected results.

1. Export typical direct and group chats with media. Verify CSV and compact JSON counts, HTML previews against the date/type selection and separation between accounts and privacy modes.
2. Check the native folder picker and all three layouts. Pause and restart a job, resume explicitly, cancel a second job and repeat an unchanged incremental export. Confirm no duplicate messages or rewritten unchanged media.
3. Open Word and PDF from recent messages and selected results. Compare the citations, decisions, owners and deadlines to the original messages.
4. Browse a long history, jump to a search result, switch session filters and use the context menu. Test Moments dates and keywords, account switching and annual-report rendering on the target machine.
5. Close the app. In 64-bit PowerShell in the extracted kit folder, run `.\Verify-QA.ps1` **without arguments**. Expect `stage: Installed`, `version: 1.7.0-qa.20261213.2` and `checkedFiles: 381`. Report those fields and any failed step. The script checks registration, uninstaller, shortcut targets and file hashes, not functional acceptance. A `Payload` result is not an installed result.

## C2 cited minutes and classification

**December 12, 2026.** This follow-up used synthetic conversations and local models. Evidence is under `tmp/acceptance-20261212-1055/`. It does not depend on a live account.

The smaller model once returned only an overview for an open question (`export-undecided-small`). On a long selection it described a decision in the overview and an assignment as a topic, without citing either in the required section (`confirm-long-small`). Both file checks failed despite successful inference. The [minutes service](../src/wechat_decrypt_tool/chat_minutes.py) now asks for tasks before decisions in the structured response without changing the displayed order. The long-selection prompt maps previously classified passages to their sections. If any row classified as an explicit decision or task is missing from the corresponding citations, export fails before file creation. [Regression tests](../tools/tests/test_chat_minutes.py) check the missing citations and document errors. This verifies row coverage, not the meaning of every sentence. The service does not recategorize by keyword or silently retry.

**File checks.** Source Electron exported Word and PDF from a short selection, an undecided question and a two-row long selection. Each Qwen2.5 Instruct Q4_K_M model used 1, 1 and 13 calls per format respectively with local llama.cpp, Vulkan, 8,192 tokens, temperature 0 and seed 42. All **12 files** passed the scope, content and source-row checks. The four undecided files cited the topic without inventing an assignment or decision. Usage matched all **60** runtime completions. All six single-page PDF renders were legible without clipping. The smaller model repeated the short task as a topic. Word was not launched. See `balanced-{short,undecided}-{small,large}/`, `selected-long-{small,large}/` and `readback/`. The long runs used the same passage prompt as the final source; subsequent example reordering applied only to unclassified input.

**Separate application-service checks.** Each score below counts a case only when the number of decisions and tasks, the required terms and the exact source row match. An open discussion must have neither a decision nor a task. These 64 calls produced no export files. The application diagnostic logs contained none of the checked private markers.

| Model | Fixed | Earlier eight cases | Additional cases | Audit | Total |
| --- | ---: | ---: | ---: | ---: | ---: |
| Qwen2.5 1.5B | 8/8 | 8/8 | 7/8 | 5/8 | 28/32 |
| Qwen2.5 7B | 8/8 | 7/8 | 8/8 | 8/8 | 31/32 |

The three leftmost sets informed prompt selection. The audit set was outside the calibration grid but was also run on an earlier candidate. These are not blind estimates. The 1.5B model missed the decision section for `choice`, `choice_first` and `joint`, and a commitment appeared only in the overview. The 7B model omitted a decision from its section in `both`. Short inputs do not have preclassified rows. Compare each draft to its sources. See `qa-{fixed,second,fresh,audit}-{small,large}/{qa-result.json,fragment-trace.jsonl,runtime.json}`. The second set uses the same file as [the earlier eight cases](#c2-eight-unseen-cases).

## C2 unresolved discussions and evidence-preserving merges

**December 12, 2026.** The [previous prompt](#c2-duplicate-decisions-and-actions) caused both tested models to invent an action for an open question. The [minutes service](../src/wechat_decrypt_tool/chat_minutes.py) now contrasts a settled decision, an assigned task and an unresolved discussion. It accepts the model's Chinese field labels while retaining the existing serialized schema. At every merge, a decision or action must cite sources already used for that purpose by an input summary. Promoting a topic or borrowing citations from the other section fails with HTTP 502 before the file is written. This checks the origin of the citation, not the truth of a claim.

| Local Qwen2.5 Instruct Q4_K_M | Fixed classification cases, before → after | Additional prompt probes, before → after | Source Electron readback |
| --- | --- | --- | --- |
| 1.5B | 6/8 → 8/8 | 3/11 → 7/11 | 3 DOCX and 3 PDF |
| 7B | 6/8 → 8/8 | 7/11 → 11/11 | 3 DOCX and 3 PDF |

The eight cases used the application model service. The eleven variants were direct model probes used during prompt selection, **not** independent validation or file exports. The smaller model still missed a commitment, swapped roles between messages and twice repeated a statement across sections. Compare the draft with its citations. Neither the model defaults nor the export format changed.

The source Electron runs used local llama.cpp b12977 with Vulkan, an 8,192-token context, temperature 0 and seed 42. Each model produced separate Word and PDF files for a short exchange, a long selection (18,368 characters) and an undecided discussion. The 12 files used 60 real calls (1, 13 and 1 per format per model); runtime output token counts matched the application receipts. All six completed runs exited cleanly. A second structured read of all 12 files checked each expected point and citation, rejected uncited trailing text and matched usage in call start order (`c2-rechecked-time.log`). All six PDF renders were inspected for clipping. The four unresolved outputs contained a cited topic, no decision and no action. This is not an installed Microsoft Word test.

Evidence in `tmp/acceptance-20261212-0736/`: `c2-report.json`, `run-claims-{small,large}-final/`, `hold-small-r6/`, `hold-large-commit/` and the six named runs in the report. The first `export-small-long` attempt exited with code 1 and is not counted; `export-small-long-repeat` is a separate completed run. [Automated merge regressions](../tools/tests/test_chat_minutes.py) are separate from inference. The [acceptance driver](../tools/serve_snapshot_chat_acceptance.py) supports `--minutes-search --minutes-undecided` for the unresolved selection.

### C2 eight unseen cases

After the [logging changes](phase-b-handoff.md#b5-member-and-model-logs), each model processed eight new short exchanges through `summarize_chat_minutes` without further tuning. Both used the same local runtime, Vulkan, an 8,192-token context, temperature 0 and seed 42. The check scored the number of decisions and tasks, selected factual details and the cited source row. It did not grade the overview or export additional documents.

| Model | Matched | Failure |
| --- | ---: | --- |
| Qwen2.5 1.5B Instruct Q4_K_M | 7/8 | On `owner` the model put the same instruction in both decisions and tasks. The application rejected the duplicate instead of returning a draft. This counts as a failed case. |
| Qwen2.5 7B Instruct Q4_K_M | 7/8 | On `reverse` an assignment with a deadline preceded a confirmed venue. The overview mentioned both, but the sections reported the assignment as a decision, treated the venue as a topic and omitted the task. |

Both models left the two open questions undecided. A valid citation does not establish that a statement belongs in the right section. Check the source for assignments and decisions before using the draft.

Evidence under `tmp/acceptance-20261212-0736/`: `minutes-holdout.py` (SHA-256 `a9085a9b57a8929029a3d2df307007296b3dcc2903f95cf0dbd041dfa553e858`) and `unseen-{small,large}/{qa-result.json,fragment-trace.jsonl,runtime.json}`. Each runtime completed eight calls, the check process exited with code 0 and the listener closed. Neither set of 32 diagnostic records included the test account, sender prefix or an exact input sentence. The fixture traces are separate from those diagnostics.

## C1 per-generation storage details

The account's existing storage overview lists completed snapshot generations and reports logical bytes and file counts per generation. It marks every generation referenced by a current pointer in the account family at the start of the scan. Other completed generations are not necessarily safe to remove: they may be in use or may never have been published. Incomplete candidates still count toward the overall snapshots category, but do not appear as completed rows. Foreign account generations are excluded.

This first inventory was read-only. At that stage cleanup covered only rebuildable chat search indexes. See [retention and manual cleanup](#c1-automatic-retention-and-manual-cleanup) for the current snapshot controls. Logical file sizes do not measure reclaimable space when generations share files. Account and alias pointers are read under the publication lock; filesystem measurements run outside that lock.

| Verification | Result |
| --- | --- |
| Targeted backend suite | 171 passed. The new tests cover real pointer publication in a temporary output directory, account-family scope, incomplete and foreign generations, input validation, unchanged files after inventory, and index-only cleanup. |
| Frontend Vitest suite and Nuxt generation | 1324 passed; Nuxt generated 45 static routes. The storage fixture shows current and non-current rows without a snapshot delete action. |
| Electron component render with synthetic data | Inspected 760px and 400px views. The disclosure shows current and non-current rows, including sizes, without horizontal overflow. |

Do not infer removability from this inventory. No real WeChat data or installed app was used.

## C1 per-database refresh

Refresh compares the exact source-relative database path and fingerprints of the main file and its WAL or journal with the current published generation. It reauthenticates the supplied key against each unchanged database header from the same source observation. For a changed generation, it copies only changed encrypted inputs into staging and decrypts those databases. An unchanged database is copied from the previous materialized output while checking its recorded SHA-256 and size. The builder refuses damaged output and does not hide it by decrypting again. Old manifests without output fingerprints require one new full build.

An unchanged result verifies the existing materialized outputs and never switches the pointer. A changed build still checks the complete source manifest before and after staging; the refresh no longer repeats a separate whole-source checksum pass before calling the builder. The worker checks the selected account, source directory identity, saved key, and expected current pointer again before publishing or acknowledging unchanged. A candidate that stops during capture or between database operations is cleaned up; the [worker also discards its own fully built candidate](#c1-unpublished-worker-candidate-lifecycle) when it stops or rejects publication before attempting it.

This slice initially used separate copies. It reduced repeated decryption without changing retained disk space or measuring end-to-end refresh latency. See the later [NTFS implementation](#c1-read-only-ntfs-reuse-and-migration).

| Verification | Result |
| --- | --- |
| Targeted backend regression | 197 passed, including 12 new tests. They exercised real decryption on synthetic databases, atomic pointer publication, committed WAL addition/removal, equal-size/equal-mtime changes, wrong keys, same-size damaged outputs, cancellation, and competing publication. |
| Two-database case | Initial build decrypted both databases. A change to only the message WAL then decrypted one database and made a verified independent copy of the other. Both generations returned their expected rows and passed SQLite integrity checks. |

Windows live-SHM capture under concurrent production writes and representative large-account performance have not been measured.

## C1 database access and generation readers

The chat routes, shared chat lookups, SNS lookups, session-preview inputs, and SQLite diagnostics open existing databases with [SQLite read-only mode](https://www.sqlite.org/uri.html#recognized_query_parameters). The connections still read committed changes in legacy WAL files; they do not assert that a live database is immutable. The session-preview builder holds a stable-account write reservation from input selection through commit and connection close. It cannot write a published database, bypass a new publication with an older read pin, or report success if clearing a rebuilt table fails. Its writer and the SNS index writer open existing private database files only, refusing missing files, links, and shared hard-linked files.

A managed generation is reserved separately from its account. Pointer resolution and acquisition of the generation reservation share the publication lock. A nested scope shares its parent's reservations; an independent scope takes its own reservations before an inherited parent can close. Queued work owns the captured generation until the actual worker exits, even after the HTTP request or waiting coroutine is cancelled. Refresh holds both old and new generations through comparison and archival, and explicit archive reads own a separate reservation. Account deletion checks the generations before persisting its deletion plan.

| Verification | Result |
| --- | --- |
| Targeted backend regression | 216 passed. Covers pointer changes during streams and queued work, alias isolation, independent-context adoption, cancellation, failed thread start, refresh comparison and archival, writer/publication ordering, deletion refusal, and read-only access to committed WAL updates. |

A bare path lookup outside a read scope is not a reservation. No real WeChat data, installed app, or large-account performance was tested in this slice.

## C1 automatic retention and manual cleanup

Every new pointer has a durable publication order. Before replacing a pointer, the registry records the verified predecessor in a retention ledger. No directory is eligible from its name, modification time, or successful build alone. The sweep leaves standalone build API outputs, unpublished candidates, and old snapshots without recorded publication order untouched. It keeps the newest three recorded generations and all current alias pointers, and skips generations with active readers.

The refresh worker runs the sweep after publishing and archiving. It also retries on a successful unchanged check. Settings can run the same sweep for the selected account without pausing sync. Moving a generation into quarantine happens under the publication lock after its identity and reader count are checked. Once detached, recursive removal runs outside that lock. The receipt survives a partial removal; outstanding files remain counted in Storage. A [Windows sharing or lock violation](https://learn.microsoft.com/en-us/windows/win32/debug/system-error-codes--0-499-) is reported as deferred, not deleted. Other errors remain visible, including any already completed removals. The sweep relies on the participating backend's output-profile lock and read scopes, not arbitrary outside processes.

Desktop output migration verifies the original filesystem identities and rebinds the corresponding copied directories in the retention ledger. The backup keeps the original receipts, including pending quarantine records. Full account deletion refuses a pending quarantine instead of silently leaving its data behind.

| Verification | Result |
| --- | --- |
| Backend regression | 228 passed, including automatic retry without a new publication, alias and reader protection, Windows directory sharing, interrupted publication and removal, and desktop migration followed by backend quarantine recovery. |
| Desktop Node suite | 218 passed, including migration rebind, unchanged original backup, rollback, and rejection of changed source identity. |
| Frontend tests and generation | 89 Node and 1325 Vitest tests passed; Nuxt generated 45 routes. Electron fixture checked the confirmation and pending-storage state at 760px and 400px. |

Real WeChat files were not opened or removed.

## C1 read-only NTFS reuse and migration

New generation databases on local NTFS become read-only before publication. The builder first probes hard linking, alias deletion, and write protection inside its own staging directory. Unchanged source databases can then reuse an already sealed output through an [NTFS hard link](https://learn.microsoft.com/en-us/windows/win32/fileio/hard-links-and-junctions); their recorded byte length and SHA-256 still have to match. Changed source databases are still captured and decrypted. The capacity estimate no longer reserves a full second file for a successful hard link.

An unsealed private predecessor or a known link limitation produces a verified independent copy with an explicit reason in the generation manifest. On a capable NTFS volume the new copy is sealed without touching the old file. Other filesystems retain independent copies and the existing application-level write guard; they do not get NTFS file-level protection. Permission errors, unexpected I/O errors, and damaged predecessor output fail the build without publishing it. Older unsealed snapshots are not changed in place.

Rollback, retention, and account deletion remove the specific file name with [Windows' extended file disposition](https://learn.microsoft.com/en-us/openspecs/windows_protocols/ms-fsa/4c26c8cb-5a8f-4339-a372-b315c4974131) without clearing any surviving alias's read-only attribute. A sharing conflict on an alias in retirement keeps its receipt for retry. Desktop output migration creates independent snapshot copies, checks that the destination shares no file identities, and leaves the backup in place if a tree slated for removal has a link outside it. The destination's private copies use the application write guard and are resealed on a later changed build on capable NTFS. Storage sizes are still logical bytes, not predicted reclaimable space.

| Verification | Result |
| --- | --- |
| Targeted backend regression | 236 passed. A four-generation NTFS fixture hard-linked the unchanged database, decrypted only the database with new WAL data, and reclaimed the oldest name while preserving bytes, SQLite integrity, and write refusal on a surviving name. Tests also cover known link limits, unexpected permission failures, unsealed predecessors, capacity, and native sharing-conflict recovery. |
| Desktop Node suite and Electron's Node runtime | 225 desktop tests passed. The 47 migration tests also passed under Electron's embedded Node, including commit and rollback of read-only hard-linked generations, rejection of shared targets, and preservation of aliases outside a cleanup tree. |

No real WeChat files were used for this change. See the later [sizing and latency run](#c1-windows-sizing-and-latency).

## C1 Windows sizing and latency

Large refreshes verify two distinct files at a time. The previous manifest is only a scheduling hint: at least two files of 32 MiB or larger trigger parallel source verification. Large predecessor outputs likewise use two readers. Captured files, supported fallbacks to independent copies, decryption, publication, and retention retain a single owner. Each source pass and each required output SHA-256 still runs in full. Source readers finish before releasing Windows WAL pins; predecessor readers finish before failed staging is deleted. Case-colliding source paths fail before any shared stream is opened. Desktop diagnostics expose copy, reuse, decrypt, and retention timings without account, path, or message data.

On Windows / local NTFS, the synthetic fixture contained **785.125 MiB** across three encrypted source databases: two large inactive shards with ballast, and one small active shard with 600 fixture messages. It ran the real one-shot worker, decryption, pointer publication, notification comparison, archival, and retention. Only account and key resolution were supplied by the fixture. Five changed refreshes and three unchanged checks were timed per mode; initial decryption and synthetic WAL creation are excluded from the following medians. Disk allocation was read from [Windows file standard information](https://learn.microsoft.com/en-us/windows/win32/api/winbase/ns-winbase-file_standard_info), counted once per file identity in the retained generation tree, excluding the source, logs and archive.

| Metric | Serial checks, hard links | Two readers, hard links | Two readers, independent copies |
| --- | ---: | ---: | ---: |
| Changed request to durable pointer | 1,712 ms | 915 ms | 1,324 ms |
| Changed request through worker completion | 1,749 ms | 951 ms | 1,399 ms |
| Unchanged request through worker completion | 1,130 ms | 594 ms | 583 ms |
| NTFS allocated space after three retained generations | 786.4 MiB | 786.4 MiB | 2,355.4 MiB |

The changed-generation publication samples under hard links ranged from 909 to 940 ms in the final two-reader run. The independent-copy comparison preserves the same data but deliberately disables sharing. Both modes reported about 2,355 MiB of logical file size, so the logical storage total cannot predict physical disk usage. These are local, cache-warm samples; they do not establish a worst-case or a background commit-to-publication guarantee. The idle change probe is not part of the measured one-shot request; see the [cadence comparison](#c1-shorter-change-probe).

Reproduce from the repository root in Windows PowerShell:

```powershell
New-Item -ItemType Directory -Path tmp -Force | Out-Null
.\.venv\Scripts\python.exe tools/benchmark_snapshot_refresh.py --cold-mib 384 --temp-parent (Resolve-Path tmp) |
  Set-Content -LiteralPath 'tmp/c1-refresh-benchmark.json' -Encoding utf8
```

A separate native SQLite test used two temporary WAL databases with open writers. New transactions could commit while the capture was pinned; parallel reads still matched the previously selected byte lengths and hashes. Truncating checkpoints were blocked until lock release, and a new capture observed the new commits. The targeted backend regression passed 241 tests; the desktop suite passed 226 tests.

**Optional multi-account evaluation:** The worker rejects a second account with `409 busy` instead of stopping the first one; stopping another account leaves the active worker running. See the [single-worker account handoff acceptance](#c1-single-worker-account-handoff) for the verified behavior. A future scheduler should track requests, stop signals, and status per canonical account, keep heavy builds globally bounded, and preserve read leases and account deletion ordering. The chat page's explicit stop-on-switch behavior and auto-reply's single-account status dependency would need to change together. No concurrent-account mode was added.

## C1 continuous watcher latency

For a changed generation, the final source verification and read-only predecessor verification can now overlap. Each group is capped at two readers when the size threshold is reached. The predecessor workers only open the previously sealed outputs and create aliases inside owned staging; they never seek a live source stream. The builder releases the source pins before waiting for any remaining predecessor work. On cancellation or failure it cancels queued work and joins active readers before deleting staging. A failed attempt that requires an independent copy still runs on the serial path. A same-size source change or an actual I/O error still blocks publication.

The continuous harness starts the real watcher and subscribes to the actual account-scoped SSE iterator. It atomically exposes a fully prepared synthetic committed WAL at five phases of the 500 ms idle probe, then times the verified pointer and the first ensuing SSE change frame. It checks the revision, the published message row, archival row count, and retention. WAL generation is outside the measured interval. This does not start a live WeChat writer, bind a network listener, or measure DOM rendering.

With the same 785.125 MiB source, two rounds at each probe phase gave the following ten samples per implementation. The poll interval did not change.

| Metric | Before overlapping verification | After |
| --- | ---: | ---: |
| Synthetic commit to published pointer, median | 1,144 ms | 896 ms |
| Synthetic commit to SSE change frame, median | 1,144 ms | 896 ms |
| Synthetic commit to SSE change frame, range | 958–1,410 ms | 711–1,149 ms |
| SSE change frame in less than one second | 2 / 10 | 6 / 10 |

The interval from pointer publication to the stream frame stayed under 1 ms in this in-process run. Source detection and verification still dominate; six samples met one second, not all ten. The earlier one-shot numbers are a separate measurement and should not be substituted for watcher latency.

The targeted backend suite passed 243 tests. The overlap regression holds a predecessor worker open across the final source scan, verifies the source scope closes first, and covers a link limit, access denial, actual source mutation, and cancellation without changing the previous publication. The three existing chat snapshot frontend suites passed 49 tests with simulated API inputs; those tests do not measure real page rendering.

Run the same fixture in Windows PowerShell:

```powershell
.\.venv\Scripts\python.exe tools/benchmark_snapshot_refresh.py --cold-mib 384 --revisions 10 --continuous --temp-parent (Resolve-Path tmp) |
  Set-Content -LiteralPath 'tmp/c1-watcher-benchmark.json' -Encoding utf8
```

These one-shot and in-process stream measurements do not establish user-visible latency. See the browser result below.

## C1 real chat page acceptance

The Windows fixture used the generated Nuxt frontend, the normal backend lifecycle and access middleware, and a fresh Edge browser profile on the same loopback origin. It created an isolated synthetic account with valid session and contact databases, registered its synthetic key through the real key store, built a verified baseline, and let the chat page start the watcher. The only added HTTP actions verify fixture identity and atomically make the next synthetic committed WAL visible. Chat, status, and SSE used their real HTTP routes; no chat data or responses were intercepted. The browser checked the new generation, the same message ID in the message response and visible bubble, and the corresponding account SSE frame. It did not request a manual refresh.

The first browser run exposed an HTTP 404 on direct chat links: when generated `404.html` exists, Starlette returns it as a response rather than raising the exception expected by the SPA routing code. The mount now handles both forms of a missing view, returning the non-cacheable app shell for direct client-side routes. Missing APIs and static assets still return errors. The final browser run required HTTP 200 for the direct chat document and recorded only the expected missing portraits from the synthetic fixture.

In the earlier Windows / NTFS run with **785.148 MiB** of encrypted fixture data, all ten changes appeared in the real browser chat pane. This run used the original 500 ms probe.

| Metric | Median | Range |
| --- | ---: | ---: |
| Synthetic commit to browser SSE frame | 831 ms | 696–1,133 ms |
| Browser SSE frame to visible text bubble | 40 ms | 34–41 ms |
| Synthetic commit to visible text bubble | 869 ms | 730–1,173 ms |

Seven of ten commits reached the visible bubble in under one second. The ten browser samples were a separate run from the earlier in-process SSE benchmark, so differences between their medians are not a measured browser effect. The final screenshot also shows the last distinct message in the conversation and session preview. These measurements exercise the generated frontend in Edge, not an installed Electron application or the production WeChat writer.

Reproduce in Windows PowerShell with a fresh output directory and an installed Playwright module:

```powershell
npm --prefix frontend run generate
New-Item -ItemType Directory -Path tmp -Force | Out-Null
$playwright = Join-Path $env:USERPROFILE '.cache\codex-runtimes\codex-primary-runtime\dependencies\node\node_modules\playwright'
.\.venv\Scripts\python.exe tools/serve_snapshot_chat_acceptance.py --cold-mib 384 --revisions 10 `
  --temp-parent (Resolve-Path tmp) --output tmp/c1-chat-browser-recheck --playwright $playwright `
  --browser 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'
```

The output directory contains `browser.json` and `last-visible-message.png`. The launcher shuts down the backend and removes its temporary synthetic profile. The targeted backend regression passed 325 tests, the three frontend snapshot suites passed 49 tests, and Nuxt generated 45 routes. That run did not cover installed-app acceptance, production WeChat live-writer capture or cold-cache and slower-drive comparisons.

## C1 source Electron acceptance

The same synthetic chat fixture also ran under source Electron **45.2.1** with the real desktop `main.cjs`, preload, `BrowserWindow`, and spawned source backend. The launcher sets `appData` before the desktop chooses its storage identity; it verifies both `userData` and `sessionData`, then verifies the preload's output path and backend port. The frontend, keys, data, and output are isolated from the installed profile. The fixture disables OS message notifications and prevents `uv` from syncing dependencies or accessing the network. No installer or packaged artifact is used.

With the original 500 ms probe, ten changes in the **785.148 MiB** fixture appeared in the desktop chat pane without manual refresh. The watcher, real HTTP SSE, API responses, and visible message IDs agreed. Commit-to-visible latency had a **913 ms median**, a **722–1,198 ms range**, and **6 of 10** samples below one second. Browser SSE-to-visible latency had a **38 ms median**. These samples are not a direct A/B comparison with the separate Edge run.

After ten changes, three generations remained. The test closed the app and confirmed the backend port was free, relaunched the same isolated profile, and observed the same final archived generation (revision 11) and last message without a new publication. The second exit released the port again, and the fixture's temporary profile was removed. Both source backend child exits were logged with code 1 by the desktop's existing Windows stop path; this verifies listener cleanup and state recovery, not a graceful backend exit code.

With the generated UI and Playwright variable from the browser example above, run:

```powershell
.\.venv\Scripts\python.exe tools/serve_snapshot_chat_acceptance.py --cold-mib 384 --revisions 10 `
  --temp-parent (Resolve-Path tmp) --output tmp/c1-electron-recheck --playwright $playwright `
  --electron desktop/node_modules/electron/dist/electron.exe
```

The new output directory contains the raw timing report, a desktop log, and screenshots before and after reopening. The browser mode also passed a two-revision regression after the harness change; the desktop suite passed 226 tests and the targeted backend suite passed 325. Use the checkout's Electron only. This verifies the source desktop shell, not the Windows installer, packaged backend, real WeChat writer, or unlock flow on an existing profile.

## C1 shorter change probe

The watcher now samples for source changes every **200 ms** instead of 500 ms. The old probe wait explained the slow samples near the start of a poll period: builds took 645–693 ms before and 647–677 ms after. The shorter probe does not change full source and predecessor verification, atomic publication, retention, or the independent full reconciliation interval. Nominal idle probing rises from two to five checks per second; contention with an active writer has not been measured.

The in-process comparison used the same **785.125 MiB** encrypted NTFS fixture and ten synthetic changes at five offsets per run. The HTTP/DOM runs used **785.148 MiB** and scaled their intended idle delays to the probe interval returned by the live status route. The page must show the same message ID as the real chat response on the published generation, with a corresponding account SSE frame.

| Path | Probe interval | Median | Range | Strictly below 1,000 ms |
| --- | ---: | ---: | ---: | ---: |
| Commit to in-process SSE, baseline | 500 ms | 904 ms | 728–1,186 ms | 6 / 10 |
| Commit to in-process SSE, current | 200 ms | 760 ms | 679–878 ms | 10 / 10 |
| Commit to visible chat bubble, Edge | 200 ms | 835 ms | 743–954 ms | 10 / 10 |
| Commit to visible chat bubble, source Electron | 200 ms | 824 ms | 766–914 ms | 10 / 10 |

The in-process harness still retained three generations after revision 11 and verified the 610 archived rows. Retained generation allocation stayed at **786.4 MiB** in both runs, excluding the source and message archive. Source Electron also retained three generations, reopened the same revision 11 and final message, and released the backend port. The targeted Python regression passed **431 tests**, including snapshot integrity, leases, retention and SSE. Raw reports: `tmp/c1-cadence-{baseline,candidate}.json` and `tmp/c1-cadence-{edge,electron}/browser.json`; the fixture commands above reproduce them. These are cache-warm, local synthetic checks, not an installed-app, production writer, cold-cache, or long-running disk-growth result. The Phase D gate is not closed by these runs alone.

## C1 committed WAL probes and busy generation retention

The idle probe now uses the committed prefix, WAL header (including reset salt), file identity and pinned SHM boundary for a pinned WAL. The physical size and modification time of the uncommitted tail no longer trigger a new build. The complete capture and periodic reconciliation are unchanged. A live disposable Windows SQLite writer reproduced the old defect when uncommitted frames spilled to disk. The fixed probe stayed unchanged until commit, and recognized a new commit after a WAL reset at the same length and SHM boundary.

For a shared snapshot database, validation now preserves the [Win32 sharing error](https://learn.microsoft.com/en-us/windows/win32/debug/system-error-codes--0-499-) when opening the file. Validation still checks the same file identity, link count and read-only attributes. The retention sweep defers only an eligible generation whose validation cannot finish because of that conflict. A separate access-denied test still stops with an error. A native exclusive-handle test verified that another eligible generation is removed normally and that the surviving hard-link alias retains the same bytes and protection. A refresh worker test verified publication and deferred retention together, followed by removal on the next unchanged check without incrementing the revision.

The continuous synthetic Windows / NTFS harness checks archival and retention after every publication. On a **785.125 MiB** source, **60 out of 60** changed revisions emitted SSE in under one second (median **752 ms**, range **660–880 ms**). It reached revision 61 with 660 archived rows and removed 58 obsolete generations. Every settled revision kept at most three generations; once three were present their allocation stayed between **786.376 and 786.388 MiB**. Allocation uses unique file identities in the generation tree, not a count of all aliases, and excludes source files and the archive. The snapshot/retention/lease/notification regression passed **76 Python tests**. Local evidence: `tmp/c1-retention-endurance-60.json`.

```powershell
.\.venv\Scripts\python.exe tools/benchmark_snapshot_refresh.py --cold-mib 384 --revisions 60 --continuous --temp-parent (Resolve-Path tmp) |
  Set-Content -LiteralPath 'tmp/c1-retention-endurance-60.json' -Encoding utf8
```

The source-Electron follow-up verified the first eight messages in one run and the first three in a second run, but neither completed the ten-message check. The fixture's next synthetic WAL rename failed with Windows `EPERM` before the commit became visible. A separate disposable-file check reproduced the same Node rename error while a Python `open('rb')` handle was held and succeeded after release; this does not identify the exact handle in either Electron run. Both run reports are retained in `tmp/c1-committed-probe-electron/` and `tmp/c1-committed-probe-electron-recheck/`. Neither partial run counts as completed desktop acceptance.

This is a bounded synthetic run, not a live WeChat writer, long-running whole-profile disk measurement, or packaged-app acceptance. Source-side lock contention is distinct from retention conflicts and is covered in the follow-up below.

## C1 complete source acceptance with native fixture publication

For standard C1 runs the isolated fixture writer now uses [Windows ReplaceFile](https://learn.microsoft.com/en-us/windows/win32/api/winbase/nf-winbase-replacefilew) after the initial WAL creation. It waits at most two seconds and only for exact sharing or lock violations. Access denial and other errors abort instead of being retried. A successful publication records its timestamp and sharing-conflict count before returning the receipt. Electron writes and reads the fixture request and receipt outside the application; the stock backend, watcher, SSE and chat APIs are unchanged. A terminal publication error is relayed to the desktop verifier so it can close the isolated app and keep the partial report.

Both full reruns used the **785.148 MiB** fixture and verified that all ten visible message IDs matched the real chat API and a post-publication SSE event. No manual refresh was requested. These runs encountered no native sharing conflicts; five separate native tests validated actual held-reader recovery, timeout, access denial, first creation and rejection of an unexpected existing WAL.

| Path | Median commit-to-visible | Range | Under one second |
| --- | ---: | ---: | ---: |
| Source Electron 45.2.1 | 788.8 ms | 720.5–915.7 ms | 10 / 10 |
| Edge | 819.3 ms | 716.8–918.0 ms | 10 / 10 |

The Electron run kept three generations and reopened the same archived revision 11 and final message. Both runs released their listeners and disposable profiles. They recorded no page or protocol errors; the HTTP errors were fixture avatars not present. The related Python suite passed **97 tests**. The unchanged B1 popup mode also passed its Settings test, privacy masking and click-through after the relay change. Local evidence: `tmp/c1-native-publish-electron/browser.json`, `tmp/c1-native-publish-edge/browser.json`, and `tmp/b1-popup-after-c1-fixture/browser.json`. Use the same source-Electron or Edge commands above with new output directories to reproduce. This closes the failed synthetic C1 desktop rerun, not installed-app, cold-cache, actual WeChat or long-running whole-profile acceptance.

## C1 continuous sync during SQLite lock contention

An active watcher now reports `source_busy` when the startup probe, idle probe or full capture hits a typed [SQLite WAL lock conflict](https://sqlite.org/walformat.html#wal_locks) or an in-progress WAL-index header publication. It remains enabled, but is not running a build while waiting. Status includes the originating operation and error text. The chat interface keeps the last verified view, continues status polling and displays a waiting notice. Status changes do not impersonate a snapshot publication on SSE.

No request is acknowledged and no new generation is published while capture is blocked. A failed full capture releases its predecessor lease before the next check. The next observation still uses normal locks, binding and generation checks; an idle probe that sees no change does not force a build. The wait respects stop and does not shorten the probe interval into a busy loop when reconciliation is due. A standalone one-shot still fails explicitly, and source format, identity, permission and cleanup failures are not treated as contention. A user request queued while the watcher waits is matched by request ID; stopping first does not report the request as complete.

Backend verification used a disposable native Windows SQLite WAL writer and the actual checkpoint lock. Continuous sync preserved the previous pointer during startup and idle contention, then acknowledged an unchanged check or published a new synthetic encrypted WAL and read its new row. A standalone request stayed failed after unlock. Additional tests injected the same typed failure during a real verified build, checked predecessor lease release and request completion, and verified stop and terminal source-format behavior. **83 targeted Python tests**, **62 Vitest tests**, and **45 generated Nuxt routes** passed. The separate synthetic file-replacement issue is covered by the [native fixture publication reruns](#c1-complete-source-acceptance-with-native-fixture-publication).

### Source Electron contention recovery

Source Electron **45.2.1** with the real local backend passed the startup contention flow on **16.992 MiB** and **785.148 MiB** encrypted fixtures. A separate fixture process acquired the SQLite **PENDING** byte on the disposable Windows database and wrote a new encrypted WAL while holding that native lock. A fresh status poll after the WAL commit still showed `source_busy`; the previous message remained visible, the revision and request acknowledgement stayed unchanged, and the SSE cursor did not advance.

After the harness released the lock, the same request completed, revision 2 was published and archived, and the message ID on screen matched the chat API's new generation. An account SSE event arrived after unlock, the waiting notice disappeared, and there were no manual refresh requests. Both disposable backend ports closed. A normal source Electron rerun also published two changes and reopened the final archived revision; the Python suite passed **670 tests**. This exercised the native PENDING byte, not a live SQLite writer in Electron; the checkpoint-writer test above is separate. Neither result establishes real-WeChat, installed-app, or worst-case latency.

Use a new output location:

```powershell
$playwright = Join-Path $env:USERPROFILE '.cache\codex-runtimes\codex-primary-runtime\dependencies\node\node_modules\playwright'
.\.venv\Scripts\python.exe tools/serve_snapshot_chat_acceptance.py --source-contention --cold-mib 384 --revisions 1 `
  --temp-parent (Resolve-Path tmp) --output tmp/c1-native-source-contention-recheck --playwright $playwright `
  --electron desktop/node_modules/electron/dist/electron.exe
```

Evidence: `tmp/c1-native-source-contention-electron-20261211/` and `tmp/c1-native-source-contention-large-20261211/` each contain `browser.json`, `source-busy.png`, and `source-recovered.png`; the normal replay receipt is `tmp/c1-source-contention-ordinary-regression-20261211/browser.json`.

## C1 unpublished worker candidate lifecycle

The builder now hands the refresh worker an in-memory receipt with the newly created directory's filesystem identity. A late stop or a competing pointer can discard that exact candidate before the worker attempts publication. The discard operation verifies the directory identity, release of readers, the retention ledger and current pointers for every compatible alias. Corrupt publication metadata or a replaced directory blocks the discard. The worker gives up deletion authority before invoking the publisher: an exception is not proof that the pointer was never replaced. Standalone builds and older unclassified candidates are not scanned or removed.

The discard revokes the path-bound manifest and detaches the candidate under the publication lock. Snapshot database deletion uses the existing read-only hard-link-safe path after releasing that lock. Its ownership receipt stays in place while deleting data, so a failed file removal remains visible in Storage as occupied staging, not verified history or a successful deletion. This is not a background retry or recovery mechanism for interrupted discard.

**92 targeted Python tests passed**. Regressions verified a late stop with and without an earlier generation, competing publication, current and former alias references, an active reader, replaced directory identity, an unreadable alias pointer, an error after pointer replacement, and a simulated failed discard that still appears in Storage. A separate continuous fixture used a **66 MiB** synthetic source: all 15 changes reached SSE, revision 16 contained 615 archived rows, and no settled revision retained more than three generations. Local evidence: `tmp/c1-candidate-ownership-regression.log` and `tmp/c1-candidate-lifecycle-watcher.json`. No real WeChat writer, installed client or process-crash recovery of a newly built candidate was tested.

## C1 whole-profile storage with active search

Previously, a search could build a new full-text index on every refresh while the retirement sweep removed only the verified snapshot. Full-text indexes for former generations and their SQLite sidecars could therefore accumulate. The sweep now removes those rebuildable files from the exact retired generation's cache for the owner and aliases, using the existing publication receipt and reader exclusions. It leaves the message archive, account-level indexes, other cache files, and unmanaged generations alone. An occupied index retains the retirement receipt for a later sweep. A former index without a matching receipt is not removed retroactively; use **Clear search indexes** in Storage when the account is idle.

Index reuse now considers only donors whose verified generation is still present, so a locked index left in a pending retirement cannot break a new build. Reading the donor and atomically publishing an index use the same exclusion as retirement. Status reads sample build progress before inspecting the files, so a poll cannot pair newly completed progress with a missing-file observation taken before the build published.

The isolated Windows benchmark uses authenticated synthetic WALs and the actual continuous refresh, archive, retirement, and search-index workers. It measures allocated file bytes across the backend profile, including the data directory, output, logs and retention ledger. File identities count once for allocation, even when the logical sum counts multiple hard links. Each sample is taken after the watcher and full-text index have settled; it does not measure peak staging, filesystem metadata, desktop browser state, production-writer latency or concurrent searches on a large archive.

The **785.15 MiB** synthetic source passed **120 changed WAL revisions plus the initial publication**. From revision 3 through 121 every sample had exactly three verified generations and three complete search indexes. The final current message database and archive both passed SQLite integrity checks. The archive's generation matched the published pointer, and **720** rows and **720** distinct message IDs were found in the archive itself.

| Storage | Revision 3 | Revision 121 |
| --- | ---: | ---: |
| Backend profile, allocated | 801.303 MiB | 804.737 MiB |
| Verified snapshots, allocated | 786.435 MiB | 786.458 MiB |
| Search indexes, allocated | 14.043 MiB | 16.656 MiB |
| Backend logs, allocated | 0.063 MiB | 0.820 MiB |
| Stable message archive, logical | 0.762 MiB | 0.801 MiB |

The backend profile ended at **804.768 MiB** after stopping the watcher. The **3.434 MiB** increase across the settled window was mainly in the three growing indexes and the log, not in an accumulating count of old index copies. This is a bounded fixture result, not a quota for user data. All **667 Python tests** passed, including Windows exclusive-share, junction, and publication-status regressions.

Evidence: `tmp/c1-whole-profile-120-20261211.json`, `tmp/c1-whole-profile-120-20261211-fixed.stderr.log`, and `tmp/c1-whole-profile-regression-20261211.log`. The first full-size run reproduced the transient status mismatch and is recorded in `tmp/c1-whole-profile-120-20261211.stderr.log`. From the repository root, reproduce with a new report path:

```powershell
.\.venv\Scripts\python.exe tools/benchmark_snapshot_profile.py --cold-mib 384 --revisions 120 --temp-parent (Resolve-Path tmp) --output tmp/c1-whole-profile-recheck.json
```

## C1 single-worker account handoff

Two ordinary pages can read an idle status before either submits a start. Equivalent starts for the already-enabled account now share the same watcher and request ID, without changing its interval or submitting a check. An interval change, a different account's start or one-off, and any attempt to start before the prior owner releases its lease still return a conflict. A stop for another account does not affect the owner.

Previously the worker advertised `active_account: null` before releasing its account-work reservation, even though the next start could still be refused because the old thread was alive. It now reports the old owner through `stopping`, releases the reservation, and only then publishes the free slot. A thread that has finished all work cannot block an otherwise valid start while returning. The renderer observes the finishing state; a manual click during that period gives an explicit notice and does not submit a request. Normal automatic sync can continue after release, but a user-paused account is not resumed automatically.

| Verification | Result |
| --- | --- |
| Deterministic worker regressions | Both reproduced before the fix: simultaneous equivalent starts returned 409 to one caller, and the slot appeared free while the old worker held a live reservation. With the fix, the competing account starts on its first attempt after the lease is released, even while the retired thread is deliberately held before return. |
| Real source Electron and loopback backend | Two equivalent HTTP starts reused one request ID. The second account's start and one-off were refused while the first owned the watcher; a stop for the second account did not change the first account's pointer or request ID. The main window switched A → B → A through the real selector; each source's committed WAL reached the correct renderer. The pinned A window kept its draft and A's messages without submitting watcher commands. No manual refresh request was observed. |
| Lock and automated regression | B6 source Electron lock/unlock, dual-window delivery and locked cold restart passed again. The snapshot Python suite passed 82 tests; frontend passed 91 Node and 1,436 Vitest tests and generated 45 Nuxt routes. |

Evidence: `tmp/c1-handoff-electron-two-accounts/browser.json`, `tmp/c1-handoff-electron-lock-regression/browser.json`, `tmp/c1-handoff-regression-before.log`, and `tmp/c1-watcher-handoff-python.log`. The [B2 source Electron procedure](phase-b-handoff.md#source-electron-dual-window-acceptance) uses the same real two-account fixture. This verifies a serialized handoff with synthetic accounts, not simultaneous account monitoring, real-account sync, or an installer rebuild.

## C1 stream cancellation and cold restart

Disconnecting an idle snapshot stream left its worker waiting for the next ten-second heartbeat. Cancelling the subscription now releases that wait without advancing the event sequence or ending another subscriber's wait. Both stream regressions in `tests/test_snapshot_notification_stream.py` failed before the change and passed afterward.

After the [shutdown changes](windows-installer-acceptance.md#shutdown-investigation), a source Electron run published 10 synthetic WAL revisions against **785.15 MiB** of inputs. All 10 committed updates reached the visible chat in **814.8–925.8 ms** without a manual refresh. Reopening retained three generations. The two quits took 916 and 850 ms, with two zero backend exits and no remaining listener. The synthetic peer had no avatar; its avatar requests returned 404. This measures the fixture, not a production writer or long-term storage.

See `tmp/g0-4-stock-launch-20261212/large-quit-v8b/browser.json`. The preceding `large-quit-v8/` attempt stopped with code 1 during reopen and has no passing report.

The rerun after the [settings changes](windows-installer-acceptance.md#settings-changes-and-writer-shutdown) took **824.7–962.6 ms** from commit to visible text (median **883.3 ms**). All 10 IDs matched. No manual refresh was issued, three generations remained, both quits took 938 ms and both backends exited with code 0. See `tmp/g0-4-settings-20261212/post-large/browser.json`.

After the [window resize repair](#c2-browsing-improvements), all 10 change events arrived within one second (789.5–973.3 ms), but **only 9 of 10** messages were visible within one second. The slowest took 1,018.6 ms: 973.3 ms to the event and another 45.3 ms to visible text. The functional check passed: all IDs matched, three generations remained, both backends exited normally and no manual refresh was issued. This does not satisfy a strict end-to-end latency gate. See `tmp/g0-4-settings-20261212/large-window-1/browser.json`.

## C2 local chat export formats

Open **Export chat history** on the chat page and select **WeClone CSV** or **Compact JSON** under file format. Both use the existing ZIP export: choose conversations, dates, and message types as before. Incremental folders are not supported for either format. Both include only media the exporter can already read locally; they do not extract keys from the running WeChat process or fetch remote media. ZIP checksums and the existing encrypted archive option still apply.

- **WeClone CSV (`weclone_csv`)** writes UTF-8 files under `conversations/<chat>/messages_0_<count>.csv`, with `users.json` when an applicable contact remark is available. The format follows the [WeClone generic CSV contract](https://www.weclone.love/en/docs/deploy/export-chat-history#generic-csv-format) and the [WeClone 1.0.5 reader](https://github.com/xming521/WeClone/blob/v1.0.5/weclone/data/chat_csv.py#L96-L141). Extract the ZIP and point WeClone's `csv_folder` at `conversations/`. To use images, place the extracted `media/images/` contents under WeClone's `dataset/media/images/`. A row has an empty `src` if its matching attachment is not present in the archive. An export does not start WeClone or a training run.
- **Compact JSON (`compact_json`)** writes a versioned `messages.compact.json` for each conversation. Messages reference a shared `senders` dictionary by numeric index. `relationshipStats` counts emitted messages overall, by direction, and by type, and records the first and last timestamps in Unix seconds. The non-self count includes any exported non-self system rows; these are counts, not inferred relationships. Two messages with the same text remain separate. Source message IDs are strings to preserve all digits. The existing JSON format is still available and preserves original message text, including HTML-like literals.
- **Privacy mode** uses archive-local conversation numbers (e.g. `chat_0001`) in every ZIP format, pseudonymizes participants, replaces message text, and omits avatars and media. HTML still shows message times, directions, and types. Regenerate older private HTML, JSON, TXT, and Excel ZIPs before sharing: their paths may contain a stable contact hash that links separate exports. Compact JSON omits source IDs; WeClone CSV uses an export-local record number in the source-ID column.

The initial generated chat page and real FastAPI run exported both formats in Edge from a disposable synthetic profile. Each saved ZIP contained 601 messages; both passed payload checksum verification. The page rejected the incremental-folder combination in both directions. The test supplied an origin-private browser directory instead of automating the OS picker. The targeted Python regression passed 339 tests, the frontend export suite passed 21 tests, and Nuxt generated 45 routes. Automated checks also covered local attachments, privacy, encrypted archives, cancellation, and legacy JSON.

### WeClone CSV fixed layout and upstream import

WeClone requires one folder per chat and a flat image directory. The generic **By file type** and **Root documents** layouts put CSVs outside the documented import directory, so WeClone found no conversations there. **By conversation** kept the CSVs discoverable but nested images where WeClone's image lookup did not find them. The application now keeps WeClone CSV on the fixed folder layout, hides the generic directory selector for this format only, and rejects an explicit layout at the API boundary. Switching to another format restores that format selector's previous choice. A previously paused WeClone job with a custom layout remains visible and cancellable but cannot be resumed; create a new export. Previously completed ZIPs remain downloadable byte for byte.

The unmodified [WeClone 1.0.5 source](https://github.com/xming521/WeClone/tree/d3001cfe3928ceef87d2010300f57b544f5ed3a4) reproduced all three incompatible layouts using archives from the old exporter. After the fix, its real reader and local snapshot builder read **10 synthetic CSV rows across two private chats and one group**. They preserved the private partner remark, direction, multiline Chinese text and original large message ID; the image lookup found the one archived image with identical bytes and left the missing image unresolved. Separately, generated Nuxt in Edge **159.0.4402.55** retained a JSON layout selection, omitted it when queuing WeClone CSV, then downloaded a checksum-verified **601-row** ZIP. WeClone's own reader read those 601 CSV rows and built one local conversation snapshot from that browser download. This does not mean there were 601 training samples.

Verification: **684 Python, 91 frontend Node, and 1,472 Vitest tests** passed; Nuxt generated **45 routes**. Evidence is under `tmp/c2-weclone-v105-20261211/`: `before-receipt/interoperability.json`, `after-receipt/interoperability.json`, `edge/browser.json`, `edge/archive-check.json`, and `edge/reader/reader.json`. No training, inference, installed-app, or real-account run was performed.

This covers the two format options in C2. The task queue is described below; Word/PDF summaries and browsing improvements are separate roadmap work.

**December 12, Windows test race.** An earlier suite run (`tools-members.log`, 278 passed, one failed) hit a `PermissionError` reading the historical-layout job journal while its writer replaced it. The in-memory finish time preceded the last write. The [test helper](../tools/tests/test_chat_export_formats.py) now joins the dedicated queue before reading the journal. The test checks the persisted `done` receipt, downloads the old-layout ZIP byte for byte and verifies that the journal did not change. No product retries were added. Twenty repeats passed (`c2-legacy-joined.log`), followed by the full 280-test tools suite (`tools-final-joined.log`). Only the latter counts toward the [source checkpoint](engineering-roadmap.md#source-checkpoint--2026-12-12-utc).

## C2 managed ZIP task queue

On the chat export panel, choose **Add to background queue** with ZIP output selected. A destination picker is not required. Open **Export → Chat export jobs** to see jobs for the selected account, set the simultaneous job limit from **1 to 5**, pause, continue, cancel, or download a completed ZIP. The existing immediate ZIP, incremental folder, and full account archive flows remain separate.

- Queued or running work can be paused. Continuing starts the same export again from the latest available snapshot for the recorded account; it does not append to a partial ZIP. After an application restart, interrupted work waits for an explicit Continue action. An acknowledged cancellation does not turn into a resumable job after a crash.
- The account-owned journal and finished ZIP live in the managed export directory. The ZIP is published once, without overwriting an existing file. If the backend exits around publication, the recovered job is marked complete only if the archive matches that job and its contents pass checksum verification. Account deletion removes its managed queue and archives.
- Background jobs do not persist encryption keys, capture keys from a running process, fetch remote media, or start voice transcription. WEC1 and local transcription remain available where the existing immediate export supports them. Privacy-filtered ZIPs remain supported. The journal contains local job options, not message contents or encryption keys.

Verification used a disposable profile, the generated frontend, Edge, and two successive FastAPI processes. A task was queued and paused, another was cancelled, and the paused task was resumed after restart. Its browser download contained **601 synthetic messages** and passed archive integrity and job ID checks. Separate tests force process exits before and after publication, assert account isolation and application-lock enforcement, and unwind failed temporary or journal writes. The backend regression passed **372** tests and the focused frontend regression passed **38** tests. This verifies source behavior, not a packaged installer, a real WeChat account, or abrupt power loss.

The shutdown test in `tools/tests/test_chat_export_queue.py` holds an actual writer just before checksum publication. The queue rejects new work and waits for the accepted writer. After a restart, both the interrupted and queued jobs stay paused. Only the explicitly resumed job publishes a verified ZIP. See [Windows shutdown evidence](windows-installer-acceptance.md#shutdown-investigation) for the separate desktop process checks.

### C2 output migration and cold restart

The December 12 rerun moved the completed job in 4,215 ms. The 17,182-byte archive matched across the move and cold restart. Four entries and all 602 messages passed readback, including the last local ID. See `tmp/acceptance-20261212-0736/c2-move/{browser.json,archive-verified.json}`.

Source Electron created a background JSON ZIP containing **602 synthetic messages**, including a new revision. The test moves a **completed** job. The separate blocked-writer test above covers in-progress work.

- **Original window:** the renderer received an account event on a new subscription. The replacement backend reported the same ready archive. Both desktop notification streams and the toolbar reconnected after approval.
- **Cold restart:** without an output override, the desktop found the new directory, no pending target, the same snapshot generation and the same visible message ID.
- **Integrity:** the downloads before migration, after migration and after restart matched byte for byte. The verifier checked four file checksums, export ID, account, peer, local IDs 1–602 and the newest message ID and content. All three backends exited with code 0; the listener closed. The synthetic peer has no avatar (404).

The original move took 5,145 ms (`move-zip-1`). The two runs with the additional original-window and full ID checks took 4,123 and 3,731 ms (`move-resume-1`, `move-window-1`). The ZIP for that run was 17,177 bytes. Evidence: `tmp/g0-4-settings-20261212/move-window-1/{browser.json,archive-verified.json,desktop.log,chat.zip,after-reopen.png}`. With a generated UI and Playwright available, run from the repository root with a fresh output path:

```powershell
$pw = Join-Path $env:USERPROFILE '.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright'
.\.venv\Scripts\python.exe tools/serve_snapshot_chat_acceptance.py --move-output --revisions 1 --cold-mib 8 `
  --temp-parent tmp --output tmp/check-output-move --playwright $pw --electron desktop/node_modules/electron/dist/electron.exe
```

### C2 queue control journal failures

Pause, resume, and cancel now write the new job state to the journal before changing the live job or signalling its worker. Previously a failed resume reported an error but left the job eligible to start when another worker freed a slot. A failed pause or cancel could also stop a worker despite the error. The API reports that it could not access the job record without returning the original filesystem path; the underlying exception remains in the backend log.

Five fault-injection cases failed before the fix and passed after it. They cover failed resume through the local HTTP endpoint, delayed dispatch after a different worker finishes, explicit retry, and failed pause or cancel on both queued and running jobs. The full Python run passed 646 tests, including ZIP, browser staging, and native folder publication. The 47 focused frontend tests passed using the project's Vitest configuration. No installer was rebuilt for this fix.

### C2 queue settings recovery

New and resumed background jobs now validate the concurrency setting before recording any change that could make them run. If the setting becomes invalid while a job runs, that job can finish, but the dispatcher stops admitting work instead of substituting a default. A failed journal write for an unrelated job whose authorization expired is logged and does not prevent other valid jobs from starting.

If the task center reports that the setting is malformed, explicitly choose a new limit from **1 to 5**, then select **Save and resume scheduling**. This is a shared limit for all local accounts and may start jobs already queued. An unreadable file or unsafe path is an error instead of a repair prompt; the application does not replace an unreadable file. A rejected new job does not appear after repair, and a rejected resume leaves the original job paused.

The full Python suite passed **660** tests; the focused frontend suite passed **54**. Generated Nuxt contained **45** routes. Edge **159.0.4402.55** and the real local backend rejected a creation against malformed settings, saved the user-selected limit, listed zero admitted jobs on read-back, and accepted a subsequent **By file type** job. The browser downloaded the one completed ZIP; it contained **601** synthetic messages and all four checksummed members verified. The isolated backend shut down. Evidence: `tmp/c2-queue-settings-20261211/browser.json` and `archive-check.json` alongside the two screenshots and smoke scripts. No installed package or real WeChat account was used.

The [earlier C2 Windows candidate](windows-installer-acceptance.md#earlier-c2-layouts-candidate) repeated this acceptance with the extracted installer UI and its frozen backend, then downloaded and opened a **Root documents** HTML export offline. This tests packaged files, not installation, upgrade, uninstall, or the stock ZIP desktop program.

## C2 browser incremental task queue

In a supported Chromium browser, select **Incremental folder**, choose the folder to read its baseline, then add the export to the background queue. The backend retains the changed files and the preceding baseline digest. **Awaiting save** means the files are staged, not written to the user's directory. After reopening the browser or backend, use **Choose folder and save** in the task center to select the original directory or its parent.

The browser checks the selected baseline before applying the changes. It refuses an advanced or unrelated baseline and refuses to overwrite unowned paths. Same-origin tabs share a write lock; a job marker records new file creation before an interrupted write can leave an empty placeholder. Changed files are verified by SHA-256, stale files are removed only if recorded by the previous baseline, and the new baseline is written last and read back before confirming completion. A lost confirmation can be retried without downloading or rewriting files already saved. The queue reuses the existing hash-based media diff and does not resend unchanged media; the browser verifies unchanged managed files by existence and size, not by rehashing them. This does not coordinate writes from another browser profile or external process.

The staged transfer, stale receipt, interrupted-stage restart, cross-account checks, and a new SQLite message retaining an unchanged local image are covered by automated tests: **380** targeted Python regressions and **51** frontend tests passed. A separate Edge run used two FastAPI processes and the browser's origin-private filesystem in place of the OS folder picker: a staged 601-message export survived restart, the first confirmation was dropped, and the next confirmed without additional file transfers. A subsequent queued no-op wrote no files or baseline bytes, and the existing immediate update also preserved that baseline.

That origin-private browser run did not verify the OS picker, a packaged installer, or a real WeChat profile.

### C2 Edge directory picker and baseline errors

The export panel and task center distinguish an unavailable picker selection from a successful selection. [The browser's directory-picker contract](https://wicg.github.io/file-system-access/#api-showdirectorypicker) can report either cancellation or refused access as `AbortError`; the interface reports that neither resulted in a usable directory and does not guess which one happened. An aborted selection retains any earlier choice and does not save a queued task. Once the picker supplies a handle, an I/O or permission failure while reading the directory clears that failed choice and reports the read error. Only an absent baseline is treated as absent; a readable but malformed baseline remains invalid. The panel prevents changing the destination during creation and prevents starting an export before selection and baseline checking have finished.

**Native Windows picker:** Microsoft Edge **159.0.4402.55** ran with a fresh, isolated browser profile and the browser sandbox enabled. Cancelling the actual read/write folder dialog showed the new message, sent no job or commit request, and left the disposable directory unchanged. Evidence: `tmp/c2-real-edge-cancel-final-20261211/cancel.json` and `cancelled-native-picker.png` in the same directory. No directory permission was granted in that run.

**Write protocol:** A separate Edge regression used origin-private test handles, not the native dialog. The staged **601-message** job survived a backend and browser restart. A lost commit confirmation was recovered with **0** file downloads; a queued no-op wrote **0** files and the immediate no-op preserved the baseline. Evidence: `tmp/c2-edge-opfs-picker-regression-20261211-final/browser.json`. The frontend passed **91 Node** and **1,455 Vitest** tests; Nuxt generated **45** routes.

**Native Windows write and restart:** In a separate Edge run the user selected the disposable directory and granted access in the browser. Cancelling a subsequent change kept the selected directory and created no job. The initial runner matched both the directory and the summary label; the locator now targets the directory control. With the real picker, the queued job survived a browser and backend restart. The backend reported **done**, and independent reads verified **601 messages**, all **four** managed file hashes and sizes, the baseline SHA-256 and the unrelated file. No picker or site permission was replaced.

**Receipt correction:** The initial runner stalled reading the commit response body after the page had accepted the HTTP status without consuming the JSON. The queue now verifies the same `status: success` receipt as immediate saves. Empty, truncated, incomplete and negative HTTP 200 responses fail visibly. An explicit retry verifies the existing files and resubmits the receipt without rewriting them. The check now inspects the HTTP status, request digest and subsequent server state. The three focused frontend suites passed **80 tests**.

The subsequent run used the regenerated UI and the same physical directory. A new no-op task had no changed or stale files. The two jobs displayed **done**, and the baseline and four file timestamps matched the first write to the nanosecond. The first write and the post-fix no-op were separate runs, not one uninterrupted test of the final build. See `tmp/c2-edge-positive-20261212/cancel.json`, `tmp/c2-edge-positive-20261212-r2/{staged,first-write}.json` and `tmp/c2-edge-positive-20261212-r3/{browser.json,completed-native-folder.png}`. This is browser acceptance on synthetic data, not installer acceptance.

For a positive run, choose the exact directory printed by the runner at each of the four prompts, and confirm Edge access to that directory. The browser restarts between staging and saving. Run `--cancel-only` separately with another output directory to check cancellation.

```powershell
$playwright = Join-Path $env:USERPROFILE '.cache\codex-runtimes\codex-primary-runtime\dependencies\node\node_modules\playwright'
.\.venv\Scripts\python.exe tools/verify_browser_chat_folder_export.py `
  --edge 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe' --playwright $playwright `
  --temp-parent (Resolve-Path tmp) --output tmp/c2-edge-native-write-recheck
```

### C2 immediate browser save isolation

An immediate ZIP download now snapshots the job, file name and selected destination before its first asynchronous read. Its save attempt owns an abort signal. Changing accounts or destroying the page cancels that attempt and prevents its late callbacks from changing a newer task's progress or result. Enabling privacy mode stops an active unredacted save; leaving privacy mode does not replay it. An old server cancellation response also cannot reintroduce a job after the account or export panel changed.

ZIP and incremental writes use the same cancellable browser writer. Once the browser has started closing a native writable stream, the app cannot guarantee undoing that commit; it does not delete the destination or report success in the new account. [The file-system API commits stream changes at close](https://fs.spec.whatwg.org/#api-filesystemfilehandle-createwritable). An incremental retry still needs the original directory and baseline. A ZIP can be explicitly saved to a newly selected directory after failure; changing the selection does not retry the download automatically. Hiding the panel alone does not cancel a save already in progress.

**Browser acceptance:** the generated application in Edge used two verified synthetic accounts and real origin-private directory handles. The test held the actual, checksum-valid ZIP response from the first account, closed the panel, and switched accounts through the real sidebar selector. The browser cancelled the precise old download; the old directory still contained only its original note. The second account's saved ZIP matched its actual HTTP response by SHA-256. Both server archives held **601** messages and passed archive checksums; each included only its own account's distinguishing fixture message. The private-directory incremental regression also passed restart, lost confirmation, and zero-file no-op checks. These are not Windows native folder-picker or installed-app results.

Evidence: `tmp/c2-zip-save-account-switch-20261211-final/browser.json`, `new-account-saved.png`, and the two synthetic ZIPs in that directory; `tmp/c2-zip-save-incremental-regression-20261211/browser.json`; and `tmp/c2-zip-save-frontend-20261211-final.log`. The frontend passed **91 Node** and **1,462 Vitest** tests; Nuxt generated **45** routes.

```powershell
$playwright = Join-Path $env:USERPROFILE '.cache\codex-runtimes\codex-primary-runtime\dependencies\node\node_modules\playwright'
.\.venv\Scripts\python.exe tools/verify_browser_chat_zip_save.py `
  --edge 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe' --playwright $playwright `
  --temp-parent (Resolve-Path tmp) --output tmp/c2-zip-save-account-switch-recheck
```

### C2 immediate incremental save acknowledgement

The immediately saved browser export now distinguishes local write completion from server acknowledgement. Once the browser has read back the written baseline and verified the changed files under its directory lock, it retains the manifest for that task in the open session. If the acknowledgement fails or is invalid, the user sees that the directory was verified but the save was not confirmed. An explicit retry rechecks the same directory and resends only the existing commit request. It neither asks for the staged manifest again nor re-downloads or rewrites files. A missing directory, changed baseline, damaged changed file, or pending marker blocks the retry; it never starts a new write from an older baseline.

In isolated Edge **159.0.4402.55**, two actual FastAPI exports wrote **601** synthetic messages each into browser origin-private test directories. In the first case, FastAPI confirmed the original request and removed its stage, but the browser did not receive the reply. In the second case, the first request never reached FastAPI, so the stage was still readable. In both cases the manual retry made one commit request, did not download staged files, and kept all managed file digests and modification times unchanged. The immediate bodyless commit contract and the background account/digest contract are unchanged. The focused backend suite passed **8** tests, and the frontend passed **91 Node** and **1,470 Vitest** tests. Nuxt generated **45** routes.

Evidence: `tmp/c2-immediate-confirm-20261211/browser.json` and the two screenshots beside it. This verifies same-session retry on the real backend; it does not persist immediate jobs across a page reload or verify a native Windows directory or installed build.

The [refreshed Windows candidate](windows-installer-acceptance.md#refreshed-windows-candidate) also passed both acknowledgement cases using its extracted UI and frozen backend.

```powershell
$playwright = Join-Path $env:USERPROFILE '.cache\codex-runtimes\codex-primary-runtime\dependencies\node\node_modules\playwright'
.\.venv\Scripts\python.exe tools/verify_browser_chat_folder_export.py --immediate-confirmation `
  --edge 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe' --playwright $playwright `
  --temp-parent (Resolve-Path tmp) --output tmp/c2-immediate-confirm-recheck
```

### C2 browser save status and progress ownership

**December 12, 2026.** A finished backend job does not mean the browser wrote the file. The [export panel](../frontend/components/chat/ChatExportDialog.vue) now labels the percentage as file generation progress. The badge distinguishes a ready file, a save in progress, a failed write, an unconfirmed save and completion. The browser result shows the selected destination once and omits the server's absolute ZIP path. A write failure offers a write retry. A lost receipt offers verification and confirmation only.

The [immediate exporter](../frontend/composables/chat/useChatExport.js) keeps the last save result when the panel reopens or a new request fails. It validates the account, foreground job, output mode and privacy choice before accepting a new task. A progress update must match that job. Closing the panel detaches the progress reader without cancelling an in-flight browser write. Reopening subscribes to the existing task. A stale cancellation response cannot reverse a terminal event. Invalid events and stream failures now surface in the panel instead of silently switching to HTTP polling. Clients without EventSource read progress serially, cancel outstanding reads on teardown and stop on a failed read. [Creation and status requests](../frontend/composables/useApi.js) disable implicit retries.

| Generated UI in headless Edge 159.0.4402.55 | Evidence under `tmp/acceptance-20261212-0736/` |
| --- | --- |
| [ZIP](../tools/verify_browser_chat_zip_save.cjs): two accounts with 601 messages each. A held download displayed saving, not success. Switching accounts cancelled only that download. Its directory kept the original note. The second account's file matched its HTTP response. An existing directory named like the ZIP caused an actual write failure. It remained a directory. Explicitly saving to a different directory recovered the identical ZIP. | `c2-zip-save-final/browser.json`, both ZIPs and four screenshots |
| [Incremental](../tools/verify_browser_chat_immediate_confirmation.cjs): each of two 601-message jobs showed an unconfirmed save. The first acknowledgement was lost after commit; the second request never reached the backend. Both manual retries sent just one bodyless commit and preserved the baseline and four file hashes and timestamps. | `c2-receipt-save-final/browser.json` and four screenshots |

The tests used real browser origin-private storage, not Windows picker permissions. The earlier `c2-zip-progress` runner exited with code 1 after printing both checksum results. It is excluded. The [focused status and ownership tests](../frontend/tests/chat-export-model-options.test.js) and [transport checks](../frontend/tests/chat-export-jobs.test.js) are part of the [full suite](engineering-roadmap.md#source-checkpoint--2026-12-12-utc), not additional passes. The pre-fix failures and final 100-test focused run are in `c2-ui-red.log`, `c2-status-red.log`, `c2-progress-red.log`, `c2-late-red.log` and `c2-late-green.log`.

## C2 desktop incremental task queue

In the desktop app, select **Incremental folder**, choose a local directory, and select **Add to background queue**. The task updates the selected archive or its managed child directory. An existing archive keeps its layout unless a different one is explicitly requested, which requires a new directory. It writes to disk without a second browser pick or ZIP download. The global export panel shows completion and the saved directory while the original directory is still available. Resetting an existing baseline remains an immediate action and does not change its layout.

Immediate and background updates bind the selected directory's filesystem identity and the original baseline bytes before leaving the request. Both use the same cross-process directory lock and check the baseline again before writing. Work on different folders can proceed concurrently. Two stale tasks for the same baseline do not silently overwrite one another. The writer verifies changed staged files by SHA-256, checks ownership before removing or replacing files, and publishes the new baseline last. A no-op leaves existing baseline bytes and file timestamps unchanged.

On restart, pre-commit jobs may be continued explicitly. An interrupted commit is marked complete only if its original directory, expected baseline, changed file receipts, and stale-file removals can be verified; otherwise it reports an error and does not replay writes. A hard termination can leave a partial set of external files or an unconfirmed temporary file. The queue does not clean up unproven external artifacts, and external tools that ignore the directory lock are not coordinated.

Source Electron **45.2.1** used the real main process, preload and directory-picker IPC, with the OS dialog itself returning a disposable fixture directory. The isolated job saved **601** synthetic messages; all **4** managed files passed SHA-256 verification. The job remained complete after reopening the same desktop profile; a second identical job wrote **0** files and retained the baseline timestamp and adjacent unowned notes. Both closes released the backend port. The targeted regressions passed **406** Python and **54** frontend tests, including competing workers, a replaced directory, and forced process exits before, during, and after publication.

### C2 native Windows folder picker and moved exports

The directory picker now opens as a modal owned by the main desktop window. Explicit cancellation leaves the selection alone. Native failures and invalid replies are errors rather than cancellations; the import page clears an old preview if its attempt to choose a replacement fails. The existing desktop IPC checks still reject another window or an operation invalidated by an app lock.

Native folder jobs keep their completed history if the archive directory is moved or replaced. The task center now shows that the original directory is unavailable, without advertising its old path or trying to rewrite it. A completed browser folder job is not flagged: the backend cannot recheck a folder the browser wrote.

Source Electron **45.2.1** selected a disposable directory in the actual Windows folder dialog. The queued export saved **601** synthetic messages; all **4** managed files matched the baseline's SHA-256 checksums. After the fixture moved the archive, refreshing the task center showed it was unavailable but still complete. The moved baseline and adjacent unowned file were unchanged, and the backend port closed after the run. No OS picker replacement was used. This run passed **24** Python, **18** desktop, and **53** frontend regression tests, plus the ordinary Edge snapshot flow. Nuxt generated **45** static routes.

```powershell
$playwright = Join-Path $env:USERPROFILE '.cache\codex-runtimes\codex-primary-runtime\dependencies\node\node_modules\playwright'
.\.venv\Scripts\python.exe tools/serve_snapshot_chat_acceptance.py --folder-export --cold-mib 1 --revisions 1 `
  --temp-parent (Resolve-Path tmp) --output tmp/c2-native-picker-recheck --playwright $playwright `
  --electron desktop/node_modules/electron/dist/electron.exe
```

Use a new output directory, then select the exact fixture path printed by the runner. The artifacts are `browser.json`, `folder-available.png`, and `folder-unavailable.png`.

### C2 chat export directory layouts

The export screen in the locally installed WeFlow 1.0.0 reference (`resources/app.asar`, `dist/assets/ExportPage-CH9yjoDs.js`) defines three layouts:

| Layout | Chat documents | Media |
| --- | --- | --- |
| A — By file type | In a dedicated chat-text directory | In sibling directories by media type |
| B — Root documents, media by conversation | At the archive root | By media type, then by conversation |
| C — By conversation | Inside each conversation directory | Inside the same conversation directory |

Choose a layout in the chat export panel before starting or queuing a ZIP or incremental folder export. A puts documents under `texts/` and message attachments under sibling type directories such as `images/`. B puts `chat-…` documents in the root and attachments under `media/<type>/<conversation>/`. C stores the documents and attachments under `conversations/<conversation>/`. Shared interface assets and avatars retain their shared paths; HTML pagination and conversation metadata stay in the conversation's support directory. The packaged reference worker is not used as a path oracle because it does not implement every distinction advertised by its UI.

If the layout is left unspecified, an existing incremental archive inherits its recorded layout. Old archives and older job records without a layout continue using `conversations/` with shared `media/`. A different layout requires a new directory; a reset does not reorganize an existing archive. The layout is bound to the job journal and to the incremental baseline so reopening a paused job does not change its output. Per-conversation media is not borrowed across B/C conversations, and an incremental update preserves unchanged file bytes and timestamps.

The layout regression uses synthetic SQLite and a shared PNG in two conversations. It covers paused ZIP jobs resumed by a new manager, browser deltas reopened from disk with the original layout, native HTML paths and pagination, a same-layout no-op and append, rejection of a mismatched layout, and unchanged image timestamps. The full Python suite passed **655** tests. The focused frontend suite passed **52** tests, including the selector, request serialization, browser write and stale-path validation. Offline Edge **159.0.4402.55** opened all three native exports, navigated between conversations with `#` and `%` in a name, loaded earlier pages, and decoded the original image. The receipt is `tmp/c2-layout-browser-20261211/browser.json`.

The browser folder writes were tested through the browser filesystem interface with test directory handles, not a new manual OS-picker run. No installer was rebuilt and no real WeChat data was used. [WeClone CSV uses a fixed layout](#weclone-csv-fixed-layout-and-upstream-import), not one of these three generic layouts.

## C2 local chat minutes

Open **Chat minutes** from the conversation toolbar to summarize the latest 80 available messages. For a narrower scope, use the minutes action on loaded results from the current conversation's keyword-mode search. A supported message type can be selected with no keyword. The backend replays the conversation, sender, message-type, and date filters, and rejects selected hits that are no longer present. The source is the local decrypted snapshot, not attachments or a live remote stream.

Choose a saved OpenAI Chat Completions-compatible text profile explicitly. The app only connects to a literal loopback address (`127.0.0.1` or `[::1]`), does not use environment proxies, rejects redirects, and never substitutes the default or a cloud profile. This applies to xwechat's own request; an independently configured local model daemon must also use a local model if inference itself must stay offline. Minutes reuse the summary template and reject invalid source IDs, truncated replies, and stale application-lock operations before saving.

The desktop app saves editable Word and selectable-text PDF files under the account's managed `exports/<account>/minutes/` directory. A dedicated action opens the exact saved file. Browser users can download Word or print/save the escaped local preview as PDF through the browser. Closing during desktop PDF rendering cancels the matching pending operation; a document that already crossed the save boundary is not deleted. Privacy mode disables the minutes actions.

Source Electron **45.2.1** generated both formats from synthetic chat data through a scripted loopback service, verified the two requested OS-open paths with a fixture handler, and cancelled a separate real PDF render before any file was published. Inputs across the three operations each contained exactly 80 unique source messages. The generated PDF rendered in PDFium, and the DOCX was visually checked after a read-only [Word fixed-format export](https://learn.microsoft.com/en-us/office/vba/api/word.document.exportasfixedformat). Chinese text, headings and source labels were read back in both. The targeted regressions passed **428** Python, **71** frontend, and **234** desktop tests. These tests do not establish real model inference quality, packaged installer behavior, a real WeChat profile, or the OS file-association path.

### C2 dense recent messages on an 8,192-token model

The previous final merge reused the raw classification examples and always reserved 3,072 output tokens. With structured output, even a single valid combined fragment could exceed the remaining input budget. The merger now uses the previously classified sections and reserves only as much of the output target as the measured request allows, never less than the fragment reservation. Oversized requests that cannot be reduced, invalid citations, and truncated replies still fail before publication. Fragments now list assignments before decisions, matching the final schema.

A source check with local Qwen2.5-7B Q4_K_M reproduced the refusal on 80 synthetic rows. The first fix saved a document but missed one assignment. After the fragment change the same sample contained all 10 assignments with owners and deadlines and all three decisions, each with the expected source among its citations. DOCX and a two-page Electron PDF rendered from the same response matched all 20 points and source labels on readback. This is a regression sample, not a general accuracy score. Focused checks: 52 Python, 20 frontend and 7 desktop tests passed. The user subsequently confirmed the [source retest](#c2-source-walkthrough). The [installed R2 check](#c2-installed-qa-acceptance) verified Sample A separately.

### C2 JSON request integrity

The short local-model recheck logged the minutes request twice, including the synthetic conversation and search selection. The shared path-repair route parsed every JSON request and rewrote backslashes even after a successful parse. Only two of its 17 registered routers actually declare a database storage path. The other 15 now use standard FastAPI request handling. All 17 OpenAPI documents remained identical, including the loopback requirement for minutes. Three previously failing checks passed: escaped Unicode found the original indexed row, invalid escapes returned 422 before inference and the path logger no longer received search text. The two separately generated documents also produced no path-logger entries. This check is specific to these requests, not a claim about every log.

### C2 duplicate decisions and actions

A short run on the 1.5B CPU model produced valid files but failed content review. The Word decision repeated the action verbatim, leaving the actual decision only in the overview. The independently generated PDF was correct. See `tmp/c2-minutes-real-model-20261211/run-short-final-privacy-03/evidence/document-check.json`.

The prompt now asks separately what was decided and who must do what next, including when both facts occur in one message. If a conclusion and action have the same text and a shared source, the backend reports a model error (HTTP 502) before writing either requested format. The comparison ignores surrounding whitespace and trailing full stops, exclamation marks and semicolons. It does not discard entries, fill gaps from the overview or retry. Both format regressions failed before the change; all 38 focused minutes tests then passed.

The 1.5B CPU retest used a single mixed message and one call per file. The 1.5B Vulkan retest used the two-row, 18,368-character selection and 13 calls per file. Both Word and PDF passed the content and source checks. Neither run logged a request through the path-repair logger. See `run-short-split-04/` and `run-long-split-vulkan-05/` under `tmp/c2-minutes-real-model-20261211/`, each with `evidence/document-check.json` and `runtime.json`.

The 7B Vulkan recheck ran the same long and short selections on one local server, using separate source Electron profiles. The long selection took 13 calls per file (at most 1,757 tokens in and out combined per call); the short one took one. Both runs verified the two files, source IDs and model receipts, closed the backend with code 0 and produced no path-repair log entries. The server's output token counts matched the application's usage for all 28 calls. See `run-pair-7b-11/{long,short}/evidence/` and `run-pair-7b-11/runtime.json`. Earlier interrupted runs are not passes: in particular, both files in `run-long-split-7b-09/` passed a separate readback, but its backend exited with code 1.

All four PDFs from those runs rendered as one legible, unclipped page each (`evidence/visual/electron-1.png`). All four Word files passed structured readback. The earlier [rendering and timing comparison](#c2-long-minutes-with-source-passage-selection) used the previous prompt.

**Separate classification check, not a document export:** each model answered eight synthetic inputs using the earlier prompt and schema. The cases covered a mixed message at two timestamps, separate rows, the reverse order, a task alone, a decision alone, background only and an unresolved question. Both scored **6/8** on the expected decisions, assignments and source IDs. Both invented an action for the unresolved question. The 1.5B model also treated a confirmed decision as a task. The 7B model repeated the same task as a decision in the reverse-order case; the application's same-source duplicate check caught it on readback. Valid source IDs alone do not establish that an assignment exists. Compare drafts with the cited messages.

Two alternative prompts scored 4/8 and 1/8 on the same 1.5B inputs, so neither was selected in that round. The first avoided inventing a task but missed the standalone decision and standalone task. Evidence: `tmp/c2-minutes-real-model-20261211/{run-claims-10,run-claims-large-1}/` contains the raw responses, `classification-12.json` for that earlier prompt and the runtime receipts. Both listeners closed. These 32 calls are separate from the eight exported documents.

### C2 minutes citation and file receipt checks

Minutes now number the rows in their own selection. Two keyword results with different anchors but the same server message ID no longer share a citation. An isolated SQLite regression replayed the real keyword search, verified two distinct source labels in the loopback request, and read back citations for row 1 and row 2 in both the Word file and the document passed to the PDF renderer. Shared message identities outside Minutes are unchanged.

The frontend confirms output only when the browser response and, for desktop PDF, the save receipt name the exact artifact ID and format. A different filename with the right extension is not a saved-file confirmation. The user-facing Word download name is unchanged.

The focused regression passed **23 Python, 15 frontend, and 7 desktop tests**; Nuxt generated **45** routes. A source Electron rerun used a scripted loopback service with a disposable synthetic profile. It generated and read back one Word and one PDF file, verified that Open targeted each managed artifact with a fixture handler, and cancelled a third render before publication. Both single-page documents were visually checked. No real model inference, real account, OS file association, or installed build was tested.

### C2 minutes from type-only results

The chat search already accepted an empty keyword with an explicit message type, but Minutes hid the action and its API independently rejected the empty string. The action now accepts the first 80 unique loaded anchors for the current conversation's keyword mode, including when its only search term is a supported message type. The dialog distinguishes type-filtered results from keyword results. Global, semantic and stale results remain ineligible. The backend replays the selected sender and time bounds, rejects a blank search without a type, and fails before model invocation if a filter change excludes a chosen hit. It never expands the request to recent messages or substitutes a model.

Source Electron used the real search sidebar, generated from a single returned system-message hit and saved both Word and PDF. The explicitly selected scripted loopback endpoint received exactly one fixture row on each of its two requests; the ordinary messages never reached it. Both generated files were read back with the correct filtered scope and citation. Focused backend regression: **43 tests passed**. Frontend regression: **91 Node and 1,441 Vitest tests passed**; Nuxt generated 45 routes.

```powershell
.\.venv\Scripts\python.exe tools/serve_snapshot_chat_acceptance.py --minutes-search --cold-mib 8 --revisions 1 `
  --temp-parent (Resolve-Path tmp) --output tmp/c2-type-minutes-recheck --playwright $playwright `
  --electron desktop/node_modules/electron/dist/electron.exe
```

Evidence: `tmp/c2-type-minutes-electron-check/browser.json` and `document-check.json` in the same directory. This run verified search, transport, and documents with a scripted model response, not real inference, an installed build, or OS file association.

### C2 minutes with real local inference

The first actual local inference preserved the confirmed decision in the overview but omitted the decision section in both saved files. The decision therefore had no source label of its own. The minutes-specific prompt now names the four output fields, requires explicit decisions to remain in the cited conclusions even when mentioned in the overview, and tells the model to use empty arrays for sections without evidence. The minutes schema also requires those arrays to be present: a missing field is an explicit model-output error, not an empty section. The same output instructions apply when merging batches. The shared AI summary schema and loopback-only transport are unchanged.

Source Electron **45.2.1** ran the same one-row type-only selection before and after the fix using [Qwen2.5-1.5B-Instruct Q4_K_M](https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF/tree/91cad51170dc346986eccefdc2dd33a9da36ead9) on [llama.cpp b12977 Windows CPU](https://github.com/ggml-org/llama.cpp/releases/expanded_assets/b12977). The downloaded model and runtime matched the published SHA-256 digests. The process used offline mode and a fresh literal `127.0.0.1` endpoint. The acceptance profile explicitly enabled the runtime's JSON Schema response format. No scripted model response, proxy, fallback model, or retry was used in the inference run.

After the fix the real model returned **99 generated tokens per document**, matching both the runtime logs and the app's two successful first-attempt usage records. The Word and PDF files each put the chosen plan in **Confirmed decisions** and the named owner's Friday checklist in **To-do**, each with the original `第 1 条` source. Both single pages were read back and visually checked (Electron PDF rendered with Poppler; the DOCX was opened read-only in Word for a fixed-format proof). The two fixture ports were closed after the run. The Python suite passed **685 tests**, including rejection of a missing conclusions array without publishing a file; the existing scripted Electron acceptance also passed again after the change.

Evidence under `tmp/c2-minutes-real-model-20261211/`: `run-first/evidence/document-check.json` preserves the failed decision check; `run-structured-fields/runtime.json` and `run-structured-fields/evidence/` contain the successful runtime, browser, source attribution, original documents and rendered proofs. The isolated driver `run-fixture.py` takes a new `run-*` directory name. To reuse the repository's acceptance script with another running local server, append `--minutes-model-url http://127.0.0.1:PORT/v1 --minutes-model MODEL` to the source Electron command above, substituting the server's actual port and model alias. Its optional real-model mode checks this fixture's facts in both documents; a failed check keeps the files and text for inspection.

This proves genuine inference and reported facts for one model, one synthetic message, and one source build. The long synthetic run below has a separate result. Ambiguous real conversations, Windows installation, OS file association, and live WeChat auto-reply remain untested.

### C2 long minutes: initial failures

This section records the original failures. See [source passage selection](#c2-long-minutes-with-source-passage-selection) for the rerun.

Minutes now budget the serialized messages, structured output and generation against the selected profile's window. When a single request does not fit, they split source text without dropping characters or changing its original row citation. Intermediate requests use a smaller output reservation and merge only groups that fit; the final summary has its own budget. A window that cannot fit a source fragment or reduce a group fails explicitly. The existing 120-second deadline, loopback-only constraint and source validation remain in force. Usage records share a trace per export but retain a separate operation ID per model invocation.

The long source Electron fixture selected two synthetic type-only search hits (9,182 and 9,186 characters) and explicitly selected the same Qwen2.5-1.5B Q4_K_M model with an 8,192-token window. The full-window attempt before the fix received an invalid source ID and saved no files; its actual 7,379 prompt tokens plus the 3,072 reserved for output exceeded the profile budget. The bounded CPU run reached 120 seconds without saving either file. An initial Vulkan run exposed an intermediate merge that could not fit with the final output reservation. After giving intermediate merges their own budget, the [Windows Vulkan runtime](https://github.com/ggml-org/llama.cpp/releases/expanded_assets/b12977) offloaded all 29 layers to the Radeon RX 6750 GRE and produced both formats. All 52 structured model calls stopped normally on the first attempt (26 per export, at most 1,983 actual input plus output tokens per call); the per-call output counts matched the runtime. Both files preserved the selected scope and cited the decision on row 1, but omitted row 2's named Friday action, so **long content and citation acceptance failed**.

An isolated fragment trace reproduced misclassified decisions and invented tasks even before merging. Forcing all fragment output into the document would preserve those errors as well as valid evidence; the product does not do so. All **688 Python tests** passed, including full source reconstruction across windows, retained row IDs, separate export and invocation diagnostics, single-fragment finalization, and explicit failure when a merge cannot fit. These runs do not demonstrate completeness or semantic accuracy for long real chats. No account data or installed build was used.

The separately selected [Qwen2.5-7B-Instruct Q4_K_M](https://huggingface.co/Qwen/Qwen2.5-7B-Instruct-GGUF) also ran on Vulkan with the same two inputs, window, deadline and acceptance checks. Both shards matched the published SHA-256 digests. Both files cited the Friday action on row 2, but placed the confirmed plan under **Topics** and treated background as a decision instead. All 50 structured calls stopped normally on the first attempt (25 per export, at most 1,385 actual input plus output tokens per call, with output counts matching the runtime). The model listener was closed and **long content and citation acceptance still failed**. See `tmp/c2-minutes-real-model-20261211/run-long-7b-vulkan/`. No default profile or model was changed.

Evidence: `tmp/c2-minutes-real-model-20261211/` contains `run-long-reproduce`, `run-long-fragments`, `run-long-vulkan`, `run-long-vulkan-traced` and the synthetic-only `run-long-fragment-trace/fragment-trace.jsonl`. The final Vulkan directory includes `runtime.json`, `evidence/document-check.json` and both artifacts. `run-short-window-regression/` records the passing repeat of the one-row Word and PDF run on the updated source, with one real call per format and both facts correctly cited. To repeat long acceptance, use the earlier source Electron command with `--minutes-long --minutes-model-url http://127.0.0.1:PORT/v1 --minutes-model MODEL`, an actual loopback server configured for 8,192 tokens, and a fresh output directory. It fails if either artifact loses either fact or its original source.

### C2 long minutes with source passage selection

Repeatedly summarizing background text changed which facts survived. If the complete selection does not fit, the backend now splits only oversized messages at paragraph boundaries or within the request budget. The local model labels each passage as reference, discussion, decision or action. It cannot supply replacement text, senders or citations. The backend retains original text and row IDs, reports how many reference passages it excluded, and rejects an all-reference selection. It uses one final summary if possible and the bounded merge otherwise. Short selections still use one request. Lock and cancellation checks apply between calls; the whole export still has 120 seconds.

The same two synthetic rows (18,368 characters total) passed the source Electron type-only search and both exports. Each file had exactly one confirmed plan attributed to row 1 and one Friday checklist action assigned to Lin Zhou attributed to row 2. The check rejects extra items, uncited text and incorrect or combined citations. Each export used 12 classifications (10 reference passages) and one summary, with an 8,192-token context and no retries.

| Qwen2.5 Instruct Q4_K_M / llama.cpp b12977 | Word | PDF | Max. input + output tokens per call |
| --- | ---: | ---: | ---: |
| 1.5B / Vulkan | 13.31 s | 2.73 s | 1,754 |
| 7B / Vulkan | 35.06 s | 9.44 s | 1,757 |
| 1.5B / CPU | 35.80 s | 9.63 s | 1,754 |

Times span the first through last model call per trace, not user-visible export latency. PDF ran second on the same server. The short 1.5B CPU check passed with one call per format. All four listeners closed. See `tmp/c2-minutes-real-model-20261211/run-long-passage-{gpu,7b,cpu}-final/` and `run-short-passage-final/` for runtime and document receipts. The preceding `run-extractive-{v2,7b-v2,cpu-v2}/evidence/visual/` checks rendered the Word files with Microsoft Word and inspected both formats at page size: all six pages were legible and unclipped.

The 34 focused tests include exact text reconstruction, wrong source IDs, extra selector fields, all-reference input, oversized windows and locking mid-selection. This fixture does not establish selection accuracy for arbitrary conversations or acceptance on an installed build. A model can still misclassify evidence.

## C2 browsing improvements

The [popout resize fix](phase-b-handoff.md#source-electron-dual-window-acceptance) also covers virtualized history. On a wider pane, the old height estimate could move the list away from the bottom a second time. In Edge, 200 loaded rows kept the newest ID (610) in view across five sizes, within one pixel of the end. When reading older messages, reducing the height kept ID 589 as the top visible row instead of jumping to the end. Search then located the unmounted ID 520. There were no page errors; only missing fixture avatars returned 404. See `tmp/g0-4-settings-20261212/edge-reflow-4/{resizing.json,edge.json,responses.json}`.

- **Sessions:** the sidebar windows the existing loaded list rather than mounting all rows. All, Unread, Groups, Direct Chats, and Pinned filters combine with local search and do not change the open conversation. The existing session context menu and actions remain available by right-click or keyboard. The server still returns up to 400 sessions per request; this change does not add pagination to that contract.
- **Messages:** long histories mount a measured window of rows in the existing scroll container. The window maintains the visible anchor when older messages are inserted or rows resize. Search, source links, and quotes can mount a target outside the current window before checking whether it is visible. Active playback, focused controls, expanded disclosures, and native text selections keep their rows mounted.
- **Moments:** keywords and optional inclusive local-calendar date bounds reach the server. The server filters the stored timeline data before pagination and uses the post timestamp, not a comment timestamp. A filtered refresh keeps the loaded range and does not append a page from a different snapshot to the current results. The filters keep the selected author; switching accounts clears the prior results and filters.

Isolated Edge acceptance loaded 400 sessions with 15 rows mounted initially and reached session 400. With 200 chat messages loaded across four real pages, the viewport at the newest end mounted 12 rows. An initially unmounted keyword result entered the actual chat viewport; opening type-only search also preserved the required empty query without a 422 response. Moments showed exactly the three matching posts on the selected day, including both day boundaries, and clearing the filters restored the unfiltered posts. Separate regressions cover retained scroll position across a cached page return, selected text and voice rows, and cross-snapshot pagination. Verification passed **431** targeted Python tests, **1,393** Vitest tests, and **89** Node tests. It used synthetic data, not an installed app or real account.

## C2 annual-report GPU assessment

**Keep the Windows default and the existing process-level opt-in.** The default was introduced to mitigate GPU-process crashes (commits `60eb13b` and `86607e0`). `ELECTRON_ENABLE_GPU=1` skips xwechat's acceleration-disable path in a fresh process; it does not force a particular WebGL backend. The local inference device settings are unrelated.

The controlled Windows comparison used source Electron **45.2.1**, Chromium **156.0.8078.75**, and an AMD Radeon RX 6750 GRE 10GB (driver **32.0.21045.11001**). Each mode started a fresh process and isolated profile. Both generated and indexed the same 2025 workload (601 synthetic messages across 350 active days, matching daily-count hash), opened the Calendar Room in a focused 1280×800 CSS viewport at 150% scale, and used the same 1920×1080 WebGL canvas with normal motion. The probe read [Electron GPU feature status](https://www.electronjs.org/docs/latest/api/app#appgetgpufeaturestatus) after a GPU update and queried the renderer from the scene's actual WebGL 2 context.

| Windows source mode | Actual WebGL renderer | Drawing frames in 8 s | p50 / p95 / p99 draw interval | Intervals above 33.34 ms |
| --- | --- | ---: | ---: | ---: |
| Default | ANGLE/D3D11, Microsoft Basic Render Driver (software) | 159 | 52.8 / 53.1 / 53.3 ms | 158 |
| `ELECTRON_ENABLE_GPU=1` | ANGLE/D3D11, AMD Radeon RX 6750 GRE (hardware) | 1,361 | 5.9 / 6.0 / 6.0 ms | 0 |

These are animation-frame intervals for callbacks in which the scene drew, not GPU execution time or displayed FPS. Each sample followed a two-second warm-up. A reversed-order repeat confirmed the renderer identities and the same p95 values. No spontaneous WebGL context loss or GPU/renderer process exit was observed. Each mode also saved a real **1920×1080** PNG using the annual report's desktop capture action, with the calendar, Chinese text, and message count visible in both. The fixture recorded the Explorer-reveal request instead of opening Explorer; it did not stub capture or file saving.

To reproduce from the repository root, pass the local Playwright package directory in `$playwright` and use a fresh output path:

```powershell
npm --prefix frontend run generate
foreach ($mode in 'default', 'enabled') {
  .\.venv\Scripts\python.exe tools/serve_snapshot_chat_acceptance.py --wrapped-gpu $mode --cold-mib 8 --revisions 1 `
    --temp-parent (Resolve-Path tmp) --output "tmp/c2-wrapped-gpu-$mode-recheck" --playwright $playwright `
    --electron desktop/node_modules/electron/dist/electron.exe
  if ($LASTEXITCODE -ne 0) { break }
}
```

Evidence: `tmp/c2-wrapped-gpu-default-20261211-r5/` and `tmp/c2-wrapped-gpu-enabled-20261211-r5/` contain `browser.json`, `frame-sample.json`, and `exported-calendar.png`; the reverse-order receipts use the `-r4` suffix. The shared fixture's existing conversation-details mode also passed a source Electron rerun with two published revisions, and the Python regression passed **670 tests**.

The source result supports keeping the explicit opt-in for this environment, not changing the default for bundled builds. Before exposing a setting, verify a clean Windows installation, app startup and lock/unlock with acceleration enabled, and stability on other GPUs and drivers. Only one report scene and this host were measured.
