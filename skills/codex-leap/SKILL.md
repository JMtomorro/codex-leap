---
name: codex-leap
description: Check, try, install, troubleshoot, or remove Codex Leap on Ubuntu GNOME. Use for its temporary previous-prompt arrow and Side Chat reply positioning, including Codex 上翻提问 and 侧聊自动回到回复开头. Skip ordinary conversation summaries and browser scrolling.
---

# Codex Leap

Resolve `scripts/leap.py` relative to this skill. Run it with `/usr/bin/python3 -IBu` in the desktop user's session. The Python helper draws the arrow. Loading this skill alone starts no service.

## Choose the requested operation

- For compatibility or a missing arrow, start with `check` and `status`. For a read-only UI check, use `probe` with the Codex desktop window focused. A hidden side chat is fine when checking only the main pane. A terminal user can run `sleep 5 && ./leap probe` from the repository and switch back to Codex.
- Explain unmet requirements. The tested target uses GNOME, XWayland and the desktop executable at `/usr/lib/chatgpt/ChatGPT`. Do not switch display protocols or change scaling to make a probe pass.
- For a temporary trial, run `run` in a foreground terminal. Ctrl+C ends that trial. For an explicitly requested install or update, use `install`, which enables a per-user login service. Check `status` afterward. Keep an existing legacy reader untouched if detected.
- For removal, use `uninstall`. It only manages the service and files installed by this package. Never infer permission to remove a different reader or delete edited files.

## Interpret results

`arrow-ready` means the pane and control position were identified. `previous-found` means a prompt begins above the viewport. Neither proves that a click happened. If the main pane is available, scroll up in a long answer and click ↑ twice. Scroll down to reveal the original ↓. A stop of about three seconds should hide ↑. Only a visible Side Chat can automatically return to the beginning of a newly completed reply.

For troubleshooting, use the status codes from the user service. Avoid taking screenshots or collecting conversations, window titles, and prompts.

`history-unloaded` means that a blank prefix suggests virtualized history. Only a manual click can trigger a bounded search for older prompts. `no-rows` means that message controls are unavailable. The service logs `history-load` during the search, `corrected` after a manual jump was accepted without moving, and `aligned` when the position checks out. A timeout or interruption stops navigation. Never simulate clicks or force a scroll to bypass those checks.
