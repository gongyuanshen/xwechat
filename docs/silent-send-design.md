# Minimized silent send

Status: implemented and accepted on a real client (final decisions and status in section 8).
Supported WeChat version: Windows WeChat 4.1.15.13 (Qt client) only.

## 1. Background and goal

The standard send path needs the WeChat window in the foreground: it activates the window, takes keyboard focus and clicks with the real mouse. Users wanted manual sends and auto-replies to work while WeChat is minimized, without stealing the foreground, moving the mouse or interrupting other work.

Goal: an optional send mode, selected in settings, that sends text silently while WeChat is minimized and the target conversation is already open in WeChat.

## 2. Scope and non-goals

In scope:

- Text messages, for manual sends and auto-replies.
- A global `send_mode` setting with two values: `standard` (default) and `minimized_silent`.
- A description of the limits in the settings page.

Not in scope:

- Switching conversations automatically. Probing showed this cannot be done silently (section 3.3).
- Hiding to the tray, closing to the tray, moving the window off-screen or making it transparent.
- Images and files: rejected in silent mode.
- Any behavior change in the standard mode. The settings copy does not describe how the standard mode works.
- Injecting into or hooking the WeChat process (the project's zero-injection rule).

## 3. Verified facts from probing

All results below were obtained on WeChat 4.1.15.13 with standalone probe scripts that were kept local and are not part of the repository.

### 3.1 Sending in the current conversation

- With WeChat minimized, writing the draft with UIA `SetValue` and posting mouse down/up messages to a cached Send button position sends the message. Success means the input box is cleared and exactly one new message with the same text appears.
- While minimized, UIA still reports control rectangles from the restored window rather than coordinates near -32000, so the click position must be cached by the application instead of read live.

### 3.2 Foreground stealing

- UIA `SetValue` on the input or search box makes WeChat the foreground window for roughly 0.3–0.7 s; the window stays minimized.
- The posted Send click itself does not steal the foreground.
- Raising `ForegroundLockTimeout`, `LockSetForegroundWindow` and `WM_CHAR` had no effect.
- Temporarily adding `WS_EX_NOACTIVATE` to the WeChat window stops `SetValue` from taking the foreground. The full flow (write draft and click Send) succeeded 3/3 times with UIA writes and 3/3 with LegacyIAccessible writes; WeChat held the foreground for 0 ms and stayed minimized.
- Write time: about 0.43 s with UIA and 0.92 s with LegacyIAccessible.

### 3.3 Switching conversations (not feasible)

- Writing to the search box and posting Enter while minimized restored and activated the window; minimizing again took about 0.6 s and still flickered.
- With `WS_EX_NOACTIVATE`, all 6 conversation switches failed: the search result list could not be read after writing the search box, probably because it is not rendered while minimized (not verified).
- Posted or sent mouse clicks, UIA Invoke and `SelectionItem.Select` could not switch conversations reliably.
- Conclusion: silent mode never switches conversations.

### 3.4 Consequences

- The user must open the target conversation in WeChat before minimizing it.
- Auto-reply can serve only the conversation that is currently open in WeChat. If the user switches to another conversation, replies must stop rather than go to the wrong person.

## 4. Design

### 4.1 Modules

- `src/wechat_decrypt_tool/wechat_silent_send.py`: version check, Send button position cache, adding and restoring `WS_EX_NOACTIVATE`, startup cleanup, and `SilentQtUI`, which reuses the read-only helpers of `WeChatQtUI` and replaces the text send flow.
- `wechat_qt_ui.py` and the `_activate_window` path are unchanged.
- `wechat_ui_bridge.py` branches on `send_mode` only in `send_message` and `send_controlled_text`; rate limiting, the single-flight lock and window binding checks stay ahead of the branch.

### 4.2 Silent text flow

1. Existing preflight: workstation lock, process, window, client lock, hung window, and window binding (auto-reply).
2. Version check: anything other than 4.1.15.13 is rejected.
3. The window must be minimized (`WECHAT_SILENT_NOT_MINIMIZED`).
4. The chat title must equal the target conversation (`WECHAT_SILENT_SESSION_MISMATCH`); no switching and no retry.
5. Draft check: the input box must be empty or already contain the pending text.
6. The cached Send position must exist and the window client size must match the cache (`WECHAT_SILENT_BUTTON_CACHE_INVALID`); the application never clicks a guessed position.
7. Add `WS_EX_NOACTIVATE` and read it back (`WECHAT_SILENT_STYLE_FAILED`); from here a `finally` block restores it.
8. Write the draft with UIA `SetValue` without taking focus, and read it back.
9. Pre-submit checks that do not depend on the foreground: valid handle, still minimized, title still matches, draft equals the expected text, Send button and message list present, no timeout. `verify_before_submit` and `persist_submission` keep their existing order.
10. Mark `submission_attempted`, then post `WM_MOUSEMOVE`, `WM_LBUTTONDOWN` and `WM_LBUTTONUP` to the cached position.
11. Confirmation reuses the existing rule: the input box is cleared and exactly one new identical message appears. An uncertain result raises "result needs review, do not resend", keeps the rate-limit record and is never resent.
12. `finally`: restore the window style and read it back; a failed restore is logged and fails the call explicitly.

There is no silent fallback: every failure raises; nothing degrades to the standard mode or to blind key presses.

### 4.3 Window style and crash leftovers

- The style bit is added only if it was absent, and only a bit added by the application is removed.
- On service startup and before each silent send, a leftover `WS_EX_NOACTIVATE` on the WeChat main window is removed.
- The style is held only during a send; the single-flight lock prevents concurrent silent sends.

### 4.4 Send button position cache

- Captured while the window is visible: the Send button's screen rectangle is converted to client coordinates and stored with the client size.
- Capture points: saving the silent mode, the send status probe, and auto-reply window detection.
- If the window size changes, the cache is invalid and the error tells the user to restore WeChat once and minimize it again.

### 4.5 Error codes

- `WECHAT_SILENT_VERSION_UNSUPPORTED`, `WECHAT_SILENT_NOT_MINIMIZED`, `WECHAT_SILENT_SESSION_MISMATCH`, `WECHAT_SILENT_BUTTON_CACHE_INVALID`, `WECHAT_SILENT_STYLE_FAILED`, `WECHAT_SILENT_STYLE_RESTORE_FAILED`, `WECHAT_SILENT_TEXT_ONLY`, `WECHAT_SILENT_UNSUPPORTED`.
- Existing codes are reused: `WECHAT_DRAFT_CONFLICT`, `WECHAT_SEND_UNCONFIRMED`, `WECHAT_SEND_STATE_CHANGED` and others.
- Failures before submission roll back the rate-limit record; once submission was intended or the click was posted, the record is kept for review.

## 5. Auto-reply

- Only the conversation currently open in WeChat can be served.
- A conversation mismatch is a pre-submit failure: it is rolled back and not counted as sent. Under the existing exception handling in `ai/auto_reply.py`, the conversation is paused until the user resumes it.

## 6. Settings page

- A send mode selector with "Default" and "Minimized silent". The default mode's mechanism is not described.
- The silent mode description states that it only applies to the conversation open in WeChat, that auto-reply serves one conversation at a time and pauses when the user switches away, that the target conversation must be opened before minimizing, and that only WeChat 4.1.15.13 is supported.

## 7. Test plan

- Python unit tests with fake `win32gui` and UIA objects: the standard path is unchanged; every rejection in section 4.2 produces no submission; the style is restored on every failure path; uncertain results are not resent and keep the rate-limit record; an invalid `send_mode` raises; startup cleanup removes only the application's style bit.
- Frontend tests: the selector saves and shows the stored mode, the limits are visible, and the default is the standard mode.
- Real client acceptance with File Transfer on WeChat 4.1.15.13: repeated sends while another application is in the foreground, style restoration, mismatch rejection, cache invalidation after a resize, end-to-end auto-reply, typing in another application during sends, and DPI scaling at 100%, 125% and 150%.

## 8. Final decisions and status

### 8.1 Decisions

1. Silent mode handles text only. Image and file sends are rejected at the entry point with `WECHAT_SILENT_TEXT_ONLY`.
2. If the window is not minimized, the silent send is rejected with `WECHAT_SILENT_NOT_MINIMIZED`; no draft is written and nothing is clicked.
3. `send_mode` is global, not per account. It is stored in the AI store (`kind=wechat_send_mode`, `id=global`); a missing record means `standard`.
4. Silent mode applies only to the conversation open in WeChat; a mismatch returns `WECHAT_SILENT_SESSION_MISMATCH` without switching.
5. The settings page shows only "Default" and "Minimized silent".

### 8.2 Implemented

- `src/wechat_decrypt_tool/wechat_silent_send.py` (new): version check (4.1.15.13 only), Send button position cache, `WS_EX_NOACTIVATE` add/restore, startup cleanup, `SilentQtUI`.
- `wechat_ui_bridge.py`: `send_message` and `send_controlled_text` branch on `send_mode`; `send_image` and `send_file` are rejected in silent mode; the standard path is unchanged.
- `routers/chat_send.py`: `GET` and `PUT /api/chat/send/mode`; saving the silent mode and reading the send status refresh the button position while the window is visible.
- `routers/auto_reply.py`: window detection refreshes the button position.
- `ai/lifecycle.py`: service startup removes a leftover `WS_EX_NOACTIVATE`.
- Frontend: `SendModeSettings.vue` on the AI services auto-reply tab, and `getChatSendMode` / `setChatSendMode` in `useApi.js`.
- Tests: local backend tests for the silent sender and flow, and `frontend/tests/send-mode-settings.test.js`.

### 8.3 Real client acceptance (WeChat 4.1.15.13)

- WeChat minimized with another window in the foreground, 10 consecutive sends through the real bridge entry point: 10/10 succeeded, each clearing the input box and adding exactly one identical message.
- WeChat held the foreground for 0 ms, stayed minimized, the mouse did not move and no `WS_EX_NOACTIVATE` was left behind; each send took about 0.44–0.47 s.
- Rejections: not minimized, image, file and conversation mismatch were all rejected as expected and sent nothing.
- End-to-end auto-reply (user-run): with silent mode on and WeChat minimized, an incoming message received an auto-reply and WeChat stayed minimized. This run is confirmed only by the user's report; foreground time and style leftovers were not recorded. An earlier attempt failed at the model call because the model provider account was in arrears (HTTP 400 `Arrearage`), unrelated to silent send.

### 8.4 Auto-reply behavior (code reading only)

- A conversation mismatch is a pre-submit failure, so `ai/auto_reply.py` pauses that conversation until the user resumes it.
- In silent mode auto-reply therefore serves only the conversation currently open in WeChat.

### 8.5 Not verified

- The auto-reply pause on a conversation mismatch on a real client (code reading only).
- Whether typing in another application is interrupted during auto-replies in real use; the acceptance run measured 0 ms of foreground time.
- Other DPI scales and window sizes. A size change invalidates the cache until WeChat is restored and minimized again.
- The settings page click flow in the real application (component tests only).
- The silent branch of `send_controlled_text` has no unit test; it was covered by one real auto-reply run (section 8.3).
- Behavior after a WeChat upgrade; versions other than 4.1.15.13 are rejected.
