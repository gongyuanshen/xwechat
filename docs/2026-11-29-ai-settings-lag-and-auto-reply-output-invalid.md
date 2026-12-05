# AI settings latency and auto-reply `output_invalid`

Recorded: 2026-11-29 (local time of the investigation).

## Resolution — source changes, 2026-11-29

- **Settings latency:** The chat toolbar and settings panel read the same per-account URLs. With one same-URL GET deliberately held open in an isolated Electron 45.2.1 session, a second GET waited **20,001 ms before sending**; NetLog recorded `HTTP_CACHE_ADD_TO_ENTRY` / `ERR_CACHE_LOCK_TIMEOUT` (-409). The same URL with `cache: 'no-store'` took **3 ms total**, as did an unrelated URL with default caching. Dynamic AI GETs now skip the HTTP cache. A validated runtime status is shown as soon as it arrives; history loads separately and a history failure no longer stops status polling. This reproduces the timing signature, not the original user's NetLog or the cause of the first outstanding request. No proxy or port change is required.
- **Invalid auto-replies:** Both failed calls in the incident used text mode on Bailian Beijing's `deepseek-v4.1-flash-1017`. The 07:56 response had trailing text and a second JSON object; the raw 07:08 response is unknown. [Bailian documents strict JSON Schema](https://help.aliyun.com/zh/model-studio/qwen-structured-output) for this model and its alias on Beijing Chat Completions, including thinking mode. Capability resolution now recognizes these models on the affected endpoint. With the current profile metadata, the effective source is `provider-docs`; no profile edit is needed. Auto-replies request a single `AutoReplyBody` and still reject extra text. No retries, extraction of a partial reply, or changes to submission logic.
- **Automated regression:** 132 focused frontend tests and 7 offline backend tests passed. The backend tests inspect the serialized SDK request, accept a valid response, and reject two objects without a second request.
- **Electron request-path comparison:** In Electron 45.2.1 with the project's ofetch, a deliberately outstanding GET to the same URL delayed the previous `useAiApi().request` by 20,003 ms total. The working-tree implementation took 5 ms, as did a default GET to a different URL. NetLog attributed 20,000 ms to the baseline request's cache lock. These are request timings, not total settings-page load times.
- **Electron settings component:** With synthetic data, the current component displayed status and an editable form in 36 ms while history was held open. When the history read failed, the page showed the error and continued polling status. History did not retry until the user action was simulated; that second read succeeded and cleared the error. No writes or external requests were observed.
- **Live model:** Three synthetic greetings used the configured Bailian model and auto-reply reasoning settings through the application's strict provider path with an output cap of 768 tokens per call. All three returned exactly one valid `AutoReplyBody` on their first attempt, with `output_format=json_schema` and finish reason `stop`. Per-call durations: 1,773 / 523 / 604 ms; provider-reported totals: 1,592 input and 52 output tokens. No conversation data, custom user prompt, retries or WeChat sends; the calls used a temporary audit store. The installed application and installer were not tested.

## Original investigation (before the fixes above)

Both issues were unresolved at the time. All temporary instrumentation (`TEMP-TIMING`, `TEMP-RAWOUT`) was removed afterwards; `providers.py` and `useAiApi.js` then matched the committed versions, and the temporary raw-output file was deleted.

### Issue 1: Settings → AI services froze while loading

#### Symptoms

- The settings page stayed on "Loading auto-reply configuration…" and "Status: not loaded" for a long time.
- The stalled request was usually `auto-reply/status`, sometimes `auto-reply/config` and `model-capabilities`.
- Each stall lasted almost exactly 20.01 seconds.
- Intermittent: restarting the app or reloading the page cleared it, and it returned a few minutes later.

#### Evidence

- **The request waited about 20 seconds before it was sent.** Chromium timing showed `reqStart≈20001ms` with zero queueing, DNS and connect time; time to first byte was only 8–32 ms.
- **Other requests issued at the same moment were fast**, for example `history` took a few milliseconds.
- **The backend was responsive.** When the settings page opened at 08:06:29, the backend answered `settings`, `history`, `status`, `usage` and other requests within about one second. `auto-reply/config` and `model-capabilities` only appeared in the backend log at 08:06:49, exactly 20 seconds later, so the requests were held before reaching the backend.
- Direct curl and Node requests to the backend were always fast.

#### Ruled out

- Slow or locked backend handlers.
- Chromium's six-connections-per-host limit: only a few connections to port 3000 were captured.
- The frontend 20-second timeout: in `frontend/composables/useApi.js` it applies only to the calendar `daily_counts` request.
- Request interception, proxy settings or a Service Worker in the Electron main process: `desktop/src/main.cjs` only sets GPU-related command-line switches.

#### Unconfirmed suspicions at the time

1. **System proxy.** A local Windows proxy was enabled with loopback addresses in its bypass list. Chromium does not proxy loopback by default, so this lead was weak and was never confirmed.
2. **The Nuxt development server hop.** In development mode requests go through `nuxi dev` on port 3000 before the backend on port 10392; the backend log could not tell whether the delay was in the browser or in that hop.
3. **Chromium cache lock.** An early `cache: 'no-store'` experiment on `status` was inconclusive and was reverted. The later NetLog reproduction above confirmed this cause.

### Issue 2: Auto-replies occasionally failed with `output_invalid`

#### Symptoms

- The auto-reply history showed "failed before submission" with `AUTO_REPLY_ERROR: strict model call failed (output_invalid)`.
- Intermittent: replies at 07:08 and 07:56 failed while others, such as 07:47, succeeded with the same model and settings.

#### Confirmed cause of the 07:56 failure

The diagnostic capture showed the model returning a valid JSON object, then a paragraph of reasoning text, then a second, different JSON object. Strict validation requires the whole response to be exactly one `{"body": "..."}`, so it failed. The finish reason was `stop`, so the output was not truncated. Structured output was not requested at the time (`native`, `schema_output` and `json_output` were all false); only the prompt constrained the format.

#### Unconfirmed at the time

- The 07:08 failure was also `output_invalid` (22 output tokens) but its raw output was not captured, so its cause is unknown. The successful reply used 13 output tokens.
- The failure rate was not measured.
- The model was not declared as supporting `structured_output`, so the structured-output path was not used; support had not been checked.

#### Relevant code

| Location | Content |
|---|---|
| `src/wechat_decrypt_tool/ai/providers.py` | Strict mode makes a single attempt (`attempts = 1 if policy.strict_output`), validates with `model_validate_json(text, strict=True)` and raises `output_invalid` without retry. The call audit records only field names and error types, never model output, for privacy. |
| `src/wechat_decrypt_tool/ai/auto_reply.py` | `AutoReplyBody` allows only `body`, with `strict=True` and `extra='forbid'`; the auto-reply strict call. |

#### Options considered

1. Retry once with a format reminder.
2. Extract the first complete JSON object before validation. Rejected: when the model emits two different objects, the first is not necessarily the intended reply.
3. Request structured output so the model cannot add extra text. Chosen, after confirming the provider documents JSON Schema support for this model.
4. Retry, then extract (1 and 2 combined).
