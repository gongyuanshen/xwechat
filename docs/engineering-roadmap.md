# `xwechat` Engineering Transformation and Feature Roadmap

> **Document Scope:** Executable engineering transformation and phased feature roadmap for `xwechat` (Native-Hook Edition, Windows 10/11 x64, Python 3.11 FastAPI + Nuxt 4 / Vue 3 + Electron 45).
>
> **Reference Baseline:** Compiled from a read-only feature audit of reference projects `WeFlow` / `WeCue 1.0.0` (upstream commit `a7656bf2`), combined with the `xwechat` working-tree code inventory and the [`docs/native-hook-send-design.md`](native-hook-send-design.md) architecture specification.

## Delivery status

**19/19 feature tasks implemented and accepted for development.** The operator accepted the 13 Phase A–C tasks and confirmed [D1–D6 together in isolated QA](phase-d-handoff.md#combined-development-acceptance) on 2026-12-14. C3 records exclusions, not a twentieth task. The separate [G0 checklist](g0-acceptance.md) is **complete (4/4)**. G0-1 closed by operator sign-off, G0-2 and G0-3 cover the tested source scenarios, and G0-4 covers the previous Windows candidate.

This is a working-tree report, not a release. The [G0 development record](g0-acceptance.md) covers **2,779 automated tests**, two local models and the [G0 Windows candidate](windows-installer-acceptance.md#g0-windows-candidate). The [Phase B candidate check](#phase-b-candidate-check) is historical. The original design below describes scope, not acceptance.

### Phase A–C development acceptance passed — 13

| Task | Implemented behavior | Acceptance boundary |
| --- | --- | --- |
| A1 | Private replies can quote plain text. Group chats support member mentions. Draft text, quotes and mentions stay with the account and chat. Removed obsolete UIA instructions. | The operator verified a private quote, a group mention and draft retention across two live accounts. |
| A2 | Seven receipt states, manual review of uncertain outcomes and post-send refresh. An unknown outcome never triggers automatic resend. | [The live retest](g0-acceptance.md#live-retest-after-restart) confirmed a quote without manual intervention and stopped a five-segment reply after its first segment. |
| A3 | Friend approval confirmation accepts optional remarks and labels and validates the selected account. | One incoming request was accepted. The operator confirmed the friendship. |
| A4 | Group member counts, role badges, paged search, mention shortcuts and a sender filter that can be cleared. | The operator passed [all four source checks](phase-b-handoff.md#b3-a4-and-a5-source-walkthrough). [Edge](phase-b-handoff.md#b3-a4-and-a5-isolated-checks) also verified 30-day counts against B3 without sending. |
| A5 | All six chat refinements: emoji picker, per-account blur exceptions, message inspector, image copy and media save, collapsible sign-up threads and quote layout selection. | The operator passed [all six source checks](phase-b-handoff.md#b3-a4-and-a5-source-walkthrough), including the message inspector, and confirmed the settings navigation fix. |
| B1 | Account-specific notification filters, hidden legacy lists with explicit import, five popup positions and click routing. | [Windows development checks passed](phase-b-handoff.md#b1-b2-and-b6-windows-acceptance). Windows history showed generic text. A stale activation did not open a chat. |
| B2 | Tray mute and Settings, all close choices, silent startup, shortcuts, Ctrl+K and chat popouts. | [Windows development checks passed](phase-b-handoff.md#b1-b2-and-b6-windows-acceptance). Group and private windows retained both drafts through A → B → A. |
| B3 | Two-stage statistics, shared groups, cancellation, sender filters and shard navigation. [Source Electron checked the drawer](phase-b-handoff.md#b3-a4-and-a5-isolated-checks) from 601 to 603 messages. All 51 fast requests took under 100 ms on a synthetic million-row index. | The operator passed [all seven source checks](phase-b-handoff.md#b3-a4-and-a5-source-walkthrough). The timing excludes deep analysis. Installed drawer acceptance remains open. |
| B4 | [Scheduled and multi-part sends](phase-b-handoff.md#b4-scheduled-and-multi-part-sends), scoped queues, offline recovery, manual review and two-stage reminders. | [Live File Transfer](phase-b-handoff.md#b4-live-delivery): one single and one pair, three matching server receipts in order, no duplicates or retries. [Isolated Windows checks](phase-b-handoff.md#b4-acceptance-evidence) verified both reminder stages and a manual click into the missed-job queue. Installed notification checks remain open. |
| B5 | [Source acceptance passed](phase-b-handoff.md#b5-source-acceptance) for the four-step wizard, saved-key verification, a 49-entry local guide, redacted diagnostics and performance capture. [Search](phase-b-handoff.md#b5-search-term-privacy), [member and model logs](phase-b-handoff.md#b5-member-and-model-logs) have separate privacy checks. | [Real account and exports](phase-b-handoff.md#b5-live-account-and-export-checks): one live candidate, both saved-key roles verified, 34 samples and 14 matching backend timings. |
| B6 | [Password-only lock](phase-b-handoff.md#b6-password-only-lock), credential protection, tray, shortcut and locked restart passed. [Windows acceptance](phase-b-handoff.md#b1-b2-and-b6-windows-acceptance) confirmed HTTP 423 at 301 seconds, preview and OS history withdrawal, and recovery of both drafts. | The vault does not encrypt chat databases or media. |
| C1 | [Incremental refresh and protected retention](phase-c-handoff.md#c1-sustained-refresh-and-storage). The staged Electron UI displayed 120/120 updates within one second at 1,594 MiB. All 40 live markers were archived once and three generations were retained. | [Accepted by the operator](phase-c-handoff.md#c1-acceptance-decision). Six of the last eight live updates met the one-second target. Revisit latency only if it affects daily use. Concurrent monitoring remains optional. |
| C2 | WeClone CSV, compact JSON, resumable and incremental exports, cited Word/PDF minutes, chat and Moments filters. The [source walkthrough](phase-c-handoff.md#c2-source-walkthrough) passed **14/14**. | **[Installed QA R2 accepted](phase-c-handoff.md#c2-installed-qa-acceptance)**: 381 files verified; four checks exercised on R2, queue controls accepted on earlier real-data evidence. Compare decisions and assignments to their sources: the separate [classification checks](phase-c-handoff.md#c2-cited-minutes-and-classification) scored 28/32 and 31/32. |

### Phase D isolated development acceptance passed — 6

| Task | Implemented behavior | Acceptance boundary |
| --- | --- | --- |
| D1 | [Per-contact and relationship style](phase-d-handoff.md#d1-local-writing-style), selected chats, Moments, image context and a draft preview without a sender. | The operator retested the combined quote and preference question. The corrected preview separated the two subjects. No real conversation was submitted. |
| D2 | [Encrypted memory](phase-d-handoff.md#d2-encrypted-contact-memory), local vector retrieval, candidate review, health checks, repair, snapshots and key rotation. | The operator approved one of two suggestions. Encrypted round-trip, key rotation and restart passed; retaining memory blocked lock disablement. |
| D3 | [Per-contact assisted replies](phase-d-handoff.md#d3-per-contact-assisted-replies), interruption, independent review, approval, follow-up and feedback. | The manual specialist held the draft. Withdrawal cancelled approval without submission. [Four Windows clicks](phase-d-handoff.md#windows-notification-check) used a QA executable, not an installer. |
| D4 | [Communication packs](phase-d-handoff.md#d4-communication-packs), 96 built-in cards, reviewed document imports, withdrawal and rollback. | Pricing was enabled only in the chosen account. A reviewed TXT import, selected-card preview, withdrawal and rollback passed. |
| D5 | [Specialist studio](phase-d-handoff.md#d5-specialist-studio), four templates and four questions about the task and approvals. | The operator chose a manual-approval specialist. The model could not override that decision. |
| D6 | [Referrals](phase-d-handoff.md#d6-referrals), seven-day matching for selected introducers, optional independent review and approved messages. | The operator confirmed the manual default. Eight local model judgments matched the synthetic cases. Live acceptance, remarks, labels and greetings were not tested. |

## Current execution order

1. **G0-1 through G0-3 are complete.** The operator accepted the in-app self-check for one account. The [live follow-up](g0-acceptance.md#live-retest-after-restart) confirmed owner intervention at 1/5 and a new private quote without manual review.
2. **G0-4 passed for the [tested 1.7.0 candidate](windows-installer-acceptance.md#notebook-launch-and-profile-migration).** Fresh installation, upgrade from 1.6.1 and both default uninstalls passed in Windows Sandbox. The notebook host blocked Setup. The kit predates the [status cache](g0-acceptance.md#running-client-check) and [startup navigation](g0-acceptance.md#startup-navigation) fixes.
3. **D1–D6 passed [combined isolated development acceptance](phase-d-handoff.md#combined-development-acceptance).** The [3,385 automated tests](phase-d-handoff.md#verification), local model checks and separate Windows notification QA are not installer acceptance. Apply the [candidate checklist](phase-d-handoff.md#combined-operator-check-for-a-future-candidate) to a new build and the [live prerequisites](phase-d-prerequisite-review.md#phase-d-entry-decision) before considering unattended use. [Parallel development](phase-d-handoff.md#parallel-development) did not require separate installations.

---

## 1. Background and Overall Strategy

### 1.1 Completed Foundation (Native-Hook Edition)

`xwechat` completely removed the legacy `standard` (UIA foreground automation) and `minimized_silent` (background posted-click) send paths along with the `uiautomation` dependency, and established a short-lived Frida native-injection foundation for background sending and friend-request approval:

- **Silent background text sending:** Through `src/wechat_decrypt_tool/native_send/` (`NativeSendService`, `driver.py`, `ledger.py`, `pacing.py`), messages are submitted directly in the background by exact `wxid` / `xxx@chatroom` without activating, focusing, or switching the WeChat window. Account identity is verified both by an isolated pure-Python subprocess handle probe (`identity_probe_worker.py`, replacing the reference project's 67 MB .NET probe) and by in-process live `wxid` double-reads.
- **Rich native text actions on the backend:** Backend `POST /api/chat/send` and the Frida agent support **private-chat native quote replies** (`type=49, subtype=57`) and **group `@member` mentions** (strictly blocking `notify@all`), with dual-source confirmation across 7 coroutine-safe (`ProbeListener`) receipt hooks and local decrypted snapshots.
- **Native friend verification approval (`VerifyUser`):** `NativeFriendService` and `routers/general.py` provide deterministic `requestId`/`fingerprint` pending-request lists, server-side live re-reads of `FMessageTable` and `contact.db` immediately before submission (never accepting client-supplied `ticket` values), a 10/hour rate limit, `contact.db` outcome recovery, and an explicit approval button in `frontend/pages/contacts.vue`.
- **Offline structural ABI verification (`Weixin.dll 4.1.15.13`):** `tools/native_abi_probe.py --dll <Weixin.dll> --offline` resolves all **52 / 52 anchors** without process injection, adapting automatically to `4.1.15.13` stack-frame differences (`handlerJobPairFrameOffset = 200`, `outputKind = "frame_address"`, `outputOffset = 208` → `this.context.rbp.add(208)`), with all 8 agent templates rendered, SHA-256 manifest verified, and preflight checks passing.
- **Historical automated baseline (mock drivers and offline checks only).** For current totals, see the [isolated follow-up](#isolated-follow-up--2026-12-12-utc).
  - Backend `pytest`: **325 / 325** passed (including `test_native_core.py`, `test_native_abi_resolver.py`, `test_native_driver.py`, `test_native_services_and_routers.py`, `test_send_offload.py`, and related suites).
  - Frontend `npm test`: `node --test` **85 / 85** passed; `vitest` **104 files / 1,239 / 1,239** passed.
  - Desktop packaging scripts: `node --check desktop/scripts/build-backend.cjs` and `desktop/tests/build-backend-version.test.cjs` **2 / 2** passed.

### 1.2 Acceptance Boundaries and Native Capability Limits

Following the verification boundaries in [`AGENTS.md`](../AGENTS.md), automated tests, offline binary checks, real model inference, live WeChat operations, and installer checks are recorded separately and never merged into a single "fully verified" claim:

| Category | Current status | Notes and boundaries |
| --- | --- | --- |
| Channel status (G0-1) | **Complete by operator sign-off** | The operator accepted the [post-restart application check](g0-acceptance.md#live-retest-after-restart) for one WeChat 4.1.15.13 account in place of the independent report for this round. |
| Messages and friend requests (G0-2) | **Passed for tested source cases** | [01–03 and 05–06](g0-acceptance.md#two-account-check) covered messages, drafts and friend approval. [04 and the new 02](g0-acceptance.md#live-retest-after-restart) verified owner interruption and automatic local confirmation. |
| Real models and controlled live replies (G0-3) | **Controlled reply and owner interruption verified** | [One complete reply](g0-acceptance.md#two-account-check) and [one interrupted reply](g0-acceptance.md#live-retest-after-restart). The [two local model checks](g0-acceptance.md#local-models) used synthetic input. |
| Windows distribution (G0-4) | **Sandbox lifecycle passed for this candidate** | [Both installations matched all 390 files](windows-installer-acceptance.md#notebook-launch-and-profile-migration). Both default uninstalls retained the synthetic profile. The notebook host blocked the unsigned installer. |
| Native channel capability boundary (permanent record) | **Explicitly restricted** | Neither the reference `wechat-send` bridge nor `xwechat` includes native hooks for image/file/voice/video sending, message recall, friend rejection, or contact profile editing. `/api/chat/send/image` and `/api/chat/send/file` must fail fast with HTTP `422` (`WECHAT_NATIVE_ATTACHMENT_UNSUPPORTED`) and never silently drop attachments or fall back to UIA. |

### 1.3 Phased Strategy

Execute in four progressive phases — **complete high-frequency chat and send UX first → strengthen desktop ergonomics, notifications, and security → remove sync and storage bottlenecks → deliver the full AI assisted-reply system**:

1. **Unlock existing native-send capabilities (Phase A):** Expose backend private quotes, group `@mentions`, 7-state receipts, and `VerifyUser` remarks/labels in the frontend while fixing cross-chat draft leakage, obsolete UIA copy, and post-send refresh lag.
2. **Close desktop shell and daily workflow gaps (Phase B):** Add native new-message notifications, tray/popout ergonomics, two-stage conversation statistics, scheduled/multi-part send queues, zero-friction directory discovery and diagnostics, and local password application lock.
3. **Eliminate sync latency and storage growth (Phase C):** Upgrade full-database snapshot re-decryption to per-database incremental refresh with automatic `generation-*` garbage collection, add high-value export/browsing improvements, and document explicit exclusions.
4. **Phase D:** Develop the reply system as one project with six deliverables. Verify low-latency sync, native receipts, desktop alerts and local encryption before enabling unattended replies.

```mermaid
flowchart LR
    Base["Completed Base: Native-Hook Backend + 52/52 Offline ABI"] --> PA["Phase A (P0): Native Send & Chat UX Closure"]
    PA --> PB["Phase B (P1): Desktop Notifications, Tray, Wizard & App Lock"]
    PB --> PC["Phase C (P1-P2): Incremental Snapshot Refresh, GC & Exports"]
    PC --> PD["Phase D (Milestone): AI Assisted-Reply System"]
```

---

## 2. Existing `xwechat` Strengths (Do Not Duplicate)

Before porting capabilities from reference projects, preserve the subsystems already implemented natively in `xwechat` and reuse them directly:

| Capability Domain | Existing `xwechat` Strengths (Key Modules) | Engineering Discipline |
| --- | --- | --- |
| **Key acquisition & verified snapshots** | Pure-memory YARA + `Weixin.dll` XOR-mask key scanning (`key_v4.py`, `dll_key_scan.py`); local `kvcomm` image-key derivation + V2 template check + memory fallback (`image_key_resolver.py`, `image_key_memory_scan.py`); Windows SHM/WAL committed-prefix verified snapshots (`windows_wal_capture.py`, `independent_snapshot.py`) | Keep the read-only verified-snapshot architecture; B5 uses an independent read-only directory check; optimize refresh incrementally in Phase C1. |
| **Anti-revoke archive & rich browsing** | Automatic original-message anti-revoke archiving and badges (`anti_revoke.py`, `frontend/pages/revokes.vue`); 13 message renderers, WXGF decoding, merged-forward viewer, calendar heatmap, image lightbox, resource sidebar; full Moments (including Live Photo WASM decoding and cover history, `frontend/pages/sns.vue`), official accounts/favorites/mini-programs/Finder/payments pages; 10-chapter Three.js 3D annual report (`frontend/pages/wrapped/`) and Chat Time Machine (`frontend/pages/time-machine.vue`) | Do not port upstream WeFlow's dormant SQLite anti-revoke triggers, annual report, or Moments backend endpoints. |
| **Local multimodal compute & search** | Unified search across chats, extracted attachments, OCR, and local library (`unified_search.py`, `frontend/pages/search.vue`); local vector semantic search (`local_search/`); built-in offline RapidOCR PP-OCRv6 (CPU / AMD DirectML, `local_ocr.py`); **three-engine offline speech-to-text** (Zipformer CTC / Whisper Turbo / Qwen3-ASR 0.6B, single/batch/sidebar); local acceleration manager (CPU / CUDA / DirectML, `local_acceleration.py`) | Do not introduce `sherpa-onnx-node` / SenseVoiceSmall stacks from reference projects; retain the existing three-engine ASR and acceleration stack. |
| **Knowledge management, Deep Agent & MCP** | Personal library (`frontend/pages/library.vue`), matters and deadline reminders (`frontend/pages/matters.vue`); DeepAgents conversational assistant (multi-chat/topic scopes, subtasks, source citations, context compaction, `frontend/pages/agent.vue`); scheduled/manual summaries and chat insights (`ai/insights.py`, `ai/insight_live.py`); **HTTP MCP server** (`mcp/tools.py`) | Phase D assisted replies and Phase B4 reminders reuse the `ai/` provider layer, `matters`, and `local_search`. |
| **Encrypted archives & operational isolation** | WEC1 whole-package encrypted exports with SHA-256 manifests (`export_crypto.py`); full account archive export and independent application-data backup/restore (`routers/account_archive_export.py`, `application_backup.py`); transactional atomic output-directory migration (`desktop/src/output-dir-worker.cjs`) | Keep existing archive formats and verification semantics; add optional export formats in Phase C2 only. |
| **Stricter native-send guardrails** | Simulated typing delay + CSPRNG jitter, 3-second duplicate fence, rolling 15/min and 120/hr rate caps, 10/hr friend-approval cap, short-lived attach/detach, process quarantine on failed drain (`blocked_processes`), and a pure-Python handle probe that removes the 67 MB .NET runtime | Every new sending entry point (quotes, group `@mentions`, scheduled/multi-part queues, assisted replies) must go through `NativeSendService` and the exclusive action queue. |

---

## 3. Phase A (Batch 1, P0, High-Frequency): Native Send and Chat UX Closure

**Phase goal:** Close the gap where backend native capabilities lacked frontend controls or receipt visibility, eliminate cross-chat draft leaks and legacy UIA copy, and deliver high-value chat micro-interactions.

### A1. Private Quote Replies, Group `@Member` Mentions, Per-Chat Drafts, and UIA Copy Cleanup

- **Reference basis:** `WeFlow` `ChatPage` quote/mention UX and draft isolation; existing `POST /api/chat/send` `quote` (`QuoteInput`) and `mentions` (`MentionInput`) support.
- **Original gap:**
  1. `MessageInputWorkspace.vue` only submitted `{ account, username, display_name, content }` with no quote menu, quote preview bar, or group `@` picker.
  2. `MessageInputWorkspace.vue` did not isolate drafts by conversation key, risking sending conversation A's draft to conversation B after switching chats.
  3. `AutoReplySettings.vue` still contained obsolete UIA form checks and instructions (`target_name` full WeChat display name, foreground window switching warnings, and `client_displayed` receipts).
- **Design:**
  - **Private quotes:** Add a "Quote reply" action in `ChatOverlays.vue` (private non-system, non-revoked messages with valid `serverId`/`localId`), render a dismissible quote preview above `MessageInputWorkspace.vue`, and populate `quote` on submit (rejecting group quotes and quote+mention combinations to match `native_message.js`).
  - **Group `@mentions`:** Typing `@` in a group chat opens a lightweight member picker (filtering by pinyin/nickname/remark, excluding self and system accounts, **never offering `@all` / `notify@all`**), inserting `@DisplayName\u2005` and maintaining structured `mentions`; also support mentioning from message avatar context menus and the group member sidebar.
  - **Per-chat drafts:** Maintain a draft map keyed by `(account, username)` (text + pending quote + pending `mentions`), saving and restoring automatically on chat switches while clearing transient error banners (preserving `needs_review` notices).
  - **Remove legacy UIA copy:** Update `AutoReplySettings.vue` and `AutoReplyControl.vue` to remove `target_name` validation and foreground-focus warnings, showing native account binding status and `server_accepted` / `local_outgoing_observed` / `needs_review` semantics.
- **Key `xwechat` files:**
  - `frontend/components/chat/MessageInputWorkspace.vue`
  - `frontend/components/chat/ChatOverlays.vue`
  - `frontend/composables/chat/useChatEditing.js`
  - `frontend/pages/chat/[[username]].vue`
  - `frontend/components/AutoReplySettings.vue`
  - `frontend/components/chat/AutoReplyControl.vue`
- **Estimated size:** `Small–Medium`

### A2. Seven-State Send Receipt Pill, `outcome_unknown` Manual Review, and Immediate Post-Send Refresh

- **Reference basis:** `WeFlow` 7-state send status pill (queued / awaiting receipt / awaiting confirmation / server accepted / observed in WeChat / needs review / rejected) and `wechat:messaging` `reviewOperation` (`observed_sent` | `confirmed_not_sent`).
- **Original gap:** Requests lacked client-generated `intent_id` values and optimistic bubbles; `WECHAT_NATIVE_SEND_UNKNOWN` (`outcome_unknown`) had no in-app manual review workflow; post-send refresh only reread old snapshots until external polling caught up.
- **Design:**
  - **Optimistic bubble + 7-state pill:** Generate a UUID `intent_id` before submit, display a pending outgoing bubble in `MessageList.vue`, and map backend receipt states and error codes to the 7-state pill.
  - **Local-only ledger query and manual review API:** Expose `Depends(local_only)` ledger query and `POST /api/chat/send/operations/{operation_id}/review` (`resolution: "observed_sent" | "confirmed_not_sent"`) in `routers/chat_send.py` and `native_send/ledger.py`:
    - `observed_sent`: resolves `needs_review` as manually verified sent and clears the blocking alert;
    - `confirmed_not_sent`: records manual confirmation and allows the user to **manually click Send again** with a fresh `intent_id`, strictly preserving the **never auto-resend** rule.
  - **Immediate post-send sync:** After `POST /api/chat/send` returns `local_queued`, `server_accepted`, or `local_outgoing_observed`, trigger `useSnapshotRefresh.js` `refreshOnce()` to pull the latest committed snapshot and deduplicate the optimistic bubble.
- **Key `xwechat` files:**
  - `src/wechat_decrypt_tool/routers/chat_send.py`
  - `src/wechat_decrypt_tool/native_send/ledger.py`
  - `src/wechat_decrypt_tool/native_send/service.py`
  - `frontend/composables/useApi.js`
  - `frontend/composables/chat/useChatMessages.js`
  - `frontend/composables/chat/useSnapshotRefresh.js`
  - `frontend/components/chat/MessageList.vue`
  - `frontend/components/chat/MessageInputWorkspace.vue`
- **Estimated size:** `Medium`

### A3. Friend Request Approval with Optional Remarks and Labels (`remark` / `labels`)

- **Reference basis:** `WeFlow` `native-friend.js` `constructRequest(values)` forwarding `['name', 'ticket', 'scene', 'flags', 'remark', 'labels']` to `VerifyUser`.
- **Original gap:** `native_friend.js` already supported packing `remark` and `labels`, but `routers/general.py`, `friend_service.py`, and `frontend/pages/contacts.vue` did not expose them.
- **Design:**
  - Extend `POST /api/general/friend-verifications/accept` with optional `remark: str = ""` (trimmed, length-bounded, control-character checked) and `labels: list[str] = []` while keeping `extra="forbid"` and refusing client-supplied `ticket` or `encrypt_user_name`.
  - In `NativeFriendService.accept()`, after `before_commit_guard` re-reads `FMessageTable` and verifies `fingerprint`, attach the explicit `remark` and `labels` to the native submission and record redacted length/count metadata in the ledger.
  - Upgrade the confirmation dialog in `frontend/pages/contacts.vue` into a lightweight form with a nickname placeholder, optional remark input, and existing contact-label checkboxes from `contact.db`, preserving loading, `confirmed_contact`, and `needs_review` states.
- **Key `xwechat` files:**
  - `src/wechat_decrypt_tool/routers/general.py`
  - `src/wechat_decrypt_tool/native_send/friend_service.py`
  - `src/wechat_decrypt_tool/native_send/models.py`
  - `frontend/composables/useApi.js`
  - `frontend/pages/contacts.vue`
- **Estimated size:** `Small`

### A4. Group Member Sidebar Search, Counts, `@Mention` Shortcut, and Sender Filter

- **Reference basis:** `WeFlow` `chat:getGroupMembersPanelData` (10-minute TTL cache, group-nickname resolution, and member search).
- **Original gap:** `GroupMembersSidebar.vue` only rendered basic paged members and hover cards without total counts, search, owner/admin badges, `@mention` shortcuts, or per-sender filtering.
- **Design:**
  - Add group member panel metadata in `routers/chat.py` / `routers/chat_contacts.py` (total count, owner/admin flags, unified group-nickname/remark/nickname resolution, optional 30-day message counts) backed by a short-TTL cache invalidated on snapshot generation changes.
  - Enhance `GroupMembersSidebar.vue` with a header count bar, live keyword search, a member `@mention` shortcut (inserting an `@` mention into the composer and focusing it), and a "Filter by sender" action with a clearable filter banner at the top of the chat.
- **Key `xwechat` files:**
  - `src/wechat_decrypt_tool/routers/chat.py`
  - `src/wechat_decrypt_tool/routers/chat_contacts.py`
  - `frontend/components/chat/GroupMembersSidebar.vue`
  - `frontend/composables/chat/useChatSearch.js`
  - `frontend/pages/chat/[[username]].vue`
- **Estimated size:** `Small`

### A5. Chat Micro-Interaction Bundle (Six High-Value Refinements)

1. **Standard WeChat emoji picker:** Add an offline categorized emoji panel in `MessageInputWorkspace.vue` inserting standard WeChat bracketed emoji tokens at the cursor while preserving `Enter` / `Shift+Enter` send behavior.
2. **Privacy blur whitelist:** Extend `usePrivacyText.js` and `SettingsDialog.vue` to maintain a per-account whitelist of contacts kept clear while privacy blur mode is active.
3. **Message inspector:** Add a "Message info" modal from `ChatOverlays.vue` showing structured message type/subtype, `localId`/`serverId`, sender `wxid`, second-precision timestamp, send receipt status, local media/`.dat` path, voice duration, and emoji metadata.
4. **Copy image / Save media as:** Add "Copy image" (via `desktop/src/preload.cjs` → `desktop/src/main.cjs` Electron `clipboard.writeImage`) and "Save as..." (native save dialog for images, videos, files, and stickers) to the message context menu and image lightbox.
5. **Collapsible long group sign-up threads:** Detect multi-line group sign-up threads in `MessageContent.vue` and collapse threads exceeding the configured line threshold (e.g., 8 lines) with an expand/collapse toggle showing total item count.
6. **Quote layout toggle:** Add a "Quote layout: quote above / reply above" setting with a live mini preview in `SettingsDialog.vue`, applied in `MessageContent.vue`.

- **Key `xwechat` files:**
  - `frontend/components/chat/MessageInputWorkspace.vue`, `frontend/components/chat/MessageContent.vue`, `frontend/components/chat/ChatOverlays.vue`, `frontend/components/chat/SessionListPanel.vue`
  - `frontend/composables/usePrivacyText.js`
  - `frontend/components/SettingsDialog.vue`
  - `desktop/src/main.cjs`, `desktop/src/preload.cjs`
- **Estimated size:** `Medium`

---

## 4. Phase B (Batch 2, P1, Small–Medium): Desktop Experience, Notifications, and Productivity Tools

**Phase goal:** Complete desktop notification workflows, multi-window and tray ergonomics, two-stage conversation insights, scheduled/multi-part send queues, zero-friction connection diagnostics, and local password application lock.

### B1. Native Desktop New-Message Notifications (Allow/Block Filters and Click-to-Open)

- **Reference basis:** `WeFlow` `systemNotificationService.js` + `NotificationWindow.js` (dual-column allow/block selector, avatar LRU cache, five popup positions, click-to-conversation routing).
- **Original gap:** `desktop/src/ai-notifications.cjs` previously only surfaced AI follow-up alerts and matter reminders, with no incoming WeChat message notifications.
- **Design:**
  - **Backend event source:** Detect newly persisted `is_sender == 0` messages on incremental updates in `snapshot_events.py` / `snapshot_refresh.py` (excluding initial full decryption and historical backfills) and emit account-isolated lightweight summary events over SSE.
  - **Filtering and privacy controls:** Support "Notify all / Allowlist only / Blocklist" modes with dual-column contact/group pickers, quiet hours, group mention-only toggle, and privacy-mode generic wording without body previews.
  - **Native toast + click routing:** Extend desktop notification handling (`desktop/src/chat-notifications.cjs` alongside `desktop/src/ai-notifications.cjs`) with Windows native notifications and optional non-focusable popups (five screen positions, local avatar LRU cache); clicking restores/focuses the main window and routes to `/chat/<username>` while updating taskbar/tray unread badges.
- **Key `xwechat` files:**
  - `src/wechat_decrypt_tool/snapshot_events.py`, `src/wechat_decrypt_tool/snapshot_refresh.py`
  - `desktop/src/ai-notifications.cjs`, `desktop/src/chat-notifications.cjs`, `desktop/src/main.cjs`, `desktop/src/preload.cjs`, `desktop/src/desktop-settings.cjs`
  - `frontend/components/SettingsDialog.vue`, `frontend/pages/chat/[[username]].vue`
- **Implementation and acceptance:** [Phase B handoff](./phase-b-handoff.md#b1-desktop-new-message-notifications) · [Settings test receipts](./phase-b-handoff.md#explicit-settings-test-receipts) · [Windows notification revocation](./phase-b-handoff.md#windows-chat-notification-revocation) · [Windows notification history content boundary](./phase-b-handoff.md#windows-notification-history-content-boundary) · [Source Electron popup](./phase-b-handoff.md#source-electron-popup-acceptance). [Windows history, activation and popup checks passed](phase-b-handoff.md#b1-b2-and-b6-windows-acceptance).
- **Estimated size:** `Medium`

### B2. Desktop Tray and Window Ergonomics (Silent Startup, Close Behavior, Chat Popouts, Global Shortcuts)

- **Reference basis:** `WeFlow` desktop lifecycle controls (silent startup, `ask/tray/quit` close preference, `window:openSessionChatWindow`, cross-window `chat:messagesChanged` sync).
- **Original gap:** Tray support was packaged-only with just Show/Quit; silent startup, close confirmation dialog, global show/hide shortcut, and independent conversation popout windows were absent.
- **Design:**
  - **Silent startup & close policy:** Add "Start minimized to tray" and the three-state close preference (`ask` with a remember option, `tray`, `quit`) in `desktop/src/desktop-settings.cjs` and `SettingsDialog.vue`.
  - **Enhanced tray menu:** Unify tray behavior across development and packaged modes with unread counts, quick notification mute, show/hide toggle, Settings shortcut, and clean quit.
  - **Independent chat popout windows:** Add "Open in separate window" in `SessionListPanel.vue` and the chat header; deduplicate `BrowserWindow` instances by `(account, username)` in `desktop/src/main.cjs`, render a focused chat view without global navigation, and synchronize updates and send receipts via backend SSE / `BroadcastChannel`.
  - **Keyboard shortcuts:** Register a configurable global show/hide shortcut in the main process (explicitly reporting conflicts rather than silently failing) and add `Ctrl+K` quick conversation switching with arrow-key navigation in the renderer.
- **Key `xwechat` files:**
  - `desktop/src/main.cjs`, `desktop/src/preload.cjs`, `desktop/src/desktop-settings.cjs`
  - `frontend/components/SettingsDialog.vue`, `frontend/components/DesktopTitleBar.vue`
  - `frontend/components/chat/SessionListPanel.vue`, `frontend/pages/chat/[[username]].vue`
- **Implementation and acceptance:** [Phase B handoff](./phase-b-handoff.md#b2-desktop-window-controls) · [Source Electron dual-window acceptance](./phase-b-handoff.md#source-electron-dual-window-acceptance) · [Source Electron account switch](./phase-b-handoff.md#source-electron-account-switch) · [Windows shortcut dispatch and silent startup](./phase-b-handoff.md#source-electron-windows-shortcut-and-silent-startup). [Native menus, close choices and group/private popouts passed](phase-b-handoff.md#b1-b2-and-b6-windows-acceptance).
- **Estimated size:** `Medium`

### B3. Two-Stage Conversation Details and Relationship Statistics Drawer

- **Reference basis:** `WeFlow` `chat:getSessionDetailFast` + `chat:getSessionDetailExtra` + `chat:getGroupMyMessageCountHint`.
- **Original gap:** `ContactProfileCard.vue` only displayed basic contact card info and friend source without message volume, participation ratio, payment totals, shared groups, or database shard distribution.
- **Design:**
  - **Stage 1 (fast endpoint <100 ms):** `GET /api/chat/sessions/{username}/detail-fast` returns avatar, remark/nickname, `wxid`, friend source/region or group announcement summary, first/last message timestamps, and quick links.
  - **Stage 2 (cancellable deep stats):** `GET /api/chat/sessions/{username}/detail-extra` (supporting `AbortController` cancellation and snapshot-generation caching) aggregates total/self message counts, media/payment/call breakdowns, shared groups (private) or active-speaker ranking (group), and `message_*.db` shard distribution with cache timestamp and manual refresh.
  - **Frontend drawer:** Add `SessionDetailDrawer.vue` on the right side of the chat page, rendering Stage 1 immediately and streaming Stage 2 stats with click-through links into filtered search/views.
- **Key `xwechat` files:**
  - `src/wechat_decrypt_tool/routers/chat.py`, `src/wechat_decrypt_tool/routers/chat_contacts.py`
  - `frontend/composables/useApi.js`
  - `frontend/components/chat/ContactProfileCard.vue`, `frontend/components/chat/SessionDetailDrawer.vue`
  - `frontend/pages/chat/[[username]].vue`
- **Implementation and acceptance:** [Phase B handoff](./phase-b-handoff.md#b3-two-stage-conversation-details) · [Fast endpoint loopback timing](./phase-b-handoff.md#b3-loopback-timing) · [Source Electron drawer](./phase-b-handoff.md#source-electron-drawer-acceptance) · [Message counts and unfiltered navigation](./phase-b-handoff.md#b3-message-counts-and-unfiltered-conversation-navigation) · [Conversation portrait states](./phase-b-handoff.md#b3-conversation-portrait-states) · [Native group-video sender counts](./phase-b-handoff.md#b3-native-group-video-sender-counts) · [Personal messages and shards](./phase-b-handoff.md#b3-a4-and-a5-isolated-checks) · [Source walkthrough](./phase-b-handoff.md#b3-a4-and-a5-source-walkthrough). Installed drawer acceptance remains open.
- **Estimated size:** `Small–Medium`

### B4. Local Scheduled Sends and Multi-Part Send Queues

- **Reference basis:** `WeFlow` `CuePage` scheduled, multi-part, and two-stage reminder queues (15 minutes early + on-time Windows notifications).
- **Original gap:** `NativeSendService` already supported multi-segment sending (`send_sequence`) and `matters.vue` had deadline reminders, but users could not schedule single or multi-bubble sends directly from chat.
- **Design:**
  - **Persistent scheduler:** Add `src/wechat_decrypt_tool/native_send/scheduler.py` and `src/wechat_decrypt_tool/routers/scheduled_send.py` (all routes `Depends(local_only)`), persisting one-shot and recurring (daily/weekly/weekday) scheduled and multi-part jobs in a dedicated SQLite table (supporting text, private quotes, and group `@mentions`).
  - **Safety gates:** Due jobs execute exclusively through `NativeSendService` (exclusive queue, account verification, `pacing.py` typing jitter and global caps):
    - Account switches, absent WeChat client, or quarantined processes **retain the job** as blocked and notify the user;
    - Any `outcome_unknown` halts subsequent segments and moves the job to `needs_review` (**never auto-resending**);
    - Jobs missed while offline are marked `missed` for explicit user decision (never firing a catch-up burst on startup).
  - **Composer & matter integration:** Add a scheduled/multi-part editor in `MessageInputWorkspace.vue` (quick presets: 10s, 1m, 10m, 1h, 20:00, tomorrow 09:00, daily 09:00 + custom timestamp; reorderable multi-bubble editor) and add two-stage (15-minute advance + on-time) Windows notifications for `frontend/pages/matters.vue`.
- **Key `xwechat` files:**
  - `src/wechat_decrypt_tool/native_send/scheduler.py`, `src/wechat_decrypt_tool/routers/scheduled_send.py`
  - `src/wechat_decrypt_tool/api.py`
  - `frontend/components/chat/MessageInputWorkspace.vue`, `frontend/pages/matters.vue`, `frontend/composables/useApi.js`
- **Implementation and acceptance:** [Local matter reminders](./phase-b-handoff.md#b4-local-matter-reminders) · [Browser reminder queue acceptance](./phase-b-handoff.md#browser-reminder-queue-acceptance) · [Cold backend restart and offline deadline catch-up](./phase-b-handoff.md#pending-reminders-across-cold-backend-restart) · [Desktop reminder acceptance receipts](./phase-b-handoff.md#desktop-reminder-acceptance-receipts).
- **Scheduled delivery:** [Application wiring and acceptance](./phase-b-handoff.md#b4-scheduled-and-multi-part-sends) · [Receipt and scheduling integrity](./phase-b-handoff.md#b4-receipt-and-scheduling-integrity) · [Earlier offline prototype](./phase-b-handoff.md#b4-scheduled-message-prototype-admission-and-recovery). The [live run](./phase-b-handoff.md#b4-live-delivery) verified three outgoing texts. The [Windows evidence](./phase-b-handoff.md#b4-acceptance-evidence) distinguishes test presenters, real platform receipts and installation.
- **Estimated size:** `Medium`

### B5. Running Directory Discovery, Four-Step Connection Wizard, Built-In Error Reference, and Redacted Diagnostics

- **Reference basis:** `WeFlow` `WechatConnection.exe` JSON-RPC `discover`, `WechatConnectionPanel.js` four-step wizard, `ErrorReferencePage.js`, `performanceDiagnostics`, and `diagnostics:exportErrorLog`.
- **Original gap:** Initial setup in `decrypt.vue` required manual `db_storage` entry; error troubleshooting relied on raw logs; reporting hangs or bugs lacked one-click redacted diagnostics and performance sampling.
- **Design:**
  - **Running directory discovery:** An explicit request checks open files in the same Windows user session. Matched directories are candidates, never native account bindings. See [implementation and evidence](phase-b-handoff.md#b5-running-directories).
  - **Four-step guided wizard:** Provide a four-stage flow (`1. Detect running WeChat` → `2. Acquire & verify keys` → `3. Verified snapshot sync` → `4. Native send channel ready`) separating read-channel and send-channel status pills, offering actionable remediation cards for UAC mismatch, logged-out WeChat, account changes, or read-only paths, and retaining a collapsible manual 64-hex key verification fallback.
  - **Searchable built-in error reference:** Maintain a structured error-code catalog (`WECHAT_NATIVE_*`, `WECHAT_FRIEND_*`, key scanning, snapshot build/sync, packaging) linked inline from `ErrorNotice.vue`.
  - **Redacted diagnostics export & performance sampler:** Extend `desktop/src/ai-diagnostics.cjs`, `desktop/src/diagnostics-export.cjs`, `desktop/src/perf-sampler.cjs`, and `routers/system.py` with one-click strictly redacted diagnostic bundle export (stripping message bodies, nicknames/`wxid`, `ticket`, keys, and user path segments) and an opt-in lightweight performance sampler (main/renderer CPU, working set, long frames, snapshot refresh stage timings, zero PII).
- **Key `xwechat` files:**
  - `frontend/pages/connection.vue`, `frontend/utils/connectionWizard.js`, `frontend/composables/useApi.js`
  - `src/wechat_decrypt_tool/wechat_detection.py`, `src/wechat_decrypt_tool/routers/wechat_detection.py`, `src/wechat_decrypt_tool/routers/system.py`
  - `frontend/pages/decrypt.vue`, `frontend/components/ErrorNotice.vue`, `frontend/components/NativeSendStatusPanel.vue`, `frontend/components/SettingsDialog.vue`
  - `frontend/lib/error-reference.js`, `frontend/components/DiagnosticsPanel.vue`, `src/wechat_decrypt_tool/request_logging.py`
  - `desktop/src/diagnostics-export.cjs`, `desktop/src/perf-sampler.cjs`, `desktop/src/main.cjs`, `desktop/src/preload.cjs`
- **[Source acceptance passed](./phase-b-handoff.md#b5-source-acceptance).** The [live account check](./phase-b-handoff.md#b5-live-account-and-export-checks) verified the wizard and exports during capture. Export after stop passed on synthetic data.
- **Implementation and acceptance:** [Privacy-safe diagnostics and performance capture](./phase-b-handoff.md#b5-privacy-safe-diagnostics-and-performance-capture) · [Source Electron diagnostics and native save acceptance](./phase-b-handoff.md#source-electron-diagnostics-and-native-save-acceptance) · [Built-in error reference](./phase-b-handoff.md#b5-built-in-error-reference) · [Connection and data preparation wizard](./phase-b-handoff.md#b5-connection-and-data-preparation-wizard) · [Explicit saved-key verification](./phase-b-handoff.md#b5-explicit-saved-key-verification).
- **Estimated size:** `Medium`

### B6. Password-based application lock

- **Reference scope:** local password setup, password change, unlock and disable.
- **Original gap:** Locally stored database decryption keys, image keys, AI provider API keys, and MCP tokens lacked startup/idle gatekeeping, allowing anyone at an unlocked desktop to browse local chats.
- **Design:**
  - **Local lock & key-derived credential sealing:** Derive an encryption key from a dedicated application password (PBKDF2/Argon2id) to seal persisted sensitive credentials (DB keys, image keys, AI API keys, MCP bearer tokens) with atomic migration and backup rollback. Invalid configuration or wrong passwords raise explicit errors and never fall back to empty defaults or clear data.
  - **Automatic locking policy:** Support lock on startup, idle timeout (5/15/30 min), lock on minimize to tray, and instant lock shortcut; locked state returns HTTP 423, suspends renderer views, and hides open popout windows and notification previews.
- **Unlock:** Use the local application password. Keep authenticated migration, password rotation, lockout, recovery and automatic lock policies. No platform credential requirement.
- **Key `xwechat` files:**
  - `desktop/src/main.cjs`, `desktop/src/preload.cjs`, `desktop/src/desktop-settings.cjs`, `desktop/src/app-lock.cjs`
  - `src/wechat_decrypt_tool/routers/system.py`
  - `frontend/components/SettingsDialog.vue` (opens the dedicated local desktop window); `desktop/src/app-lock-ui/` (isolated lock and password setup UI; regular pages never handle passwords)
- **Current scope and migration:** [Password-only lock](./phase-b-handoff.md#b6-password-only-lock).
- **Generated chat acceptance:** [B6 lock and live-message recovery](./phase-b-handoff.md#b6-generated-chat-recovery-after-unlock). This verifies source Electron, not installed-app acceptance.
- **[Windows development checks](phase-b-handoff.md#b1-b2-and-b6-windows-acceptance):** A guarded shortcut and a real five-minute Windows idle interval each locked the app. Tray lock removed the app popup and the Windows history entry.
- **Earlier isolated Windows package checks:** [Frozen backend and unpacked layout](./phase-b-handoff.md#b6-frozen-windows-backend-and-unpacked-layout) · [Wrapped package GUI and live snapshot](./phase-b-handoff.md#b6-wrapped-package-gui-and-live-snapshot). The disposable package passed password lock, tray relock, new-message recovery and locked cold startup. The [stock ZIP](phase-b-handoff.md#stock-zip-and-extracted-setup-checks) subsequently passed these checks.
- **Implementation and acceptance:** [Backend lock and credential-control boundary](./phase-b-handoff.md#b6-backend-lock-and-credential-control-boundary) · [Desktop startup and lock ordering](./phase-b-handoff.md#b6-desktop-startup-and-lock-ordering) · [Authenticated control and sealed startup](./phase-b-handoff.md#b6-authenticated-control-and-sealed-startup) · [Bundled desktop password window](./phase-b-handoff.md#b6-bundled-desktop-password-window) · [Credential migration recovery](./phase-b-handoff.md#b6-credential-migration-recovery) · [Offline credential maintenance](./phase-b-handoff.md#b6-offline-credential-maintenance) · [Local credential settings](./phase-b-handoff.md#b6-local-credential-settings) · [Automatic locking policy](./phase-b-handoff.md#b6-automatic-locking-policy).
- **Estimated size:** `Medium`

---

## 5. Phase C (Infrastructure Hardening and Optional Enhancements)

**Phase goal:** Reduce message latency and storage growth through incremental refresh and snapshot cleanup. Add selected export and browsing improvements while keeping the C3 exclusions.

### C1. Incremental Snapshot Refresh and Automatic `generation-*` Retention / GC

- **Original pain points:**
  1. `snapshot_refresh.py` previously probed SHM/WAL changes and re-verified, copied, and re-decrypted **all databases** into a brand-new `verified_snapshots/generation-<uuid>`, causing multi-second sync latency and heavy disk I/O on large accounts.
  2. `storage_service.py` cleaned FTS indexes but never pruned old `verified_snapshots/generation-*` directories, causing unbounded disk growth.
  3. The watcher tracked a single account at a time and stopped the previous account on switch.
- **Design:**
  - **Per-database fingerprint incremental refresh:** Track each `.db` file's last verified `(file_size, mtime_ns, committed_wal_digest)` in `independent_snapshot.py` and `snapshot_refresh.py`; only verify and re-decrypt databases that actually changed (typically active `message_N.db`, `session.db`, or `general.db`), reusing unchanged databases into the new immutable generation via read-only NTFS hard links (falling back to an independent copy with a recorded reason when hard links cannot be created) while preserving atomic publication.
  - **Safe `generation-*` GC:** Track active read leases in `snapshot_registry.py`, retain the latest 2–3 verified generations by default, and asynchronously prune unreferenced stale generations (deferring busy handles to the next cycle without reporting false success). Expose per-generation storage breakdown and manual cleanup in `storage_service.py` and `StorageSettings.vue`.
  - **Multi-account evaluation (optional):** Evaluate safe account handoff vs. concurrent multi-account watching.
- **Key `xwechat` files:**
  - `src/wechat_decrypt_tool/independent_snapshot.py`
  - `src/wechat_decrypt_tool/snapshot_refresh.py`
  - `src/wechat_decrypt_tool/snapshot_registry.py`
  - `src/wechat_decrypt_tool/storage_service.py`
  - `src/wechat_decrypt_tool/routers/storage.py`
  - `frontend/components/StorageSettings.vue`
- **Implementation and acceptance:** [Per-generation storage details](./phase-c-handoff.md#c1-per-generation-storage-details) · [Per-database refresh](./phase-c-handoff.md#c1-per-database-refresh) · [Database access and generation readers](./phase-c-handoff.md#c1-database-access-and-generation-readers) · [Automatic retention and manual cleanup](./phase-c-handoff.md#c1-automatic-retention-and-manual-cleanup) · [Read-only NTFS reuse and migration](./phase-c-handoff.md#c1-read-only-ntfs-reuse-and-migration) · [Windows sizing and latency](./phase-c-handoff.md#c1-windows-sizing-and-latency) · [Continuous watcher latency](./phase-c-handoff.md#c1-continuous-watcher-latency) · [Real chat page acceptance](./phase-c-handoff.md#c1-real-chat-page-acceptance) · [Source Electron acceptance](./phase-c-handoff.md#c1-source-electron-acceptance).
- **C1 timing and reliability:** [200 ms probe comparison](./phase-c-handoff.md#c1-shorter-change-probe) · [Committed WAL probes, busy generation retention and 60 synthetic revisions](./phase-c-handoff.md#c1-committed-wal-probes-and-busy-generation-retention) · [Complete source Electron and Edge acceptance](./phase-c-handoff.md#c1-complete-source-acceptance-with-native-fixture-publication) · [Native Windows lock contention and source Electron recovery](./phase-c-handoff.md#source-electron-contention-recovery) · [Worker-owned unpublished candidate cleanup](./phase-c-handoff.md#c1-unpublished-worker-candidate-lifecycle) · [Whole-profile storage with active search](./phase-c-handoff.md#c1-whole-profile-storage-with-active-search) · [Cold restart](./phase-c-handoff.md#c1-stream-cancellation-and-cold-restart) · [Visible-text timing and first-WAL fix](./phase-c-handoff.md#c1-display-latency-after-the-snapshot-read-change). [Sustained refresh and storage](./phase-c-handoff.md#c1-sustained-refresh-and-storage) covers the larger fixture, simultaneous message and session changes, native sharing conflicts and read-only observation. [Real-account timing](./phase-c-handoff.md#c1-real-account-timing) missed the target in both timed windows. The [follow-up source run](./phase-c-handoff.md#c1-mixed-refresh-after-the-live-misses) passed 60/60 paired updates. [Daily source retest](phase-c-handoff.md#c1-source-retest-with-the-daily-watcher): three generations retained, 6/8 under one second in the last live run. The later cold archive change passed 226 focused tests and 24/24 dense fixture updates. The [operator accepted C1](phase-c-handoff.md#c1-acceptance-decision) without requiring another timing run.
- **Multiple-account evaluation:** [Single-worker account handoff](./phase-c-handoff.md#c1-single-worker-account-handoff) verifies safe A → B → A transitions, same-account start deduplication, and isolated Windows chat windows with synthetic data. Concurrent account monitoring remains optional and is not enabled.
- **Estimated size:** `Medium–Large`

### C2. Optional Export and Browsing Enhancements

1. **WeClone fine-tuning CSV & compact deduplicated JSON:** Add WeClone-compatible CSV and sender-deduplicated compact JSON with summary statistics in `chat_export_service.py`, `routers/chat_export.py`, and `ChatExportDialog.vue`.
2. **Managed background export queue (pause / resume / cancel):** Upgrade multi-chat exports to a persistent job queue (pause/resume/cancel, concurrency 1–5, three directory layouts, incremental media skipping) wired into `GlobalExportDialog.vue`.
3. **Local Word (`.docx`) / PDF chat minutes:** Generate cited `.docx` / `.pdf` meeting minutes or discussion summaries locally from a selected message range using existing AI summary templates and `python-docx` / local PDF rendering.
4. **Lightweight browsing refinements:**
   - Windowed rendering and filter pills (all/unread/group/private/pinned) + context menu in `MessageList.vue` / `SessionListPanel.vue`;
   - Frontend keyword and date-range filter controls for Moments in `frontend/pages/sns.vue`;
   - Evaluate optional GPU hardware acceleration settings in `desktop/src/main.cjs` for 3D annual-report WebGL rendering.

- **Key `xwechat` files:**
  - `src/wechat_decrypt_tool/chat_export_service.py`, `src/wechat_decrypt_tool/chat_incremental_export.py`, `src/wechat_decrypt_tool/routers/chat_export.py`, `src/wechat_decrypt_tool/routers/record_export.py`
  - `frontend/components/chat/ChatExportDialog.vue`, `frontend/components/GlobalExportDialog.vue`
  - `frontend/components/chat/MessageList.vue`, `frontend/components/chat/SessionListPanel.vue`, `frontend/pages/sns.vue`
- **Estimated size:** `Medium`

[C2 source completion and privacy fixes](phase-c-handoff.md#c2-source-completion-and-installation-handoff) · [Windows QA R2](phase-c-handoff.md#c2-windows-qa-r2) · [C2 installed QA acceptance](phase-c-handoff.md#c2-installed-qa-acceptance)

[C2 local chat export formats: implementation and acceptance](phase-c-handoff.md#c2-local-chat-export-formats) · [WeClone 1.0.5 import and fixed-layout correction](phase-c-handoff.md#weclone-csv-fixed-layout-and-upstream-import)

[C2 managed ZIP task queue: writer shutdown, restart and explicit resume](phase-c-handoff.md#c2-managed-zip-task-queue) · [Output migration and cold restart](phase-c-handoff.md#c2-output-migration-and-cold-restart)

[C2 queue control journal failures: fix and regression coverage](phase-c-handoff.md#c2-queue-control-journal-failures)

[C2 queue settings recovery: explicit repair and browser acceptance](phase-c-handoff.md#c2-queue-settings-recovery)

[C2 browser incremental task queue: staged save and receipts](phase-c-handoff.md#c2-browser-incremental-task-queue)

[C2 Edge directory picker: cancellation, read errors, user-selected folder and no-op recheck](phase-c-handoff.md#c2-edge-directory-picker-and-baseline-errors)

[C2 immediate browser save: account isolation, cancel boundaries, and manual retry](phase-c-handoff.md#c2-immediate-browser-save-isolation)

[C2 immediate incremental save: confirmation-only retry](phase-c-handoff.md#c2-immediate-incremental-save-acknowledgement)

[C2 desktop incremental task queue: safe publication and restart acceptance](phase-c-handoff.md#c2-desktop-incremental-task-queue)

[C2 native Windows folder picker and moved exports](phase-c-handoff.md#c2-native-windows-folder-picker-and-moved-exports)

[C2 chat export directory layouts: three policies, compatibility, and acceptance](phase-c-handoff.md#c2-chat-export-directory-layouts)

[C2 local chat minutes: Word/PDF, source scope, and acceptance](phase-c-handoff.md#c2-local-chat-minutes)

[C2 minutes citation and file receipt checks](phase-c-handoff.md#c2-minutes-citation-and-file-receipt-checks)

[C2 JSON request integrity](phase-c-handoff.md#c2-json-request-integrity) · [Decision and action checks](phase-c-handoff.md#c2-duplicate-decisions-and-actions) · [Unresolved discussion and merge checks with both models](phase-c-handoff.md#c2-unresolved-discussions-and-evidence-preserving-merges). The short mixed message and the 18,368-character selection passed both formats with both models. The long case kept the decision on row 1 and the task, owner and deadline on row 2. An exact duplicate across the decision and action fields raises a visible error.

[C2 minutes from type-only results](phase-c-handoff.md#c2-minutes-from-type-only-results) · [Real local inference and cited decision correction](phase-c-handoff.md#c2-minutes-with-real-local-inference)

[C2 long minutes: initial failures](phase-c-handoff.md#c2-long-minutes-initial-failures) · [Source selection and two-model retest](phase-c-handoff.md#c2-long-minutes-with-source-passage-selection)

[C2 browsing improvements: message and session windows, Moments filters](phase-c-handoff.md#c2-browsing-improvements)

[C2 annual-report GPU assessment: measured Windows source build; default unchanged; installed browsing confirmed, cross-driver testing not performed](phase-c-handoff.md#c2-annual-report-gpu-assessment)

### C3. Explicit Exclusions and Technical Clarifications

| Reference Capability | Decision | Rationale |
| --- | --- | --- |
| **Financial reconciliation & report delivery panel** (`cue:financePanel`, XLSX voucher checks, versioned spreadsheet directives) | **Explicitly excluded** | Highly vertical accounting workflow unrelated to `xwechat`'s general-purpose local WeChat archiving, search, and AI assistant scope. |
| **Local message mutation / deletion** (`chat:mutateMessage`) | **Explicitly excluded** | Overwriting or deleting SQLite message rows violates `xwechat`'s immutable verified-snapshot architecture and forensic trustworthiness. |
| **`welive.exe`** | **Not ported as real-time capture (clarification)** | Read-only audit confirmed `WeFlow`'s `welive.exe` is a low-priority offline batch-export runner (`welive.exe weflow-export`), not a real-time message capture engine. `xwechat` addresses low-latency sync via **C1 incremental snapshot refresh**. |
| **Native image/file/recall/reject-friend hooks & anti-detection stealth** | **Explicitly out of scope** | Reference `wechat-send` itself does not provide these hooks; `xwechat` also enforces an architecture redline against anti-tamper evasion, kernel drivers, or hooking security/telemetry routines. |
| **Dormant upstream WeFlow backend modules & 67 MB .NET probe** | **Explicitly excluded** | `xwechat` already has stronger anti-revoke, Moments, 3D annual reports, three-engine offline ASR, and a lightweight pure-Python handle probe. |

---

## 6. Phase D (Dedicated Milestone): AI Assisted-Reply System

> **Architecture Principle:** The AI assisted-reply system spans writing-style profiling, encrypted vector contact memory, an opt-in reply state machine, structured communication strategy packs, a conversational specialist studio, and a referral coordinator. It is engineered as one cohesive initiative after Phases A–C stabilize rather than stitched together piecemeal.

### 6.1 Requirements for unattended operation

1. **Sub-second incremental sync (depends on C1):** The 15-second freshness check, burst message coalescing, and immediate owner-takeover interruption depend on sub-second snapshot latency and bounded disk retention.
2. **Complete native-send loop and safety stops (depends on A1, A2, A3):** Automated private quotes, group `@mentions`, and friend approvals with remarks/labels require 7-state receipts, real-client verification baselines, and `outcome_unknown` manual review.
3. **Observable alerts, diagnostics, and encryption at rest (depends on B1, B5, B6):** Pending approvals, pause alerts, and account-change warnings must surface via desktop notifications; persisted contact memory must reuse application-lock encryption.

[D1–D6 are implemented in source](phase-d-handoff.md). The existing [manual review and owner intervention checks](./phase-d-prerequisite-review.md) do not establish readiness for unattended operation.

### 6.2 Six-Subsystem Breakdown

#### D1. Personal Writing-Style Profiler and Cross-Chat Context Engine
- **Goal:** Avoid generic customer-support phrasing by matching the user's real tone, sentence cadence, punctuation, expressions, and emoji habits for **each specific contact**.
- **Core capabilities:**
  - Extract historical outgoing samples per contact/relationship into an inspectable, editable personal style profile (formality, segmentation, recurring phrasing, address forms, and taboos);
  - **Cross-chat context correlation:** Pull bounded recent messages from related contacts/groups (e.g., 200–320 messages), recent Moments summaries, and key image understandings reusing `ai/insights.py`, `ai/media.py`, and `local_search/`.
- **Estimated size:** `Large`

#### D2. Locally Encrypted Vector Contact Memory (with Pending Review Queue and Health Checks)
- **Goal:** Maintain durable, auditable local facts and relationship context per contact so the assistant avoids repeating questions or confusing relationships.
- **Core capabilities:**
  - **Encrypted vector storage:** Persist contact facts, preferences, commitments, relationship labels, and timelines in encrypted storage + local vector retrieval protected by the B6 application-lock master key;
  - **Pending review queue:** Candidate memories extracted from chats enter a pending queue by default (or opt-in auto-accept per contact) for one-click approve, edit, or reject;
  - **Memory health check & repair:** Scan for conflicting facts, expired commitments, orphaned vectors, or index corruption with one-click repair and snapshot rollback export.
- **Estimated size:** `Large`

#### D3. Per-Contact Assisted-Reply State Machine and Guardrails
- **Goal:** Upgrade `src/wechat_decrypt_tool/ai/auto_reply.py` into an observable, interruptible per-contact assisted-reply state machine.
- **Core capabilities:**
  - **Burst coalescing:** Merge rapid consecutive incoming fragments during a dynamic quiet window before drafting;
  - **15-second freshness re-check & instant interruption:** Re-read the latest snapshot immediately before submitting through `NativeSendService`; discard the draft or yield immediately if the peer sends more messages or the owner replies manually;
  - **Independent reviewer:** Run local rules + a separate lightweight model check to block sensitive commitments (transfers, contracts, privacy leaks), tone drift, or hallucinations, downgrading failures to manual approval with a desktop notification;
  - **Gentle follow-up:** Opt-in daytime-only (e.g., `09:00–22:00`) quiet-window follow-up (6 hours quiet by default), off by default, private chats only, with strict daily caps;
  - **Per-reply negative feedback:** Record structured one-click feedback tags ("Doesn't sound like me", "Too formal", "Shouldn't have followed up", "Misunderstood intent") as per-contact prompt constraints.
- **Estimated size:** `Large`

#### D4. Communication and Negotiation Knowledge Packs (Structured Strategy Cards + Versioned Corpus)
- **Goal:** Capture high-stakes communication scenarios (pricing negotiation, payment follow-up, de-escalation, boundary setting) as composable, rollback-safe structured packs rather than unwieldy prompts.
- **Core capabilities:**
  - Structured strategy cards (triggers, core positions, glossary, evidence templates) managed in a versioned registry supporting enable/disable, per-card withdrawal, and rollback;
  - Local document import (reusing `attachment_service.py` to extract PDF/DOCX/TXT with human review before activation).
- **Estimated size:** `Medium–Large`

#### D5. Conversational Specialist Creation Studio (Plan Agent Studio)
- **Goal:** Let users configure dedicated communication specialists without authoring raw system prompts.
- **Core capabilities:**
  - Up to four guided Q&A rounds capturing relationship, communication goal, forbidden topics, and approval policy into a declarative specialist profile;
  - Built-in templates (cross-team coordination, client follow-up, parent-teacher communication, meeting scheduling) integrated with `frontend/pages/agent.vue` and `src/wechat_decrypt_tool/ai/agent_service.py`.
- **Estimated size:** `Medium–Large`

#### D6. Friend Referral Coordinator and Tiered New-Friend Onboarding
- **Goal:** Build a controlled onboarding and referral workflow atop `NativeFriendService`.
- **Core capabilities:**
  - Tiered friend-request policy: `off` (manual only) / `always` (rule-based approval with remarks and labels) / `agent` (rule match plus separate model evaluation);
  - **Referral coordinator:** Match "Contact A referred Contact B" conversations against incoming friend requests within a 7-day window; request confirmation when identity is ambiguous, pass source remark + referral label through `VerifyUser`, and prepare an approval-gated greeting draft.
- **Estimated size:** `Medium–Large`

---

## 7. Implementation Matrix and Verification Principles

### 7.1 Priority and Status Summary

> **How to read the checklist:** A checked task is complete in source, not certified for live use or distribution. The four G0 gates are not feature tasks. See [delivery status](#delivery-status) for the implemented scope and remaining checks.

#### Pre-Existing Native-Hook Verification Gates (G0)

| ID | Gate | Category | Key Entry Points / Files | Status |
| --- | --- | --- | --- | --- |
| G0-1 | Live read-only `--dry-probe` + `friendDry` self-check on running WeChat `4.1.15.13` | Online read-only probe | `tools/native_abi_probe.py`, `native_send/driver.py` | - [x] [Complete by operator sign-off](g0-acceptance.md#live-retest-after-restart) using the in-app result for one profile. No separate CLI run or cleanup trace. |
| G0-2 | Operator-authorized live text, private quote, group `@mention`, multi-segment interruption, and friend approval | Authorized live WeChat ops | `routers/chat_send.py`, `routers/general.py`, `native_send/` | - [x] [Live owner interruption and quote retest](g0-acceptance.md#live-retest-after-restart) passed alongside [text, group mention, account switch and friend approval](g0-acceptance.md#two-account-check). |
| G0-3 | Real model inference + controlled live auto-reply verification | Real model + live ops | `ai/auto_reply.py`, `routers/auto_reply.py` | - [x] [One complete reply](g0-acceptance.md#two-account-check) and [one interrupted reply](g0-acceptance.md#live-retest-after-restart). Separate [local model checks](g0-acceptance.md#local-models) used synthetic input. |
| G0-4 | Rebuild PyInstaller `wechat-backend.exe` + Electron installer and complete clean installation lifecycle checks | Frozen installer acceptance | `desktop/scripts/build-backend.cjs`, `backend_entry.py`, [Windows installation gate](windows-installer-acceptance.md) | - [x] [Windows Sandbox: 1.7.0 fresh install, 1.6.1 upgrade, installed wizard and both default uninstalls](windows-installer-acceptance.md#notebook-launch-and-profile-migration). The host block and subsequent source changes are separate. |

#### Phased Feature Matrix

| ID | Phase | Feature | Reference Basis (`WeFlow` / `WeCue`) | Key `xwechat` Files | Size | Dependencies | Status |
| --- | --- | --- | --- | --- | --- | --- | --- |
| **A1** | Phase A (P0) | Private quote replies, group `@mentions`, per-chat drafts, and UIA copy cleanup | `ChatPage` quote/mention UX and draft isolation; native protocol support | `MessageInputWorkspace.vue`, `ChatOverlays.vue`, `useChatEditing.js`, `frontend/pages/chat/[[username]].vue`, `AutoReplySettings.vue`, `AutoReplyControl.vue` | Small–Medium | None (backend ready) | - [x] Source complete. [Quotes, mentions and drafts](../frontend/tests/chat-phase-a-messaging.test.js). |
| **A2** | Phase A (P0) | 7-state receipt pill, `outcome_unknown` manual review, and immediate post-send sync | 7-state receipt UI, `wechat:messaging` `reviewOperation` | `routers/chat_send.py`, `native_send/ledger.py`, `native_send/service.py`, `MessageList.vue`, `MessageInputWorkspace.vue`, `useChatMessages.js`, `useSnapshotRefresh.js` | Medium | A1 | - [x] Source complete. [Receipts and manual review](../frontend/tests/chat-send-receipt-review.test.js). |
| **A3** | Phase A (P0) | Friend request approval with remarks and labels (`remark` / `labels`) | `native-friend.js` `constructRequest` `remark`/`labels` | `routers/general.py`, `native_send/friend_service.py`, `native_send/models.py`, `frontend/pages/contacts.vue`, `useApi.js` | Small | None | - [x] Source complete. [Confirmation, remarks and labels](../frontend/tests/contacts-friend-verification.test.js). |
| **A4** | Phase A (P0) | Group member sidebar search, counts, `@mention` shortcut, and sender filter | `chat:getGroupMembersPanelData`, `chatGroupDirectory.js` | `routers/chat.py`, `routers/chat_contacts.py`, `GroupMembersSidebar.vue`, `useChatSearch.js`, `frontend/pages/chat/[[username]].vue` | Small | A1 | - [x] Source complete. [4/4 manual checks](phase-b-handoff.md#b3-a4-and-a5-source-walkthrough), [member sidebar](../frontend/tests/group-members-sidebar.test.js) and [sender filter](../frontend/tests/chat-sender-filter.test.js). |
| **A5** | Phase A (P0) | Chat micro-interactions (emoji picker, privacy whitelist, message inspector, copy image/save media, collapsible sign-ups, quote layout) | `wechat-emojis`, privacy whitelist, message inspector, sign-up collapse, `quoteLayout` | `MessageInputWorkspace.vue`, `MessageContent.vue`, `ChatOverlays.vue`, `usePrivacyText.js`, `SettingsDialog.vue`, `desktop/src/main.cjs`, `desktop/src/preload.cjs` | Medium | None | - [x] Source complete. [6/6 manual checks](phase-b-handoff.md#b3-a4-and-a5-source-walkthrough). [Emoji](../frontend/tests/chat-phase-a-messaging.test.js), [layout](../frontend/tests/message-content-ux.test.js), [privacy](../frontend/tests/privacy-whitelist.test.js), [inspector](../frontend/tests/message-info-dialog.test.js) and [media](../desktop/tests/chat-media-actions.test.cjs). |
| **B1** | Phase B (P1) | Native desktop new-message notifications (allow/block lists, quiet hours, click routing) | `systemNotificationService.js`, `NotificationWindow.js` | `snapshot_events.py`, `snapshot_refresh.py`, `desktop/src/ai-notifications.cjs`, `desktop/src/chat-notifications.cjs`, `desktop/src/main.cjs`, `desktop/src/desktop-settings.cjs`, `SettingsDialog.vue` | Medium | A5, C1 | - [x] [Windows development checks passed](phase-b-handoff.md#b1-b2-and-b6-windows-acceptance). |
| **B2** | Phase B (P1) | Desktop tray and window ergonomics (silent startup, close choices, chat popouts, global shortcuts) | `app:setLaunchAtStartup`, `window:confirmCloseRequested`, `openSessionChatWindow` | `desktop/src/main.cjs`, `desktop/src/preload.cjs`, `desktop/src/desktop-settings.cjs`, `SettingsDialog.vue`, `SessionListPanel.vue`, `frontend/pages/chat/[[username]].vue` | Medium | B1 | - [x] [Windows development checks passed](phase-b-handoff.md#b1-b2-and-b6-windows-acceptance). |
| **B3** | Phase B (P1) | Two-stage conversation details and relationship statistics drawer | `chat:getSessionDetailFast`, `chat:getSessionDetailExtra` | `routers/chat.py`, `routers/chat_contacts.py`, `ContactProfileCard.vue`, `SessionDetailDrawer.vue`, `frontend/pages/chat/[[username]].vue` | Small–Medium | None | - [x] Source complete. [7/7 manual checks](phase-b-handoff.md#b3-a4-and-a5-source-walkthrough). Installed drawer acceptance remains open. |
| **B4** | Phase B (P1) | Local scheduled sends and multi-part send queues (with two-stage reminders and safety gates) | `CuePage` scheduled, multi-part, and reminder queues | `native_send/scheduler.py`, `routers/scheduled_send.py`, `api.py`, `MessageInputWorkspace.vue`, `frontend/pages/matters.vue` | Medium | A1, A2, G0-2 | - [x] [Source acceptance passed](./phase-b-handoff.md#b4-live-delivery). [Windows and package evidence](./phase-b-handoff.md#b4-acceptance-evidence); installation pending. |
| **B5** | Phase B (P1) | Running directory discovery, four-step connection wizard, error reference, and redacted diagnostics | `WechatConnection.exe`, `WechatConnectionPanel.js`, `ErrorReferencePage.js`, `performanceDiagnostics` | `wechat_detection.py`, `routers/system.py`, `frontend/pages/connection.vue`, `frontend/pages/decrypt.vue`, `ErrorNotice.vue`, `desktop/src/ai-diagnostics.cjs` | Medium | G0-1 | - [x] [Source acceptance passed](phase-b-handoff.md#b5-source-acceptance). |
| **B6** | Phase B (P1) | Password-based application lock | `auth:enableLock`, `auth:unlock` | `desktop/src/app-lock.cjs`, `desktop/src/main.cjs`, `desktop/src/preload.cjs`, `desktop/src/desktop-settings.cjs`, `SettingsDialog.vue` | Medium | B2 | - [x] [Windows development checks passed](phase-b-handoff.md#b1-b2-and-b6-windows-acceptance). Real idle and locked restart passed. |
| **C1** | Phase C (P1) | Incremental snapshot refresh and automatic `generation-*` retention / GC | Low-latency verified snapshot architecture | `independent_snapshot.py`, `snapshot_refresh.py`, `snapshot_registry.py`, `storage_service.py`, `routers/storage.py`, `StorageSettings.vue` | Medium–Large | None | - [x] [Accepted by the operator](phase-c-handoff.md#c1-acceptance-decision). All 40 markers archived once, three generations retained. Occasional latency above one second is accepted for daily use. |
| **C2** | Phase C (P2) | Optional export enhancements (WeClone CSV, compact JSON, resumable export queue, Word/PDF minutes) + browsing refinements | `exportWorker.js`, `export:jobs:*`, `cue:makeLocalDocument` | `chat_export_service.py`, `chat_incremental_export.py`, `routers/chat_export.py`, `ChatExportDialog.vue`, `GlobalExportDialog.vue`, `frontend/pages/sns.vue` | Medium | None | - [x] Source complete. [Windows QA R2 accepted](phase-c-handoff.md#c2-installed-qa-acceptance); queue controls accepted on prior evidence. |
| **D1** | Phase D | Personal writing-style profiler and cross-chat context engine | `replyInsightsWorker.js`, `ReplyAssistant` style and cross-chat context | `src/wechat_decrypt_tool/ai/`, `src/wechat_decrypt_tool/local_search/` | Large | C1, B3 | - [x] [Writing style and scoped draft preview](phase-d-handoff.md#d1-local-writing-style). |
| **D2** | Phase D | Locally encrypted vector contact memory (review queue + health checks & repair) | `contact-memory` (`sqlcipher` + `vec0`), review queue and repair | `src/wechat_decrypt_tool/ai/contact_memory/`, `src/wechat_decrypt_tool/local_search/` | Large | B6, D1 | - [x] [Encrypted storage, review, repair and rollback](phase-d-handoff.md#d2-encrypted-contact-memory). |
| **D3** | Phase D | Per-contact assisted-reply state machine (coalescing, 15s freshness, independent reviewer, gentle follow-up, negative feedback) | `reply:*`, `wechat:messaging`, `agentRunWorker.js` | `src/wechat_decrypt_tool/ai/auto_reply.py`, `src/wechat_decrypt_tool/routers/auto_reply.py`, `AutoReplySettings.vue`, `AutoReplyControl.vue` | Large | A1, A2, B1, C1, G0-2, G0-3, D1, D2 | - [x] [Opt-in assisted replies and manual approval](phase-d-handoff.md#d3-per-contact-assisted-replies). No unattended live acceptance. |
| **D4** | Phase D | Communication and negotiation knowledge packs (strategy cards, versioned corpus, rollback) | `negotiation/`, `communication-knowledge/`, `cue:importDocument` | `src/wechat_decrypt_tool/ai/knowledge_packs/`, `src/wechat_decrypt_tool/routers/ai_knowledge.py`, `attachment_service.py`, `frontend/pages/library.vue` | Medium–Large | D2, D3 | - [x] [Versioned knowledge packs, human-reviewed imports and rollback](phase-d-handoff.md#d4-communication-packs). |
| **D5** | Phase D | Conversational specialist creation studio (Plan Agent Studio) | `AgentCreationPage.js`, `create-communication-agent` | `src/wechat_decrypt_tool/ai/agent_studio.py`, `src/wechat_decrypt_tool/ai/agent_service.py`, `frontend/pages/agent.vue`, `AgentStudioDialog.vue` | Medium–Large | D1, D3, D4 | - [x] [Four-step specialist creation and approval policy](phase-d-handoff.md#d5-specialist-studio). |
| **D6** | Phase D | Friend referral coordinator and tiered new-friend onboarding | `wechat:friends` (`off/always/agent`), referral coordinator | `src/wechat_decrypt_tool/ai/referrals.py`, `src/wechat_decrypt_tool/ai/referral_policy.py`, `src/wechat_decrypt_tool/routers/ai_referrals.py`, `frontend/pages/contacts.vue` | Medium–Large | A3, D2, D3, G0-2 | - [x] [Opt-in referrals, confirmation and first greeting](phase-d-handoff.md#d6-referrals). |

### 7.2 Verification Categories and Engineering Redlines (Per `AGENTS.md`)

For every change and milestone handoff, record verification evidence, scope, untested cases, and boundaries separately across the five categories below — never collapsing them into a single "fully verified" claim:

1. **Automated tests (mocks / fixtures):**
   - Backend: `.venv\Scripts\python.exe -m pytest -q` (covering endpoint contracts, error codes, permission boundaries, and edge-case regressions);
   - Frontend: `npm test` inside `frontend/` (`node --test` + `vitest`);
   - Desktop: `desktop/tests/*.test.cjs` and `node --check`.
2. **Offline binary and static checks (zero process attachment):**
   - Whenever `src/wechat_decrypt_tool/native_send/agents/` or `src/wechat_decrypt_tool/native_send/profiles/` changes, regenerate and verify `manifest.json` SHA-256 digests and run `tools/native_abi_probe.py --dll <Weixin.dll> --offline` to confirm all anchors and template renders pass.
3. **Online read-only probes (zero writes, zero messages sent):**
   - When modifying directory discovery (B5) or channel self-checks, run `--dry-probe` / discovery checks against a running WeChat client and explicitly record zero messages sent, zero friends approved, and clean detach.
4. **Authorized live WeChat operations & real model inference (recorded separately):**
   - For sending, quoting, group `@mentions`, friend approval with remarks/labels, scheduled sends, or auto-replies, record live WeChat results separately against an operator-authorized target (such as `filehelper` or an explicit test request);
   - For AI summaries, style profiles, independent review, or assisted replies, record real model inference quality separately from live delivery results.
5. **Frozen installer acceptance (Windows x64):**
   - When dependencies, Electron main/tray/native modules (`frida`), or packaged resources change, rebuild PyInstaller `wechat-backend.exe` and the Electron installer and verify startup, channel self-test, notifications/tray, and core workflows in the packaged environment.

#### Phase B candidate check

**2026-12-12 UTC.** The new [Windows candidate](windows-installer-acceptance.md#phase-b-windows-candidate) is for testing, not a release. The [stock desktop and extracted Setup evidence](phase-b-handoff.md#stock-zip-and-extracted-setup-checks) supersedes earlier results for the current build. Each checkpoint reports its own totals.

1. **Automated:** 2,679 passes: 468 default Python, 290 tools, 91 frontend Node, 1,554 Vitest and 276 desktop Node. Nuxt generated 45 routes. Chunk size, plugin timing, annotation and external server cache driver warnings were recorded. The static UI was tested, not a separate SSR deployment.
2. **Read-only Windows:** the directory check found one candidate and the stock ZIP prefilled its path. A running process and visible client window did not establish an account match or native send readiness. This was neither G0-1 nor G0-2. No live send or friend action was performed.
3. **B4:** the real minute picker and both reminder stages passed across a full 15-minute window. The details view updated within 853 ms of the deadline. This did not test Windows banners. The offline scheduler rejects stale claims, uncertain outcomes and damaged receipt histories. At that checkpoint it was not connected to the app. The [later source run](phase-b-handoff.md#b4-live-delivery) verified delivery.
4. **Distribution:** the stock ZIP now shuts down cleanly on disposable profiles. The app can [reuse source data](windows-installer-acceptance.md#first-installation-versus-a-clean-profile). Installing for the first time on that PC is a continuity test, not a replacement for clean-machine, upgrade and uninstall checks. No installer ran.
5. **Scope:** No new C or D work, model run or publication was included.

#### Isolated follow-up — 2026-12-12 UTC

The local report is `tmp/acceptance-20261212-1055/source-checkpoint.json`. The earlier [source checkpoint](#source-checkpoint--2026-12-12-utc) is separate. Counts are not cumulative. This follow-up used temporary profiles, not the daily installation or a live account.

1. **Automated:** 2,650 tests passed: 449 default Python, 288 in `tools/tests`, 91 frontend Node, 1,546 Vitest and 276 desktop Node. Nuxt generated 45 routes. Build warnings included chunk size, plugin time, an annotation and an unresolved server cache driver treated as external (`nuxt-lock.err`). The static UI was exercised; a separate SSR deployment was not tested. The interrupted `tools-session` process returned 1 and is excluded.
2. **Desktop and local data:** [B1–B6](phase-b-handoff.md#notification-and-lock-regressions) cover popup isolation, popouts, detail statistics, reminder queue recovery, diagnostic privacy and lock maintenance. A continuous API-to-Edge check displayed the due reminder after 1,001 ms. The last three full date-picker runs ended early. [C1](phase-c-handoff.md#c1-unobstructed-timing-and-the-larger-fixture) preserved 120 writes in ten updates. The staged UI met the one-second target on the 785 MiB fixture and missed it on the 1,594 MiB fixture. A separate [ZIP migration](windows-installer-acceptance.md#local-isolation-and-early-exit-reporting) retained 602 messages after restart.
3. **Live operations:** no discovery probe, live message, friend approval or unattended reply was attempted. G0-1 and G0-2 were open at this checkpoint. See the [subsequent sign-off](g0-acceptance.md).
4. **Real local inference:** [C2](phase-c-handoff.md#c2-cited-minutes-and-classification) used 60 calls for 12 verified files and 64 additional calls for classification. The two models missed five classifications in total. This is not G0-3 or evidence that [Phase D](phase-d-prerequisite-review.md#phase-d-entry-decision) is ready.
5. **Windows:** [G0-4](windows-installer-acceptance.md#local-isolation-and-early-exit-reporting) remains open. Resource comparison and source execution are not a frozen app, clean installation, upgrade or uninstall. No installer ran. The [interpreter interruptions](windows-installer-acceptance.md#local-interpreter-interruptions) are unresolved.

#### Source checkpoint — 2026-12-12 UTC

Local evidence: `tmp/acceptance-20261212-0736/source-checkpoint.json`. The [interrupted interpreter runs](windows-installer-acceptance.md#local-interpreter-interruptions) are not counted as passes.

1. **Automated:** 2,612 tests passed: 448 in the default Python suite, 280 in `tools/tests`, 91 frontend Node, 1,523 Vitest and 270 desktop Node. Nuxt generated 45 routes. The following checks are separate.
2. **Offline and isolated:** [A1/A4/A5](phase-b-handoff.md#phase-a-browser-acceptance-and-member-counts), [B1–B6](phase-b-handoff.md#december-12-isolated-acceptance) and [785 MiB refresh](phase-c-handoff.md#c1-display-latency-after-the-snapshot-read-change) used disposable profiles. [120 additional commits](phase-c-handoff.md#cold-recovery-and-120-additional-writes) passed across seven cold starts, not in one uninterrupted process. [Edge folder checks](phase-c-handoff.md#c2-edge-directory-picker-and-baseline-errors) covered 601 messages, four managed files and their baseline. [Two accounts, a ZIP conflict and two failed save acknowledgements](phase-c-handoff.md#c2-browser-save-status-and-progress-ownership) were retested in browser-private directories, not through the native picker. [Moving a completed ZIP](phase-c-handoff.md#c2-output-migration-and-cold-restart) covered 602 messages. No native agents or version profiles changed in these repairs.
3. **Live read-only probe:** not run. No new compatibility or live discovery claim.
4. **Real inference:** two local models, short, long and unresolved synthetic inputs, [12 DOCX/PDF outputs](phase-c-handoff.md#c2-unresolved-discussions-and-evidence-preserving-merges). Each model also passed [seven of eight unseen classification cases](phase-c-handoff.md#c2-eight-unseen-cases) in a separate check without file export. The [earlier owner-intervention check](phase-d-prerequisite-review.md#owner-intervention-and-local-inference) had zero submissions. **Live WeChat:** no sends or friend operations. This run did not verify [unattended operation](phase-d-prerequisite-review.md#phase-d-entry-decision).
5. **Windows distribution:** the [earlier stock ZIP](windows-installer-acceptance.md#stock-zip-lifecycle-initial-failure) failed backend shutdown. Source and unpacked shell checks do not qualify a current frozen build, installer or release.

#### Cross-Phase Engineering Redlines

- **Never auto-resend on unknown outcomes:** Across manual sends, scheduled/multi-part queues (B4), and assisted replies (D3), `outcome_unknown` is never success and must never trigger automatic retry; retain drafts, original context, and `needs_review` state for manual resolution.
- **Explicit errors for configuration and data failures:** Defaults apply only to missing configuration. Corrupted settings, invalid passwords, read/write failures, and unsupported native attachment sends (`422`) must raise explicit errors at their source and surface through existing error states without silent degradation, empty `catch` blocks, or fake empty lists.
- **Centralized boundary validation and least privilege:** All send, probe, friend-approval, scheduling, and diagnostics-export endpoints retain `Depends(local_only)` even when remote LAN mode is enabled, never exposing local WeChat injection or sensitive credentials. Logs and diagnostics exports are strictly redacted with zero message text or credential leakage.
- **Small incremental changes and full-chain cleanup:** Clean up obsolete copy, state fields, and dedicated tests whenever a capability changes; keep repository documentation and GitHub presentation in English while preserving natural Chinese UI copy inside the application.
