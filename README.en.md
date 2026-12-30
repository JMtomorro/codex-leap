# Codex Leap

**Get back to the question in one click.** Step through previous prompts in the main chat and Side Chat. In Side Chat, start reading a long answer from its first line when it finishes.

[简体中文](README.md) · [Quick start](#quick-start) · [Compatibility](#compatibility) · [Optional skill](#optional-codex-skill) · [Issues](https://github.com/JMtomorro/codex-leap/issues)

![A simulated conversation shows Leap moving back one prompt at a time and returning to the bottom.](docs/leap.svg)

*Illustration with sample text. This independent Linux desktop project is unaffiliated with OpenAI.*

## How it feels

| Action | Result |
| --- | --- |
| Scroll up in a chat | ↑ appears briefly in the same spot as the built-in ↓ above the composer. |
| Click ↑ | Jump to the closest prompt starting above the viewport. Click again to go back one more turn. |
| Scroll down | ↑ gives way to the native ↓. Click ↓ to return to the bottom. |
| Pause for about three seconds | ↑ disappears even if the pointer is over it. |

Both panes work independently. **The main chat never scrolls automatically.** Keep Side Chat visible with Codex in the foreground for an entire new turn. Once a long answer finishes and its layout settles, Leap scrolls to the start of that answer. Streaming keeps its normal behavior. If Leap detects that you scrolled back, switched tabs, left the window or locked the screen, it skips the automatic jump. You can still navigate manually when you return.

**A long chat may have only a few turns loaded near the viewport.** When you click ↑, the pane may move a short distance to load older turns before aligning the prompt. Leap uses your original reading position to choose the previous prompt, even if several short turns appear together. Scrolling down, switching chats or leaving the window cancels the search.

## Compatibility

Tested on **Ubuntu 24.04 LTS with GNOME, a Wayland session, and Codex desktop 26.1209.32027 running through XWayland**. The reader recognizes Simplified Chinese and English controls. This is early software. Desktop updates may change the accessibility tree.

- Requires a local desktop session, AT-SPI, X11 SHAPE, and Python 3.11+. Login startup uses a systemd user service.
- The executable must be `/usr/lib/chatgpt/ChatGPT`. Other installation paths, native Wayland windows, web browsers, Windows and macOS are outside the current scope.
- Overlapping windows of identical size, hidden tabs, replies already in progress and short answers can prevent a match. Each click can load up to four overlapping sections of history within about 1.8 seconds. If the prompt is still unavailable, the pane stays at the loaded position. You can click ↑ again.
- Direction is inferred from content movement. Quick switches, layout changes and tiny trackpad movements can be missed. Codex may hide ↓ when you are already at the bottom.

## Quick start

Use a terminal in your desktop session. Skip the first line if you have the packages. **Run Leap itself as your normal user.**

```bash
sudo apt install git python3-dbus python3-xlib python3-cairo at-spi2-core
git clone https://github.com/JMtomorro/codex-leap.git
cd codex-leap
./leap check
```

Try `./leap run` after the check passes. Leave that terminal open, switch to Codex, scroll up in an existing long answer and click ↑. Press **Ctrl+C** in the terminal to end the trial. No startup files are installed.

To launch Leap at login, end the trial first and run the following commands. You can keep Codex open.

```bash
./leap install
./leap status
```

Look for `codex-leap.service active enabled`.

| Task | Command |
| --- | --- |
| Pause or resume | `systemctl --user stop codex-leap.service` or `systemctl --user start codex-leap.service` |
| Read-only window check | `sleep 5 && ./leap probe` then switch to Codex within five seconds |
| Recent status codes | `journalctl --user -u codex-leap.service -n 15 --no-pager` |
| Update | Run `git pull --ff-only` in the checkout, review the changes and run `./leap install` again |
| Uninstall | Run `./leap uninstall` from the checkout. The checkout and system dependencies remain. |

The installer keeps runtime files and a checksum record in `~/.local/lib/codex-leap/` and installs `codex-leap.service` in the systemd user directory under `$XDG_CONFIG_HOME` (normally `~/.config/systemd/user/`). It refuses to overwrite modified files. If the older `codex-side-reader.service` is running or enabled, the installer leaves it alone and declines a second installation. You can keep using the original reader.

## Optional Codex skill

The [skill](skills/codex-leap/SKILL.md) helps Codex check compatibility, install, diagnose or remove Leap. The Python helper handles desktop events. All navigation features work without the skill.

For discovery, run these commands in the repository root and keep the checkout in place. Existing links are left alone.

```bash
mkdir -p "$HOME/.agents/skills"
ln -sT "$PWD/skills/codex-leap" "$HOME/.agents/skills/codex-leap"
```

In a new conversation, try “Use `$codex-leap` to check my desktop before installing anything.” Linking the skill starts no service. To remove the link, first verify that it points here, then run `unlink "$HOME/.agents/skills/codex-leap"`. The service and the skill have independent lifecycles. See [OpenAI’s skill guide](https://learn.chatgpt.com/docs/build-skills).

## Troubleshooting

1. Scroll up in a long answer with at least one prompt above the viewport. Allow a moment for a newly opened pane to be detected.
2. Run `sleep 5 && ./leap probe` and focus Codex. Look for `main` and `side`. The code `arrow-ready` confirms the button position and `previous-found` indicates a prompt above the viewport. With `history-unloaded`, a click will look for earlier prompts. With `no-rows`, the app has no accessible message rows yet. Probing never scrolls.
3. For `background`, check focus, the executable path and XWayland. A closed Side Chat may return `no-unique-side`. For `ambiguous-window`, offset overlapping windows.
4. When reporting an issue, include the OS, client version, display protocol, steps and sanitized status codes. Leave out conversations, secrets and full desktop screenshots.

## How it works and what it reads

[reader.py](skills/codex-leap/scripts/reader.py) inspects accessible roles, positions, states, controls and hidden speaker labels through AT-SPI. A click resolves the previous user prompt on demand. Automatic positioning checks the new prompt, generation state, reply toolbar and stable layout before requesting one `ScrollTo` on the answer.

Manual navigation uses `ScrollTo` to align a prompt and `ScrollToPoint` to reveal unloaded history within that pane. If the client accepts a manual jump but the view stays put, Leap rechecks the window, chat, layout and prompt position before trying one correction. Automatic jumps and rejected requests are never retried.

[side_arrow.py](skills/codex-leap/scripts/side_arrow.py) draws a temporary circular child window inside the verified client. The helper does not request message bodies or drafts, access conversation databases, connect to the internet, record the screen, simulate input, modify client files or change display scaling. AT-SPI and X11 provide access to desktop controls. Review the code before installing.

## Contributing

Compatibility reports and patches are welcome. Use fictional examples and keep main-chat navigation manual. Tests use simulated controls, temporary homes and a fake service manager. No real conversations are required.

```bash
PYTHONPATH=skills/codex-leap/scripts /usr/bin/python3 -B -m unittest discover -s tests
```

[MIT License](LICENSE)
