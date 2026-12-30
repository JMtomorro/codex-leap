"""In-memory state tests only. No bus connections or real desktop actions."""

import dataclasses
import unittest
from unittest.mock import patch

import reader as r

WIN = (400, 999)
PANEL = r.Panel("frame", "tab", "panel", "root", "app-shell-tab:1")
PREV = r.Turn("u0", "a0", "copy0", "read0", True)
CURRENT = r.Turn("u1", "a1", "copy1", "read1", True)


class Model:
    def __init__(self):
        self.target = PANEL
        self.window = WIN
        self.current = PREV
        self.status = "ready"
        self.position = -600
        self.actions = []
        self.accepted = True

    def guard(self):
        if self.window is None:
            raise r.Skip("locked")
        return self.window

    def discover(self):
        return self.target

    def phase(self, panel):
        return self.status

    def turn(self, panel):
        return self.current

    def geometry(self, panel, turn):
        return (self.position,)

    def sections(self, panel):
        return ("content", "composer")

    def verify(self, panel):
        return (0, 0, 700, 400)

    def rect(self, path):
        return (0, self.position if path == "content" else 0, 700, 1100)

    def state(self, path):
        return r.SELECTED

    def align(self, turn):
        self.actions.append(turn.answer)
        return self.accepted


class TestReader(unittest.TestCase):
    def setUp(self):
        self.m = Model()
        self.events = []
        self.w = r.Watcher(self.m, self.m.guard, WIN, True, self.events.append)
        self.now = 10.0

    def step(self, dt=0.55):
        self.now += dt
        with patch.object(r.time, "monotonic", return_value=self.now):
            self.w.step()

    def streaming(self):
        self.step()
        self.m.current = r.Turn("u1")
        self.m.status = "running"
        self.step()
        self.m.current = r.Turn("u1", "a1")
        self.step()

    def pending(self):
        self.streaming()
        self.m.current = CURRENT
        self.m.status = "ready"
        self.step()
        self.step()
        self.assertEqual(self.m.actions, [])
        self.assertTrue(self.w.pending)

    def leave_idle(self):
        self.m.status = "ready"
        self.m.current = CURRENT
        self.m.window = WIN
        self.m.target = PANEL
        for _ in range(12):
            self.step()

    def test_latest_once(self):
        self.pending()
        self.leave_idle()
        self.assertEqual(self.m.actions, ["a1"])
        self.assertIn("aligned", self.events)

    def test_initial_busy(self):
        self.m.status = "running"
        self.step()
        self.leave_idle()
        self.assertEqual(self.m.actions, [])

    def test_no_start_even_if_history_changes(self):
        self.step()
        self.leave_idle()
        self.assertEqual(self.m.actions, [])

    def test_locked(self):
        self.pending()
        self.m.window = None
        self.step()
        self.leave_idle()
        self.assertEqual(self.m.actions, [])

    def test_window_changed(self):
        self.pending()
        self.m.window = (400, 1000)
        self.step()
        self.leave_idle()
        self.assertEqual(self.m.actions, [])

    def test_panel_changed(self):
        self.pending()
        self.m.target = dataclasses.replace(PANEL, tab="other")
        self.step()
        self.leave_idle()
        self.assertEqual(self.m.actions, [])

    def test_manual_up(self):
        self.streaming()
        self.m.position += 150
        self.step()
        self.leave_idle()
        self.assertEqual(self.m.actions, [])

    def test_up_during_generation_only_cancels_automatic_scroll(self):
        self.streaming()
        direction = r.Direction()
        self.assertFalse(direction.sample(self.w, self.now))
        self.m.position += 150
        self.step()
        self.assertEqual(self.w.panel, PANEL)
        self.assertTrue(direction.sample(self.w, self.now))
        self.assertIn("skipped-manual-scroll", self.events)
        self.leave_idle()
        self.assertEqual(self.m.actions, [])
        self.assertFalse(direction.sample(self.w, self.now))

    def test_manual_after_end(self):
        self.pending()
        self.m.position += 100
        self.leave_idle()
        self.assertEqual(self.m.actions, [])

    def test_alert(self):
        self.pending()
        self.m.current = dataclasses.replace(CURRENT, problem=True)
        self.step()
        self.leave_idle()
        self.assertEqual(self.m.actions, [])

    def test_resume_from_sleep(self):
        self.pending()
        self.step(15)
        self.leave_idle()
        self.assertEqual(self.m.actions, [])

    def test_dry(self):
        self.w.apply = False
        self.pending()
        self.leave_idle()
        self.assertEqual(self.m.actions, [])
        self.assertIn("would-scroll", self.events)

    def test_rejected_action_not_retried(self):
        self.m.accepted = False
        self.pending()
        self.leave_idle()
        self.assertEqual(self.m.actions, ["a1"])
        self.assertIn("rejected", self.events)

    def test_no_toolbar(self):
        self.streaming()
        self.m.status = "ready"
        for _ in range(12):
            self.step()
        self.leave_idle()
        self.assertEqual(self.m.actions, [])

    def test_layout_must_settle(self):
        self.pending()
        self.m.position -= 20
        self.step()
        self.assertEqual(self.m.actions, [])
        self.leave_idle()
        self.assertEqual(self.m.actions, ["a1"])

    def test_new_turn_while_settling(self):
        self.pending()
        self.m.status = "running"
        self.step()
        self.leave_idle()
        self.assertEqual(self.m.actions, [])

    def test_same_user_not_armed(self):
        self.m.current = r.Turn("u1")
        self.streaming()
        self.leave_idle()
        self.assertEqual(self.m.actions, [])

    def test_switch_rechecks_promptly_and_ignores_previous(self):
        self.pending()
        with (
            patch.object(self.m, "phase", side_effect=r.Skip("tab-switched")),
            patch.object(r.time, "monotonic", return_value=self.now + 0.1),
        ):
            self.assertLess(self.w.step(), 0.25)
        self.m.target = dataclasses.replace(PANEL, tab="other")
        self.step()
        self.assertEqual(self.w.panel, self.m.target)
        self.assertEqual(self.w.mode, "idle")
        self.assertEqual(self.m.actions, [])

    def test_guard_last_moment(self):
        self.pending()
        with patch.object(self.w, "guard", side_effect=[WIN, WIN, None]):
            self.step()
        self.leave_idle()
        self.assertEqual(self.m.actions, [])


class TestActiveFrame(unittest.TestCase):
    def setUp(self):
        self.children = {
            "app": ["visible", "extra"],
            "visible": ["chrome"],
            "chrome": ["actual-web-document"],
            "extra": ["blank-document"],
        }
        self.rectangles = {
            "actual-web-document": (115, 70, 2765, 1731),
            "blank-document": (0, 0, 2100, 1575),
        }
        self.expected = (116, 70, 2764, 1730)
        self.tree = r.Tree(None, ("test", "app"), lambda: self.expected)
        self.tree.children = lambda node: self.children.get(node, [])
        self.tree.role = lambda node: (
            "document web"
            if node in self.rectangles
            else ("panel" if node == "chrome" else "frame")
        )
        self.tree.rect = lambda node: self.rectangles[node]

    def test_blank_auxiliary_ignored(self):
        self.assertEqual(self.tree.active_frame(), "visible")

    def test_dont_rely_on_frame_order(self):
        self.children["app"].reverse()
        self.assertEqual(self.tree.active_frame(), "visible")

    def test_identical_window_positions_blocked(self):
        self.rectangles["blank-document"] = self.expected
        with self.assertRaisesRegex(r.Skip, "ambiguous-window"):
            self.tree.active_frame()

    def test_unmatched_window_blocked_even_if_alone(self):
        self.children["app"] = ["extra"]
        with self.assertRaisesRegex(r.Skip, "ambiguous-window"):
            self.tree.active_frame()

    def test_no_doc_in_auxiliary(self):
        self.children["extra"] = []
        self.assertEqual(self.tree.active_frame(), "visible")

    def test_background_frame_same_size_different_origin(self):
        self.rectangles["blank-document"] = (3000, 70, 2764, 1730)
        self.assertEqual(self.tree.active_frame(), "visible")


class TestTemporaryButton(unittest.TestCase):
    def test_direction_and_timeout(self):
        d = r.Direction()
        self.assertFalse(d.update(PANEL, -1000, 1500, 10.0))
        self.assertTrue(d.update(PANEL, -900, 1500, 10.1))
        self.assertTrue(d.update(PANEL, -900, 1500, 13.2))
        self.assertFalse(d.update(PANEL, -900, 1500, 13.4))
        self.assertTrue(d.update(PANEL, -800, 1500, 13.6))
        self.assertFalse(d.update(PANEL, -840, 1500, 13.7))

    def test_pressed_protects_click_then_expires(self):
        d = r.Direction()
        d.update(PANEL, -600, 1200, 0.0)
        d.update(PANEL, -500, 1200, 0.2)
        self.assertTrue(d.update(PANEL, -500, 1200, 3.3, pressed=True))
        self.assertTrue(d.update(PANEL, -500, 1200, 3.5))
        self.assertFalse(d.update(PANEL, -500, 1200, 4.2))

    def test_new_panel_does_not_inherit_an_arrow(self):
        d = r.Direction()
        d.update(PANEL, -600, 1200, 0.0)
        self.assertTrue(d.update(PANEL, -500, 1200, 0.1))
        other = dataclasses.replace(PANEL, tab="tab2")
        self.assertFalse(d.update(other, -300, 1200, 0.2))
        self.assertFalse(d.update(other, -300, 1200, 0.5))

    def test_content_reflow_does_not_create_up_arrow(self):
        d = r.Direction()
        d.update(PANEL, -600, 1200, 0.0)
        self.assertFalse(d.update(PANEL, -500, 1100, 0.1))
        self.assertFalse(d.update(PANEL, -650, 1250, 0.2))

    def test_exact_native_slot(self):
        bounds = (116, 70, 2764, 1730)
        viewport = (1823, 250, 1057, 1550)
        self.assertEqual(
            r.arrow_box(bounds, viewport, 1551, (2316, 1429, 71, 71)),
            (2200, 1359, 71),
        )

    def test_main_cannot_auto_align(self):
        primary = r.Tree(None, ("test", "app"), primary=True)
        with self.assertRaisesRegex(r.Skip, "main-is-manual-only"):
            primary.align(CURRENT)

    def test_step_to_previous_user_without_reading_body(self):
        t = r.Tree(None, ("test", "app"))
        t.sections = lambda panel: ("content", "footer")
        t.verify = lambda panel: (0, 100, 600, 500)
        t.rows = lambda content: iter(("b3", "u3", "b2", "u2", "b1", "u1"))
        t.role = lambda n: "heading" if n.startswith("u") else "section"
        t.attrs = lambda n: {
            "class": "sr-only" if n.startswith("u") else "bg-user-message"
        }

        def label(n):
            self.assertTrue(n.startswith("u"))
            return "你说："

        t.label = label
        y = {"content": -1400, "b1": -1400, "b2": -200, "b3": 120}
        t.rect = lambda n: (70, y[n.replace("u", "b")], 400, 40)
        self.assertEqual(t.previous_question(PANEL), ("b2", -300))
        y.update(b2=100, b3=420, b1=-1100, content=-1100)
        self.assertEqual(t.previous_question(PANEL), ("b1", -1200))
        y.update(b1=100, b2=1300, b3=1620, content=100)
        self.assertIsNone(t.previous_question(PANEL))

    def test_stale_destroy_event_is_drained_before_reuse(self):
        from unittest.mock import Mock

        import side_arrow

        button = side_arrow.UpButton.__new__(side_arrow.UpButton)
        button.conn = Mock()
        child = button.win = Mock()
        events = []

        def deliver():
            child.destroy.assert_called_once_with()
            events.extend(["enter", "destroy"])

        button.conn.sync.side_effect = deliver
        button.conn.pending_events.side_effect = lambda: len(events)
        button.conn.next_event.side_effect = lambda: events.pop(0)
        button.hide()
        self.assertEqual(events, [])
        self.assertIsNone(button.win)
        self.assertIsNone(button.target)
        button.conn.sync.assert_called_once_with()
        self.assertEqual(button.conn.next_event.call_count, 2)
        button.hide()
        child.destroy.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
