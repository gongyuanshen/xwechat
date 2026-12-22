# AI services, model choices and permissions

This guide describes the source tree, not a released installer. Real Qwen tests and one approved connection check each for DashScope and the signed-in ChatGPT plan used synthetic text. The Windows development app completed ChatGPT sign-in, plan authorization and catalog retrieval. The [first five](#five-feature-plan-verification-2026-12-15) and [remaining eleven](#remaining-eleven-feature-checks-2026-12-15) feature checks used live ChatGPT inference, synthetic inputs and isolated WeChat fixtures.

## Connect and choose a model

1. Open **Settings → AI services → Model services**. For a local server, prepare and load a model in LM Studio (start its local server), Ollama (start its service), or your own manager. Check the address and port against the manager. The app does not download these weights, scan the machine or start the server.
2. Add the service. Check the protocol, base URL and optional credential. Fetch or refresh the model list. A connection failure, rejected credentials, empty list and missing saved model are different problems. For an ordinary compatible endpoint that does not publish a list, switch to manual entry in settings. Entering an ID is not a successful connection test.
3. Save the model. You can keep several IDs under one ordinary service. Check the capabilities of **each** model: context and output limits, images, tools, reasoning and structured output. Capabilities of a different ID are not evidence for this model.
4. Choose the default text model and, where needed, a vision model and independent reviewer. For each function, follow its default or select a saved model. A narrower explicit selection on a rule, conversation or request takes precedence. Changing the Agent does not change the default. Removing a pin restores inheritance. A missing, ambiguous, deleted or stale selection requires a decision; the app will not pick the first available model. A missing legacy vision service will not redirect images to the writer. If you removed and re-added a model ID, reselect it to restore a stale pin.
5. Select the data account and grant access for the purpose and actual recipient. **Test connection** sends a synthetic text or image probe. **Recognition test** sends only the preset or text you submit with a temporary message ID. Review the displayed target, emotion, intent, explanation and uncertainty. Valid structure does not establish accuracy. Changing the input, model or account invalidates the old result. No chat, memory or index is searched; no label, portrait or analysis-history entry is created. Both tests may consume usage.

Model listing is not inference. A local URL, even loopback, does not establish that the manager will run offline. Check the manager's forwarding and billing settings. A model with vision can process images itself if there is no separate vision binding. An explicit vision binding is not optional when invalid, and text-only models cannot silently discard required images. Review is a separate role, not implied by the writer.

## Sign in with ChatGPT on Windows

Use **Continue with ChatGPT** on the same settings page. Complete sign-in in the system browser and return to the app. A signed-in identity without plan permission cannot generate. Use **Authorize plan use** when needed, verify the current account and workspace, refresh the official catalog and explicitly save a listed model. Signing in alone never changes a binding. There is no custom endpoint, forwarded token, manual model ID or pasted credential for this connection.

**If the browser returns but the app reports an error**, the browser has only delivered a response. The app still has to exchange the code, validate the signed identity and save the account. Check the message under **Continue with ChatGPT**. For troubleshooting, share the error text and time, not the callback URL. A model catalog refresh or a paid test request cannot fix a failed sign-in.

**If the browser times out first**, close the stale tab. While the app is waiting, choose **Restart sign-in**. If the attempt has already ended, choose **Continue with ChatGPT**. Finish in the new tab. Retrying the old web page does not renew the app's request. The ten-minute countdown is the local callback deadline, not a promise that the web session will last that long. An error shown only on the web page cannot update the app without a callback.

Restart closes the previous listener before opening a fresh request for the same account and consent choice. Once the backend receives a valid callback, it stops the local expiry timer. Identity verification then has its own 60-second limit. ChatGPT connections use the Windows HTTPS proxy and host exceptions when configured. API-key and local model routes are unchanged.

The backend handles the one-time loopback handoff and callback, PKCE and identity validation. It protects sessions with Windows DPAPI, verifies a current-user-only file ACL before each atomic write and serializes refresh. Use a Windows location that supports file permissions. The renderer and tasks receive references, not login secrets. Changing accounts or sessions invalidates the old request identity; reload the catalog and check bindings and schedule permissions again. **Disconnect** removes local credentials and attempts remote revocation. If the app cannot confirm revocation, review the connection in ChatGPT. Disconnecting does not recall previously sent data.

Plan usage belongs to the signed-in account, **not** the API key balance. See [ChatGPT usage](https://chatgpt.com/settings/usage) and the provider's own bill. In **AI services → Usage records**, distinguish the target, model, operation, status and reported tokens. Missing usage is unknown, not zero; the app does not estimate the remaining plan allowance. A refusal, content filter, limit, incomplete stream or lost permission is not success. No request is transferred to a second account or paid API.

The implementation uses the [open-source sign-in protocol](https://developers.openai.com/siwc/token-sharing-open-source/sign-in), [model catalog and streaming Responses](https://developers.openai.com/siwc/token-sharing-open-source/models-and-inference), [session guidance](https://developers.openai.com/siwc/token-sharing-open-source/profiles-and-sessions) and [preview constraints](https://developers.openai.com/siwc/token-sharing-open-source/preview-limitations). Plan requests set `store: false` and `stream: true` and require a completed response. Local scheduling does not request server-side background mode. The preview does not accept an output-token cap, so a local planning budget is not a provider-side spending limit. The [DevKit license](https://github.com/openai/sign-in-with-chatgpt-devkit/blob/main/LICENSE) has non-commercial and distribution conditions; no DevKit code is bundled here.

## What can be sent

Each row uses the selected service for the named feature. The last column describes **when the app dispatches a request**, not a real-inference pass. “User” means a direct action by the account holder. “Automatic” uses the feature's own activation and event conditions, not a summary schedule. “Timer” requires a separately approved interval or daily schedule. Each feature requires its own permission for the account and recipient. All roles require compatible capabilities. Check the provider's [sign-in terms](https://openai.com/policies/sign-in-with-chatgpt-terms/) and [usage policies](https://openai.com/policies/usage-policies/) separately. A saved model does not guarantee service acceptance; another model is never silently substituted.

| D4 / F5 | Trigger and destination | Material and result boundary | ChatGPT plan |
| --- | --- | --- | --- |
| 1 | Incoming chat → automatic reply writer and reviewer | Allowed messages, context, style, enabled memory and references; reviewer also sees the draft. WeChat submission is separate. | Automatic |
| 2 | Loaded, paged or incoming messages → recognition | Other participants' text, relevant context and source IDs. No fabricated neutral labels. | Automatic |
| 3 | Start a person, member or group portrait → portrait model | Scoped expressions, behavioral features, labels and cited evidence. The separate OpenAI API-key connection remains unavailable for this purpose. | User |
| 4 | Due summary rule → schedule text and optional vision | Incremental chat, speakers, timestamps, media, segment summaries and merge. No old-plan replay, count trigger or run-now permission. | Timer |
| 5 | Sidebar or chat panel question → Agent | Question, authorized chats, attachments, specialists, evidence and answers. Continue checks the original identity; rerun is a new action. | User |
| 6 | Start summary → manual summary | Selected messages, times, speakers and references; each segment and the merge use the same approved scope. | User |
| 7 | Recent chat or selected search results → minutes | Selected text or type, speaker, time, source IDs and partial summaries. Only complete cited results can be exported. Word/PDF rendering does not infer again. | User |
| 8 | Input toolbar suggestion → draft | Recent conversation and reply target. Produces editable text, never a send. | User |
| 9 | Try a style → preview writer and optional vision | Selected style, recent context, knowledge, specialist instructions and explicitly enabled contact memory. Memory revision is checked. | User |
| 10 | Ask about a saved topic → library | Selected version, preserved text, reports and citations. Viewing, restoring or saving is not an inference trigger. | User |
| 11 | Matching rule → alert text and optional vision | Conditions, incremental material and sources. Errors differ from no match. Running a rule now is not a scheduled turn. | Timer |
| 12 | Silence after a conversation → follow-up writer and reviewer | Eligible context, plan, style, references, memory and draft. Conditions are rechecked before sending. | Automatic |
| 13 | Incoming friend request → referral judgment | Applicant identity, verification text, recommendation and related messages. Manual and rule-only modes do not call a model. | Automatic |
| 14 | Image or scanned page → parent feature's vision role | Image data and task context for overview, close reading or captioning. Check the image recipient before the first byte; local OCR is separate. | Inherits parent |
| 15 | Agent or library step → parent model and configured roles | Tool inputs/results, specialist work, notes, compression, handoff and report. Local tool execution alone does not start inference. | Inherits parent |
| 16 | Click a test → connection or recognition test | Synthetic prompt/picture or deliberately submitted text. No permanent chat result. | User |

For automatic replies and follow-ups, select a writer and, when assisted replies are enabled, a different reviewer. These can be two saved models on the same ChatGPT connection. Check both **Automatic reply** and **Follow-up** permissions, even if both inherit the same default. A pinned conversation choice takes precedence. For referrals, select model judgment; manual and rule-only modes do not call a model.

Keyword search, local BGE retrieval, existing indexes, speech recognition, OCR, contact memory extraction, pure rule evaluation and history browsing do not require a generative service. Selecting a result as evidence for a model is a separate action.

## Change or revoke access

- Approve **data account × feature × recipient**, not just a display name. A new account, purpose or actual service requires separate approval. Different contacts within that scope do not. Check each receiver if text, vision and review go to different services. Plan permission, sharing data, enabling a timer and permission to send WeChat messages are separate decisions.
- Preview the affected accounts, old and new choices and counts before editing, removing or switching services. Cancel to leave the old configuration intact. A stale preview must be refreshed. On confirmation, only checked, authorized functions may take new work; unchecked affected functions pause. An unchanged fixed rule is not moved just because the default changed.
- Old queued work is **Waiting for confirmation**, including after restart. Inspect the account, original scope and proposed target. Confirm only the intended item. The backend rechecks the account, original messages, rule, capabilities, service revision and permissions. Old plan timers cannot be replayed as new scheduled turns.
- Revoke permission in AI services to prevent further requests. A segment, reviewer or tool follow-up must not escape revocation. Work already sent cannot be recalled or reissued to a different recipient automatically. A WeChat send with an unknown outcome stays under manual review with its evidence and attachments; it is not retried.

## Implementation and removed entries

[Model selection](../src/wechat_decrypt_tool/ai/model_selection.py), [access checks](../src/wechat_decrypt_tool/ai/model_access.py), [transactional changes](../src/wechat_decrypt_tool/ai/model_switch.py) and [waiting tasks](../src/wechat_decrypt_tool/ai/model_waiting.py) reuse AIStore. [Settings](../frontend/components/AiSettings.vue) and feature selectors use saved references, not independent service credentials. [ChatGPT sessions](../src/wechat_decrypt_tool/ai/chatgpt.py) are separate from ordinary API key storage. [Portraits](chat-insights.md) and [Agent](chat-agent.md) describe the corresponding scopes.

The old global selection writer, engine switch and Laya-only status, download, pause and import routes were removed. The four local classifier/runtime modules, model manifest, dedicated notices, download and validation scripts, startup and shutdown hooks, acceleration polling and exclusive test cases were removed with them. The desktop packager still collects the shared resource directory; the removed files no longer enter the archive. There is no weight migration or shared-directory purge. Earlier history remains readable within its original account and removal scope. Old labels and opt-in switches do not authorize or impersonate a new model. Shared ONNX, speech, retrieval and OCR resources remain.

## Verification

Run from the checkout with isolated data and output directories. These checks use synthetic material, not a current user's database or API key:

```powershell
uv lock --check --offline
uv run --locked --inexact --group dev --extra voice-transcription python tools/verify_ai_runtime.py
$tests = (Get-ChildItem tools/tests/test_*.py | Where-Object Name -Match '^test_(chat_minutes|reply|contact_memory|g0_auto_reply|referral|agent_studio|unified_ai|ai_|chatgpt|insight|model_selection)').FullName
uv run --locked --inexact --group dev --extra voice-transcription python -m pytest -q @tests
npm --prefix frontend test
node --test (Get-ChildItem -LiteralPath .\desktop\tests -Filter *.test.cjs).FullName
npm --prefix frontend run generate
```

- [Routing and permission checks](../tools/tests/test_unified_ai.py), [scheduler](../tools/tests/test_ai_schedule.py) and [portraits](../tools/tests/test_insight_routing.py) cover stale changes, revocation, restart, original-message identity and interrupted work. In the queue scenario ten affected entries wait across restart, one fixed control remains on its old target, and confirming one item sends only that item to the new target. Nine remain waiting.
- [Session](../tools/tests/test_chatgpt_plan.py), [feature](../tools/tests/test_ai_plan_entries.py) and [graph](../tools/tests/test_ai_plan_graph.py) tests exercise synthetic callback, scopes, refresh, account changes, refusal, malformed or incomplete responses, limits and routing. A scripted response is not evidence of provider acceptance, account charges or accuracy.
- [Desktop harness](../tools/serve_snapshot_chat_acceptance.py): supply `--minutes-search --unified-ai` with the Electron executable, Playwright package, fresh temporary parent and output paths. Inspect rendered screens and the request ledger, not just the exit code. The harness uses two synthetic accounts, scripted loopback services and document readback.
- [Recognition CLI](../tools/verify_live_insights_model.py): `--preflight --model-config tmp/qa.json --output tmp/qa-preflight` requires one credential-free ProviderInput JSON and a new output path. A preflight does not call a model. Real tests require an explicitly supplied service, model and exact normalized `--approve-recipient`. Do not point a QA run at daily settings.
- The private `tests/test_ai*.py` and `tests/test_local_search*.py` suites are absent here; the legacy aggregate runner is not evidence for them.

### Reproduce the rendered checks

Start the fixture server from `frontend` with `node node_modules/vite/bin/vite.js --config vite.acceptance.config.mjs --host 127.0.0.1 --port 3087 --strictPort`. In a second PowerShell at the repository root, set `XWECHAT_BROWSER` to a test Chromium executable and `XWECHAT_PLAYWRIGHT` to the absolute Playwright package folder. This code uses a new output folder, not your normal browser profile.

```powershell
$qa = Join-Path (Get-Location) ('tmp/ai-check-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $qa -ErrorAction Stop | Out-Null
$env:WECHAT_TOOL_DATA_DIR = Join-Path $qa 'data'
$env:WECHAT_TOOL_OUTPUT_DIR = Join-Path $qa 'output'
$env:XWECHAT_FIXTURE_ORIGIN = 'http://127.0.0.1:3087'
$env:XWECHAT_PLAN_OUTPUT = Join-Path $qa 'plan'
$env:PYTHONPATH = "$PWD/tools/tests;$PWD/tools;$PWD/src"
uv run --locked --inexact --group dev --extra voice-transcription python -m pytest -q tools/tests/verify_plan_browser.py
if ($LASTEXITCODE) { throw 'Plan browser check failed' }
foreach ($name in 'live-recognition','chat-insights','insights-dashboard','auto-reply') {
    $page = if ($name -eq 'insights-dashboard') { 'chat-insights' } else { $name }
    node "frontend/tests/fixtures/verify-$name-browser.cjs" --browser $env:XWECHAT_BROWSER --playwright $env:XWECHAT_PLAYWRIGHT --output "$qa/$name" --fixture "$env:XWECHAT_FIXTURE_ORIGIN/tests/fixtures/$page.html"
    if ($LASTEXITCODE) { throw "Fixture failed: $name" }
}
uv run --locked --inexact --group dev --extra voice-transcription python tools/serve_snapshot_chat_acceptance.py --electron desktop/node_modules/electron/dist/electron.exe --playwright $env:XWECHAT_PLAYWRIGHT --temp-parent $qa --output "$qa/desktop" --minutes-search --unified-ai --revisions 1 --cold-mib 1
```

Inspect the screenshots and `browser.json`, `unified-wire.json`, `document-check.json` and `plan/protocol.json` together. The [plan browser test](../tools/tests/verify_plan_browser.py) runs the settings UI, local API, real loopback listener and Windows encryption. A scripted identity provider replaces the external browser handoff, discovery, token and inference endpoints. The official site is not opened.

### Evidence by feature

| Rows | Reproducible checks with synthetic inputs |
| --- | --- |
| 1, 12 | [Automatic reply and follow-up](../tools/tests/test_reply_assist.py), [plan writer and reviewer](../tools/tests/test_ai_plan_actions.py), [unknown receipts](../tools/tests/test_g0_auto_reply.py): separate roles, changed conditions, no automatic submission on review failure, no replay of an uncertain send. |
| 2, 3 | [Recognition and portrait provenance](../tools/tests/test_insight_routing.py): live batch held across restart, no invented labels, member identity and evidence checks, previous result retained on failure. |
| 4, 6, 11 | [Schedules](../tools/tests/test_ai_schedule.py), [plan timers](../tools/tests/test_chatgpt_plan.py) and [segmentation and alerts](../tools/tests/test_ai_plan_entries.py): due versus manual, revoked access, segmented merge, hit, no hit and failure. |
| 5, 10, 15 | [Agent graph](../tools/tests/test_ai_plan_graph.py), [specialists](../tools/tests/test_agent_studio.py) and [checkpoints](../tools/tests/test_ai_checkpoints.py): both panels, versioned topic with restricted tools, deduplicated rerun, child scope, reduction, relay, compaction, synthesis and per-call usage. Internal stages are driven explicitly; this is not a real model choosing a plan. |
| 7 | [Minutes](../tools/tests/test_chat_minutes.py), [document validation](../tools/tests/test_chat_minutes_docx.py) and [plan entry checks](../tools/tests/test_ai_plan_entries.py): recent and filtered input, splitting and merge, source rejection, cancellation and readback. |
| 8, 9 | [Draft and preview](../tools/tests/test_ai_plan_entries.py), [reply context](../tools/tests/test_reply_context.py) and [memory](../tools/tests/test_contact_memory.py): distinct targets, no send, material scope, permission and revision checks. |
| 13 | [Referrals](../tools/tests/test_referrals.py) and [plan judgments](../tools/tests/test_ai_plan_actions.py): manual and rule-only paths do not infer. The model path distinguishes approval, rejection and an interrupted stream. |
| 14 | [Agent scan tests](../tools/tests/test_ai_plan_graph.py) and [image role tests](../tools/tests/test_ai_plan_entries.py): PDF page rendering, overview and full reading, selected visual model, no text-only substitution, cache reuse and revocation before another image. For style previews, summaries and alerts the visual role received the picture, while the writer received only its description. The synthetic catalog and response model were checked separately. |
| 16 | [Routing](../tools/tests/test_unified_ai.py) and [rendered settings](../tools/verify_unified_ai.cjs): model listing, image probe, trial messages, invalid source, account switch, request cancellation and zero permanent results. |

For **F5.1 auto-reply, F5.2 message recognition, F5.3 person classification, F5.12 proactive follow-up and F5.13 referral judgment**, the [plan dispatch tests](../tools/tests/test_ai_plan_entries.py) use the same permission endpoints as Settings. They exercise an inherited model, a feature-specific model, a provider refusal without retry and revocation before another request. The external identity and Responses endpoints are simulated. These tests do not verify real account eligibility, allowance consumption or WeChat delivery.

### Isolated Windows results (2026-12-14, Pacific time)

| Layer | Observed result |
| --- | --- |
| Baseline | 304 targeted Python checks, 98 Node checks, 1,790 frontend component tests and 300 desktop tests passed before the changes. No baseline failures in those runs. |
| Backend | 430 primary tests passed, including seven checkout-local output tests, plus 348 checks on adjacent areas including receipt handling, account boundaries, lock and migration recovery. LangGraph emitted two experimental v3 streaming warnings. Offline lockfile and synthetic runtime checks passed. |
| Frontend and desktop | 98 Node checks, 1,793 component tests and 300 desktop tests passed. The static build generated 45 routes. Four additional rendered fixtures passed 57 checks in Chromium via Playwright; screens included narrow, dark, long-label, keyboard and failure states. Standalone browser launches had a GPU startup error on this host and are not counted as passes. |
| Source Electron | Two synthetic accounts, a disposable profile and scripted loopback services. The final runs recorded 19 AI screens, 12 requests to the test service and two separate minutes generations. Each document contained only the selected row on readback. Avatar 404s for synthetic contacts, a rejected trial source (422) and the deliberately cancelled trial were recorded separately from application errors. |
| Plan protocol | Sign-in without consent, separate plan consent, catalog refresh, trial, usage, limit after a partial stream, workspace change and unconfirmed remote revocation passed with test identities. One scripted completion reported 30 input and 20 output tokens. The failed stream had unknown usage; these numbers are not a bill. |
| Other local features | The CPU OCR probe processed nine generated samples. The runtime checked shared libraries and retrieval catalog IDs; local-search, voice and acceleration settings passed their tests. This was not a real BGE indexing run, microphone transcription or GPU benchmark. |
| Staging | A frozen Windows backend started and passed the snapshot probe, invalid maintenance command, seal, rekey and unseal checks. Its archive was checked for required modules, shared resources, removed classifier files, and stray credential/database files. This is not installer acceptance. |

A second run captured the redacted local audit for 121 of the primary tests. This subset produced 118 usage records across the 15 selectable purposes; visual and internal steps are roles of their parent, not additional settings. There were 84 successful, 32 failed and two cancelled records. Of these, 86 included reported usage; the remaining 32 did not. Negative tests check the failed and cancelled outcomes, not just successful generation. These records include scripted responses and pre-dispatch errors; the count is not a provider request count. In the queue test, both receivers recorded zero requests after recovery. Confirming one waiting item increased only the new receiver's count to one. Dispatching the independent fixed control then increased only the old receiver's count to one.

**Failure and recovery checks.** On a synthetic configuration with a missing legacy vision service and a model ID removed and later re-added, the previous selector could show an active target or silently reuse the writer. Both roles now stay unavailable until explicitly changed. Desktop and 390 px browser checks verified two separate decisions, no inference and no new grant.

The synthetic endpoint originally reported the writer’s model ID even for visual calls. It now checks requests against the visible catalog and identifies the requested model in its completions. The tests compare the two roles, request bodies, actual response metadata and recorded usage.

A stopped Agent could show a complete answer after continuing but remain busy because a cancelled checkpoint left SQLite locked. Cancelled writes now roll back under the saver lock and the last session waits for a started write before closing. Three deterministic cases and 177 stop/continue cycles passed, including 64 without instrumentation. Both Electron panels could stop, continue and rerun. A separate partial-stream limit left the UI showing an authorized plan; the selector now removes that session and keeps the actual error. Switching or disconnecting interrupts even stalled plan streams and catalog reads. Invalid ACLs prevent replacing the previous protected session file.

**At this checkpoint:** real local and cloud inference, browser sign-in, account usage and revocation were still unverified. A blocked row is not a pass.

### Local Qwen verification (2026-12-15)

The source checkout used the existing Qwen2.5 Instruct 1.5B and 7B Q4_K_M files and the existing Vulkan llama.cpp server. File hashes were checked against the earlier local test records. Each model ran separately on loopback with a temporary profile, synthetic messages and no credentials. The server stopped after each run. No model manager was installed.

| Local check | Result across both models |
|---|---|
| [Live recognition](../tools/verify_live_insights_model.py), 8,192-token context | 6/6 batches, 14 messages. Checked message IDs, event order, cache and restoration. |
| [Portraits](../tools/verify_chat_insights_model.py), 32,768-token context | 6/6 cases: a direct chat, a group and a named member per model. Checked citations and required null fields. This does not establish that the inferred traits are correct. |
| [Desktop minutes](../tools/serve_snapshot_chat_acceptance.py), 8,192-token context | Reopened 12/12 Word and PDF files. In the long case each export took 13 calls; the decision cited message 1 and the assignment cited message 2. The open question produced neither a decision nor an assignment. |

These checks accounted for 39 model calls per model, 78 in total, matched to server logs and application usage records. Preflight made no model calls. The label budget now counts a second schema only when the client transmits it. Portrait requests include the exact eligible source IDs. The 8,192-token profile did not fit the full portrait fixture; the larger context was selected explicitly, not by automatic fallback.

**Additional checks.** Both models returned drafts and style previews without sending messages. Manual and scheduled summaries and matching and non-matching alerts passed the synthetic cases. The summary path now applies the selected text model's output budget after a 1.5B run repeated a name until timeout.

**Observed failures.** One 1.5B response used the string `"null"` instead of JSON `null`. Replaying the same output verified that the field validator now rejects it without rewriting it. In fresh five-text trials, 1.5B met the format contract on 4/5 and 7B on 5/5; the remaining 1.5B response exceeded the label length limit and returned HTTP 422. These are format checks, not accuracy scores. In separate samples 1.5B confused two same-name participants and misread a complaint as concern. The 7B Agent changed Saturday to the current date when shortening a notice, even though the call succeeded.

### Connection and sign-in recovery checks (2026-12-15)

- **Saved services:** one short synthetic request per service returned HTTP 200 and exactly `OK`. Local `c2-qwen7b` reported 18 input and 2 output tokens. DashScope `deepseek-v4.1-flash-1017` reported 10 input and 2 output tokens. This used the entire one-request cloud approval, without retries. The temporary local server was stopped. A saved profile does not start the server.
- **Login:** the [Edge fixture](../frontend/tests/fixtures/verify-plan-browser.cjs) passed 16 checkpoints, including an abandoned page, immediate restart, an explicit browser timeout, a missing callback, a fresh sign-in and each of the five feature selectors. The [session tests](../tools/tests/test_chatgpt_plan.py) also check late cancellation, request identity, post-callback network failure and redaction. Public issuer discovery returned HTTP 403 on the old direct route and HTTP 200 via the configured Windows route. Public signing keys were accessible. These public reads do not diagnose a timeout inside the external page.
- **Post-callback verification:** the old validator rejected an [OpenID Connect](https://openid.net/specs/openid-connect-core-1_0.html#IDTokenValidation) audience encoded as a single-element array. With a signed test identity, the browser returned 200 in both versions while login completion changed from 422 to 200. The [validator](../src/wechat_decrypt_tool/ai/chatgpt.py) accepts the issued client ID as a string or its sole array element and rejects additional audiences and a mismatched authorized party. The Windows app then verified a real array-form identity, displayed plan authorization and retrieved the model catalog (HTTP 200).
- **Earlier plan connection check:** the saved `gpt-6.3-astra` profile returned exactly `OK` via the project’s ChatGPT Responses client. The stream completed with the same model ID and reported 15 input and 5 output tokens. The one-request approval is exhausted. This test used an isolated consent and usage database, not the daily usage history. The default model did not change.
- **Isolated tests:** 15 cases passed: five permission and dispatch cases, four recognition and portrait cases, three reply and follow-up cases, and three referral cases. The wider regression run passed 230 tests, including these 15.

### Five-feature plan verification (2026-12-15)

At 15:42 UTC+8, the same signed-in ChatGPT account completed all eight approved requests without retries. Each returned HTTP 200, a completed stream and the requested model ID. Six requests used `gpt-6.3-astra`; two used `gpt-6.2-sol` for independent review. All inputs were synthetic. WeChat actions and the passage of time were simulated.

| Case | Requests | Tokens | Observed result |
|---|---:|---:|---|
| F5.1 Auto-reply | 2 | 1,516 | The reviewer cleared the draft. The isolated outbox recorded one submission. |
| F5.2 Message recognition | 1 | 893 | The emotion and intent matched the fixture (happy, asking about time). The message reference and fingerprint matched. |
| F5.3 Fictional direct-chat portrait | 2 | 2,820 | Labeling and portrait generation completed. The six trait fields and source references passed validation. MBTI and the affinity score were null. |
| F5.12 Proactive follow-up | 2 | 1,151 | After six simulated hours, the reviewer flagged `intent`. The draft entered manual approval with zero submissions. Test cleanup cancelled it. |
| F5.13 Referral | 1 | 213 | One simulated acceptance produced an icebreaker draft. No message was sent. |

The service reported **5,809 input + 784 output = 6,593 tokens**, excluding the earlier connection check. The isolated usage records are not a reading of the official plan allowance.

Two of four original live test cases failed assertions. The portrait test applied a group-chat rule to a direct chat, which allows an affinity object with a reason and no score. The combined reply and follow-up test expected automatic submission even when review flagged the draft. Six offline checks against the original responses and stored records passed without additional inference. The owner accepted F5.12 on the manual approval outcome. No live follow-up was submitted after a clear review, and no repeat was requested.

### Remaining eleven feature checks (2026-12-15)

All 11 remaining rows exercised the ChatGPT plan with synthetic inputs. From 16:08 to 16:35 UTC+8, 18 scenarios made **32 requests** without automatic retries. Each returned HTTP 200, a completed stream and the selected model ID. The two intentional Agent restarts are included. The same plan account supplied 27 text calls (`gpt-6.3-astra`) and five image calls (`gpt-6.2-sol`). Each call matched one isolated usage record and its authorized role. No API key or local model supplied these answers.

| Case | Requests | Tokens | Verified behavior |
| --- | ---: | ---: | --- |
| F5.4 Scheduled summary | 1 | 574 | A due rule ran once. Checking it again in the same period made no request. The summary cited the correct Wednesday event. |
| F5.5 Agent conversations | 6 | 16,584 | The sidebar and standalone Agent each submitted a question, follow-up and explicit restart. All six answers were saved. The initial sidebar display failed; see the separate check below. |
| F5.6 Manual summary | 3 | 2,130 | Two partial summaries and their merge preserved separate sources for Saturday and Sunday. |
| F5.7 Minutes | 2 | 1,932 | Reopened the six-message Word document and the PDF for one selected search result. The citations matched each scope. Export made no extra call. |
| F5.8 Reply suggestion | 1 | 333 | The chat input endpoint used six messages and returned a Sunday draft without sending it. A stale model revision was rejected before dispatch. |
| F5.9 Style preview | 2 | 1,661 | Vision described a red image. The writer received the description, selected pricing guidance and style preferences. It asked for the quotation scope without sending. Memory consent and version checks ran separately on isolated fixtures. |
| F5.10 Library and topic Q&A | 3 | 11,233 | With no daily chat account in the fixture, the model listed and read materials. It cited the selected first version, not the newer conflicting version. |
| F5.11 Alerts | 3 | 930 | A vision and text match created one alert. A text miss created none. The request failure case used a controlled test. |
| F5.14 Image and scan reading | 2 | 547 | Overview and detailed reading correctly identified a blue PDF page. Cache hits and local permission withdrawal produced no further image calls. |
| F5.15 Internal Agent steps | 5 | 9,872 | A child call, reduction, handoff, context compression and final synthesis shared the parent task. The report cited the meeting time. The test invoked these stages explicitly; it did not measure autonomous planning. |
| F5.16 Connection and recognition trials | 4 | 2,029 | Text and green-image probes succeeded. Preset and custom trials matched the expected emotion, intent and source without writing production labels. |

**Agent display check.** The initial sidebar run saved the restart answer but displayed only the first two answers. The [regression test](../frontend/tests/chat-agent.test.js) reproduced this when a newer streamed answer arrived before an older status snapshot. The [shared panel](../frontend/components/chat/ChatAgentPanel.vue) now adds the turn from the confirmed submission and rejects late snapshots from the previous run. The standalone view displayed all three live answers after the fix. In the sidebar, a read-only copy displayed all three original answers in Edge with no new inference. The original failed display check is retained; the fixed sidebar was not charged for another run.

**Reconciliation.** Responses reported **42,744 input + 5,081 output = 47,825 tokens** in this batch. Together with the first five rows, the 16 features accounted for **40 calls and 54,418 tokens**, excluding the earlier 20-token connection probe. These are model-reported counts, not an official allowance measurement. Local verification passed 209 backend tests, 21 memory and guidance tests, 327 Agent frontend tests and nine checks against the exported evidence. These test counts are not extra live requests.

**Scope.** The owner confirmed the earlier allowance check. This batch did not independently measure the official balance, test cloud billing, revoke the live account, sign out or switch live accounts. Those account transitions and provider failure paths have isolated tests. No real WeChat messages were sent. Installer acceptance and release are separate.
