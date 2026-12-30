"""The user's click target, owned by this process and clipped to the Codex X window."""

import math
import select
import time
from contextlib import suppress

import cairo
from Xlib import X, Xcursorfont, display, error
from Xlib.ext import shape


def icon(diameter, state):
    """Physical pixels in native server order on the local XWayland display."""
    surface = cairo.ImageSurface(cairo.FORMAT_RGB24, diameter, diameter)
    ctx = cairo.Context(surface)
    ctx.scale(diameter / 32, diameter / 32)
    # A softly shaded rim and a round-capped arrow, like the sibling down control.
    ctx.set_source_rgb(0.865, 0.87, 0.878)
    ctx.paint()
    edge = cairo.LinearGradient(0, 0, 0, 32)
    edge.add_color_stop_rgb(0, 0.918, 0.922, 0.926)
    edge.add_color_stop_rgb(1, 0.849, 0.855, 0.86)
    ctx.set_source(edge)
    ctx.arc(16, 16, 16, 0, 2 * math.pi)
    ctx.fill()
    shade = {"normal": 1.0, "hover": 0.95, "pressed": 0.89}[state]
    ctx.set_source_rgb(shade, shade, shade)
    ctx.arc(16, 15.94, 15.13, 0, 2 * math.pi)
    ctx.fill()
    ctx.set_source_rgb(0.096, 0.106, 0.118)
    ctx.set_line_width(1.42)
    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    ctx.set_line_join(cairo.LINE_JOIN_ROUND)
    ctx.move_to(16, 22.5)
    ctx.line_to(16, 9.5)
    ctx.move_to(10.15, 15.35)
    ctx.line_to(16, 9.5)
    ctx.line_to(21.85, 15.35)
    ctx.stroke()
    surface.flush()
    return surface


def circle(diameter):
    """One span per row. Outside the circle the chat receives all pointer input."""
    radius = diameter / 2
    for y in range(diameter):
        dx = math.sqrt(radius**2 - (y + 0.5 - radius) ** 2)
        x = max(0, round(radius - dx))
        yield (x, y, diameter - 2 * x, 1)


class UpButton:
    """An X11 child, never a desktop-wide always-on-top window."""

    def __init__(self):
        self.conn = display.Display()
        self.conn.set_error_handler(self._error)
        if (
            not self.conn.has_extension("SHAPE")
            or self.conn.display.info.image_byte_order != X.LSBFirst
        ):
            self.conn.close()
            raise RuntimeError("unsupported X display")
        self.failed = False
        self.win = None
        self.target = None
        self.pressed = None
        self.inside = False
        self.cursor = None
        self.images = {}
        self.image_size = 0
        self.state = None

    def _error(self, _error, _request):
        # The parent or its compositor surface can be destroyed during an event.
        self.failed = True

    def _cursor(self):
        if not self.cursor:
            hand = Xcursorfont.hand2
            font = self.conn.open_font("cursor")
            self.cursor = font.create_glyph_cursor(
                font, hand, hand + 1, (0, 0, 0), (65535, 65535, 65535)
            )
            font.close()
        return self.cursor

    def _picture(self, host, size, state):
        if size != self.image_size:
            for pixmap in self.images.values():
                pixmap.free()
            self.images.clear()
            self.image_size = size
        if state not in self.images:
            pixmap = host.create_pixmap(size, size, 24)
            gc = pixmap.create_gc()
            pixels = icon(size, state)
            pixmap.put_image(
                gc, 0, 0, size, size, X.ZPixmap, 24, 0, bytes(pixels.get_data())
            )
            gc.free()
            self.images[state] = pixmap
        return self.images[state]

    def _draw(self):
        if self.win is None:
            return
        state = (
            "pressed"
            if self.pressed and self.inside
            else "hover"
            if self.inside
            else "normal"
        )
        if self.state != state:
            self.state = state
            image = self._picture(self.win, self.image_size, state)
            self.win.change_attributes(background_pixmap=image)
            self.win.clear_area()
            self.conn.flush()

    def hide(self):
        old = self.win
        self.target = self.win = self.state = self.pressed = None
        self.inside = False
        if old is not None:
            old.destroy()
            # python-xlib immediately recycles the child XID. A delayed
            # DestroyNotify for the old child must not detach its replacement.
            # Each button owns a dedicated connection and has no live child now.
            self.conn.sync()
            while self.conn.pending_events():
                self.conn.next_event()

    def show(self, target):
        if self.failed:
            self.hide()
            self.failed = False
        if target is None:
            self.hide()
            return
        if self.target == target and self.win:
            return
        self.hide()
        x, y, size = target.box
        parent = self.conn.create_resource_object("window", target.window[1])
        geom = parent.get_geometry()
        if (
            geom.depth != 24
            or not 22 <= size <= 124
            or x < 0
            or y < 0
            or x + size > geom.width
            or y + size > geom.height
        ):
            return
        self.state = "normal"
        pic = self._picture(parent, size, self.state)
        self.win = parent.create_window(
            x,
            y,
            size,
            size,
            0,
            X.CopyFromParent,
            X.InputOutput,
            X.CopyFromParent,
            override_redirect=1,
            background_pixmap=pic,
            cursor=self._cursor(),
            event_mask=X.EnterWindowMask
            | X.LeaveWindowMask
            | X.StructureNotifyMask
            | X.ButtonPressMask
            | X.ButtonReleaseMask,
        )
        self.win.set_wm_name(
            "Codex Side Chat - previous question"
            if target.panel.tab
            else "Codex Main Chat - previous question"
        )
        self.win.shape_rectangles(
            shape.SO.Set, shape.SK.Bounding, X.YXBanded, 0, 0, list(circle(size))
        )
        self.win.map()
        self.target = target
        self.conn.flush()

    def _event(self, event):
        if (
            self.win is None
            or getattr(getattr(event, "window", None), "id", None) != self.win.id
        ):
            return
        if event.type == X.DestroyNotify:
            self.win = None
            self.hide()
            return
        if getattr(event, "send_event", False):
            return
        if event.type == X.EnterNotify:
            self.inside = True
        elif event.type == X.LeaveNotify:
            self.inside = False
        elif event.type == X.ButtonPress and event.detail == X.Button4:
            return ("up", self.target)
        elif event.type == X.ButtonPress and event.detail == X.Button5:
            return ("down", self.target)
        elif (
            event.type in (X.ButtonPress, X.ButtonRelease) and event.detail == X.Button1
        ):
            radius = self.image_size / 2
            self.inside = (event.event_x + 0.5 - radius) ** 2 + (
                event.event_y + 0.5 - radius
            ) ** 2 <= radius**2
            if event.type == X.ButtonPress:
                self.pressed = self.target if self.inside else None
            else:
                pressed, self.pressed = self.pressed, None
                if self.inside and pressed is not None and pressed == self.target:
                    self._draw()
                    return pressed
        self._draw()

    def wait(self, delay, *others):
        """Only our child windows. No global hotkeys, grabs or input synthesis."""
        buttons = (self, *others)
        fds = [button.conn.fileno() for button in buttons]
        until = time.monotonic() + delay
        while True:
            for button in buttons:
                while button.conn.pending_events():
                    result = button._event(button.conn.next_event())
                    if result is not None:
                        return result
                    if time.monotonic() >= until:
                        return
            remaining = until - time.monotonic()
            if remaining <= 0 or not select.select(fds, [], [], remaining)[0]:
                return

    def close(self):
        with suppress(OSError, error.ConnectionClosedError, error.DisplayError):
            self.conn.close()
