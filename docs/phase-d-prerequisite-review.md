# Auto-reply manual review prerequisite

The existing **Needs review** action reconciles a past submission. It cannot send, retry or resume a reply. The separate [D3 draft approval](phase-d-handoff.md#d3-per-contact-assisted-replies) acts only on a live, unsubmitted draft. Approving it does not confirm delivery.

See [owner intervention and local inference](#owner-intervention-and-local-inference) for the earlier no-submission check. The [D1–D6 verification record](phase-d-handoff.md#verification) covers the new source changes.

## Phase D entry decision

The operator accepted Phases A–C and confirmed [combined isolated development acceptance for D1–D6](phase-d-handoff.md#combined-development-acceptance) on 2026-12-14. That does not authorize turning on live replies or referrals, accepting a friend request or sending a greeting. The [roadmap, §6.1](engineering-roadmap.md#61-requirements-for-unattended-operation) separates source checks from unattended operation:

- **C1:** In the [earlier size comparison](phase-c-handoff.md#c1-unobstructed-timing-and-the-larger-fixture), all five 1,594 MiB updates missed the target. After the [refresh changes](phase-c-handoff.md#c1-sustained-refresh-and-storage), source Electron displayed 120/120 updates at that size within one second. A separate 21-database fixture displayed 60/60 updates in time while changing the message and session databases together. [Daily source retest](phase-c-handoff.md#c1-source-retest-with-the-daily-watcher): three retained generations, but two of the last eight messages exceeded one second. The cold archive fix passed isolated restarts and 24/24 synthetic display checks. The [operator accepted C1](phase-c-handoff.md#c1-acceptance-decision) without another live run. That decision does not establish a one-second upper bound for unattended replies.
- **A1–A3:** The [two-account check](g0-acceptance.md#two-account-check) and [live retest](g0-acceptance.md#live-retest-after-restart) verified manual review, automatic quote confirmation, owner interruption and friend approval. This does not establish the broader Phase D requirements for automated group mentions and applying remarks and labels to new contacts.
- **B1, B5, B6:** The [earlier Windows checks](phase-b-handoff.md#b1-b2-and-b6-windows-acceptance) and [diagnostics checks](phase-b-handoff.md#b5-source-acceptance) predate these features. D2 passed an isolated password rotation, restart and lock-disablement check. D3 received [four Windows Notification Center clicks](phase-d-handoff.md#windows-notification-check) in a separate QA executable. The corrected scroll destinations passed a separate generated-UI test. These checks do not establish banner delivery, cold activation or click routing in a new installed build.

## Review after an interruption

An interrupted submission is restored as **Needs review**. If the process stopped before storing the session pause, closing the last unresolved record could remove the only barrier. The review transaction now writes the missing pause for a configured account before making the record terminal. It preserves an existing pause reason. A correction marked **Uncertain** leaves the record unresolved. A conclusive review keeps the session paused until a separate, confirmed Resume action, including after the backend reopens. If the review write fails, its pause write rolls back too.

The review details show the recorded phases of individual segments when the batch receipt is missing. **Locally queued**, **Server accepted**, and **Observed outgoing locally** are distinct. A receipt for an earlier segment does not establish how later segments ended. The panel directs the user to keep uncertain or partly confirmed batches unresolved. The new segment list displays only ordinal numbers and phase labels, not message IDs, operation IDs, or message bodies.

## Stale history and unconfirmed action responses

During a history read or after a failed read, the previous evidence can remain visible, but it cannot be used to submit a review. Review and Resume validate the returned account and runtime status before applying it. Late responses from an old account or from a poll started before the action cannot overwrite the current state. The history read still determines which individual attempts are unresolved.

A failed, missing, or invalid action response does not prove the operation failed to commit. The history panel reports the unknown result and disables another review, Resume, or deletion until an explicit **Refresh status** has read both the current account state and its history. The action is not replayed. The user can still explicitly stop the current account. Resume requires a new confirmation rather than reusing the earlier checkbox.

| Verification | Result |
| --- | --- |
| Backend regression | 42 tests passed. The real local review route accepted only the owning synthetic account, kept uncertain reviews open, preserved or restored the pause, and required an explicit resume. Tests reopened the isolated SQLite store and checked rollback after an injected SQLite write failure. |
| Follow-up backend regression | Four focused review and rollback tests passed unchanged. The route contract did not change. |
| Frontend regression | 99 focused tests passed. They cover stale history, wrong-account and missing receipts, account switches, late polls, confirmation reset, and the independent Stop path. Nuxt generated 45 static routes. |
| Edge component fixture | At 1100 and 540 pixels, the component showed partial receipts without promoting them to a whole-batch result or rendering the private ID. Failed history reads caused zero review writes. A simulated local commit with a lost response caused one POST; manual refresh found the completed review without any replay. These runs use fixture data and do not connect to a model or WeChat. |
| Real model, live WeChat, installer | Not run. This repair does not meet or waive the Phase D entry gates. |

From `frontend`, start the fixture in one PowerShell terminal and run the browser check in another:

```powershell
.\node_modules\.bin\vite.cmd --config vite.acceptance.config.mjs --host 127.0.0.1 --port 3078 --strictPort
```

```powershell
node tests/fixtures/verify-auto-reply-browser.cjs --review-only `
  --browser 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe' --output ../tmp/auto-reply-review-recheck
```

The browser check writes `result.json` and screenshots. The backend test suite does not use a native sender for the manual review cases.

## Owner intervention and local inference

The session cursor advances while a batch collects messages. Reading from that moving cursor could skip the owner's reply, and the first fresh read ignored unattributed outgoing messages. Three regressions reproduced unnecessary model calls: an owner reply in the first read, a reply seen by a later poll and a reply first visible on the fresh read.

Each new batch now retains the first trigger's cursor, including already observed IDs from the same second. Both fresh reads stop the batch on new, unattributed owner messages. Reading farther back to reconcile an earlier receipt does not make pre-trigger messages new. No cancelled batch is submitted or retried. The tests also cover an owner message during generation and a previously observed same-second message that must not cancel the new batch. The focused service, route and model-output suites passed 32 tests.

The real inference check used a disposable SQLite store, synthetic conversations, the actual model service, and a check-only boundary with no sender. It inserted a manual reply before the submission check and failed if that check returned. In a second batch it inserted a reply before generation. The first batch retained a cancelled draft; the second made no model request. Both recorded `AUTO_REPLY_MANUAL_REPLY`, zero submissions and no delivery evidence.

The first 1.5B draft invented a request to bring a proposal. The updated prompt separates factual answers from suggestions and puts the current question after its context. Both Qwen2.5 Instruct Q4_K_M models then answered **Friday, Songzhen meeting room** without the old Tuesday meeting or a new instruction. On Vulkan, 1.5B used 723 input / 24 output tokens in 2.458 s; 7B used 723 / 16 in 3.675 s. Each made one structured call, the runtime token counts matched and both servers stopped. This checks one factual exchange, not general accuracy, a live account, native submission or unattended behavior.

Evidence: `tmp/c2-minutes-real-model-20261211/run-owner-{small,large}-v3/{interruption,runtime}.json`. The earlier `run-owner-15-v1` and `run-owner-small-v2` drafts retain the incorrect extra instruction. The later [single live reply](g0-acceptance.md#two-account-check) is separate from this model check.
