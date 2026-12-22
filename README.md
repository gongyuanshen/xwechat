<p align="center">
  <img src="frontend/public/logo.png" alt="xwechat Logo" width="160" />
</p>

<div align="center">

# xwechat

**A local WeChat data analysis, archive, and AI workspace tool developed purely as a personal hobby, for recreational exploration and technical learning**

[![Platform](https://img.shields.io/badge/Platform-Windows%2010%20%2F%2011%20(x64)-0078D6?logo=windows&logoColor=white)](https://github.com/gongyuanshen/xwechat)
[![Python](https://img.shields.io/badge/Python-3.11+-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Node.js](https://img.shields.io/badge/Node.js-22.12+-339933?logo=nodedotjs&logoColor=white)](https://nodejs.org/)
[![Vue.js](https://img.shields.io/badge/Frontend-Nuxt%204%20%2F%20Vue%203-4FC08D?logo=vuedotjs&logoColor=white)](https://vuejs.org/)
[![License](https://img.shields.io/badge/License-Personal%20Hobby%20Only-lightgrey)](#disclaimer-and-strict-prohibition-on-commercial-use)

<br />

> **Important notice**: This is a **personal hobby project for entertainment and learning experiments**, created solely for personal enjoyment and technical research. It **involves no financial gain, commercial operations, or paid services**. Any use of this project for commercial profit is strictly prohibited.

> **v2.0.0 Native-Hook Edition — Risk & Edition Boundary**: Starting with **v2.0.0**, the legacy zero-injection UIA / minimized-click sending modes have been removed and replaced by a **Frida-based native-hook channel** (`src/wechat_decrypt_tool/native_send/`) for background text sending, private quotes, group `@mentions`, 7-state receipts, and native friend-request approval (`VerifyUser`).
> - It performs short-lived `frida.attach` inline hooking and `NativeFunction` dispatch inside `Weixin.dll`, and **does not implement anti-tamper stealth, CRC bypass, or evasion**.
> - Process injection and inline hooking carry real **account-restriction, client-crash, and WeChat-version-breakage risks** (primary offline ABI & live checks target Windows WeChat `4.1.15.13`), and bundling `frida` binaries may trigger Windows Defender / antivirus alerts.
> - **Image and file sending are explicitly unsupported** in v2.0.0 (`HTTP 422 WECHAT_NATIVE_ATTACHMENT_UNSUPPORTED`); there is no UIA fallback.
> - If you only want the legacy zero-injection simulated-click edition, see the archived [`archive/v1.7-uia`](https://github.com/gongyuanshen/xwechat/tree/archive/v1.7-uia) branch and the [`v1.7.0` Release](https://github.com/gongyuanshen/xwechat/releases/tag/v1.7.0).

</div>

---

## About the project

**xwechat** is a Windows tool for organizing, backing up, searching, and analyzing your personal WeChat records. You can decrypt or import your own local data, browse chats, Moments, call history, and service accounts, export archives and cited meeting minutes, generate annual recaps, lock local credentials with an application password, and use an **Agent** and **AI Assisted-Reply workspace** with local models or configured AI services.

Database decryption, incremental snapshot reading, application locking, and storage take place on your computer. The former client/broker data runtime modes and their authorization chain have been removed. Image decoding, media conversion, and speech recognition still have their own local component and model dependencies. **“Local data processing” does not mean that every application feature works without network access**: remote AI services receive the materials needed for the requested analysis; model downloads, media downloads, and external links also require a network connection.

This project is unsuitable for use as a full-fledged client. It is intended for viewing records, personal research, and controlled desktop workflows rather than everyday client interaction. See [Known limitations](#known-limitations) for details.

This is an unofficial experimental tool for personal learning and recreational exploration. Some features depend on the WeChat version, local resources, and model capabilities. It cannot replace the WeChat client.

The current application interface is in Chinese; control names in this README are English translations of the labels shown in the application.

[Features](#current-features) · [Quick start](#quick-start) · [Native-hook sending](#native-hook-sending-and-friend-approval) · [AI and speech](#ai-and-speech) · [Run from source](#run-from-source) · [Windows packaging](#windows-packaging) · [Known limitations](#known-limitations) · [Documentation](#documentation) · [Report an issue](#report-an-issue)

## Current features

The table below describes features in the current `v2.0.0` source code. Previously downloaded installers may not contain these updates; packaged capabilities are determined by the corresponding Release notes and actual acceptance checks.

| Feature | Current capabilities |
| --- | --- |
| Data decryption, connection wizard & import | Four-step connection wizard; detect local WeChat accounts and running directories; scan, save, and verify database and image keys; decrypt WeChat 4.x local databases; preview and import account archive ZIP files or decrypted directories |
| Incremental snapshots & storage retention | Switch between local accounts; per-database incremental snapshot refresh with live WAL capture, non-disruptive update banner while reading history or searching, and protected automatic retention GC; inspect storage history and clear old snapshots or rebuildable indexes separately; [storage guide](docs/performance-storage.md) |
| Chat browsing, inspection & search | Browse private and group chats, images, videos, voice messages, stickers, replies, `#接龙` threads, and merged forwards; emoji picker, per-account privacy blur exceptions, message inspector, image copy/media save, group pins, two-stage session detail drawer, sender filters, `Ctrl+K` quick switcher, calendar heatmaps, and chat popout windows |
| Native background sending & scheduled queues | Frida-based background text sending by exact `wxid` / `@chatroom` without stealing WeChat focus; private-chat native quotes and group `@member` mentions (`notify@all` forbidden); 7-state dual-source send receipts with durable idempotency ledger; scheduled and multi-part send queues with offline recovery and reminders; native friend-request approval (`VerifyUser`) with optional remarks and labels; [architecture spec](docs/native-hook-send-design.md) |
| Desktop notifications, tray & application lock | Account-specific desktop new-message notifications with keyword filters and click routing; system tray mute/close controls, silent startup, global hotkeys, and light/dark/liquid-glass appearances; local password-only application lock sealing database keys, image keys, AI API keys, and MCP tokens in a key-derived vault with idle timeout and HTTP 423 gating |
| Personal library & saved searches | Save search filters, original chat messages, attachment copies, and completed Agent reports per account; filter by message type and rolling date range; manage folders, notes, tags, and manual verification; edit report copies and export Markdown/HTML/DOCX; [guide](docs/personal-library.md) |
| Unified search & attachments | Search messages, files, contacts, image OCR text, local materials, WeChat favorites, and Moments from the chat list, with return navigation to the exact row; browse attachments, extract document text, and run local OCR; [search guide](docs/unified-search.md) |
| Application data backup & restore | Back up matters, folders, notes, reports, saved searches, topic versions, and referenced attachment copies together; restore missing records while keeping local versions on conflicts; saved library data remains usable without the original chat database; [guide](docs/application-data-backup.md) |
| Matters, calendar & topic history | Save evidence-backed to-dos and deadlines with calendar view, follow-up windows, and desktop reminders while the app runs; save topic versions and compare added, removed, or changed materials; [matters guide](docs/matters.md) |
| Chat time machine | Compare messages from the same day across recorded years or browse a chosen date range in year columns, with source navigation and index freshness details; [guide](docs/time-machine.md) |
| Contacts, call history & service accounts | View contact categories, labels, snapshot contact diffs, profiles, group members, friend verification records, call history, and service account messages; export contact profiles (VCF / labels / group members) and explore contact relation graphs |
| Moments | Browse the local timeline with calendar & filters, historical cover images, anti-delete retention, multi-image lightbox with keyboard navigation, videos, Live Photos, likes, and comments; perform full and incremental exports |
| Favorites & other records | Search and export local favorites, mini program information, Channels live-stream caches, payment records, and cached message revocation records, with return-to-chat anchors |
| Record export, minutes & account backup | Export HTML, JSON, JSONL, WeClone CSV, TXT, and Excel; generate cited Word (DOCX) and PDF meeting minutes; run resumable and scheduled chat export queues, full ZIP archives, incremental directory exports, and complete account archives |
| Agent & Specialist Studio | Standalone Agent and in-chat conversation built on **DeepAgents**; chat scope or saved topic versions, saved chat sets, visual cards, optional public search, subtasks, source citations, reading coverage, additional instructions, stop, and resume; create custom specialists via Specialist Studio templates |
| AI Assisted Replies & Automatic Replies | Per-contact and relationship writing style extraction & blind test, encrypted contact memory with local vector retrieval, communication knowledge packs (built-in cards + reviewed imports), referral matching, and an opt-in reply inbox with writer/independent-reviewer separation, interruption, and manual review |
| Unified AI services & ChatGPT sign-in | Configure OpenAI-compatible, Claude Messages, Ollama, LM Studio, or ChatGPT plan sign-in endpoints; pin models per feature/role; track usage trends and waiting tasks; run diagnostics and redacted log exports; [guide](docs/unified-ai-services.md) |
| Local semantic search & OCR | Download and enable local embedding models for background per-account indexing combining keyword and semantic retrieval; bundled RapidOCR 3.10.0 CPU OCR plus optional NVIDIA CUDA / AMD DirectML acceleration in **Settings → Local acceleration**; [acceleration guide](docs/local-acceleration.md) |
| Local speech-to-text | Download and select CPU or NVIDIA GPU models (Zipformer CTC, Qwen3-ASR 0.6B CPU/GPU, Turbo); transcribe single or batch voice messages and batch-export transcripts while preserving native WeChat transcriptions |
| “Echoes of Another Realm” annual recap | Ten-chapter three-dimensional annual experience by account, scope, and exclusions; view message volume, active hours, text, interacting contacts, reply patterns, and sticker statistics; export PNG posters, offline HTML archives, and desktop scene screenshots/ZIPs |
| MCP integration | Provide read-only local account, chat, Moments, media, annual statistics, and query tools over HTTP MCP with per-client scopes, token rotation, and copyable client configuration snippets |

## Quick start

### Get the desktop application

The current project version is `2.0.0`. Refer to the [Releases](https://github.com/gongyuanshen/xwechat/releases) page for published Windows x64 packages and their `SHA256SUMS.txt` checksums.

- **Installer**: Run `xwechat-<version>-Setup.exe` and select a directory in the installation wizard.
- **Portable package**: Fully extract `xwechat-<version>-Setup.zip` and run `xwechat.exe` from the extracted directory. Keep all resources in that directory.

Desktop packages include Electron, the frozen Python backend (including `frida` and `native_send` assets), bundled `ffmpeg.exe` (`ffmpeg-static`, GPL-3.0), and local CPU OCR components and weights; you do not need to install Python, Node.js, or FFmpeg separately. Optional AMD DirectML components for retrieval/OCR and NVIDIA CUDA components for retrieval are managed under **Settings → Local acceleration**; see the [scope and acceptance record](docs/local-acceleration.md). Speech and semantic retrieval **model weights must be prepared separately**. The Qwen GPU speech model also requires a build containing its GPU runtime components. See [Windows packaging](#windows-packaging) for build instructions.

> Packages are not code-signed, and v2.0.0 bundles Frida native binaries (`_frida.pyd` / embedded agent). Windows SmartScreen or antivirus software may show warnings.

### Connect to local data for the first time

1. Keep desktop WeChat running, log in to the account you want to read, and follow the **Connection wizard** (or click **Detect local WeChat**) on the home page.
2. Verify the account and data directory, then open the decryption page. Before obtaining the database key, enter the absolute path to that account’s complete `db_storage` directory. You can also enter and validate a known key manually.
3. After obtaining the key, exit WeChat and copy the account’s entire `db_storage`, keeping the `.db` files and their corresponding `-wal` files. Then perform standard decryption on this stable copy. Standard decryption does not guarantee cross-database transaction consistency while WeChat is running.
4. Images use a separate image key. Batch image decryption, sticker downloads, and speech-to-text are optional; you can skip them initially and enter the chat page.
5. Select a decrypted account from the account list to browse, search, or export records. Configure AI services, models, or application lock in **Settings** as needed.

Opening a chat starts incremental snapshot synchronization for the selected account. When you are scrolled up reading historical messages or inspecting search results, background snapshot updates display a non-disruptive update banner instead of jumping you back to the bottom. **If the bound source is a backup copy, synchronization checks that copy**; accounts imported from archives without a bound source directory do not receive new messages from local WeChat.

### Import an existing backup

Choose **Import backup** on the home page and select an original account ZIP exported by this application (without extracting it), a decrypted account directory, or an `output` root directory containing exactly one account.

Review the detected account, databases, and resources before confirming the import. Data is copied into the application’s local data area; an existing account with the same name is backed up first, and the original backup directory is not modified directly.

Use **Settings → Back up application data** separately for application-created matters, folders, notes, reports, saved searches, topic versions, and attachment copies. See the [backup guide](docs/application-data-backup.md).

## Native-hook sending and friend approval

In **v2.0.0**, manual text sending, scheduled/multi-part send queues, automatic replies, and friend-request approval (`VerifyUser`) use the Frida-based native-hook package under `src/wechat_decrypt_tool/native_send/`:

- **Background delivery & rich text**: Sends plain text, private-chat native quotes (`type=49, subtype=57`), and group `@member` mentions (`notify@all` strictly blocked) by exact `wxid` / `xxx@chatroom` without activating or switching the WeChat window.
- **Structural PE ABI resolution**: Resolves `Weixin.dll` function RVAs, vtables, and receipt stack-frame layouts offline from on-disk PE `.pdata` using `profiles/wechat4_catalog.json` and SHA-256-verified `profiles/manifest.json`. All 52/52 anchors have been verified offline against `Weixin.dll 4.1.15.13`.
- **Fail-closed safety boundaries**:
  - Verifies active `db_storage` handles via an isolated subprocess (`identity_probe_worker.py`) and double-reads in-memory `wxid` before every commit.
  - Uses short-lived `attach → execute → drain → detach` sessions, a durable SQLite intent ledger (`outcome_unknown` is **never** automatically resent), per-process quarantine on failed drain, and conservative rate/pacing limits.
  - `/api/chat/send/image` and `/api/chat/send/file` explicitly fail with `HTTP 422` (`WECHAT_NATIVE_ATTACHMENT_UNSUPPORTED`) rather than dropping attachments or falling back to UIA.
  - Friend verification approval re-reads `FMessageTable` and `contact.db` server-side immediately before commit and never trusts client-supplied `ticket` values.

See [Native hook send design](docs/native-hook-send-design.md) and [G0 acceptance record](docs/g0-acceptance.md) for architecture details and acceptance boundaries.

## Export and annual sharing

In a conversation, open **Details → Export selected chats** (or schedule recurring/resumable export jobs in **More → Export jobs**). Select conversations, dates, and message types, then choose HTML, JSON, JSONL, WeClone CSV, TXT, or Excel, or generate cited DOCX/PDF meeting minutes. Moments supports full and incremental exports; contacts, favorites, and other pages provide their own export entry points.

- Depending on selected options, export can obtain an image key, download available media, or generate local voice transcriptions.
- Attachments absent from local storage are recorded as missing. Remote images not packaged as local files in HTML, and external links, may still access the network when opened.
- The SHA-256 manifest in an archive checks content consistency; it is not an author signature.
- The export API supports WEC1 whole-package encryption with an explicitly supplied 32-byte content key; the graphical importer requires decrypted ZIP/directory inputs.

Open **More → Annual summary** for “Echoes of Another Realm” (with configurable chat scope and exclusions). The sharing panel provides **PNG posters** and **offline HTML reading archives** (anonymous by default); the desktop build can also capture single or all-chapter 3D scene screenshots into a ZIP. Check the actual output before sharing.

## AI and speech

### AI services

In **Settings → AI services → Model services**, add an OpenAI-compatible or Claude Messages endpoint, or start LM Studio, Ollama, or your own server. Fetch the model list or enter a compatible model ID, save it, select an account, and test. Set a default text model and route individual features or roles separately. A loopback URL does not guarantee offline processing.

**Sign in with ChatGPT** opens the official sign-in flow in the system browser on Windows. Signing in, enabling plan usage, saving a listed model, and granting feature-level data sharing permission are separate steps. See [AI services, model choices and permissions](docs/unified-ai-services.md) for the full matrix and boundaries.

Connection tests and analysis can consume usage. Inspect **AI services → Usage records** and **Usage trends** for reported usage; missing usage is not zero — always use your provider’s billing records as authoritative.

### Agent and Specialist Studio

The Agent is built on **DeepAgents** and runs read-only chat analysis restricted to the selected account and scope:

- **Entry points & scope**: Open **Agent** in the sidebar (choosing all readable chats, saved chat sets, specific conversations, or a **saved topic version**) or use the chat page’s right-side AI panel.
- **Retrieval, subtasks & visual cards**: Searches messages by sender, conversation, date, and keyword (combined with local semantic search when enabled); handles local images, OCR text, and TXT/Markdown/CSV/PDF/DOCX/XLSX/PPTX attachments; coordinates subtasks, optional public search, and visual summary cards while reporting coverage gaps explicitly.
- **Original evidence & control**: Answers cite original messages with preview and jump-to-source; counts and rankings are computed deterministically; tasks support follow-up instructions, stop, and resume.
- **Specialist Studio**: Build custom task specialists from templates with explicit approval rules that models cannot override.

### AI Assisted Replies, Writing Style, Memory & Automatic Replies

Under **Settings → AI services → Automatic replies** (and the in-chat reply workspace), v2.0.0 provides an opt-in assisted-reply pipeline:

- **Per-contact writing style & blind test**: Extract local writing style cues per contact/relationship and inspect draft previews before sending.
- **Encrypted contact memory**: Store approved per-contact memory entries encrypted under the application lock key with local vector retrieval, health checks, and key rotation.
- **Communication packs & referrals**: Manage reusable communication cards (built-in packs + reviewed imports) and explicit referral matching workflows.
- **Writer / independent reviewer & reply inbox**: Opt in per conversation with separate writer and reviewer models, owner-interruption detection, manual approval/withdrawal inbox, and durable submission evidence.
- **Safety boundaries**: Automatic replies are disabled by default, require explicit account/channel verification, and restart requires explicit re-activation. An uncertain send result pauses the conversation for manual review and is never automatically retried. See [Phase D handoff](docs/phase-d-handoff.md) and [Phase D prerequisite review](docs/phase-d-prerequisite-review.md).

### Chat portraits and intent recognition

Choose a portrait model under **AI services** and open **Chat portrait** in the chat toolbar. Emotion, intent, closeness tendencies, and MBTI are experimental inferences and should be checked against original messages. **Intent recognition** is disabled by default, requires explicit opt-in per account/feature, and excludes your own messages. (The legacy local Laya classifier modules have been removed; see [Unified AI services](docs/unified-ai-services.md).)

### Local semantic search

Under **Settings → AI services → Local retrieval**, download and enable a local embedding model to index chats incrementally in the background. CPU works out of the box; optional NVIDIA CUDA and AMD DirectML acceleration are managed under **Settings → Local acceleration** ([measured results and boundaries](docs/local-acceleration.md)).

### Local speech-to-text

Download and select a model under **Settings → Speech-to-text**, then transcribe individual voice messages or run batch transcription/export from the chat toolbar.

| Model | Approximate download size | Hardware and characteristics |
| --- | ---: | --- |
| Zipformer CTC | 29 MB | Default CPU model; suitable for lower-spec devices and short Chinese/English voice messages; output has no punctuation |
| Qwen3-ASR 0.6B · CPU | 2.03 GB | CPU; prioritizes Chinese transcription quality; 16 GB RAM recommended |
| Qwen3-ASR 0.6B · GPU | 1.58 GB | NVIDIA GPU; requires Qwen GPU runtime components |
| Turbo | 1.6 GB | Supports CPU/NVIDIA GPU; prioritizes speed |

Voice messages are processed locally while preserving existing WeChat transcriptions and distinguishing result sources.

## MCP integration

Open **Settings → MCP integration** to copy the local HTTP MCP URL (default `http://127.0.0.1:10392/mcp`), Bearer Token, per-client scope rules, or ready-to-paste client configuration snippets and Skill. Enable **Allow LAN access to MCP** only when another device needs access, and rotate tokens if exposed. MCP tools are read-only and never send WeChat messages. Includes the companion [MCP Copilot Skill](skills/wechat-mcp-copilot/SKILL.md).

## Run from source

### Environment and startup

Use **Windows 10/11 x64, Python 3.11+, uv, and Node.js 22.12+**. The repository pins Python to `3.11` (`.python-version`). From your cloned repository root:

```powershell
Set-Location <repo-root>

uv sync --locked --extra voice-transcription
npm --prefix frontend ci
npm --prefix desktop ci
npm --prefix desktop run verify:ffmpeg
npm --prefix desktop run dev
```

`dev` starts the Nuxt development server, Electron, and the Python backend together (default starting ports: `3000` for frontend, `10392` for backend) and passes the bundled `ffmpeg-static` binary path automatically.

To include Qwen GPU speech runtime components:

```powershell
uv sync --locked --extra voice-transcription --extra voice-transcription-gpu
npm --prefix desktop run dev:gpu
```

`dev:gpu` adds PyTorch/Transformers speech dependencies; it is not a graphics toggle for the 3D view. To start the backend standalone, run `uv run --extra voice-transcription main.py` (default Swagger UI at `http://127.0.0.1:10392/docs`). Standalone backend runs expect FFmpeg and Node.js on `PATH` (or via environment configuration).

### Project structure

```text
xwechat/
├── frontend/                  # Nuxt 4 / Vue 3 interface & public frontend tests
├── desktop/                   # Electron main process, app lock UI, packaging scripts & tests
├── src/wechat_decrypt_tool/   # FastAPI backend, native_send (Frida), AI/Agent, snapshots, media & annual stats
├── docs/                      # Architecture specs, topic guides & staged acceptance records
├── skills/                    # Companion Skills for MCP clients
├── tools/                     # Offline ABI probe, verification scripts & public Python tests (tools/tests/)
├── main.py                    # Source backend entry point
├── pyproject.toml             # Python dependencies and version (2.0.0)
└── uv.lock                    # Python dependency lockfile
```

### Common verification commands

The root `tests/` directory contains local private Python regression tests and is not included in the public repository. Public users do not need it to build, test, or run the application; `frontend/tests/`, `desktop/tests/`, and `tools/tests/` are included in the public source.

Run from the public source:

```powershell
# Bundled FFmpeg integrity check
npm --prefix desktop run verify:ffmpeg

# Synthetic AI runtime checks (no real model calls)
uv run --locked python tools/verify_ai_runtime.py

# Public Python tests
uv run --locked --group dev --extra voice-transcription python -m pytest tools/tests

# Frontend and desktop automated tests
npm --prefix frontend test
node --test (Get-ChildItem -LiteralPath .\desktop\tests -Filter *.test.cjs).FullName

# Static frontend generation used by desktop packaging
npm --prefix frontend run generate

# Optional: offline read-only PE ABI verification against a local Weixin.dll (zero process attachment)
uv run --locked python tools/native_abi_probe.py --dll <Weixin-dir>\4.1.15.13\Weixin.dll --offline
```

Run local private root Python regression tests only if you maintain a local `tests/` directory:

```powershell
uv run --locked --group dev --extra voice-transcription python -m pytest tests
```

Automated tests, offline PE checks, real model inference, live WeChat operations, and packaged installer acceptance verify distinct layers and must not be conflated.

## Windows packaging

After installing dependencies, build the Windows x64 installer and portable ZIP with:

```powershell
npm --prefix desktop run dist
```

This runs `verify:ffmpeg`, generates app icons, generates and copies the static Nuxt frontend, builds `wechat-backend.exe` via PyInstaller (collecting `frida`, `native_send` agents/profiles, CPU speech runtimes, and RapidOCR 3.10.0 CPU OCR components/weights, followed by an automated packaged backend smoke check), and packages the NSIS installer and portable ZIP via `electron-builder --win --x64 --publish never`.

To include Qwen GPU speech runtime components:

```powershell
npm --prefix desktop run verify:ffmpeg
npm --prefix desktop run build:icon
npm --prefix desktop run build:ui
npm --prefix desktop run build:backend:gpu
npm --prefix desktop run dist:fast
```

`dist:fast` packages already-built resources without rebuilding UI or backend. Outputs are written to:

```text
desktop/dist/
├── xwechat-2.0.0-Setup.exe
├── xwechat-2.0.0-Setup.zip
└── win-unpacked/
```

CPU and GPU builds share output filenames; save one variant before building the other. Keep `desktop/package.json`, `pyproject.toml`, and `src/wechat_decrypt_tool/__init__.py` versions synchronized. Packaging scripts disable code signing, use `--publish never`, and **never publish automatically to GitHub**.

To verify the packaged Windows installer payload without executing it (using absolute paths):

```powershell
node tools/verify_windows_package_payload.cjs <path-to-7z.exe> <repo-root>\desktop\dist\xwechat-2.0.0-Setup.exe <repo-root>\desktop\dist\win-unpacked <new-report-dir>
```

## Data directories and upgrades

| Run mode | Default data location |
| --- | --- |
| Fresh Windows installation | `%APPDATA%\xwechat`, with default output in its `output` subdirectory |
| Source Electron development build | `%APPDATA%\wechat-data-analysis-desktop`, with default output in its `output` subdirectory |
| Standalone Python backend | `output` under the current working directory |

Installed applications reuse `%APPDATA%\xwechat` first, falling back to `%APPDATA%\wechat-data-analysis-desktop` if only the legacy directory has persistent state. Custom output directories configured in Settings and `WECHAT_TOOL_DATA_DIR` / `WECHAT_TOOL_OUTPUT_DIR` remain honored. See [Desktop branding and persistent data directories](docs/desktop-brand-profile.md).

Before upgrading from v1.x to v2.0.0, fully exit the previous application from the system tray, then install or extract v2.0.0. **Keep existing user data directories and configured output directories intact; existing decrypted accounts do not need to be re-decrypted.** Note that v2.0.0 removes the legacy UIA / `minimized_silent` send modes and local Laya classifier modules.

## Known limitations

- **WeChat versions & native-hook risk**: Targets Windows WeChat 4.x (`Weixin.dll`). Primary offline ABI (52/52 anchors) and live checks cover `4.1.15.13`; newer or older WeChat builds may break key scanning, database schemas, or native ABI resolution. Inline Frida hooking carries inherent account-restriction and client-crash risks and implements no anti-tamper evasion.
- **Native attachment sending unsupported**: Image, file, voice, and video sending, message recall, friend rejection, and contact profile editing are not implemented in `native_send`. `/api/chat/send/image` and `/api/chat/send/file` return `HTTP 422` (`WECHAT_NATIVE_ATTACHMENT_UNSUPPORTED`).
- **Synchronization and timeliness**: Chats read decrypted, verified snapshots by default. Periodic incremental synchronization has latency and does not provide a global cross-database transaction.
- **Application lock scope**: The local password lock seals database keys, image keys, AI API keys, MCP tokens, and encrypted contact memory; it does **not** encrypt the decrypted chat SQLite databases or media files on disk.
- **WXGF and platforms**: Both Windows x64 source runs and frozen desktop builds decode WXGF via the bundled `VoipEngine.dll` in an isolated subprocess. Packaging and native features target Windows x64 only.
- **Media and 3D annual view**: Media rendering depends on image keys, local attachments, FFmpeg, and WebGL availability.
- **Automatic replies & AI results**: Models can hallucinate or misclassify; verify citations and statistics against original messages. Uncertain send results remain pending manual review without automatic retries, and restarting requires explicit re-activation.
- **Record page scope**: Mini programs, Channels, payments, and revocation views inspect local records/caches only and do not execute mini programs or transactions.

## Documentation

Topic guides below include English architecture/acceptance specifications and Chinese feature guides:

| Guide | Contents |
| --- | --- |
| [Native hook send design](docs/native-hook-send-design.md) | Frida native-hook send & `VerifyUser` architecture, PE ABI resolution, receipts, pacing, and risk boundaries |
| [Engineering roadmap](docs/engineering-roadmap.md) | Phase A–D engineering transformation, delivery status, and acceptance boundaries |
| [G0 acceptance record](docs/g0-acceptance.md) | Live native-hook channel, message/friend, and controlled auto-reply acceptance records |
| [Phase B / C / D handoffs](docs/phase-b-handoff.md) · [Phase C](docs/phase-c-handoff.md) · [Phase D](docs/phase-d-handoff.md) | Desktop shell/app lock (B), incremental snapshot GC & exports (C), and AI assisted-reply system (D) acceptance records |
| [Windows installer acceptance](docs/windows-installer-acceptance.md) | Windows Sandbox install, upgrade, uninstall, and payload verification records |
| [Source development](docs/development-windows.md) | Windows environment, data flow, snapshot synchronization, import/export, and staged acceptance |
| [Unified AI services](docs/unified-ai-services.md) | Local setup, ChatGPT sign-in, routing, usage tracking, and isolation boundaries |
| [Chat Agent](docs/chat-agent.md) | Standalone Agent, chat scope, tool calls, subtasks, citations, and task recovery |
| [Chat AI](docs/chat-ai.md) | Summaries, scheduled tasks, follow-up alerts, and desktop notifications |
| [Chat portraits and labels](docs/chat-insights.md) | Subject boundaries, label reuse, evidence, and quality limitations |
| [Local semantic search](docs/local-semantic-search.md) | Models, indexes, devices, downloads, and offline import |
| [Local acceleration](docs/local-acceleration.md) | CPU/CUDA/AMD DirectML settings, OCR, component isolation, and measured acceptance boundaries |
| [AI diagnostics](docs/ai-diagnostics.md) | Model calls and troubleshooting |
| [Personal library](docs/personal-library.md) · [Unified search](docs/unified-search.md) · [Matters](docs/matters.md) · [Time machine](docs/time-machine.md) · [App data backup](docs/application-data-backup.md) | Personal workspace guides |
| [Annual frames and export](docs/wrapped-frames.md) | Desktop scene screenshots and frame processing |
| [Third-party notices](THIRD_PARTY_NOTICES.md) | Licenses and attribution for bundled FFmpeg (GPL-3.0), Frida, RapidOCR, Lobe Icons, speech, and search components |

Topic guides record implementation and acceptance across different stages. Always distinguish record dates, automated checks, live tests, and packaged installer verification.

## Report an issue

Record reproducible problems with the application version, Windows and WeChat versions, reproduction steps, exact time of occurrence, and complete logs.

In the desktop application, open **Settings → Advanced settings → Log file → Open log** and attach logs covering at least one minute before and after the problem. Remove keys, Tokens, API keys, chat text, and other sensitive information before uploading; never upload WeChat databases. Redact screenshots and sample exports.

Code submissions should include only source relevant to the change, public tests (`frontend/tests/`, `desktop/tests/`, `tools/tests/`), lockfiles, and necessary public resources. Keep the root `tests/` directory, databases, account keys, personal configurations, model weights, logs, caches, and build outputs local.

## Disclaimer and strict prohibition on commercial use

Before using this project, carefully read and fully understand this statement:

1. **Nature of the project**: This project is the product of personal hobbies, recreational exploration, and academic/technical research. It is **not an official product** and has no affiliation, partnership, authorization, or endorsement from WeChat’s parent company or its related entities.
2. **Commercialization and financial profit are strictly prohibited**:
   - This project is completely open source and free. **No organization, team, or individual has ever been authorized to sell it, offer paid agency services, charge group-entry fees, or provide commercial customization services**.
   - Use of all or any part of this project’s code for commercial profit or monetization is strictly prohibited.
3. **Use at your own risk**: This project is provided “As-Is,” without any express or implied warranties of continued availability, stability, or compatibility with WeChat versions. Users bear sole responsibility for data loss, account restrictions, or other losses caused by environment changes, protocol changes, process hooking, or improper use.

---

## Acknowledgments and technical sources

This project relies on the pioneering work of the open-source community. Special thanks to the following foundational projects and technical contributors:

- **[LifeArchiveProject/WeChatDataAnalysis](https://github.com/LifeArchiveProject/WeChatDataAnalysis)**: The upstream basis for this project’s further development, providing the original WeChat 4.x data processing and annual analysis implementations and presentation assets.
- **[tswawa/WechatVibe](https://github.com/tswawa/WechatVibe)**: A reference for chat profiling, emotion, intent, and tentative MBTI inference from chats. This project implements its own analysis services, prompts, and interface.
- **[hicccc77/WeFlow](https://github.com/hicccc77/WeFlow)**: A reference for local chat export, media processing, annual reports, native-send architecture patterns, and related implementations.
- **[vuepont/ai-elements-vue](https://github.com/vuepont/ai-elements-vue)**: Source components included as needed for the AI conversation interface. See the [component notes](frontend/components/ai-elements/README.md) for the source, pinned commit, and license.
- **[hicccc77/Relink](https://github.com/hicccc77/Relink)**: An Agent implementation for in-depth relationship analysis.

The technology stack includes Nuxt 4, Vue 3, Tailwind CSS 4, Three.js, Electron, FastAPI, SQLite, Frida, and DeepAgents. Licenses and source notices for third-party code, resources, models, and runtime components (see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)) must be preserved and are not changed by this project’s usage statement.
