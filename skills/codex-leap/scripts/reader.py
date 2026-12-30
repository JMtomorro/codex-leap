"""Question buttons and Side Chat reader for a local Codex XWayland window. No prompt or reply text is used."""

import argparse
import dataclasses
import fcntl
import os
import re
import time
from collections import deque
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

import dbus
from Xlib import X, display, error

DISPLAY_ERRORS = (
    error.XError,
    error.ConnectionClosedError,
    error.XauthError,
    error.XNoAuthError,
    error.DisplayError,
)

ACCESS = "org.a11y.atspi.Accessible"
COMPONENT = "org.a11y.atspi.Component"
PROPS = "org.freedesktop.DBus.Properties"
TOP_EDGE = dbus.UInt32(2)
MODAL = 1 << 16
SELECTED = 1 << 23
SHOWING = 1 << 25
VISIBLE = 1 << 30
APP = "/usr/lib/chatgpt/ChatGPT"
BUS_NAME = "org.a11y.atspi.Registry"
ROOT = "/org/a11y/atspi/accessible/root"
RUNNING = {"停止", "停止生成", "停止回复", "Stop", "Stop generating", "Stop response"}
READY = {
    "开启语音聊天",
    "开始语音聊天",
    "发送",
    "发送消息",
    "提交",
    "Start voice chat",
    "Start voice mode",
    "Start voice",
    "Send",
    "Send message",
    "Send prompt",
    "Submit",
}
USER = {"你说", "您说", "You said"}
AI = {"ChatGPT 说", "Codex 说", "ChatGPT said", "Codex said", "ChatGPT", "Codex"}
COPY = {"复制", "复制回复", "Copy", "Copy response"}
READ = {"朗读", "Read aloud"}
ERROR = {"重试", "Retry", "Try again", "中断", "Interrupted", "已停止", "Stopped"}
PANELS = {
    "section",
    "panel",
    "scroll pane",
    "landmark",
    "document web",
    "filler",
    "frame",
    "root pane",
    "application",
    "grouping",
    "layered pane",
    "footer",
    "form",
    "unknown",
    "viewport",
    "split pane",
    "embedded",
    "status bar",
}
TABS = re.compile(r"app-shell-tab-panel-(app-shell-tab:[0-9]+)\Z")
ARROW_SECONDS = 3.2
MAX_HISTORY_STEPS = 4
HISTORY_TIMEOUT = 1.8


class Skip(Exception):
    """Not a positively identified, eligible Side Chat."""


def require(condition, reason="unconfirmed"):
    if not condition:
        raise Skip(reason)


def interface(bus, dest, path, kind):
    return dbus.Interface(bus.get_object(dest, path, introspect=False), kind)


def accessibility_bus(session):
    require(session.name_has_owner("org.a11y.Bus"), "no-bus")
    addr = interface(
        session, "org.a11y.Bus", "/org/a11y/bus", "org.a11y.Bus"
    ).GetAddress(timeout=0.6)
    return dbus.bus.BusConnection(str(addr))


def app_owner(bus, pid):
    require(bus.name_has_owner(BUS_NAME), "no-registry")
    entries = interface(bus, BUS_NAME, ROOT, ACCESS).GetChildren(timeout=0.6)
    for s, path in entries:
        try:
            owner = bus.call_blocking(
                "org.freedesktop.DBus",
                "/org/freedesktop/DBus",
                "org.freedesktop.DBus",
                "GetConnectionUnixProcessID",
                "s",
                (s,),
                timeout=0.4,
            )
        except dbus.DBusException:
            continue
        if int(owner) == pid:
            return str(s), str(path)
    raise Skip("not-registered")


def window_guard(session):
    # Only read the active X window ID and PID. Never request focus or inject input.

    conn = display.Display()
    root = conn.screen().root
    active = conn.intern_atom("_NET_ACTIVE_WINDOW", only_if_exists=True)
    owner = conn.intern_atom("_NET_WM_PID", only_if_exists=True)
    require(active and owner, "no-x11")
    lock_service = "org.gnome.ScreenSaver"

    def check():
        value = root.get_full_property(active, X.AnyPropertyType)
        require(value and len(value.value) == 1 and value.value[0], "background")
        wid = int(value.value[0])
        # XWayland can retain the last X client while a native Wayland app is frontmost.
        require(getattr(conn.get_input_focus().focus, "id", None) == wid, "background")
        val = conn.create_resource_object("window", wid).get_full_property(
            owner, X.AnyPropertyType
        )
        require(val and len(val.value) == 1, "background")
        pid = int(val.value[0])
        directory = Path("/proc", str(pid))
        require(
            directory.stat().st_uid == os.getuid()
            and os.readlink(directory / "exe") == APP,
            "background",
        )
        require(session.name_has_owner(lock_service), "no-lock-status")
        locked = interface(
            session, lock_service, "/org/gnome/ScreenSaver", lock_service
        ).GetActive(timeout=0.5)
        require(not locked, "locked")
        return pid, wid

    def bounds(window):
        # AT-SPI reports native RootView in logical units, but document web in
        # physical pixels. Match the latter to the active X11 client rectangle.
        _, wid = window
        win = conn.create_resource_object("window", wid)
        pos = root.translate_coords(win, 0, 0)
        geo = win.get_geometry()
        require(win.get_attributes().map_state == X.IsViewable, "hidden")
        return int(pos.x), int(pos.y), int(geo.width), int(geo.height)

    check.bounds = bounds
    return check


@dataclasses.dataclass(frozen=True)
class Panel:
    frame: str
    tab: str
    panel: str
    root: str
    tab_id: str


@dataclasses.dataclass(frozen=True)
class Turn:
    user: str = ""
    answer: str = ""
    copy: str = ""
    read: str = ""
    body: bool = False
    problem: bool = False
    bubble: str = ""

    @property
    def question(self):
        # If the user included attachments, the hidden speaker label precedes
        # them. Prefer the actual prompt text box, without requesting its text.
        return self.bubble or self.user

    @property
    def finished(self):
        return bool(
            self.user
            and self.answer
            and self.copy
            and self.read
            and self.body
            and not self.problem
        )


@dataclasses.dataclass(frozen=True)
class QuestionTarget:
    window: tuple
    panel: Panel
    box: tuple

    def same_slot(self, other):
        # Chromium rounds the native button and the empty slot independently.
        return (
            other is not None
            and self.window == other.window
            and self.panel == other.panel
            and all(abs(a - b) <= 3 for a, b in zip(self.box, other.box, strict=True))
        )


@dataclasses.dataclass(frozen=True)
class HistoryPage:
    """Only geometry and accessible IDs. Offset is positive below the top."""

    content: str
    viewport: tuple
    offset: int
    height: int
    question: tuple | None = None
    first_row: tuple | None = None

    @property
    def missing_above(self):
        # A tall empty prefix inside the transcript is a virtualization spacer.
        # A title or a few pixels of padding at the true start aren't evidence.
        return bool(
            self.first_row
            and self.offset > 6
            and self.first_row[1] + self.offset > max(64, self.viewport[3] // 20)
        )


@dataclasses.dataclass(frozen=True)
class HistorySearch:
    target: QuestionTarget
    page: HistoryPage
    distance: int
    boundary: int
    count: int
    started: float
    sent: float


@dataclasses.dataclass(frozen=True)
class Landing:
    target: QuestionTarget
    page: HistoryPage
    boundary: int
    sent: float
    corrected: bool = False


def arrow_box(bounds, viewport, footer, anchor):
    """Use the built-in down-arrow slot while navigating up."""
    wx, wy, ww, wh = bounds
    x, y, w, h = viewport
    left, top, bw, bh = anchor
    require(22 <= bw <= 124 and abs(bh - bw) <= 4, "arrow-size")
    require(abs((left + bw / 2) - (x + w / 2)) <= max(12, bw * 0.55), "arrow-center")
    require(footer - 3 * bw <= top and top + bh <= footer + 3, "arrow-row")
    bx = left
    require(
        bx >= x + 6
        and top >= y + 6
        and top + bh <= y + h - 3
        and left + bw <= x + w - 5,
        "arrow-outside",
    )
    require(
        wx <= bx and wy <= top and bx + bw <= wx + ww and top + bw <= wy + wh,
        "arrow-window",
    )
    return bx - wx, top - wy, bw


class Tree:
    def __init__(self, bus, owner, bounds=None, *, primary=False):
        self.primary = primary
        self.bounds = bounds
        self.bus = bus
        self.service, self.app = owner
        self.slot = None

    def call(self, path, method, interface=ACCESS, signature="", args=()):
        return self.bus.call_blocking(
            self.service, path, interface, method, signature, args, timeout=0.6
        )

    def children(self, path):
        return [str(p) for s, p in self.call(path, "GetChildren") if s == self.service]

    def role(self, path):
        return str(self.call(path, "GetRoleName"))

    def attrs(self, path):
        return self.call(path, "GetAttributes")

    def state(self, path):
        return int(self.call(path, "GetState")[0])

    def label(self, path):
        # Only called on sr-only headings and action buttons. Never query text content.
        return str(self.call(path, "Get", PROPS, "ss", (ACCESS, "Name"))).strip()

    def rect(self, path):
        return tuple(
            map(int, self.call(path, "GetExtents", COMPONENT, "u", (dbus.UInt32(0),)))
        )

    def target(self, frame, panel, root):
        match = TABS.fullmatch(self.attrs(panel).get("id", ""))
        require(match, "unknown-panel")
        tabs = [
            str(p)
            for rel, refs in self.call(panel, "GetRelationSet")
            if int(rel) == 4
            for s, p in refs
            if s == self.service
        ]
        require(len(tabs) == 1, "no-tab")
        tab = tabs[0]
        require(
            self.role(tab) == "page tab" and self.state(tab) & SELECTED, "inactive-tab"
        )
        require(
            self.attrs(tab).get("id") == "app-shell-tab-" + match[1], "tab-mismatch"
        )
        require(
            any(
                int(rel) == 3 and (self.service, panel) in refs
                for rel, refs in self.call(tab, "GetRelationSet")
            ),
            "unlinked-tab",
        )
        return Panel(frame, tab, panel, root, match[1])

    def matches_window(self, frame, bounds):
        todo = [(frame, 0)]
        for _ in range(64):
            if not todo:
                return False
            node, depth = todo.pop()
            role = self.role(node)
            if role == "document web":
                if all(
                    abs(a - b) <= 6
                    for a, b in zip(self.rect(node), bounds, strict=True)
                ):
                    return True
                continue
            if depth < 11 and role in (
                "frame",
                "panel",
                "root pane",
                "filler",
                "section",
                "embedded",
            ):
                todo.extend((kid, depth + 1) for kid in self.children(node))
        raise Skip("window-layout")

    def active_frame(self):
        frames = [p for p in self.children(self.app) if self.role(p) == "frame"]
        if self.bounds:
            require(0 < len(frames) <= 12, "ambiguous-window")
            bounds = self.bounds()
            frames = [f for f in frames if self.matches_window(f, bounds)]
        require(len(frames) == 1, "ambiguous-window")
        return frames[0]

    def is_marker_preview(self, path):
        """The prompt rail uses a non-modal dialog for a hover preview."""
        a = self.attrs(path)
        if (
            a.get("tag") != "div"
            or a.get("xml-roles") != "dialog"
            or not {"z-50", "outline-hidden"} <= set(a.get("class", "").split())
            or self.state(path) & MODAL
        ):
            return False
        labels = [
            str(p)
            for rel, refs in self.call(path, "GetRelationSet")
            if int(rel) == 2  # LABELLED_BY
            for s, p in refs
            if s == self.service
        ]
        if len(labels) != 1 or self.role(labels[0]) != "push button":
            return False
        button = self.attrs(labels[0])
        return (
            button.get("tag") == "button"
            and {"h-2.5", "w-9", "cursor-interaction"}
            <= set(button.get("class", "").split())
            and bool(a.get("id"))
            and button.get("id") == a["id"] + "-marker"
        )

    def discover(self):
        frame = self.active_frame()
        todo = [(frame, False, False, None, False, False)]
        found = []
        for _ in range(360):
            if not todo:
                break
            path, main, aside, panel, thread, layout = todo.pop()
            role = self.role(path)
            if role == "dialog" and self.is_marker_preview(path):
                continue
            require(role not in ("dialog", "alert dialog"), "dialog")
            if role not in PANELS:
                continue
            a = self.attrs(path)
            tag = a.get("tag")
            xml = a.get("xml-roles")
            cls = a.get("class", "").split()
            if xml == "navigation" or tag in ("nav", "header"):
                continue
            if tag == "main":
                main = path
            if self.primary and (
                tag == "aside" or xml in ("tabpanel", "complementary")
            ):
                continue
            if tag == "aside":
                if not main:
                    continue
                aside = True
            if aside and xml == "tabpanel":
                panel = path
            thread = thread or "group/realtime-voice-thread" in cls
            layout = layout or "group/thread-scroll-layout" in cls
            if "thread-scroll-container" in cls:
                if thread and layout and xml == "region" and "peer/transcript" in cls:
                    if self.primary and main and not aside and not panel:
                        found.append(Panel(frame, "", main, path, ""))
                    elif not self.primary and panel and main and aside:
                        found.append(self.target(frame, panel, path))
                # Never scan transcript contents during window discovery.
                continue
            kids = self.children(path)
            require(len(kids) < 100, "unexpected-layout")
            todo.extend((kid, main, aside, panel, thread, layout) for kid in kids)
        require(
            not todo and len(found) == 1,
            "no-unique-main" if self.primary else "no-unique-side",
        )
        self.verify(found[0])
        return found[0]

    def verify(self, panel):
        require(self.primary == (not panel.tab), "wrong-pane")
        if panel.tab:
            require(self.state(panel.tab) & SELECTED, "inactive-tab")
        require(
            self.state(panel.root) & SHOWING and self.state(panel.panel) & VISIBLE,
            "hidden",
        )
        x, y, w, h = self.rect(panel.root)
        px, py, pw, ph = self.rect(panel.panel)
        require(
            w > 100
            and h > 100
            and x >= px - 4
            and y >= py - 4
            and x + w <= px + pw + 4
            and y + h <= py + ph + 4,
            "layout",
        )
        return x, y, w, h

    def sections(self, panel):
        children = self.children(panel.root)
        require(1 < len(children) < 15, "unexpected-scroll-content")
        content, footer = [], []
        for p in children:
            cls = self.attrs(p).get("class", "").split()
            if any(c.startswith("transcriptContent-") for c in cls):
                content.append(p)
            if any(c.startswith("footer-") for c in cls):
                footer.append(p)
        require(len(content) == len(footer) == 1, "unknown-transcript")
        return content[0], footer[0]

    def button(self, panel):
        if self.slot and self.slot[0] == panel:
            try:
                if self.slot[2] in self.children(self.slot[1]):
                    return self.slot[2]
            except dbus.DBusException:
                pass
        self.slot = None
        _, footer = self.sections(panel)
        todo = [(footer, "")]
        matched = []
        for _ in range(100):
            if not todo:
                break
            p, parent = todo.pop()
            role = self.role(p)
            if (
                role == "push button"
                and "size-token-button-composer"
                in self.attrs(p).get("class", "").split()
            ):
                matched.append((panel, parent, p))
            if role in PANELS:
                todo.extend((k, p) for k in self.children(p))
        require(not todo and len(matched) == 1, "no-composer")
        self.slot = matched[0]
        return self.slot[2]

    def phase(self, panel):
        if panel.tab:
            require(self.state(panel.tab) & SELECTED, "tab-switched")
        label = self.label(self.button(panel))
        return (
            "running" if label in RUNNING else "ready" if label in READY else "unknown"
        )

    def rows(self, content):
        # In this build Chromium flattens turn children into a single accessible group.
        # Traverse wrapper groups only, from the tail. Never expand Markdown or tools.
        todo = [(content, 0)]
        scans = 0
        while todo:
            path, depth = todo.pop()
            scans += 1
            require(scans <= 96 and depth <= 6, "layout-depth")
            cls = self.attrs(path).get("class", "").split()
            children = self.children(path)
            if depth and "relative" in cls and "shrink-0" in cls:
                yield from reversed(children)
                continue
            require(len(children) < 96, "unknown-group")
            todo.extend((p, depth + 1) for p in children)

    def turn(self, panel):
        content, _ = self.sections(panel)
        answer = copy = read = bubble = ""
        body = problem = False
        for idx, p in enumerate(self.rows(content)):
            require(idx < 1600, "turn-too-large")
            role = self.role(p)
            if (
                role == "heading"
                and "sr-only" in self.attrs(p).get("class", "").split()
            ):
                title = self.label(p).rstrip("：:").strip()
                if title in USER:
                    return Turn(p, answer, copy, read, body, problem, bubble)
                if title in AI and not answer:
                    answer = p
                continue
            if answer:
                if (
                    role in ("section", "panel", "paragraph")
                    and "bg-user-message" in self.attrs(p).get("class", "").split()
                ):
                    bubble = p
                continue
            if idx < 12 and role in ("push button", "toggle button"):
                title = self.label(p)
                if title in READ and not read:
                    read = p
                elif title in COPY and read and not copy:
                    copy = p
                elif title in ERROR:
                    problem = True
            elif role in ("alert", "alert dialog"):
                problem = True
            elif copy and role in (
                "paragraph",
                "heading",
                "section",
                "list",
                "table",
                "block quote",
                "image",
                "math",
                "code",
                "static",
                "text",
                "panel",
                "document text",
            ):
                body = True
        return Turn()

    def geometry(self, panel, turn):
        x, y, w, h = self.verify(panel)
        content, footer = self.sections(panel)
        _, fy, _, _ = self.rect(footer)
        ax, ay, _, _ = self.rect(turn.answer)
        cx, cy, _, ch = self.rect(turn.copy)
        ry = self.rect(turn.read)[1]
        require(x - 6 <= ax <= x + w + 6 and x - 6 <= cx <= x + w + 6, "outside")
        require(y < fy <= y + h + 5 and abs(ry - cy) <= max(ch, 10), "unstable-toolbar")
        require(
            y - 4 <= cy <= fy + 8 and self.rect(content)[1] <= ay + 8, "reading-history"
        )
        require(ay < y - 8 and cy + ch - ay > fy - y, "already-visible")
        return (x, y, w, h, fy, ax, ay, cy)

    def down_slot(self, panel, footer, viewport):
        # The native down arrow keeps a relative h-0 slot above the composer
        # in this build even while the arrow itself is hidden.
        x, _, w, _ = viewport
        todo = [(footer, 0)]
        found = []
        for _ in range(48):
            if not todo:
                break
            node, depth = todo.pop()
            if self.role(node) not in PANELS:
                continue
            cls = self.attrs(node).get("class", "").split()
            if "relative" in cls and "h-0" in cls:
                a, b, c, d = self.rect(node)
                if (
                    c >= 22
                    and d >= 22
                    and abs(a + c / 2 - x - w / 2) < max(12, c * 0.55)
                ):
                    found.append((a, b, c, d))
                continue
            if depth < 5 and not any(
                name.startswith("ComposerLayoutBody-") for name in cls
            ):
                todo.extend((child, depth + 1) for child in self.children(node))
        require(not todo and len(found) <= 1, "arrow-layout")
        if found:
            return found[0]
        # Some Chromium builds completely prune the empty slot. Scale from
        # the send button rather than hard-coding a screen or monitor scale.
        _, _, cw, ch = self.rect(self.button(panel))
        size = round(min(cw, ch) * 8 / 7)
        return (
            x + (w - size) // 2,
            self.rect(footer)[1] - round(1.72 * size),
            size,
            size,
        )

    def question_position(self, panel):
        require(self.bounds, "no-bounds")
        viewport = self.verify(panel)
        _, footer = self.sections(panel)
        fy = self.rect(footer)[1]
        anchor = self.down_slot(panel, footer, viewport)
        return arrow_box(self.bounds(), viewport, fy, anchor)

    def history_view(self, panel):
        viewport = self.verify(panel)
        content, _ = self.sections(panel)
        _, y, w, h = self.rect(content)
        require(w > 0 and h > 0, "hidden")
        return HistoryPage(content, viewport, viewport[1] - y, h)

    def question_page(self, page, landed=None, boundary=0):
        # Follow the original reading position when loading virtualized rows.
        # A newly mounted question may now be below the top of the viewport.
        x, top, width, _ = page.viewport
        bubble = None
        leading = deque(maxlen=6)
        for idx, node in enumerate(self.rows(page.content)):
            require(idx < 6000, "history-limit")
            leading.append(node)
            role = self.role(node)
            if (
                role in ("section", "panel", "paragraph")
                and "bg-user-message" in self.attrs(node).get("class", "").split()
            ):
                bubble = node
            if (
                role != "heading"
                or "sr-only" not in self.attrs(node).get("class", "").split()
            ):
                continue
            title = self.label(node).rstrip("：:").strip()
            if title in USER:
                anchor = bubble or node
                xx, yy, ww, hh = self.rect(anchor)
                if (
                    ww > 0
                    and hh > 0
                    and x - 6 <= xx <= x + width + 6
                    and yy < top + boundary - 6
                    and not (
                        landed
                        and anchor == landed[0]
                        and abs(yy - top - boundary - landed[1]) < 8
                    )
                ):
                    return dataclasses.replace(page, question=(anchor, yy - top))
            bubble = None
        for node in reversed(leading):
            xx, yy, ww, hh = self.rect(node)
            if ww > 0 and hh > 0 and x - 6 <= xx <= x + width + 6:
                return dataclasses.replace(page, first_row=(node, yy - top))
        return page

    def previous_question(self, panel, landed=None):
        return self.question_page(self.history_view(panel), landed).question

    def move_content(self, page, distance):
        # Chromium interprets the point relative to its web document for a
        # nested scroller. Keep the content's X offset and move only this pane.
        require(
            self.bounds and distance and 0 <= page.offset - distance < page.height,
            "history-distance",
        )
        wx, wy, _, _ = self.bounds()
        x, top, _, _ = page.viewport
        cx, cy, _, _ = self.rect(page.content)
        require(abs(top - cy - page.offset) <= 4, "moved-history")
        return bool(
            self.call(
                page.content,
                "ScrollToPoint",
                COMPONENT,
                "uii",
                (dbus.UInt32(0), wx + cx - x, wy + cy - top + distance),
            )
        )

    def scroll_heading(self, heading):
        # Neither scroll operation requests focus or synthesizes input.
        return bool(self.call(heading, "ScrollTo", COMPONENT, "u", (TOP_EDGE,)))

    def align(self, turn):
        require(not self.primary, "main-is-manual-only")
        return self.scroll_heading(turn.answer)


class Watcher:
    """Observe ready -> busy with fresh prompt -> ready with stable, complete output."""

    def __init__(self, tree, guard, window, apply=False, emit=lambda event: None):
        self.tree = tree
        self.guard = guard
        self.window = window
        self.apply = apply
        self.emit = emit
        self.reset()

    def reset(self):
        self.panel = None
        self.tree.slot = None
        self.mode = "cold"
        self.last_phase = None
        self.landed = None
        self.search = None
        self.landing = None
        self.at_start = False
        self.previous = None
        self.recheck = self.last = 0.0
        self.pending = self.scrolled = None
        self.armed_user = None
        self.position = None

    def validate(self):
        require(self.guard() == self.window, "background")
        require(self.tree.discover() == self.panel, "panel-changed")
        self.tree.slot = None

    def complete(self, turn):
        self.previous = turn
        self.mode = "idle"
        self.armed_user = self.pending = self.position = None

    def observe_position(self):
        content, _ = self.tree.sections(self.panel)
        _, y, _, height = self.tree.rect(content)
        _, top, _, vh = self.tree.verify(self.panel)
        if self.position:
            last_y, last_height = self.position
            # User moved back up while output was growing. Do not pull them away.
            if y - top > last_y + max(40, vh * 0.06) and height >= last_height - 8:
                raise Skip("manual-scroll")
        self.position = y - top, height

    def tick(self, now):
        t = self.tree
        require(self.guard() == self.window, "foreground-changed")
        if self.last and now - self.last > 3.5:
            self.reset()
        self.last = now
        if self.panel is None:
            self.panel = t.discover()
            self.recheck = now + 12
        elif now >= self.recheck:
            self.validate()
            self.recheck = now + (12 if self.mode == "idle" else 2)
        p = self.panel
        phase = t.phase(p)
        self.last_phase = phase
        if self.mode == "cold":
            if phase == "ready":
                self.complete(t.turn(p))
                self.emit("baseline")
            return
        if self.mode == "idle":
            if phase != "running":
                return
            self.validate()
            self.mode = "busy"
            self.recheck = now + 2
            self.started = now
        if self.mode == "busy":
            if phase == "running":
                if not self.armed_user:
                    if now - self.started > 5:
                        raise Skip("old-turn")
                    turn = t.turn(p)
                    if (
                        not turn.user
                        or turn.user == self.previous.user
                        or turn.finished
                    ):
                        return
                    self.armed_user = turn.user
                    self.emit("new-side-turn")
                self.observe_position()
                return
            require(self.armed_user and phase == "ready", "no-completion")
            self.mode = "settling"
            self.end = now
            self.validate()
            return
        require(phase == "ready", "not-idle")
        self.observe_position()
        if now - self.end < 0.45:
            return
        turn = t.turn(p)
        if (
            not turn.finished
            or turn.user != self.armed_user
            or turn.answer == self.previous.answer
            or turn.copy == self.previous.copy
        ):
            require(now - self.end < 3.5 and not turn.problem, "incomplete")
            self.pending = None
            return
        geo = t.geometry(p, turn)
        if not self.pending or self.pending[:2] != (turn, geo):
            require(now - self.end < 4.5, "changing-layout")
            self.pending = (turn, geo, now)
            return
        if now - self.pending[2] < 0.32:
            return
        self.validate()
        require(
            t.phase(p) == "ready" and t.turn(p) == turn and t.geometry(p, turn) == geo,
            "stale",
        )
        require(self.guard() == self.window, "background")
        self.complete(turn)
        if not self.apply:
            self.emit("would-scroll")
            return
        # Never try again on rejection: a second scroll could fight the reader.
        if not t.align(turn):
            self.emit("rejected")
            return
        self.emit("scroll-requested")
        self.scrolled = (p, turn.answer, now)

    def question_target(self):
        if self.panel is None:
            return None
        return QuestionTarget(
            self.window, self.panel, self.tree.question_position(self.panel)
        )

    def jump_question(self, target):
        require(
            self.apply and target.window == self.window and self.panel == target.panel,
            "stale-button",
        )
        if self.search:
            # A second click while loading must not issue a second page scroll.
            self.emit(self.question_prefix + "loading")
            return
        self.validate()
        self.at_start = False
        self.scrolled = self.landing = None
        if self.mode in ("busy", "settling"):
            self.mode = "cold"
            self.pending = self.armed_user = self.position = None
        t = self.tree
        page = t.question_page(t.history_view(self.panel), self.landed)
        if not page.question and not page.first_row and page.offset > 6:
            # The previous turn may have just unmounted. Wait for a fresh
            # snapshot without scrolling an unidentified or empty transcript.
            now = time.monotonic()
            self.search = HistorySearch(target, page, 0, 0, 0, now, now)
            self.emit(self.question_prefix + "waiting-for-rows")
            return
        self.navigate(target, page, 0, 0, time.monotonic())

    @property
    def question_prefix(self):
        return "question-side-" if self.panel.tab else "question-main-"

    def navigate(self, target, page, boundary, count, started):
        """Align a known prompt or load a small, overlapping slice of history."""
        t, p, prefix = self.tree, self.panel, self.question_prefix
        if not page.question and not page.missing_above:
            self.at_start = True
            self.emit(prefix + ("at-first" if page.first_row else "no-rows"))
            return
        self.validate()
        require(target.same_slot(self.question_target()), "moved-button")
        current = t.history_view(p)
        require(
            current.content == page.content
            and current.viewport == page.viewport
            and abs(current.offset - page.offset) <= 6,
            "moved-history",
        )
        if not page.question:
            require(count < MAX_HISTORY_STEPS, "history-step-limit")
            require(time.monotonic() - started < HISTORY_TIMEOUT, "history-timeout")
            distance = min(page.offset, round(page.viewport[3] * 0.8))
            require(self.guard() == self.window, "focus-changed")
            if not t.move_content(page, distance):
                self.emit(prefix + "history-rejected")
                return
            self.search = HistorySearch(
                target, page, distance, boundary, count + 1, started, time.monotonic()
            )
            self.emit(prefix + "history-load")
            return
        node, relative_y = page.question
        require(
            abs(t.rect(node)[1] - t.rect(p.root)[1] - relative_y) <= 8, "moved-question"
        )
        require(self.guard() == self.window, "focus-changed")
        if not t.scroll_heading(node):
            self.emit(prefix + "rejected")
            return
        self.landing = Landing(target, page, boundary, time.monotonic())
        self.emit(prefix + "requested")

    def check_landing(self, now):
        """Some Chromium nodes acknowledge ScrollTo while being unmounted."""
        job = self.landing
        if now - job.sent < 0.22:
            return 0.06
        self.landing = None
        t, p, prefix = self.tree, self.panel, self.question_prefix
        self.validate()
        current = t.history_view(p)
        prev = job.page
        require(
            current.content == prev.content and current.viewport == prev.viewport,
            "history-changed",
        )
        node, old_y = prev.question
        delta = old_y + prev.offset - current.offset
        if current.height != prev.height:
            delta = t.rect(node)[1] - current.viewport[1]
        if abs(delta) <= 12:
            self.landed = (node, delta)
            self.emit(prefix + "aligned")
            return 0.08
        # Correct only a verified no-op, never rejected actions, automatic
        # positioning, partial moves, reflows, late responses or new prompts.
        if (
            not job.corrected
            and now - job.sent < 0.75
            and abs(current.offset - prev.offset) <= 2
            and current.height == prev.height
        ):
            fresh = t.question_page(current, self.landed, job.boundary)
            if fresh.question and abs(fresh.question[1] - old_y) <= 4:
                self.validate()
                require(job.target.same_slot(self.question_target()), "moved-button")
                require(self.guard() == self.window, "focus-changed")
                if t.move_content(current, -fresh.question[1]):
                    self.landing = Landing(
                        job.target, fresh, job.boundary, time.monotonic(), True
                    )
                    self.emit(prefix + "corrected")
                    return 0.23
        self.landed = None
        _, footer = t.sections(p)
        visible = 0 < delta < t.rect(footer)[1] - current.viewport[1] - 20
        self.emit(prefix + ("visible" if visible else "not-aligned"))
        return 0.08

    def advance_history(self, now):
        """Wait without blocking either button. Never continue across user motion."""
        job = self.search
        require(now - job.started < HISTORY_TIMEOUT, "history-timeout")
        require(self.guard() == self.window, "background")
        if now - job.sent < 0.10:
            return 0.05
        self.validate()
        prev = job.page
        current = self.tree.history_view(self.panel)
        require(
            prev.content == current.content and prev.viewport == current.viewport,
            "history-changed",
        )
        moved = prev.offset - current.offset
        if not job.distance:
            require(abs(moved) <= 4, "history-interrupted")
            page = self.tree.question_page(current, self.landed)
            if not page.question and not page.first_row and now - job.sent < 0.35:
                return 0.06
            self.search = None
            self.navigate(job.target, page, 0, 0, job.started)
            return 0.06
        if abs(moved) < 3 and now - job.sent < 0.35:
            return 0.06
        # A virtualizer can change the estimated height of earlier messages
        # while keeping the already rendered rows fixed on screen.
        if (
            prev.height != current.height
            and prev.first_row
            and abs(moved - job.distance) > 10
        ):
            anchor, old_y = prev.first_row
            moved = self.tree.rect(anchor)[1] - current.viewport[1] - old_y
        require(abs(moved - job.distance) <= 10 and moved > 0, "history-interrupted")
        boundary = job.boundary + moved
        page = self.tree.question_page(current, self.landed, boundary)
        if (
            not page.question
            and now - job.sent < 0.28
            and (not page.first_row or page.first_row[0] == prev.first_row[0])
        ):
            # Chromium may have delivered geometry before the new AT-SPI rows.
            return 0.06
        self.search = None
        self.navigate(job.target, page, boundary, job.count, job.started)
        return 0.06 if self.search else 0.23

    def step(self):
        navigating = bool(self.search or self.landing)
        try:
            now = time.monotonic()
            if self.search:
                return self.advance_history(now)
            if self.landing:
                return self.check_landing(now)
            if self.scrolled and now - self.scrolled[2] >= 0.4:
                p, answer, _ = self.scrolled
                self.scrolled = None
                if self.guard() == self.window and (
                    not p.tab or self.tree.state(p.tab) & SELECTED
                ):
                    delta = self.tree.rect(answer)[1] - self.tree.rect(p.root)[1]
                    self.emit("aligned" if abs(delta) <= 12 else "not-aligned")
            self.tick(now)
        except Skip as reason:
            if navigating:
                self.landing = self.search = None
                self.emit("question-skipped-" + str(reason))
            if self.mode in ("busy", "settling"):
                self.emit("skipped-" + str(reason))
            elif str(reason) in (
                "ambiguous-window",
                "no-composer",
                "unexpected-scroll-content",
                "unknown-transcript",
            ):
                self.emit("unavailable-" + str(reason))
            if str(reason) == "manual-scroll" and self.panel is not None:
                # Drop only automatic positioning for this answer. The current
                # pane is still valid for the reader's temporary up button.
                self.mode = "cold"
                self.pending = self.armed_user = self.position = None
                self.recheck = 0.0
                return 0.28
            # Switching tabs invalidates the old transcript even while idle.
            # Acquire the new baseline before the first prompt whenever possible.
            switching = self.panel is not None and str(reason) in (
                "tab-switched",
                "inactive-tab",
                "panel-changed",
                "hidden",
                "no-unique-side",
            )
            self.reset()
            if switching:
                return 0.08
        return {
            "cold": 1.25,
            "idle": 0.48,
            "busy": 0.5,
            "settling": 0.22,
            "waiting": 0.55,
        }[self.mode]


class MainReader(Watcher):
    """Manual navigation only. There is no automatic scroll on the main chat."""

    def tick(self, now):
        require(self.guard() == self.window, "foreground-changed")
        if self.panel is None or now >= self.recheck:
            panel = self.tree.discover()
            require(not panel.tab, "wrong-pane")
            if self.panel != panel:
                self.reset()
                self.panel = panel
            self.recheck = now + 4
        self.mode = "idle"


class Direction:
    """Follow transcript movement, never global mouse or keyboard input."""

    def __init__(self):
        self.clear()

    def clear(self):
        self.key = None
        self.last = None
        self.until = 0.0
        self.content = None
        self.next_refresh = 0.0

    def update(self, key, offset, height, now, pressed=False):
        if self.key != key:
            self.key = key
            self.last = (offset, height)
            self.until = 0.0
            return False
        old, old_h = self.last
        dy = offset - old
        dh = height - old_h
        # Accumulate tiny touchpad deltas. If the bottom edge stays pinned,
        # it was a layout update (including streaming), not reading motion.
        if abs(dy) >= 2 or abs(dh) >= 2:
            if abs(dy + dh) <= 1 and abs(dh) >= 2:
                self.last = (offset, height)
            elif dy >= 2:
                # Virtualization can shrink the content by more than the
                # gesture. In that case the two edges move in opposite ways.
                self.last = (offset, height)
                self.until = now + ARROW_SECONDS
            elif dy <= -4 or (dy <= -2 and not self.until):
                # Ignore a one-to-three pixel bounce at the end of an up flick.
                self.last = (offset, height)
                if dy + max(0, dh) <= -2 and not pressed:
                    self.until = 0.0
            elif abs(dh) >= 2:
                self.last = (old, height)
        # Finish a click safely, but do not keep a stationary hover alive.
        if self.until and pressed:
            self.until = max(self.until, now + 0.8)
        if now >= self.until:
            self.until = 0.0
        return bool(self.until)

    def sample(self, view, now, pressed=False, landing=None):
        t = view.tree
        p = view.panel
        if p is None:
            self.clear()
            return False
        if (
            self.content is None
            or now >= self.next_refresh
            or self.key is None
            or p != self.key[0]
        ):
            self.content = t.sections(p)[0]
            self.next_refresh = now + 0.85
        _, top, width, h = t.rect(p.root)
        _, y, cw, ch = t.rect(self.content)
        require(width > 100 and h > 100 and cw > 0 and ch > 0, "hidden")
        # A transient scrollbar can change content width without changing pane.
        key = (p, self.content, width, h)
        landing = view.landing or landing
        if (
            landing
            and landing.boundary
            and self.key == key
            and self.until > now
            and landing.page.content == self.content
            and abs(top - y - landing.page.offset - landing.page.question[1]) <= 5
        ):
            # A short previous turn may be just below the top after loading.
            # Its final alignment is part of the up click, not a down gesture.
            self.last = (y - top, ch)
        visible = self.update(key, y - top, ch, now, pressed)
        if y >= top - 2 and not pressed:
            self.until = 0.0
            return False
        return visible


class Panes:
    """Schedule the two views independently. One absent pane cannot block the other."""

    def __init__(self, bus, owner, guard, window, apply, emit, manual):
        self.window = window
        self.emit = emit
        self.manual = manual

        def bounds():
            return guard.bounds(window)

        self.readers = [Watcher(Tree(bus, owner, bounds), guard, window, apply, emit)]
        if manual:
            self.readers.append(
                MainReader(
                    Tree(bus, owner, bounds, primary=True), guard, window, apply, emit
                )
            )
        self.due = [0.0] * len(self.readers)
        self.targets = [None] * len(self.readers)
        self.directions = [Direction() for _ in self.readers]
        self.check_movement = 0.0

    def poll(self, buttons=()):
        now = time.monotonic()
        sample = self.manual and now >= self.check_movement
        for i, view in enumerate(self.readers):
            due = now >= self.due[i]
            if not (due or sample):
                continue
            tracker = self.directions[i]
            landing = view.landing
            try:
                if due:
                    delay = view.step()
                    if view.panel is None and self.manual:
                        delay = min(delay, 0.38)
                    self.due[i] = time.monotonic() + delay
                if self.manual:
                    pressed = bool(buttons and buttons[i].pressed is not None)
                    visible = tracker.sample(view, now, pressed, landing)
                    if not visible:
                        self.targets[i] = None
                    else:
                        target = view.question_target()
                        if not target.same_slot(self.targets[i]):
                            self.targets[i] = target
            except dbus.DBusException:
                self.targets[i] = None
                if view.search:
                    self.emit("question-skipped-stale")
                tracker.content = None
                view.reset()
                self.due[i] = now + 0.1
            except Skip:
                self.targets[i] = None
                # An empty composer slot during a short re-render should not
                # erase the up gesture. A new panel/content ID still resets it.
                tracker.content = None
                view.recheck = 0.0
                self.due[i] = now + 0.08
        if sample:
            self.check_movement = now + (
                0.075 if any(v.panel for v in self.readers) else 0.25
            )
        due = min(self.due)
        if self.manual:
            due = min(due, self.check_movement)
        return max(0.01, due - time.monotonic())

    def down(self, target):
        if target in self.targets:
            i = self.targets.index(target)
            self.directions[i].until = 0.0
            self.targets[i] = None
            self.readers[i].search = self.readers[i].landing = None

    def up(self, target):
        if target in self.targets:
            i = self.targets.index(target)
            self.directions[i].until = time.monotonic() + ARROW_SECONDS

    def click(self, clicked):
        if clicked is None or clicked not in self.targets:
            return
        idx = self.targets.index(clicked)
        view = self.readers[idx]
        try:
            view.jump_question(clicked)
            if not view.at_start:
                self.up(clicked)
        except Skip as reason:
            self.emit("question-skipped-" + str(reason))
        except (dbus.DBusException, OSError, ValueError, *DISPLAY_ERRORS):
            self.emit("question-skipped-stale")
            view.reset()
        self.due[idx] = time.monotonic() + (0.06 if view.search else 0.23)

    def leave(self, reason):
        if self.readers[0].mode in ("busy", "settling"):
            self.emit("skipped-" + reason)


def open_button():
    # -I intentionally removes local search paths. Load only our own sibling.
    path = Path(__file__).resolve().with_name("side_arrow.py")
    spec = spec_from_file_location("side_arrow", path)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.UpButton()


def run(apply, verbose):
    # A process-scoped lock. Never start a second watcher for a double scroll.
    runtime = Path(os.environ["XDG_RUNTIME_DIR"])
    lock = os.open(
        runtime / "codex-side-reader.lock",
        os.O_WRONLY | os.O_CREAT | os.O_CLOEXEC | os.O_NOFOLLOW,
        0o600,
    )
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print("already-running")
        return
    session = dbus.SessionBus()
    guard = panes = bus = None
    last_notice = None

    def log(event):
        nonlocal last_notice
        if (
            event
            in (
                "aligned",
                "not-aligned",
                "rejected",
                "new-side-turn",
                "scroll-requested",
            )
            or event.startswith(("skipped-", "question-"))
            or (
                event != last_notice
                and (
                    verbose
                    or event == "observer-error"
                    or event.startswith("unavailable-")
                )
            )
        ):
            print(event, flush=True)
            last_notice = event

    log("automatic" if apply else "read-only")
    buttons = []
    retry_buttons = 0.0
    while True:
        delay = 0.3
        if apply and not buttons and time.monotonic() >= retry_buttons:
            try:
                buttons = [open_button()]
                buttons.append(type(buttons[0])())
                panes = None
            except (ImportError, OSError, RuntimeError, *DISPLAY_ERRORS):
                for button in buttons:
                    button.close()
                buttons = []
                retry_buttons = time.monotonic() + 5
                log("unavailable-arrow")
        try:
            if guard is None:
                guard = window_guard(session)
            window = guard()
            if (
                not panes
                or panes.window != window
                or not bus
                or not bus.get_is_connected()
            ):
                if bus is None or not bus.get_is_connected():
                    bus = accessibility_bus(session)
                panes = Panes(
                    bus,
                    app_owner(bus, window[0]),
                    guard,
                    window,
                    apply,
                    log,
                    bool(buttons),
                )
            delay = panes.poll(buttons)
        except Skip as e:
            if panes:
                panes.leave(str(e))
            panes = None
            log(str(e))
        except (dbus.DBusException, OSError, ValueError, *DISPLAY_ERRORS):
            if panes:
                panes.leave("ui-disconnected")
            panes = guard = None
            log("reconnecting")
        if not buttons:
            time.sleep(delay)
            continue
        try:
            for i, button in enumerate(buttons):
                button.show(panes.targets[i] if panes else None)
            clicked = buttons[0].wait(delay, *buttons[1:])
            if clicked and panes:
                if isinstance(clicked, tuple):
                    if clicked[0] == "down":
                        panes.down(clicked[1])
                    elif clicked[0] == "up":
                        panes.up(clicked[1])
                else:
                    panes.click(clicked)
        except (OSError, RuntimeError, ValueError, *DISPLAY_ERRORS):
            log("unavailable-arrow")
            for button in buttons:
                button.close()
            buttons = []
            retry_buttons = time.monotonic() + 1
            panes = None


def probe():
    # Diagnostic mode does not start a watcher or acquire the runtime lock.
    try:
        session = dbus.SessionBus()
        guard = window_guard(session)
        window = guard()
        bus = accessibility_bus(session)
        owner = app_owner(bus, window[0])
        for name, main in (("side", False), ("main", True)):
            tree = Tree(bus, owner, lambda: guard.bounds(window), primary=main)
            try:
                panel = tree.discover()
                tree.question_position(panel)
                page = tree.question_page(tree.history_view(panel))
                status = (
                    "previous-found"
                    if page.question
                    else "history-unloaded"
                    if page.missing_above
                    else "first"
                    if page.first_row
                    else "no-rows"
                )
                print(name, "arrow-ready", status)
            except Skip as exc:
                print(name, str(exc))
    except Skip as exc:
        print(str(exc))
    except (dbus.DBusException, OSError, ValueError, *DISPLAY_ERRORS) as exc:
        print("probe-unavailable", type(exc).__name__)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Watch Codex Side Chat. Dry run unless --apply."
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--apply", action="store_true")
    group.add_argument("--probe", action="store_true")
    parser.add_argument("--verbose", action="store_true")
    options = parser.parse_args()
    if options.probe:
        probe()
    else:
        run(options.apply, options.verbose)
