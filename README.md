<p align="center">
  <img src="frontend/public/logo.png" alt="xwechat Logo" width="160" />
</p>

<div align="center">

# xwechat

**A local Windows WeChat 4.x data browser, archive, export, and AI workspace — developed purely as a personal hobby for recreational exploration and technical learning**

[![Version](https://img.shields.io/badge/Version-2.0.0-0A7E5C)](https://github.com/gongyuanshen/xwechat/releases/tag/v2.0.0)
[![Platform](https://img.shields.io/badge/Platform-Windows%2010%20%2F%2011%20(x64)-0078D6?logo=windows&logoColor=white)](https://github.com/gongyuanshen/xwechat)
[![Python](https://img.shields.io/badge/Python-3.11+-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Node.js](https://img.shields.io/badge/Node.js-22.12+-339933?logo=nodedotjs&logoColor=white)](https://nodejs.org/)
[![Vue.js](https://img.shields.io/badge/Frontend-Nuxt%204%20%2F%20Vue%203-4FC08D?logo=vuedotjs&logoColor=white)](https://vuejs.org/)
[![License](https://img.shields.io/badge/License-Personal%20Hobby%20Only-lightgrey)](#disclaimer-and-strict-prohibition-on-commercial-use)

<p><strong>English</strong> · <a href="README.zh-CN.md">简体中文</a></p>

<br />

> **Non-commercial notice**: This is a **personal hobby project for entertainment and technical learning**, created solely for personal study and experimentation. It **involves no financial gain, commercial operations, or paid services**. Any commercial use or resale is strictly prohibited.

> **v2.0.0 Native-Hook Edition — Breaking Change & Risk Boundary**
>
> Starting with **v2.0.0**, `xwechat` removes the legacy zero-injection UIA (`standard`) and `minimized_silent` click-automation sending modes (along with image/file sending and the legacy local Laya classifier) and adopts a **Frida native-hook channel** (`src/wechat_decrypt_tool/native_send/`) for background text delivery, private quotes, group `@mentions`, 7-state receipts, and native friend-request approval (`VerifyUser`).
> - It attaches briefly to `Weixin.dll` using `frida` inline hooks and `NativeFunction` dispatch, and **implements no anti-tamper stealth, `.text` CRC bypass, or evasion**.
> - Process injection and inline hooking carry real **account-restriction, client-crash, and WeChat-version-breakage risks** (primary target: Windows WeChat `4.1.15.13`), and bundled `frida` binaries may trigger Windows Defender / antivirus alerts.
> - **Image and file sending are explicitly unsupported in v2.0.0** (`HTTP 422 WECHAT_NATIVE_ATTACHMENT_UNSUPPORTED`) with no UIA fallback.
> - **Looking for the legacy zero-injection v1.7.0 edition?** Its source code is preserved on [`archive/v1.7-uia`](https://github.com/gongyuanshen/xwechat/tree/archive/v1.7-uia), and its installers plus archived `README-v1.7.0.md` are available on the [`v1.7.0` Release](https://github.com/gongyuanshen/xwechat/releases/tag/v1.7.0).

</div>

---

## About the project

**xwechat** is an unofficial Windows desktop tool for organizing, backing up, searching, exporting, and analyzing your personal WeChat 4.x records. It combines an Electron desktop shell (`desktop/`), a Nuxt 4 / Vue 3 interface (`frontend/`), and a local Python 3.11 FastAPI backend (`src/wechat_decrypt_tool/`).

Database decryption, incremental snapshot synchronization, application password locking, local OCR, local semantic indexing, and local speech-to-text all run on your computer. **“Local data processing” does not mean every feature works offline**: configured remote AI endpoints (including ChatGPT plan sign-in) receive the materials required for the requested task; model downloads, optional web search, media fetches, and external links also require network access.

This project is designed for record viewing, personal archiving, technical study, and controlled desktop workflows — not as a full replacement for the official WeChat client. The application UI is currently in Chinese; control and menu names in this README are English translations of the labels displayed in the app.

[What changed from v1.7.0](#what-changed-from-v170-to-v200) · [Features](#feature-overview) · [Quick start](#quick-start) · [Desktop & app lock](#desktop-workspace-notifications-and-application-lock) · [Native-hook sending](#native-hook-sending-scheduled-queues-and-friend-approval) · [AI & speech](#ai-services-agent-assisted-replies-and-local-speechsearch) · [Run from source](#run-from-source) · [Windows packaging](#windows-packaging) · [Known limitations](#known-limitations) · [Documentation](#documentation)

---

## What changed from v1.7.0 to v2.0.0

`v2.0.0` is a major architectural release covering **Phases A–D**, the **Native-Hook transition**, and full-stack responsiveness hardening. Compared with `v1.7.0`, several legacy features were deliberately removed while a wide set of new capabilities were added.

### Removed or discontinued since v1.7.0

| Removed / discontinued item | Previous behavior (v1.7.0) | Current behavior in v2.0.0 |
| --- | --- | --- |
| **`standard` (UIA foreground) sending** | Activated the WeChat window, searched chats via UI Automation (`uiautomation`), and pasted/clicked to send (`wechat_qt_ui.py`) | **Removed** (including `uiautomation` dependency and `SendModeSettings.vue`). Replaced by background Frida native text sending (`native_send`). |
| **`minimized_silent` click sending** | Posted mouse clicks to an already-open minimized WeChat window (`wechat_silent_send.py`) | **Removed**. Replaced by direct `wxid` / `@chatroom` native background sending without requiring the target chat to stay open. |
| **Image and file sending** | Sent PNG/JPEG images and files through the UIA attachment picker (`image_send_confirmation.py`) | **Explicitly unsupported**. `/api/chat/send/image` and `/api/chat/send/file` fail fast with `HTTP 422` (`WECHAT_NATIVE_ATTACHMENT_UNSUPPORTED`); there is no UIA fallback. |
| **Local Laya intent-classifier engine** | Bundled download/import/status routes and local classifier runtime (`ai/insight_local*.py`, `ai/laya_runtime.py`) | **Removed**. Chat portraits and opt-in message intent recognition now use configured AI services under **Settings → AI services**. Earlier history remains readable within its original account. |
| **Legacy UIA/silent docs & v1.7 roadmap** | `docs/wechat-qt-send.md`, `docs/wechat-file-send.md`, `docs/silent-send-design.md`, `docs/custom-dev-roadmap.md` | **Archived** on [`archive/v1.7-uia`](https://github.com/gongyuanshen/xwechat/tree/archive/v1.7-uia) and the [`v1.7.0` Release](https://github.com/gongyuanshen/xwechat/releases/tag/v1.7.0) (`README-v1.7.0.md`). |

### Major additions and upgrades in v2.0.0

1. **Frida native-hook sending, scheduled queues, and friend approval (Phase A + B4)**
   - Background text sending by exact `wxid` / `@chatroom` without stealing focus or switching WeChat windows.
   - Private-chat native quote replies (`type=49, subtype=57`), group `@member` mentions (`notify@all` blocked), 7-state dual-source send receipts, durable SQLite intent ledger (`outcome_unknown` never auto-resent), pacing caps, and process quarantine.
   - Scheduled and multi-part send queues with offline recovery, manual review, and two-stage reminders.
   - Native friend-request approval (`VerifyUser`) with optional remarks and labels, server-side live `FMessageTable` re-reads, and `contact.db` outcome recovery.
2. **Password-only application lock and credential vault (Phase B6)**
   - Local password-only lock sealing database keys, image keys, AI API keys, MCP tokens, and encrypted contact memory in a key-derived vault.
   - Dedicated sandboxed Electron unlock/settings windows, idle auto-lock, tray and popup withdrawal, OS history masking, HTTP `423` backend gating, password rotation, and locked cold restart.
3. **Desktop shell, notifications, connection wizard, and bundled FFmpeg (Phase B1–B5)**
   - Account-specific desktop new-message notifications (whitelist/blacklist, keyword rules, DND, custom sounds, 5 popup positions, click routing).
   - System tray mute/Settings/close policy, silent startup, global hotkeys, `Ctrl+K` quick switcher, independent chat popout / media-preview / forward-viewer windows, Win11 Mica / liquid-glass / solid material appearance controls, and power-save blocker guard.
   - Four-step **Connection & data preparation** wizard (`/connection`), saved-key verification, 49-entry local error reference, redacted diagnostics export, performance/lag sampler, and bundled `ffmpeg-static` (`ffmpeg.exe`, GPL-3.0) with integrity checks.
4. **Incremental snapshot sync, protected retention GC, and browsing upgrades (Phase C1–C2)**
   - Per-database incremental snapshot refresh with live WAL capture, protected automatic retention GC, contact snapshot diffs, Chromium desktop cache cleanup, and a non-disruptive update banner that preserves reading/search position during background sync.
   - New **Call history** page (`/calls`); emoji picker, per-account privacy blur whitelist, message inspector, image copy/media save, collapsible `#接龙` threads, quote layout selector, group pins, two-stage session detail drawer, sender filters; Moments calendar, anti-delete retention, multi-image lightbox, and interactions view; return-to-chat anchors on favorites, payments, and revokes.
5. **Expanded export suite, cited minutes, annual scope, and scoped MCP (Phase C2)**
   - WeClone CSV and JSONL exports, resumable & scheduled chat export queues, missing-attachment reports, cited Word (DOCX) and PDF meeting minutes, and contact VCF / label / group-member exports plus contact relation graphs.
   - Annual recap custom date/chat scope, exclusions, and async desktop 3D screenshot ZIP export.
   - Per-client MCP scopes, token rotation, and copyable client configuration snippets.
6. **Unified AI services, ChatGPT sign-in, Specialist Studio, and AI Assisted-Reply System (Phase D)**
   - Official browser-based **Sign in with ChatGPT**, per-feature/per-role model routing, usage trends, waiting-task tracking, and local loopback/proxy network diagnostics.
   - Agent saved chat sets, visual summary cards, optional public search, and **Specialist Studio** (4 templates with approval rules that models cannot override).
   - Opt-in AI assisted-reply pipeline: per-contact & relationship writing-style extraction with blind-test preview, encrypted contact memory with local vector retrieval & key rotation, communication knowledge packs (96 built-in cards + reviewed imports), 7-day referral matching, and an approval/interruption reply inbox with independent writer and reviewer models.
7. **Full-stack responsiveness and UX hardening**
   - Moved 67 blocking FastAPI routes and SSE startup scans off the asyncio event loop to prevent UI stalls.
   - Unified Chinese IME composition guards (`Enter`/`Esc`), layered `Escape` modal/hotkey priority, non-blocking `<AppDialogHost>` dialogs replacing native `alert`/`confirm`/`prompt`, bounded LRU chat caching, and shared record-page lifecycle/app-lock isolation.

### Explicit architectural boundaries (intentionally excluded)

- **No anti-detection / stealth**: No custom Frida cloaking, `.text` CRC bypass, kernel drivers, or security/telemetry hooking.
- **No native media / recall / friend-reject hooks**: Image/file/voice/video sending, message recall, friend rejection, and contact profile editing are not implemented in `native_send`.
- **No local message mutation or deletion**: Verified snapshots are strictly immutable; `xwechat` never overwrites or deletes rows inside decrypted chat SQLite databases.
- **Vault scope boundary**: Application lock encrypts stored credentials and contact memory; it does **not** encrypt decrypted chat SQLite databases or local media files on disk.

---

## Feature overview

The table below reflects the current `v2.0.0` source tree. Always distinguish source code, automated tests, live checks, and published installer capabilities.

| Domain | Capabilities in v2.0.0 |
| --- | --- |
| **Connection, decryption & import** | Detect local WeChat accounts; four-step **Connection & data preparation** wizard (`/connection`); scan, save, and verify database and image keys; decrypt WeChat 4.x databases; import account ZIP archives or decrypted directories |
| **Incremental snapshots & storage** | Multi-account switching; per-database incremental refresh with live WAL capture; non-disruptive history update banner; protected retention GC; contact snapshot diffs; separate snapshot, search-index, and Chromium cache cleanup; [storage guide](docs/performance-storage.md) |
| **Chats & browsing** | Private and group chats, images, videos, voice messages, stickers, replies, `#接龙` threads, merged forwards; emoji picker, per-account privacy blur whitelist, message inspector, image copy/media save, group pins, two-stage session detail drawer, sender filters, `Ctrl+K` quick switcher, calendar heatmaps, and independent chat / media / forward windows |
| **Native sending & friend approval** | Frida background text sending by exact `wxid` / `@chatroom`; private quotes and group `@member` mentions (`notify@all` blocked); 7-state receipts and durable idempotency ledger; scheduled and multi-part queues; native `VerifyUser` friend approval with remarks & labels; [design spec](docs/native-hook-send-design.md) |
| **Desktop shell & application lock** | Per-account desktop notifications (filters, keywords, DND, sounds, 5 popup positions); tray mute/close policy, silent startup, global hotkeys, Win11 Mica/liquid-glass appearance, power-save blocker; password-only application lock & credential vault (HTTP `423`); error reference & redacted diagnostics |
| **Unified search & attachments** | Search 7 groups (messages, files, contacts, image OCR text, local materials, favorites, Moments) with exact-row return navigation; attachment browser, document extraction, local RapidOCR; [search guide](docs/unified-search.md) |
| **Personal library, matters & time machine** | Save searches (with rolling dates), original messages, attachments, and editable Agent reports (Markdown/HTML/DOCX); evidence-backed matters with calendar, follow-up windows, and reminders; topic version diffs; cross-year chat time machine; separate application data backup/restore |
| **Contacts, calls, Moments & records** | Contacts (labels, diffs, VCF/label/member exports, relation graph, friend verifications); **Call history** (`/calls`); Moments (calendar, anti-delete retention, multi-image lightbox, interactions, full/incremental export); Favorites, Service accounts, Mini programs, Channels caches, Payments, and Revokes with return-to-chat anchors |
| **Exports, minutes & annual recap** | HTML, JSON, JSONL, WeClone CSV, TXT, Excel; resumable & scheduled export queues; cited DOCX/PDF meeting minutes; complete account archives; “Echoes of Another Realm” 3D annual recap with custom scope/exclusions, PNG posters, offline HTML, and async scene screenshot ZIPs |
| **AI services, Agent & assisted replies** | OpenAI-compatible, Claude Messages, Ollama, LM Studio, and **Sign in with ChatGPT**; per-feature routing, usage trends, network diagnostics; DeepAgents Agent, saved chat sets, visual cards, optional public search, Specialist Studio; per-contact writing style, encrypted contact memory, knowledge packs, referrals, and opt-in reply inbox |
| **Local retrieval, OCR & speech** | Local semantic search (BGE / E5 ONNX + `sqlite-vec`), bundled RapidOCR 3.10.0 CPU OCR, optional NVIDIA CUDA / AMD DirectML acceleration; local speech-to-text (Zipformer CTC, Qwen3-ASR 0.6B CPU/GPU, Turbo) with batch export |
| **MCP integration** | Read-only local HTTP MCP (`http://127.0.0.1:10392/mcp`), optional LAN access, per-client scopes, token rotation, copyable client snippets, and [MCP Copilot Skill](skills/wechat-mcp-copilot/SKILL.md) |

---

## Quick start

### Get the desktop application

Download Windows x64 packages and `SHA256SUMS.txt` from the [Releases](https://github.com/gongyuanshen/xwechat/releases) page:

- **Installer**: Run `xwechat-2.0.0-Setup.exe` and select an installation directory.
- **Portable package**: Extract the full `xwechat-2.0.0-Setup.zip` archive and run `xwechat.exe` from the extracted folder. Keep all files together.

Desktop packages bundle Electron, the frozen Python backend (`frida`, `native_send` agents/profiles, CPU speech runtimes, RapidOCR 3.10.0 CPU OCR components and weights), and static `ffmpeg.exe` (`ffmpeg-static`, GPL-3.0) — no separate Python, Node.js, or FFmpeg installation is required. Optional NVIDIA CUDA and AMD DirectML acceleration packages are managed under **Settings → Advanced settings → Local acceleration** ([measured scope & results](docs/local-acceleration.md)). Speech-to-text and semantic retrieval **model weights must be downloaded or imported separately**. Qwen GPU speech requires a GPU-enabled backend build.

> Packages are not code-signed, and `v2.0.0` bundles Frida binaries (`_frida.pyd` / embedded agent). Windows SmartScreen or antivirus software may display warnings.

### Connect to local data for the first time

1. Keep desktop WeChat running and logged in, then open **Detect local WeChat** or **Connection & data preparation** (`/connection`) on the home page.
2. Verify the detected account and absolute `db_storage` directory path, then scan for or manually enter and validate your database key.
3. After obtaining the key, exit WeChat and copy the account’s complete `db_storage` folder (preserving `.db` and `-wal` files) before running standard decryption for cross-database consistency.
4. Image decryption keys, batch sticker downloads, and speech-to-text are optional and can be configured later.
5. Select the decrypted account to browse, search, export, or configure AI services and application lock in **Settings**.

Opening a chat starts incremental snapshot synchronization for accounts bound to a source directory. When scrolled up reading older messages or inspecting search results, incoming snapshot updates show a non-disruptive update banner instead of snapping you back to the bottom. **If bound to a backup copy, sync only watches that copy**; imported archives without a bound source directory do not auto-sync with live WeChat.

### Import and back up data

- **Import an account backup**: Use **Import backup** on the home page (or **More → Import backup**) with an unextracted account archive ZIP exported by `xwechat`, a decrypted account directory, or a single-account `output` root. Existing accounts with the same name are backed up first.
- **Back up WeChat accounts vs. application data**: **More → Back up WeChat account** archives databases and resources (excluding keys, source paths, and app settings). **Settings → Back up application data** separately backs up and restores application-created matters, folders, notes, reports, saved searches, topic versions, and referenced attachment copies ([backup guide](docs/application-data-backup.md)).

---

## Desktop workspace, notifications, and application lock

### Application lock and credential vault

Configure under **Settings → Application lock**:

- Sets a local application password that derives a vault key sealing database decryption keys, image keys, AI provider API keys, MCP tokens, and encrypted contact memory.
- Uses dedicated sandboxed Electron unlock and lock-settings windows, supports idle auto-lock, password rotation, tray locking, and locked cold startups, and gates backend APIs with HTTP `423` while locked.
- Locking immediately hides sensitive popups/previews, masks OS notification history, and clears open sensitive views while preserving chat drafts across unlock.
- **Boundary**: The vault does **not** encrypt decrypted chat SQLite databases or local media files on disk. See [Phase B handoff (B6)](docs/phase-b-handoff.md#b6-password-only-lock).

### Desktop notifications, windows, and appearance

- **Settings → New message notifications**: Per-account allow/block lists, keyword filters, do-not-disturb schedules, custom local notification sounds, 5 popup screen positions, and click-to-chat routing.
- **Settings → Desktop & runtime**: Launch at startup, close-to-tray behavior, silent startup, global hotkeys, and active-task power-save blocker guard (prevents sleep only while auto-reply, scheduled sends, or export queues are active).
- **Settings → Appearance & material**: Light/dark themes, Win11 Mica / solid background materials, liquid-glass interactive surface controls, and quote layout options.
- **Multi-window workflow**: Open independent chat popout windows, dedicated media-preview and merged-forward viewer windows, and press `Ctrl+K` for quick conversation switching or `Ctrl+Shift+F` for global search.
- **Settings → Diagnostics & performance**: Browse the 49-entry local error reference, record performance/lag samples, and export redacted diagnostics bundles (keys, tokens, and chat text stripped).

---

## Native-hook sending, scheduled queues, and friend approval

In `v2.0.0`, manual chat sending, scheduled/multi-part queues, automatic replies, and friend-request approval run through `src/wechat_decrypt_tool/native_send/` (check live status under **Settings → AI services → Automatic replies**):

- **Background text actions**: Sends plain text, private-chat native quotes (`type=49, subtype=57`), and group `@member` mentions (`notify@all` strictly rejected) by exact `wxid` / `@chatroom` without activating, focusing, or switching the WeChat window.
- **Offline PE structural ABI resolution**: Resolves `Weixin.dll` function RVAs, vtables, and receipt stack-frame layouts from on-disk `.pdata` using `profiles/wechat4_catalog.json` and SHA-256-verified `profiles/manifest.json`. All **52 / 52 anchors** have been verified offline on Windows WeChat `4.1.15.13`.
- **Fail-closed safety chain**:
  - Verifies active `db_storage` file handles via an isolated pure-Python subprocess (`identity_probe_worker.py`) and double-reads the live logged-in `wxid` in `Weixin.dll` memory before every commit.
  - Runs short-lived `attach → execute → drain → detach` sessions, persists intents in a durable SQLite ledger (`outcome_unknown` is **never** automatically retried), enforces conservative pacing caps, and quarantines the target PID if hook draining fails.
  - Correlates 7 coroutine-safe Frida receipt hooks with local decrypted snapshot observations for 7-state send receipts and manual review.
- **Scheduled and multi-part send queues**: Schedule one-off or segmented messages directly from the chat input toolbar with scoped queues, offline recovery, manual review on uncertain outcomes, and two-stage desktop reminders.
- **Native friend-request approval (`VerifyUser`)**: Approve incoming friend requests in **Contacts** with optional remarks and labels. Re-reads `FMessageTable` and `contact.db` server-side immediately before commit (never trusting client-supplied `ticket` values), enforces a 10/hour limit, and supports `contact.db` outcome recovery.
- **Attachments unsupported**: `/api/chat/send/image` and `/api/chat/send/file` intentionally fail with `HTTP 422` (`WECHAT_NATIVE_ATTACHMENT_UNSUPPORTED`).

See [Native hook send design](docs/native-hook-send-design.md) and [G0 acceptance record](docs/g0-acceptance.md).

---

## Browsing, search, exports, and annual recap

- **Sidebar & navigation**: Customize pinned sidebar items under **More → Edit pinned items** (shared across accounts). Use the search bar above the chat list for [all 7 unified search groups](docs/unified-search.md), `Ctrl+F` inside a conversation, and **Files** for attachment browsing and OCR.
- **Chat & record pages**: Includes emoji picker, per-account privacy blur exceptions (**Settings → Chat & privacy**), message inspector, image copy/media save, collapsible `#接龙` threads, group pins, two-stage session detail drawer, sender filters, **Call history** (`/calls`), **Moments** (calendar, anti-delete retention, multi-image lightbox with keyboard navigation, interactions), and return-to-chat anchors on Favorites, Payments, and Revokes.
- **Personal library, matters & time machine**: Save search filters, original messages, attachment copies, and editable Agent reports (exportable as Markdown, HTML, or DOCX) under **More → Local Folders** ([guide](docs/personal-library.md)). Track evidence-backed deadlines with calendar view and reminders under **More → Matters** ([guide](docs/matters.md)), and compare messages across years in **More → Chat time machine** ([guide](docs/time-machine.md)).
- **Record exports & cited minutes**: Export selected chats in **HTML, JSON, JSONL, WeClone CSV, TXT, or Excel**, generate cited **Word (DOCX) / PDF meeting minutes**, and manage resumable or scheduled export jobs under **More → Export jobs**. Contact exports support VCF, labels, and group members. Archive SHA-256 manifests verify integrity (not author identity); the export API also supports WEC1 whole-package encryption with an explicit 32-byte key.
- **“Echoes of Another Realm” annual recap**: Open **More → Annual summary**, choose custom date ranges, chat scope, and exclusions, export anonymous-by-default **PNG posters** or **offline HTML archives**, or capture async single/all-chapter desktop 3D scene screenshot ZIPs. Verify actual outputs before sharing.

---

## AI services, Agent, assisted replies, and local speech/search

### Unified AI services and ChatGPT sign-in

Configure under **Settings → AI services → Model services**:

- Add OpenAI-compatible or Claude Messages endpoints, connect local LM Studio / Ollama servers, or use **Sign in with ChatGPT** (official Windows system-browser sign-in; signing in, enabling plan usage, saving models, and granting per-feature data sharing are separate explicit steps).
- Pin default text, vision, and independent reviewer models globally or per feature/role. Run the built-in **loopback & system proxy preflight** when troubleshooting connectivity, and track reported consumption under **Usage records** and **Usage trends** (always rely on provider billing for authoritative usage). See [Unified AI services](docs/unified-ai-services.md).

### Agent and Specialist Studio

Built on **DeepAgents** for read-only analysis scoped to the active account:

- Launch from **Agent** in the sidebar (choosing all readable chats, **saved chat sets**, specific chats, or a **saved topic version**) or the chat page’s right-side AI panel.
- Combines keyword and local semantic retrieval, inspects local images, OCR text, and TXT/Markdown/CSV/PDF/DOCX/XLSX/PPTX attachments, coordinates subtasks, renders visual summary cards, supports optional public search, cites original messages with jump-to-source previews, computes counts/rankings deterministically, and supports follow-up instructions, stop, and resume.
- **Specialist Studio**: Create task-specific specialists from 4 templates with explicit approval rules that models cannot override.

### AI Assisted-Reply System and automatic replies

Managed under **Settings → AI services → Automatic replies** and the in-chat reply workspace (disabled by default):

- **Personal writing style & blind test (D1)**: Extract per-contact and relationship tone/cadence cues from outgoing history, correlate cross-chat context, and compare draft previews before enabling sending.
- **Encrypted contact memory (D2)**: Store human-reviewed per-contact memory entries encrypted under the application lock key, with local vector retrieval, health checks, snapshots, and key rotation.
- **Communication packs & referrals (D4 / D6)**: Enable built-in strategy cards (96 cards) or reviewed document imports per account, and match explicit 7-day referrals with optional independent review.
- **Reply inbox & safety stops (D3)**: Opt in per conversation with separate writer and independent reviewer models, owner-interruption detection, manual approval/withdrawal inbox, and durable submission evidence. Uncertain send outcomes pause the conversation for manual review and never auto-retry; app restarts require explicit re-activation.
- **Boundary**: Existing development and isolated QA checks do **not** establish readiness for unattended operation; see [Phase D handoff](docs/phase-d-handoff.md) and [Phase D prerequisite review](docs/phase-d-prerequisite-review.md).

### Chat portraits and intent recognition

Select models under **Settings → AI services** and open **Chat portrait** in the chat toolbar. Emotion, intent, closeness tendencies, and MBTI are experimental inferences and should be checked against original messages. **Intent recognition** is disabled by default, excludes your own messages, and requires explicit per-account/per-feature opt-in. (The legacy local Laya classifier was removed in v2.0.0.)

### Local semantic search and local acceleration

Download and enable an embedding model (BGE Small/Base Chinese or multilingual E5 Small ONNX + `sqlite-vec`) under **Settings → AI services → Local retrieval** for incremental background per-account indexing. CPU works by default; optional NVIDIA CUDA (retrieval) and AMD DirectML (retrieval & OCR) components are managed under **Settings → Advanced settings → Local acceleration** ([measured scope & acceptance](docs/local-acceleration.md)).

### Local speech-to-text

Download and select a model under **Settings → Speech-to-text**, then transcribe individual voice messages or run batch transcription and WAV/MP3 audio/transcript export from the chat toolbar:

| Model | Approximate size | Hardware and characteristics |
| --- | ---: | --- |
| Zipformer CTC | 29 MB | Default CPU model; lightweight for short Chinese/English voice clips; output has no punctuation |
| Qwen3-ASR 0.6B · CPU | 2.03 GB | CPU; higher Chinese transcription accuracy; 16 GB RAM recommended |
| Qwen3-ASR 0.6B · GPU | 1.58 GB | NVIDIA GPU; requires Qwen GPU runtime components |
| Turbo | 1.6 GB | Supports CPU / NVIDIA GPU; prioritizes speed |

Native WeChat transcriptions are preserved and distinguished from local transcription outputs.

---

## MCP integration

Configure under **Settings → MCP integration** to connect HTTP MCP clients (default `http://127.0.0.1:10392/mcp`, `Authorization: Bearer <Token>`):

- Supports optional LAN exposure, per-client account/conversation authorization scopes, token rotation, copyable client configuration snippets, and the bundled [MCP Copilot Skill](skills/wechat-mcp-copilot/SKILL.md).
- All MCP tools are strictly read-only and never send WeChat messages. Never paste real Tokens into public configs or bug reports.

---

## Run from source

### Environment and startup

Requirements: **Windows 10/11 x64**, **Python 3.11+** (pinned to `3.11` in `.python-version`), **uv**, and **Node.js 22.12+**.

```powershell
Set-Location <repo-root>

uv sync --locked --extra voice-transcription
npm --prefix frontend ci
npm --prefix desktop ci
npm --prefix desktop run verify:ffmpeg
npm --prefix desktop run dev
```

`dev` launches the Nuxt dev server (from port `3000`), Electron, and the FastAPI backend (from port `10392`) together, wiring the bundled `ffmpeg-static` binary automatically.

To enable Qwen GPU speech runtime dependencies:

```powershell
uv sync --locked --extra voice-transcription --extra voice-transcription-gpu
npm --prefix desktop run dev:gpu
```

`dev:gpu` adds PyTorch/Transformers speech dependencies (not a 3D WebGL switch). To run the backend standalone, execute `uv run --extra voice-transcription main.py` (Swagger UI at `http://127.0.0.1:10392/docs`); standalone backend mode expects FFmpeg and Node.js to be available in the environment.

### Project structure

```text
xwechat/
├── frontend/                   # Nuxt 4 / Vue 3 interface & public frontend tests
├── desktop/                    # Electron main process, app lock UI, packaging scripts & tests
├── src/wechat_decrypt_tool/    # FastAPI backend, native_send (Frida), AI/Agent, snapshots, media & annual stats
├── docs/                       # Architecture specs, topic guides & staged acceptance records
├── skills/                     # Companion Skills for MCP clients
├── tools/                      # Offline ABI probe, verification helpers & public Python tests (tools/tests/)
├── main.py                     # Source backend entry point
├── pyproject.toml              # Python dependencies and version (2.0.0)
└── uv.lock                     # Python dependency lockfile
```

### Verification commands

The root `tests/` directory contains local private Python regression tests and stays excluded from the public repository. Public contributors can run full verification directly from the public tree (`frontend/tests/`, `desktop/tests/`, and `tools/tests/`):

```powershell
# Bundled FFmpeg integrity check
npm --prefix desktop run verify:ffmpeg

# Synthetic AI runtime check (no real model calls)
uv run --locked python tools/verify_ai_runtime.py

# Public Python test suite
uv run --locked --group dev --extra voice-transcription python -m pytest tools/tests

# Frontend & desktop automated tests
npm --prefix frontend test
node --test (Get-ChildItem -LiteralPath .\desktop\tests -Filter *.test.cjs).FullName

# Static frontend generation used by desktop packaging
npm --prefix frontend run generate

# Optional: read-only offline PE ABI verification against a local Weixin.dll (zero process attachment)
uv run --locked python tools/native_abi_probe.py --dll <Weixin-dir>\4.1.15.13\Weixin.dll --offline
```

If you maintain a local private root `tests/` directory:

```powershell
uv run --locked --group dev --extra voice-transcription python -m pytest tests
```

Automated tests, offline PE checks, real model inference, live WeChat operations, and Windows Sandbox installer acceptance verify separate layers and must never be conflated.

---

## Windows packaging

Build the Windows x64 installer and portable ZIP (CPU base build with bundled `frida`, `native_send`, `ffmpeg.exe`, CPU speech runtimes, and RapidOCR 3.10.0 CPU weights):

```powershell
npm --prefix desktop run dist
```

To build with Qwen GPU speech runtime components:

```powershell
npm --prefix desktop run verify:ffmpeg
npm --prefix desktop run build:icon
npm --prefix desktop run build:ui
npm --prefix desktop run build:backend:gpu
npm --prefix desktop run dist:fast
```

`dist:fast` packages existing built UI and backend artifacts without rebuilding them. Outputs are placed in:

```text
desktop/dist/
├── xwechat-2.0.0-Setup.exe
├── xwechat-2.0.0-Setup.zip
└── win-unpacked/
```

CPU and GPU builds share output filenames; archive one variant before building the other. Keep `desktop/package.json`, `desktop/package-lock.json`, `pyproject.toml`, `uv.lock`, and `src/wechat_decrypt_tool/__init__.py` versions synchronized. Packaging disables code signing, uses `--publish never`, and **never publishes to GitHub automatically**.

To inspect and verify the packaged NSIS installer payload byte-for-byte without running it (absolute paths required):

```powershell
node tools/verify_windows_package_payload.cjs <path-to-7z.exe> <repo-root>\desktop\dist\xwechat-2.0.0-Setup.exe <repo-root>\desktop\dist\win-unpacked <new-report-dir>
```

---

## Data directories and upgrading from v1.x

| Run mode | Default data location |
| --- | --- |
| Fresh Windows installation | `%APPDATA%\xwechat` (default output in its `output` subdirectory) |
| Source Electron development build | `%APPDATA%\wechat-data-analysis-desktop` (default output in its `output` subdirectory) |
| Standalone Python backend | `output` under the current working directory |

Installed builds check `%APPDATA%\xwechat` first and reuse `%APPDATA%\wechat-data-analysis-desktop` if only the legacy directory contains state. Custom output directories configured in Settings and `WECHAT_TOOL_DATA_DIR` / `WECHAT_TOOL_OUTPUT_DIR` remain honored. See [Desktop branding and persistent data directories](docs/desktop-brand-profile.md).

**Upgrading from v1.x to v2.0.0**:

1. Exit the previous application completely from the system tray before installing or extracting `v2.0.0`.
2. **Keep your existing user data directories and configured output directories untouched** — previously decrypted accounts do not need to be re-decrypted.
3. Note that `v2.0.0` removes UIA / `minimized_silent` send modes, image/file sending, and local Laya classifier modules. If you rely on those features, stay on [`v1.7.0`](https://github.com/gongyuanshen/xwechat/releases/tag/v1.7.0).

---

## Known limitations

- **WeChat versions & native-hook risk**: Targets Windows WeChat 4.x (`Weixin.dll`). Offline ABI (52/52 anchors) and live checks target `4.1.15.13`; other WeChat builds may break key scanning, database schemas, or ABI resolution. Inline Frida hooking carries real account-restriction and client-crash risks and includes no anti-tamper stealth.
- **Attachments & unsupported native actions**: Image, file, voice, and video sending, message recall, friend rejection, and contact profile editing are unsupported in `native_send` (`HTTP 422 WECHAT_NATIVE_ATTACHMENT_UNSUPPORTED` for image/file send routes).
- **Snapshot sync timeliness**: Chats read decrypted, verified snapshots by default. Incremental refresh has bounded latency and does not provide cross-database transactions.
- **Application lock scope**: Seals credentials and encrypted contact memory only; decrypted chat SQLite databases and media files on disk remain unencrypted.
- **WXGF & platform support**: Windows x64 only. WXGF decoding uses the bundled `VoipEngine.dll` in an isolated subprocess.
- **Media & 3D annual view**: Media playback/previews depend on image keys, local files, FFmpeg, and WebGL availability.
- **AI accuracy & assisted replies**: Models can hallucinate or misclassify; verify citations and statistics against original messages. Uncertain sends stay pending manual review without auto-retry, restarts require re-activation, and unattended auto-reply is not acceptance-certified.
- **Read-only record pages**: Mini programs, Channels, Payments, Calls, and Revokes inspect local records/caches only and do not run mini programs or transactions.

---

## Documentation

The `docs/` directory includes English architecture/acceptance specifications and Chinese feature guides:

| Guide | Contents |
| --- | --- |
| [Native hook send design](docs/native-hook-send-design.md) | Frida native-hook send & `VerifyUser` architecture, PE ABI resolution, receipts, pacing, and risk boundaries |
| [Engineering roadmap](docs/engineering-roadmap.md) | Phase A–D engineering transformation, delivery status, exclusions (C3), and acceptance boundaries |
| [G0 acceptance record](docs/g0-acceptance.md) · [G0 checklist](docs/g0-windows-checklist.md) | Live native-hook channel, message/friend, and controlled auto-reply acceptance records |
| [Phase B handoff](docs/phase-b-handoff.md) · [Phase C handoff](docs/phase-c-handoff.md) · [Phase D handoff](docs/phase-d-handoff.md) | Desktop shell/app lock (B), incremental snapshot GC & exports (C), and AI assisted-reply system (D) acceptance records |
| [Phase D prerequisite review](docs/phase-d-prerequisite-review.md) | Entry criteria and boundaries before considering unattended assisted replies |
| [Windows installer acceptance](docs/windows-installer-acceptance.md) | Windows Sandbox install, upgrade, uninstall, and payload verification records |
| [Unified AI services](docs/unified-ai-services.md) | Local setup, ChatGPT sign-in, routing, Laya removal, usage tracking, and isolation boundaries |
| [Source development](docs/development-windows.md) | Windows environment, data flow, snapshot synchronization, import/export, and staged acceptance |
| [Chat Agent](docs/chat-agent.md) · [Chat AI](docs/chat-ai.md) · [Chat insights](docs/chat-insights.md) | Standalone Agent, scheduled summaries/alerts, and chat portraits/labels |
| [Local semantic search](docs/local-semantic-search.md) · [Local acceleration](docs/local-acceleration.md) | Embedding models, CPU/CUDA/AMD DirectML acceleration, RapidOCR, and measured acceptance boundaries |
| [AI diagnostics](docs/ai-diagnostics.md) · [UI search QA](docs/ui-search-qa.md) | Model troubleshooting and search verification |
| [Personal library](docs/personal-library.md) · [Unified search](docs/unified-search.md) · [Matters](docs/matters.md) · [Time machine](docs/time-machine.md) · [App data backup](docs/application-data-backup.md) · [Storage](docs/performance-storage.md) | Personal workspace and disk management guides |
| [Annual frames & export](docs/wrapped-frames.md) · [Desktop brand profile](docs/desktop-brand-profile.md) | 3D scene screenshots and persistent data-directory migration |
| [Third-party notices](THIRD_PARTY_NOTICES.md) | Licenses and attributions for bundled FFmpeg (GPL-3.0), Frida, RapidOCR, Lobe Icons, speech, and search components |

Topic guides span multiple development stages. Always check each document’s date, scope, and whether results come from automated tests, source runs, or packaged builds.

---

## Report an issue

Include the application version (or full 40-character `git rev-parse HEAD`), Windows and WeChat versions, reproduction steps, exact timestamp, and complete logs covering at least one minute before and after the problem.

Open **Settings → Advanced settings → Log file → Open log** (or export a redacted bundle from **Settings → Diagnostics & performance**). Remove all keys, Tokens, API keys, and sensitive chat text before uploading, and never upload WeChat databases.

Pull requests should include only relevant source, public tests (`frontend/tests/`, `desktop/tests/`, `tools/tests/`), lockfiles, and public resources. Keep the root `tests/` directory, databases, keys, `.env`, model weights, logs, caches, and build outputs local.

---

## Disclaimer and strict prohibition on commercial use

Before using this project, carefully read and fully understand this statement:

1. **Nature of the project**: This project is the product of personal hobbies, recreational exploration, and technical research. It is **not an official product** and has no affiliation, partnership, authorization, or endorsement from WeChat’s parent company or its related entities.
2. **Commercialization and financial profit are strictly prohibited**:
   - This project is open source and free. **No organization, team, or individual has ever been authorized to sell it, offer paid agency services, charge group-entry fees, or provide commercial customization services**.
   - Use of all or any part of this project’s code for commercial profit or monetization is strictly prohibited.
3. **Use at your own risk**: This project is provided “As-Is,” without any express or implied warranties of availability, stability, or compatibility with WeChat versions. Users bear sole responsibility for data loss, account restrictions, or any other consequences arising from environment changes, protocol changes, process hooking, or improper use.

---

## Acknowledgments and technical sources

Special thanks to the open-source projects and contributors whose work informed this project:

- **[LifeArchiveProject/WeChatDataAnalysis](https://github.com/LifeArchiveProject/WeChatDataAnalysis)**: Upstream basis for WeChat 4.x data processing, annual analysis implementations, and presentation assets.
- **[tswawa/WechatVibe](https://github.com/tswawa/WechatVibe)**: Reference for chat profiling, emotion, intent, and tentative MBTI inference. This project implements its own analysis services, prompts, and interface.
- **[hicccc77/WeFlow](https://github.com/hicccc77/WeFlow)**: Reference for local chat export, media processing, annual reports, native-send architecture patterns, and related workflows.
- **[Alpha-zua/alpha-releases](https://github.com/Alpha-zua/alpha-releases)** (**Alpha**): Reference and inspiration for local WeChat data browsing, multi-format/scheduled export, Moments calendar and anti-delete, application lock, AI assistant workflows, and MCP integration.
- **[xming521/WeClone](https://github.com/xming521/WeClone)**: Upstream specification and reader compatibility reference for the `WeClone CSV` fine-tuning chat export format (`conversations/<chat>/messages_*.csv`, `users.json`, and media layout).
- **[vuepont/ai-elements-vue](https://github.com/vuepont/ai-elements-vue)**: Included source components for the AI conversation UI (see [component notes](frontend/components/ai-elements/README.md) for pinned commit and license).
- **[hicccc77/Relink](https://github.com/hicccc77/Relink)**: Reference Agent implementation for relationship analysis.

Built with Nuxt 4, Vue 3, Tailwind CSS 4, Three.js, Electron, FastAPI, SQLite, Frida, and DeepAgents. Third-party licenses and notices (see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)) remain in full effect and are not altered by this project’s usage statement.
