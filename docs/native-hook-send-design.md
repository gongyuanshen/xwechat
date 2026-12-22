# Native Hook Send & Friend Acceptance Architecture Specification

Status: **Implemented in Source (Phases 1–3 Complete; Legacy UIA/Silent Paths Removed; Offline ABI Verified on 4.1.15.13)** — see [Engineering Roadmap](engineering-roadmap.md) and [G0 Acceptance](g0-acceptance.md) for current acceptance scope and boundaries.
Target Edition: `xwechat` Native-Hook Edition (Windows 10 / 11 x64, WeChat 4.x Qt client `Weixin.dll`)  
Primary Dev/Test Target: Local `Weixin.dll` **`4.1.15.13`** (structural ABI resolution supports WeChat 4.x builds matched by catalog recipes)  
Reference Architecture: Derived from the Frida-based native bridge inspected in `WeFlow` (`wechat-send` + `main.js`), adapted cleanly to `xwechat`'s Python FastAPI + Electron + Nuxt architecture.

> [!CAUTION]
> **Risk & Edition Boundary**
> The legacy zero-injection edition (`standard` UIA + `minimized_silent`, v1.7.0) is preserved on the `archive/v1.7-uia` branch and the `v1.7.0` Release. Starting with **v2.0.0**, the main line uses the **Frida native-hook edition** (`Interceptor.attach` inline hooks, `NativeFunction` calls, and an executable `r-x` atomic helper page inside `Weixin.dll`).
> - It does **not** implement anti-tamper stealth (no custom Frida cloaking, no `.text` CRC bypass, no kernel drivers).
> - Process injection and inline hooking carry real account-restriction and client-crash risks. Every execution path must enforce fail-closed verification, short-lived attach/detach sessions, durable idempotency, process quarantine on failed drain, and conservative behavioral pacing.

---

## 1. Locked Decisions, Scope, and Non-Goals

### 1.1 Confirmed Decisions

1. **Complete replacement of legacy send modes**: Remove both `standard` (UIA / foreground / legacy clipboard) and `minimized_silent` (`WS_EX_NOACTIVATE` + posted clicks) sending paths completely, along with their obsolete adapters, mode switcher, `uiautomation` dependency, and dedicated tests.
2. **Explicit rejection of image and file sending**: `/chat/send/image` and `/chat/send/file` must fail fast with HTTP `422` (`WECHAT_NATIVE_ATTACHMENT_UNSUPPORTED`) and clear Chinese UI guidance stating that image/file sending is not yet supported in the native-hook edition, until native media-send ABIs are designed and verified later. Never silently drop attachments or fall back to UIA.
3. **Confirmed primary WeChat target `4.1.15.13`**: Offline structural PE ABI verification against an installed Windows `Weixin.dll` `4.1.15.13` binary (for example `<Weixin-dir>\4.1.15.13\Weixin.dll`) has already succeeded for **all 52 anchors** (see Section 8.1), including message sending, private-chat quote, group `@mention`, 7 receipt hooks, live account reader, and friend-request `VerifyUser`.
4. **Friend-request acceptance (`VerifyUser`) included**: Implement native friend-request acceptance backed by `general.db` (`FMessageTable`) and `contact.db`, reusing the same identity probe, UI-thread dispatcher, live account verification, and process quarantine chain.

### 1.2 In Scope

1. **Background native text sending** for manual sends (`/chat/send`) and automatic replies (`AutoReplyService`) by exact `wxid` / `xxx@chatroom`, without activating, focusing, or switching the WeChat window.
2. **Live native account binding**: verify both active `db_storage` file handles (isolated subprocess) and `Weixin.dll`'s in-memory logged-in `wxid` before every commit.
3. **Structural PE ABI resolution + template rendering**: dynamically relocate RVAs, vtables, struct layouts, and register/stack-frame extraction expressions (`receiptContext`) from on-disk `Weixin.dll` PE `.pdata` without hardcoding a single minor version.
4. **Dual-source send confirmation**: correlate 7 coroutine-safe Frida receipt hooks (`local_queued`, `localIdRaw`, `server_accepted` / `rejected` with `serverMessageId`) with local decrypted DB observation.
5. **Rich native text actions**: private-chat native quote replies (`type=49, subtype=57`) and group `@member` mentions (`notify@all` strictly forbidden).
6. **Native friend-request acceptance (`VerifyUser`)**: list pending requests from `FMessageTable`, verify live credentials server-side immediately before commit, execute native `VerifyUser` on WeChat's UI thread, observe `resultDispatch` (`successByte`, `errorCode`), and support `contact.db` outcome recovery.
7. **Durable idempotency & enhanced behavioral pacing**: SQLite intent ledger (`outcome_unknown` never auto-resent), typing-time + CSPRNG jitter for multi-line bursts, and rolling per-minute/per-hour caps.

### 1.3 Out of Scope (Explicit Non-Goals)

- Keeping any UIA, `minimized_silent`, or clipboard/Alt+S send fallback.
- Image/file native sending in this milestone (explicitly rejected with `WECHAT_NATIVE_ATTACHMENT_UNSUPPORTED`; future work).
- Anti-detection / anti-tamper evasion or hooking WeChat security/telemetry routines.
- Mass broadcast / bulk fan-out / `@all` (`notify@all`).

---

## 2. High-Level Architecture

### 2.1 Technology Adaptation (`WeFlow` → `xwechat`)

| Layer | WeFlow Implementation | `xwechat` Native-Hook Edition Design | Rationale |
| --- | --- | --- | --- |
| Host Backend | Electron main process (Node.js) | Python 3.11 FastAPI (`src/wechat_decrypt_tool/`) | Fits `xwechat`'s existing backend, `AutoReplyService`, SQLite `records` store, and PyInstaller build |
| Frida Runtime | Node `frida@17.24.3` | Python `frida` package (pinned Windows x64 wheel in `pyproject.toml` & `uv.lock`) | Avoids shipping a second Node runtime; runs the exact same Frida JS agents |
| Handle Identity Probe | 67 MB .NET 8 `WeFlow.WechatNativeIdentity.exe` | Short-lived isolated Python worker (`identity_probe_worker.py`, frozen via `wechat-backend.exe --native-identity-probe`) using `ctypes` `NtQuerySystemInformation` + `NtDuplicateObject` + `GetFinalPathNameByHandleW` | Eliminates the 67 MB .NET binary while keeping subprocess timeout isolation against blocking named-pipe handle queries |
| PE Structural ABI Resolver | JS `abi-resolver.cjs` + `abi-bridge.cjs` | Python `abi_resolver.py` + `abi_catalog.py` using already-installed `pefile` + `hashlib` | Zero extra PE dependencies; preserves exact template-token relocation (`receipt-output`, `receipt-frame`, `message-layout`) |
| Friend Verification Data | Electron WCDB live query on `general.db` / `contact.db` | Existing `routers/general.py` (`FMessageTable`) + verified snapshot reader | Reuses `xwechat`'s existing `general.db` & `contact.db` readers and account isolation |
| Desktop Shell & UI | Electron + React | Existing Electron (`desktop/`) + Nuxt 4 / Vue 3 (`frontend/`, Chinese UI copy) | Replaced the legacy send-mode switcher with `NativeSendStatusPanel.vue`, added attachment notices in `MessageInputWorkspace.vue`, and added the approval action in `contacts.vue` |

### 2.2 Component Topology

```mermaid
flowchart TD
    UI["Vue Frontend (Chat, Contacts, AI Settings)"] -->|HTTP Local-Only| API["FastAPI Routers (chat_send.py / auto_reply.py / general.py)"]
    API --> MsgSvc["NativeSendService (service.py)"]
    API --> FriendSvc["NativeFriendService (friend_service.py)"]
    AutoReply["AutoReplyService (ai/auto_reply.py)"] --> MsgSvc

    MsgSvc --> Queue["Shared Exclusive Action Queue"]
    FriendSvc --> Queue
    MsgSvc --> Pacing["Behavioral Pacing & Rate Limiter (pacing.py)"]
    MsgSvc --> Ledger["Durable SQLite Ledger (ledger.py)"]
    FriendSvc --> Ledger
    Queue --> Driver["Frida Host Driver (driver.py)"]

    Driver -->|Subprocess + Hard Timeout| Probe["Handle Identity Probe Worker (identity_probe_worker.py)"]
    Driver -->|Read Disk PE| Resolver["PE Structural ABI Resolver (abi_resolver.py)"]
    Resolver --> Catalog["ABI Catalog + Templates (wechat4_catalog.json)"]

    Driver -->|"frida.attach(pid) + RPC"| Agent["In-Process Frida JS Agent (Weixin.dll)"]

    subgraph WeChatProcess["Target Process: Weixin.exe / Weixin.dll (x64)"]
        Agent --> Preflight["runtime_agent.js (PE & 64B Prefix Check)"]
        Agent --> AcctRead["native_account.js (Live wxid Double-Read)"]
        Agent --> Dispatch["native_dispatch.js (DispatchMessageW ProbeListener)"]
        Agent --> MsgAPI["native_message.js (Message/Quote/Mention + submitNewText)"]
        Agent --> Receipt["native_receipt.js (7 Coroutine-Safe ProbeListeners)"]
        Agent --> FriendAPI["native_friend.js (VerifyUser + resultDispatch Observer)"]
        Dispatch -->|UI Main Thread| MsgAPI
        Dispatch -->|UI Main Thread| FriendAPI
        MsgAPI -->|Native Queue| WeChatCore["Weixin.dll Messaging & Friend CGI"]
        FriendAPI -->|Native Queue| WeChatCore
        Receipt -.->|Observe Queue & Server Ack| WeChatCore
    end

    MsgSvc -->|Dual-Source Verify| Snapshot["Verified Decrypted DB Snapshot"]
    FriendSvc -->|Credential Re-Read & Contact Verify| Snapshot
```

---

## 3. Codebase Module Layout & Legacy Removal Inventory

### 3.1 New Backend Package: `src/wechat_decrypt_tool/native_send/`

```text
src/wechat_decrypt_tool/native_send/
├── __init__.py
├── errors.py                   # WeChatBridgeError base + native/friend error subclasses & fixed codes
├── models.py                   # Frozen dataclasses / Pydantic models (Binding, Action, Receipt, FriendRequest)
├── identity_probe.py           # Host client spawning isolated handle probe (20s budget, [200,600,1500,3000]ms transient retries)
├── identity_probe_worker.py    # Subprocess: NtQuerySystemInformation handle scan for message & friend db families
├── abi_resolver.py             # PE64 .pdata parser, normalized function SHA-256 matcher, vtable & RIP graph solver
├── abi_catalog.py              # Manifest SHA-256 verification + token template compiler/renderer for 8 JS agents
├── driver.py                   # Frida attach/load/dry/prepare/commit/burst/friend/drain/unload/detach & quarantine
├── ledger.py                   # Durable SQLite intent ledger for message ops & friend ops + startup crash recovery
├── pacing.py                   # Duplicate fence, typing/jitter delay, rolling per-min/per-hour caps, proactive limits
├── service.py                  # NativeSendService: exclusive action queue, burst sequences, dual-source confirmation
├── friend_service.py           # NativeFriendService: pending list, pre-commit FMessageTable re-read, accept & DB recovery
├── profiles/
│   ├── manifest.json           # SHA-256 manifest of all agent scripts & catalog files
│   └── wechat4_catalog.json    # Structural ABI recipes + reference profile & template token map
└── agents/
    ├── runtime_agent.js        # Read-only preflight (PID, canonical path, PE header, 64B prefixes)
    ├── native_account.js       # Read-only in-memory wxid snapshot with reverse-order double read
    ├── native_dispatch.js      # DispatchMessageW ProbeListener + RegisterWindowMessageW 128-bit nonce + PostMessageW
    ├── native_message.js       # Message/context/quote/mention builder, r-x lock xadd page, submitOnce fence
    ├── native_receipt.js       # 7 coroutine-safe ProbeListeners (queue, save, backfill, single_backfill, businessResult, destroy)
    ├── native_runtime.js       # Message RPC orchestrator (setup, dry, prepare, commit, receipts, close, status)
    ├── native_friend.js        # VerifyUser request builder/executor + resultDispatch observer
    └── native_friend_runtime.js # Friend RPC orchestrator (friendSetup, friendDry, friendPrepare, friendCommit, friendStatus, friendClose)
```

### 3.2 Offline Verification Tooling (`tools/`)

```text
tools/
└── native_abi_probe.py         # CLI: --offline PE ABI check on Weixin.dll & --dry-probe read-only live check (zero sends)
```

### 3.3 Legacy Files Removed (Completed Cleanup of UIA & Minimized-Silent Modes)

Per `AGENTS.md`, the obsolete adapters, blockers, copy, dependencies, and dedicated tests across the entire legacy call chain were removed during the native-hook transition:

| Legacy Artifact | Completed Action | Current Replacement / Notes |
| --- | --- | --- |
| Legacy Qt UIA adapter module (formerly under `src/wechat_decrypt_tool/`) | **Deleted** | Removed UIA Qt control tree, search box, click coordinates, and attachment dialog logic; replaced by `src/wechat_decrypt_tool/native_send/` |
| Legacy minimized-silent send module (formerly under `src/wechat_decrypt_tool/`) | **Deleted** | Removed `WS_EX_NOACTIVATE`, Send button geometry cache, and posted mouse clicks; replaced by `src/wechat_decrypt_tool/native_send/` |
| Legacy UIA image-send confirmation helper (formerly under `src/wechat_decrypt_tool/`) | **Deleted** | Removed with the legacy UIA image path in `src/wechat_decrypt_tool/wechat_ui_bridge.py` |
| Legacy send-mode radio switcher component (formerly under `frontend/components/`) | **Replaced** | Replaced by `frontend/components/NativeSendStatusPanel.vue` (channel status, risk notice, read-only `dryProbe` self-test) |
| `pyproject.toml` (`uiautomation==2.0.29`) | **Removed dependency** | Verified no module in `src/` imports `uiautomation` |
| `desktop/scripts/build-backend.cjs` | **Removed `"uiautomation"`** | Replaced with `frida` binary/module collection (`--hidden-import frida`, `--collect-binaries frida`) and `src/wechat_decrypt_tool/native_send/` data files |
| Dedicated silent-send backend tests (formerly in local `tests/`) | **Deleted** | Removed alongside the deleted minimized-silent send module |
| Legacy send-mode settings frontend test (formerly under `frontend/tests/`) | **Replaced** | Replaced by `frontend/tests/native-send-status-panel.test.js` |
| Legacy UIA/clipboard tests in local `tests/test_send_offload.py` | **Migrated / Cleaned up** | Updated to cover `NativeSendService`, `NativeFriendService`, and explicit `422` attachment rejection |

### 3.4 Existing Files to Modify

| File | Planned Changes |
| --- | --- |
| `src/wechat_decrypt_tool/wechat_ui_bridge.py` | Slim down into a thin compatibility facade (or re-export `WeChatBridgeError`, `ControlledSendError`, `WeChatRateLimitExceededError`, `WeChatBridge`) delegating `send_message`, `send_controlled_text`, and `probe_status` directly to `NativeSendService`, and raising `WECHAT_NATIVE_ATTACHMENT_UNSUPPORTED` (HTTP `422`) on `send_image` / `send_file`. Remove Win32 clipboard, `SetForegroundWindow`, `uiautomation`, and geometry cache code. |
| `src/wechat_decrypt_tool/api.py` | Keep `@app.exception_handler(WeChatBridgeError)` wired to `native_send.errors.WeChatBridgeError`; register startup recovery hook for incomplete `submitted` ledger operations and shutdown driver invalidation/detach. |
| `src/wechat_decrypt_tool/routers/chat_send.py` | Pass `account`, `username`, optional `intent_id`, `quote`, `mentions` to `NativeSendService` in `/chat/send`; make `/chat/send/image` and `/chat/send/file` fail fast with HTTP `422` (`WECHAT_NATIVE_ATTACHMENT_UNSUPPORTED`); remove `GET/PUT /chat/send/mode` (or return fixed `{"mode": "native_hook"}` during transition — recommend clean removal once frontend updated); add `POST /chat/send/native/probe` and extend `/chat/send/status`. |
| `src/wechat_decrypt_tool/routers/auto_reply.py` & `src/wechat_decrypt_tool/ai/auto_reply.py` | Replace display-name + UIA window binding with native account/process binding (`pid`, `process_created_at`, `hwnd`, `tid`, `module_sha256`, `native_account_id`); route sends directly by `session_id` (`wxid` / `@chatroom`); support multi-line sequence bursts with mid-sequence peer/owner interruption check; upgrade receipts to `server_accepted` / `local_outgoing_observed`; support native private-chat quote and group `@member` mentions. |
| `src/wechat_decrypt_tool/routers/general.py` | Add `POST /api/general/friend-verifications/probe` and `POST /api/general/friend-verifications/accept` (local-only) calling `NativeFriendService`; enrich `list_friend_verifications` items with deterministic `requestId` and `fingerprint` (never exposing raw `ticket` as a trusted client-supplied input). |
| `src/wechat_decrypt_tool/backend_entry.py` | Add `--native-identity-probe` CLI branch before FastAPI startup so PyInstaller frozen builds execute `identity_probe_worker` cleanly without needing external `python.exe`. |
| `frontend/components/AiSettings.vue` | Swap `<SendModeSettings />` for `<NativeSendStatusPanel />`. |
| `frontend/components/chat/MessageInputWorkspace.vue` | Disable / annotate image and file send actions with clear Chinese copy (`原生注入发送暂不支持图片与文件，请直接在微信客户端发送`), keeping error display intact if invoked. |
| `frontend/pages/contacts.vue` | Add explicit "通过验证" button for pending friend requests with confirmation state, loading state, and `needs_review` / error display. |
| `frontend/composables/useApi.js` | Update `sendChatMessage` / `getChatSendStatus`, add `probeNativeSend`, `probeFriendAccept`, `acceptFriendVerification`, remove `getChatSendMode` / `setChatSendMode`. |

---

## 4. Detailed Subsystem Design

### 4.1 Isolated Handle Identity Probe (`identity_probe.py` / `identity_probe_worker.py`)

A display name or `HWND` never proves which account owns a WeChat process. Before Frida attaches, the isolated worker proves the binding through active OS file handles:

1. **Supported Probe Purposes**:
   - `probe` (`active-database-handles-candidate`): verifies open handles to the bound account's core messaging databases (`message\message_0.db`, `contact\contact.db`, `session\session.db`) under `source_db_storage_path`.
   - `probeFriend` (`active-friend-database-handles-candidate`): additionally verifies open handles to `general\general.db` and `contact\contact.db`.
2. **Worker Protocol (stdin/stdout single-line JSON)**:
   - Request: `{"id": "<uuid>", "method": "probe" | "probeFriend" | "bind", "params": {"expectedAccountId": "<account>", "expectedDbStoragePath": "<canonical_path>"}}`.
   - Persistent `bind` mode (up to 63 requests per burst session, mirroring WeFlow's `helperSession`) avoids process-spawn overhead during multi-line bursts while preserving exact identity re-checks before every `commit`.
3. **Strict Validation**:
   - Require exactly one unambiguous x64 `Weixin.exe` matching the bound `db_storage` directory (matching device + file index / canonical path — never inferring `wxid` from a directory name suffix).
   - Require exactly one main window (`mmui::MainWindow` or `^Qt[0-9]{3,8}QWindowIcon$`), capturing `hwnd`, `tid`, `pid`, `process_started_at_utc_filetime`.
   - Compute streaming SHA-256 of on-disk `Weixin.dll` (`file_sha256`), `image_size`, `base_address`, and `FileVersion`.
   - Run handle path queries (`GetFinalPathNameByHandleW`) inside a bounded worker thread so a blocking named pipe triggers `scan_timeout` and lets the host kill the child process cleanly.
   - Retry only transient handle-table races (`active_databases_changed`, `database_handle_changed`, `handle_unverifiable`, `scan_timeout`, `database_families_incomplete`) using delays `[200, 600, 1500, 3000] ms` within a `20_000 ms` total budget.

---

### 4.2 PE Structural ABI Resolver & Template Compiler (`abi_resolver.py` / `abi_catalog.py`)

#### Resolution Pipeline
1. **Safe Disk Image Read**: verify `lstat` (regular file, not symlink, canonical realpath) before and after reading `Weixin.dll`, and assert `sha256(bytes) == identity.module.file_sha256`.
2. **PE64 & `.pdata` Parsing**: validate DOS/PE/AMD64/PE32+ headers, non-overlapping sections, and extract all `RUNTIME_FUNCTION` `(BeginAddress, EndAddress)` ranges from the Exception Directory, indexing functions by exact byte size (`by_size[size]`).
3. **Constraint-Propagation Solver**:
   - Match recipe `functions[]` by size, normalized 32-byte prefix (zeroing RIP/branch displacements), and full normalized SHA-256.
   - Propagate reference edges `(old_target -> new_target)` in up to 32 fixed-point rounds; fail immediately on `ABI_REFERENCE_CONFLICT`.
   - Relocate intra-function `sites` (hook addresses) once their parent function is uniquely matched.
   - Locate `tables[]` (vtables) in readable, non-writable, non-executable `.rdata` via 8-byte `imageBase + mapped_slot` lookups.
   - Verify all `leaves[]`.
   - Require **exactly one unique `(anchors, layout)` interpretation** across all catalog recipes; 0 matches → `WECHAT_NATIVE_ABI_UNSUPPORTED`, ambiguous matches → `WECHAT_NATIVE_ABI_UNVERIFIED`.
4. **Template Rendering (`abi_catalog.py`)**:
   - **Mandatory token types** (proven necessary by `4.1.15.13` vs `4.1.15.56` differences, see Section 8.1):
     - `number`: relocate reference RVAs, `timestamp`, `sizeOfImage`, vtable RVAs & slots, friend layout RVAs.
     - `string`: replace reference `profileId`, `version`, `sha256`, and live 64-byte / 32-byte `prefixHex` read directly from the verified `Weixin.dll` disk bytes.
     - `message-layout`: substitute `MESSAGE_LAYOUT` struct field offsets (`messageControlSize`, `quoteModelOffset`, `textOffset`, `mentionsOffset`, `quoteCore*Offset`, etc.).
     - `receipt-frame`: substitute `handlerJobPairFrameOffset` (e.g., `200` on `4.1.15.13`, `192` on `4.1.15.56`).
     - `receipt-output`: substitute how `businessResult` obtains the output pointer (`register` → `this.context.r12`; `frame_pointer` → `pointerAt(this.context.rbp, offset)`; `frame_address` → `this.context.rbp.add(offset)` — `4.1.15.13` uses `this.context.rbp.add(208)`!).
   - Cache compiled driver bundle in memory keyed by `(version, file_sha256)` (max 16 entries).

---

### 4.3 In-Process Frida Agents (`native_send/agents/`)

Loading the concatenated script into `Weixin.exe` does **zero native work** until `setup` or `friendSetup` is called.

#### A. Shared Core Agents
1. **`runtime_agent.js`**: verifies x64 Windows, `Process.id`, single canonical `Weixin.dll`, live PE headers (`Timestamp`, `SizeOfImage`), and 64-byte prefixes of all unpatched target functions (re-checking `module.base` at end of preflight). Never leaks raw pointers or native exception text over RPC.
2. **`native_account.js`**: walks `globalRva → app (vtable check) → app+0x68 shared_ptr → context (vtable check) → context+0x48 std::string` to read live logged-in `wxid`, rejecting system pseudo-accounts (`filehelper`, `weixin`, `gh_*`), and validates consistency via reverse-order re-read + second full snapshot.
3. **`native_dispatch.js`**: registers private Windows message `RegisterWindowMessageW("xwechat.NativeBridge." + 128bit_nonce)`, attaches a **function-form `ProbeListener`** to `user32.dll!DispatchMessageW`, matches exact `(tid, hwnd, msgId, wParam=nonce_hi64, lParam=sequence)`, saves/restores `this.lastError`, consumes slot before running the trusted synchronous closure, rejects async/thenables, enforces `10_000 ms` deadline via `GetTickCount64`, and defers `listener.detach()` via `setImmediate` if `callbackDepth > 0`.

> **Coroutine Safety Rule**: Every `Interceptor.attach` in `native_dispatch.js` and `native_receipt.js` MUST use function-form `ProbeListener` (not `{ onEnter, onLeave }`). WeChat 4.x uses stackful coroutines that switch stacks/threads; object-form `CallListener` traps the native return address and crashes WeChat. (Note: `native_friend.js` hooks `resultDispatch` only on a non-coroutine synchronous dispatch callback whose exact `returnAddress == base + resultReturnRva` is verified; if ported to `ProbeListener` as well, verify stack/arg availability at entry.)

#### B. Message Construction & Submission (`native_message.js`)
- Allocates one aligned OS page (`Memory.alloc(Process.pageSize)`), writes the 13-byte Win64 `InterlockedDecrement` stub (`mov eax,-1; lock xadd dword ptr [rcx],eax; sub eax,1; ret`), flips `rw-` → `r-x`, calls `FlushInstructionCache(-1, page, 13)`.
- Uses whole-page `Memory.alloc` for all scratch buffers so Frida Cloak does not hide allocations from `Process.findRangeByAddress`.
- Installs MSVC `std::string` fields (`len <= 15` inline SSO; `len > 15` via `Weixin.dll`'s own `allocate`, with `>= 0x1000` 32-byte alignment header).
- Constructs:
  - **Plain text**: `type = 1`, `subtype = 0`.
  - **Private-chat quote (`nativeAction.quote`)**: `constructQuoteCore` → populate fields → `projectQuoteModel` → `quotePresent = 1` → `rebuildQuoteKey` → `type = 49, subtype = 57` → `destroyQuoteCore`. Rejects group quotes or quote+mention combinations.
  - **Group `@mention` (`nativeAction.mentions`)**: requires `@chatroom`, `1..20` unique members, **hard-blocks `notify@all`**, requires `text` to begin with exact `@DisplayName\u2005` sequence, writes comma-joined member IDs to `mentionsOffset`.
- **`dryProbe()`**: constructs and cleanly destroys bare message, context, synthetic quote, and synthetic mention on the UI thread without calling `submitNewText`; asserts `safeToUnload == true`.
- **`submitOnce(messageToken, contextToken)`**: one-shot fence (`submitAttempted = true`), re-verifies image & live `verifyAccount()`, calls `submitNewText(carrier, context)`, atomically decrements caller strong refcounts on `context` & `message`. Any failure after `entered = true` quarantines all records, poisons the instance, and throws `NATIVE_SUBMIT_OUTCOME_UNKNOWN`.

#### C. 7-Hook Read-Only Receipt Observer (`native_receipt.js`)
Tracks only our registered `original` `shared_ptr` objects:
1. `constructJob` (`r14`) → binds `original` → `(job, jobControl, model, modelControl)`.
2. `enqueueJob` (`rbp - queueJobPairFrameOffset`) → asserts `jobControl.strong >= 2`, emits `local_queued` (`GetTickCount64`).
3. `saveStage` (`rdi`) → reads `localIdRaw`, `createTimeRaw`, `localStateRaw`.
4. `backfillModel` (`rax=job, rsi=newCtrl, rbx=oldCtrl`) → verifies unchanged content & key, rebinds `model` with `localIdRaw > 0`.
5. `singleBackfillModel` (`rcx=job, rax/rbx=new, r14=old`) → single-item DB writeback rebind.
6. `businessResult` (`rip == businessReturnRva`, output via template `receipt-output` token — `this.context.rbp.add(208)` on `4.1.15.13`) → parses `BaseResponse` (`baseCode`) and item (`itemCode`, `serverId`) for `type == 1` text messages, emits `business_result` (`accepted` with `serverMessageId`, `rejected`, or `unknown`).
7. `destroyOriginal` (`rcx`) → cleans up tracking map entry to prevent pointer-reuse false matches.

#### D. Friend-Request Acceptance (`native_friend.js` & `native_friend_runtime.js`)
Shares `runtime_agent.js`, `native_account.js`, `native_dispatch.js`, and `WeFlowNativeMessage.createApi`'s `createContextLease()` (for completion flag observation):
- **Profile anchors** (`friend.functions` + `friend.layout`): `constructRequest`, `executeRequest`, `destroyRequest`, `resultDispatch`, `carrierSize (0x58)`, `requestSize (0x90)`, `requestVtable`, `requestCopy`, `requestInvoke`, `requestDestroy`, `resultReturnRva`, `resultSize (0x70)`.
- **`friendDry()`**: calls `constructRequest` with synthetic dummy data (`weflow/xwechat_native_friend_dry`), verifies returned carrier & vtable & copied strings/scene/flags, creates & releases a context lease, calls `destroyRequest(object, 1)`, proves `safeToUnload == true` without calling `executeRequest`.
- **`friendCommit(operationId, credential, check)`**:
  - Builds native request with `{ name: credential.requestUsername, ticket: credential.ticket, scene: credential.scene, flags: 0, remark: credential.remark, labels: credential.labels }`.
  - Installs observer on `resultDispatch` matching exact `(context.object, context.control)` and `returnAddress == base + resultReturnRva`, capturing `successByte` (`u8` at `args[1]+0`) and `errorCode` (`s32` at `args[1]+4`): `successByte == 1` → `server_accepted`, else `outcome_unknown`.
  - Verifies live `verifyAccount()` inside the UI-thread dispatch callback, invokes `executeRequest(request.object, context.address)` (which deep-copies fields into WeChat's internal queue closure), then releases our caller `0x90` request closure.
- **`friendStatus()` / `friendClose()`**: polls `context.snapshot().complete` and `result` for up to `120 s`; only detaches `resultDispatch` observer and releases the context lease when `completed && callbackDepth == 0 && nativeInFlight == 0`.

---

### 4.4 Host Driver Lifecycle, Bursts & Quarantine (`driver.py`)

- **Shared Exclusive Lock**: Message operations and friend-accept operations share a single process-wide exclusive queue (`action_queue`) so two Frida sessions never attach to `Weixin.exe` concurrently.
- **Short-Lived Attach/Detach**:
  - Every `inspect`, `submit`, `open_burst`..`close_burst`, `inspect_friend`, and `accept_friend` ends with a strict drain sequence:
    1. Call `close` / `friendClose` RPC.
    2. Poll `status` / `friendStatus` every `100 ms` up to `DRAIN_TIMEOUT = 20_000 ms` until `running == False`, `pending == False`, `detached == True`, `nativePinned == False`, `diagnostics.safeToUnload == True`, and (for message sessions) `receipts.closed == True && receipts.detached == True && receipts.pinned == False`.
    3. Only after safe drain is proven: call `script.unload()` (`3s` timeout) → `session.detach()` (`3s` timeout).
- **Quarantine on Failed Drain**:
  - If drain/unload/detach fails or times out, **never force-unload and never kill `Weixin.exe`**.
  - Retain references to `(session, script)` in a module-level `retained_contexts` set (preventing GC teardown of live native trampolines), add `(pid, process_started_at)` to `blocked_processes`, and reject all subsequent operations with `WECHAT_NATIVE_PROCESS_QUARANTINED` until WeChat is restarted.
- **Lease Hard Caps**: `SEND_LEASE_MS = 120_000 ms`, `RECEIPT_LEASE_MS = 190_000 ms`, max `3` unsettled in-flight operations per burst, single recipient per burst.

---

### 4.5 Durable Intent Ledger, Dual-Source Confirmation & Friend Service (`ledger.py`, `service.py`, `friend_service.py`)

#### Message State Machine (`ledger.py` & `service.py`)

```mermaid
stateDiagram-v2
    [*] --> queued: "Validate payload, pacing & account binding"
    queued --> not_attempted: "Preflight / identity / account / guard failed before commit"
    queued --> submitted: "persist_submission() before commit() -> local_queued observed"
    submitted --> server_accepted: "businessResult (baseCode=0, itemCode=0, serverId>0)"
    submitted --> rejected: "businessResult (baseCode!=0 or itemCode!=0)"
    submitted --> local_outgoing_observed: "Decrypted DB matches localIdRaw / serverId / text"
    server_accepted --> local_outgoing_observed: "Post-ack DB row verification"
    submitted --> outcome_unknown: "Timeout / crash / drain failure / uncertain commit"
    outcome_unknown --> needs_review: "Manual review required (NEVER auto-resend)"
    not_attempted --> queued: "Bounded retry (4s, 10s; max 2) on transient errors only"
```

- **Crash Recovery**: On FastAPI startup, any ledger row left in `submitted` without terminal evidence moves to `outcome_unknown` (`INTERRUPTED_AFTER_SUBMIT`, `needs_review`); any row left in `queued` moves to `not_attempted` (`INTERRUPTED_BEFORE_SUBMIT`).
- **Mid-Sequence Interruption (Multi-line Replies)**: Before sending line `k > 0`, refresh the session snapshot; if a new peer message arrived or the owner manually sent a message in that chat, stop remaining lines and return exact `segments` progress.

#### Friend Acceptance Service (`friend_service.py`)
1. **Pending List (`list_pending(account)`)**:
   - Reads `FMessageTable` (`WHERE type_ = 37 AND is_sender_ = 0 ORDER BY timestamp_ DESC, rowid DESC LIMIT 1000`) from `general.db` and checks `contact` + `stranger` tables in `contact.db` (reusing `routers/general.py` logic).
   - Computes deterministic `request_id = "friend-" + sha256([account, row_id, user_name, encrypt_user_name, timestamp])` and `fingerprint = sha256([request_id, username, nickname, verification, sha256(ticket), scene, remark, label_ids])`.
   - Never accepts `ticket` or `encrypt_user_name` from HTTP requests.
2. **Pre-Commit Server-Side Re-Read (`accept(account, request_id, fingerprint, operation_id)`)**:
   - Acquires the shared exclusive action queue.
   - Prevents duplicate concurrent/unknown accepts for the same `(account, request_id)` or `(account, username)`.
   - After `friendSetup`, `friendDry`, and `friendPrepare`, the `before_commit_guard` callback re-reads `FMessageTable` and `contact.db` live, asserts the request is still pending with matching `fingerprint`, extracts `{ requestUsername, encryptedUsername, ticket, scene, remark, labels }`, re-verifies handle identity + live `nativeAccountId`, persists `attempted = True`, and invokes `friendCommit`.
3. **Outcome Recovery**:
   - If `friendCommit` returns `outcome_unknown`, subsequent status/recovery checks query `contact.db` (`SELECT username, local_type, flag, delete_flag FROM contact WHERE username = ?`) to verify whether the stranger became a confirmed friend — never blindly retrying `VerifyUser`.

---

## 5. End-to-End Message Send Sequence

```mermaid
sequenceDiagram
    participant Caller as "Router / AutoReplyService"
    participant Service as "NativeSendService"
    participant Pacing as "Pacing & Rate Limiter"
    participant Ledger as "SQLite Intent Ledger"
    participant Driver as "Frida Driver"
    participant Probe as "Identity Probe Worker"
    participant Agent as "Frida Agent (Weixin.dll)"
    participant DB as "Decrypted DB Snapshot"

    Caller->>Service: send_text(account, username, text, intent_id, native_action)
    Service->>Pacing: check_limits & apply typing/jitter delay
    Service->>Ledger: reserve(account, intent_id) -> status=queued
    Service->>Driver: open_burst(account)
    Driver->>Probe: probe active db_storage handles
    Probe-->>Driver: PID, start_time, HWND, TID, Weixin.dll SHA-256
    Driver->>Driver: resolve_abi(Weixin.dll) [cached by SHA-256]
    Driver->>Agent: frida.attach(pid) -> load -> setup -> dryProbe
    Agent-->>Driver: ok + nativeAccountId + capabilities
    Service->>Service: verify nativeAccountId == account
    Service->>Driver: prepare(operation_id, username, text, native_action)
    Driver->>Probe: recheck identity binding
    Driver->>Agent: recheck nativeAccountIdentity()
    Service->>Ledger: persist_submission() -> status=submitted, attempted=true
    Driver->>Agent: commit(operation_id) [PostMessageW -> DispatchMessageW UI thread]
    Agent->>Agent: constructMessage -> trackOriginal -> submitNewText -> release owner ref
    Agent-->>Driver: call_completed
    Driver->>Agent: poll receiptEvents(operation_id)
    Agent-->>Driver: local_queued (+ localIdRaw) -> business_result (accepted + serverMessageId)
    Service->>Ledger: commitReceipt(server_accepted, serverMessageId)
    opt Local DB Confirmation
        Service->>DB: verify matching outgoing row (localIdRaw / serverMessageId / text)
        Service->>Ledger: upgrade -> local_outgoing_observed
    end
    Service->>Driver: close_burst() -> close -> drain status -> unload -> detach
    Service-->>Caller: NativeSendReceipt
```

---

## 6. Enhanced Anti-Ban & Behavioral Pacing (`pacing.py`)

Because standard Frida hooking has no anti-detection stealth and WeFlow omits typing/global pacing, `xwechat` enforces stricter behavioral pacing on top of the existing `WeChatRateLimiter`:

| Control | Default Policy | Notes |
| --- | --- | --- |
| Duplicate content fence | `3.0 s` per `(session, content_hash)` | Retained on `outcome_unknown`; rolled back only on proven `not_attempted` |
| Per-session cooldown | `1.5 s` + CSPRNG jitter `0.2–0.8 s` | Prevents robotic fixed-interval bursts |
| Multi-line inter-message delay | Simulated typing delay `clamp(chars * 45 ms, 600 ms, 3500 ms)` + `±25%` CSPRNG jitter | Replaces WeFlow's back-to-back ~50 ms line blasting |
| Global rolling rate caps | `15 msgs / min`, `120 msgs / hour` (bounded configurable, cannot be set unlimited) | Guards against runaway auto-reply loops |
| Friend-accept rate cap | Min `3.0 s` + jitter `0.5–1.5 s` between accepts; max `10 accepts / hour` | Prevents bulk friend-accept spam signals |
| Hard-blocked high-risk actions | `notify@all` forbidden; bulk fan-out API forbidden; proactive mode off by default (private-only, `1–5/day`, `6h` quiet, `09:00–22:00`) | Prevents spam/mass-mention triggers |
| Zero persistent idle hooks | Always `close` → drain → `unload` → `detach` when finished; `120 s` send lease cap | Minimizes Frida attachment window |

---

## 7. API & Frontend Contract

### 7.1 Endpoints

1. **`POST /chat/send`** (`routers/chat_send.py`):
   - Request: `account`, `username`, optional `display_name`, `content`, optional `intent_id`, optional `quote`, optional `mentions`.
   - Response: `success`, `session` (`username`), `operation_id`, `content_length`, `duration_ms`, `timestamp`, `confirmation` (`"local_queued" | "server_accepted" | "local_outgoing_observed"`), `server_message_id`.
2. **`POST /chat/send/image` & `POST /chat/send/file`**:
   - Explicitly reject immediately with HTTP `422`, `code: "WECHAT_NATIVE_ATTACHMENT_UNSUPPORTED"`, `detail: "当前原生注入版本暂不支持发送图片或文件"`.
3. **`GET /chat/send/status`**:
   - Returns `{ running, pid, window_found, hwnd, locked, native: { ready, wechat_version, abi_status, account_matched, quarantined, can_quote, can_mention_members, can_send_group, can_accept_friend, detail } }`.
4. **`POST /chat/send/native/probe`**:
   - Local-only read-only self-test (`identity_probe` → `resolve_abi` → `dryProbe` + `friendDry`, **zero messages sent / zero friends accepted** → clean `detach`).
5. **`GET /api/general/friend-verifications`** (`routers/general.py`):
   - Keep existing fields and add `requestId` and `fingerprint` for pending `type == 37 && !isSender` rows.
6. **`POST /api/general/friend-verifications/probe`** & **`POST /api/general/friend-verifications/accept`** (new, `local_only`):
   - Accept payload: `{ account, request_id, fingerprint, operation_id? }` (never accepts `ticket` from client).
   - Response: `{ operation_id, request_id, username, state: "server_accepted" | "confirmed_contact" | "not_attempted" | "outcome_unknown", error_code? }`.

### 7.2 Error Code Catalog (Fail-Fast, No Fallback)

| Error Code | HTTP | Meaning | Auto-Retry? |
| --- | --- | --- | --- |
| `WECHAT_NATIVE_UNAVAILABLE` | 503 | Frida runtime or manifest SHA-256 check failed | No |
| `WECHAT_NATIVE_IDENTITY_FAILED` | 409 | Handle probe could not uniquely bind `account` to a `Weixin.exe` PID/HWND | Bounded (`not_attempted`) |
| `WECHAT_NATIVE_ACCOUNT_CHANGED` | 409 | Live in-memory `wxid` does not match selected `xwechat` account | No (pause auto-reply) |
| `WECHAT_NATIVE_ABI_UNSUPPORTED` | 422 | Local `Weixin.dll` did not match any structural recipe | No |
| `WECHAT_NATIVE_ABI_UNVERIFIED` | 500 | Ambiguous recipe match or `dryProbe`/`friendDry` layout check failed | No |
| `WECHAT_NATIVE_PROCESS_QUARANTINED` | 409 | Prior cleanup/drain failed; restart WeChat to clear | No |
| `WECHAT_NATIVE_BUSY` | 409 | Shared exclusive action queue is busy | Bounded (`not_attempted`) |
| `WECHAT_NATIVE_ATTACHMENT_UNSUPPORTED` | 422 | Image or file send requested in native-hook edition | No |
| `WECHAT_NATIVE_SEND_REJECTED` | 409 | `businessResult` returned non-zero `baseCode` / `itemCode` | No |
| `WECHAT_NATIVE_SEND_UNKNOWN` | 504 | Entered `submitNewText` or interrupted before receipt finalized (`needs_review`) | **NEVER** |
| `WECHAT_FRIEND_REQUEST_CHANGED` | 409 | `FMessageTable` row missing, already accepted, or fingerprint changed before commit | No |
| `WECHAT_FRIEND_OUTCOME_UNKNOWN` | 504 | Entered `VerifyUser` (`executeRequest`) but completion/result uncertain (`needs_review`) | **NEVER** |

### 7.3 Frontend UI Changes (Chinese UI Copy Preserved)

- **`frontend/components/NativeSendStatusPanel.vue`** (replaced the legacy send-mode switcher in `frontend/components/AiSettings.vue`):
  - Displays current native channel status (WeChat version, ABI match, account match, capabilities: 文字 / 引用 / 群@ / 好友通过).
  - Explicit risk & limitation notice (Frida short-lived injection, no image/file sending yet, `outcome_unknown` never auto-resends).
  - **"检测原生发送通道（不发消息）"** button calling `POST /chat/send/native/probe`.
- **`frontend/components/chat/MessageInputWorkspace.vue`**:
  - Clearly indicates image/file sending is unsupported in the native-hook edition (disables send button for attachments or surfaces the `422` error cleanly without silent dropping).
- **`frontend/pages/contacts.vue`**:
  - Adds **"通过验证"** button on pending friend-verification items, showing pending/confirmed/needs-review state clearly.

---

## 8. Verified Offline ABI Baseline (`Weixin.dll 4.1.15.13`) & Maintenance

### 8.1 Offline Verification Record (2026-12-11, Read-Only Disk PE Check)

Executed offline structural resolution against an installed Windows `Weixin.dll` `4.1.15.13` binary (zero process attachment, zero hooks installed):

- **File Identity**:
  - Size: `201,552,944` bytes (`sizeOfImage: 202,039,296`)
  - Timestamp: `1789961080`
  - SHA-256: `10f8e995453e2da46d4f2b5080cd6da1f13cc5147746adc119ceae38cb039de5`
- **Resolution Result**: **`ok: true`** in `1,446 ms`
  - Matched recipe: `abi-ef91e5e789a5880bd0b213676f7234a921118a61ec034a9f15e2508484da4d90`
  - Resolved anchors: **52 / 52** (10 message functions, 7 receipt hooks, 5 account snapshot symbols, 4 friend functions + 5 friend layout RVAs, 8 core vtables, 9 receipt layout vtables/callsites, 4 receipt context symbols)
  - Sample resolved RVAs on `4.1.15.13`:
    - `message.constructMessage`: `0x6f4c70` (`7294064`)
    - `message.submitNewText`: `0x19d0be0` (`27069376`)
    - `friend.constructRequest`: `0x1778670` (`24610992`)
    - `friend.executeRequest`: `0x177f660` (`24639648`)
    - `receipt.businessResult`: `0x3a00cef` (`60820783`)
    - `account.globalRva`: `0xb9115e0` (`194061968`)
  - **Critical `4.1.15.13` Frame Layout Difference**:
    - `receiptContext.handlerJobPairFrameOffset = 200` (`0xc8`, vs `192` / `0xc0` in `4.1.15.56`)
    - `receiptContext.outputKind = "frame_address"`, `outputOffset = 208` (`this.context.rbp.add(208)`, vs `this.context.r12` in `4.1.15.56`)

This confirms two essential engineering facts:
1. All message-send, quote, `@mention`, receipt-hook, account-reader, and friend-accept anchors are already resolvable on `4.1.15.13`.
2. The Python template compiler **must** implement the `receipt-frame` and `receipt-output` (`register` / `frame_pointer` / `frame_address`) token substitutions from `abi-bridge.cjs` — hardcoding `r12` / `0xc0` would break receipt confirmation on `4.1.15.13`.

### 8.2 Future WeChat Update Procedure
1. Run `python tools/native_abi_probe.py --dll <Weixin.dll> --offline` against the new binary.
2. If resolved (`ok: true`), run `--dry-probe` against the live client (zero sends) to verify `MESSAGE_LAYOUT` struct offsets and `safeToUnload == true`.
3. If `abi_unresolved`, reverse-engineer changed function/struct patterns offline and append a new verified recipe to `wechat4_catalog.json`, then regenerate `manifest.json`.

---

## 9. Security, Privacy & Packaging

### 9.1 Security & Diagnostics
- All send, probe, and friend-accept endpoints enforce `local_only`.
- Native diagnostics emit only fixed codes, stage names, UUIDs, and counters — **never** message bodies, `ticket` values, recipient IDs, pointers, Frida stack traces, or user directory paths.
- `manifest.json` SHA-256 verification runs before loading any JS agent script or ABI catalog.

### 9.2 Dependencies & Windows Build (`pyproject.toml` & `desktop/scripts/build-backend.cjs`)
- **Remove**: `uiautomation==2.0.29` from `pyproject.toml`, `uv.lock`, and `desktop/scripts/build-backend.cjs`.
- **Add**: pinned `frida` Windows x64 wheel in `pyproject.toml` & `uv.lock`.
- **PyInstaller updates (`desktop/scripts/build-backend.cjs`)**:
  - `--collect-binaries frida` and `--hidden-import frida`
  - `--add-data` for `src/wechat_decrypt_tool/native_send/agents` and `src/wechat_decrypt_tool/native_send/profiles`
  - Frozen `identity_probe_worker` runs via `sys.executable --native-identity-probe` (dispatched in `backend_entry.py`) instead of requiring a system Python interpreter.
- **AV Heuristic Notice**: document clearly that bundling `frida` (`_frida.pyd` / embedded `frida-agent.dll`) may trigger Windows Defender / AV alerts.

---

## 10. Phased Implementation Plan & Verification Matrix

### Phase 1: Core Infrastructure, Offline ABI & Handle Probe (Zero Injection)
- Add `frida` to `pyproject.toml` and remove `uiautomation`.
- Build `native_send/{errors,models,ledger,pacing,abi_resolver,abi_catalog,identity_probe,identity_probe_worker}.py`, `profiles/wechat4_catalog.json`, `profiles/manifest.json`, and `tools/native_abi_probe.py`.
- Wire `--native-identity-probe` in `backend_entry.py`.
- **Verification**:
  - *Automated unit tests*: PE parser, conflict/ambiguous rejection, template rendering for both `4.1.15.13` (`frame_address` / `200`) and `4.1.15.56` (`r12` / `192`), ledger crash recovery (`submitted` → `outcome_unknown`), pacing caps/jitter, handle probe timeout kill.
  - *Offline real-binary test*: `native_abi_probe.py --dll <Weixin-dir>\4.1.15.13\Weixin.dll --offline` resolves all 52 anchors.

### Phase 2: Frida Agents, Driver & Read-Only Live `dryProbe` / `friendDry`
- Port the 8 JS agents into `native_send/agents/`, seal `manifest.json`, implement `driver.py` (attach, RPC timeout/cancel, burst leases, drain verification, `blocked_processes` quarantine, `epoch` invalidation).
- **Verification**:
  - *Automated unit tests*: mocked Frida lifecycle (drain timeout → quarantine, RPC error sanitization, `submitOnce` reuse rejection, single-recipient burst lock).
  - *Real WeChat read-only test (`4.1.15.13`)*: `native_abi_probe.py --account <acct> --dry-probe` proves handle binding, live `wxid` readback, `dryProbe()` + `friendDry()` `safeToUnload == true`, clean `detach`, zero messages sent, zero friends accepted.

### Phase 3: Message Send, Friend Accept, Auto-Reply & Legacy Cleanup
- Implement `service.py` (`NativeSendService`) and `friend_service.py` (`NativeFriendService`).
- Removed the legacy Qt UIA, minimized-silent, and UIA image-confirmation modules, stripped legacy UIA/silent code from `src/wechat_decrypt_tool/wechat_ui_bridge.py`, and deleted obsolete tests.
- Update `routers/chat_send.py` (including `422` attachment rejection), `routers/auto_reply.py`, `ai/auto_reply.py`, `routers/general.py`, and frontend (`NativeSendStatusPanel.vue`, `AiSettings.vue`, `MessageInputWorkspace.vue`, `contacts.vue`, `useApi.js`).
- **Verification**:
  - *Automated backend + frontend tests*: router contracts (`422` for image/file, `200` for native text, friend accept validation rejecting client tickets), auto-reply mid-sequence stop & `needs_review`, Vue component tests.
  - *Real WeChat send acceptance (`4.1.15.13`, explicit user authorization)*:
    1. Background plain-text send to `filehelper` while WeChat is minimized on another chat → verify `server_accepted` + `local_outgoing_observed` + clean `detach`.
    2. Private-chat native quote reply and group `@member` mention (plus verify `notify@all` rejected).
    3. Multi-line sequence send with pacing delay + mid-sequence interruption test.
    4. Live account mismatch rejection (`WECHAT_NATIVE_ACCOUNT_CHANGED`, `not_attempted`).
    5. Real friend-request acceptance on an explicit owner-designated test request (verify `server_accepted` / `contact.db` confirmation).
    6. Separate real-model + real-WeChat auto-reply acceptance.

### Phase 4: Frozen Windows Packaging & Installer Acceptance
- Update `desktop/scripts/build-backend.cjs`, rebuild `wechat-backend.exe` and Electron package.
- **Verification**:
  - *Installer acceptance*: run packaged app on Windows x64, verify frozen `frida` loading, frozen `--native-identity-probe`, bundled `manifest.json` SHA-256 verification, UI channel self-test, and a real background text send.

> Per `AGENTS.md`, each verification category (automated tests, offline PE check, real read-only `dryProbe`, real WeChat send / real model inference, and frozen installer acceptance) must be recorded separately and never combined as a single "fully verified" claim.
