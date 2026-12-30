"""Regression tests for navigation in a recycled AT-SPI transcript."""

import dataclasses
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import reader as r
from side_arrow import UpButton

WIN = (55, 88)
MAIN = r.Panel("frame", "", "main", "root", "")
SIDE = r.Panel("frame", "tab", "side", "secondary", "app-shell-tab:1")
BOX = (412, 640, 52)


class Transcript(r.Tree):
    """Mount only a subset of the prompts. Do not store or expose their text."""

    def __init__(self):
        super().__init__(
            None, ("test", "app"), lambda: (40, 70, 1200, 900), primary=True
        )
        self.window = WIN
        self.panel = MAIN
        self.content = "body"
        self.offset = 5000
        self.height = 9000
        self.box = BOX
        self.positions = {"a": 2400, "b": 4680, "c": 5000, "d": 7400}
        self.mounted = ["d", "c"]
        self.actions = []
        self.accept = self.respond = True
        self.gutter = 0

    def guard(self):
        return self.window

    def discover(self):
        return self.panel

    def verify(self, panel):
        return 120, 250, 700, 600

    def sections(self, panel):
        return self.content, "footer"

    def question_position(self, panel):
        if self.box is None:
            raise r.Skip("arrow-layout")
        return self.box

    def rect(self, node):
        if node == self.panel.root:
            return self.verify(self.panel)
        if node == self.content:
            return 160, 250 - self.offset, 620 - self.gutter, self.height
        if node == "footer":
            return 120, 810, 700, 40
        return 450, 250 + self.positions[node[1:]] - self.offset, 340, 64

    def rows(self, content):
        for row in self.mounted:
            yield "b" + row
            yield "q" + row

    def role(self, node):
        return "heading" if node.startswith("q") else "section"

    def attrs(self, node):
        return {"class": "sr-only" if node.startswith("q") else "bg-user-message"}

    def label(self, node):
        if not node.startswith("q"):
            raise AssertionError("No message labels")
        return "You said:"

    def call(self, node, method, interface, signature, args):
        assert node == self.content and method == "ScrollToPoint"
        assert (interface, signature) == (r.COMPONENT, "uii")
        assert args[0] == 0 and args[1] == 80
        distance = args[2] - 70 + self.offset
        self.actions.append(distance)
        if self.accept:
            self.offset -= distance
        return self.accept

    def scroll_heading(self, node):
        self.actions.append(node)
        if self.respond and self.accept:
            self.offset = self.positions[node[1:]]
        return self.accept


class NavigationTest(unittest.TestCase):
    def setUp(self):
        self.clock = self.enterContext(
            patch.object(r.time, "monotonic", return_value=10.0)
        )
        self.t = Transcript()
        self.events = []
        self.w = r.MainReader(self.t, self.t.guard, WIN, True, self.events.append)
        self.w.step()
        self.target = self.w.question_target()

    def click(self):
        self.w.jump_question(self.target)

    def advance(self, sec=0.25):
        self.clock.return_value += sec
        self.w.step()

    def test_one_click_finds_previous_after_mount_even_if_now_below_top(self):
        self.click()
        self.assertEqual(self.t.actions, [480])
        self.t.mounted.extend(["b", "a"])
        self.advance()
        self.advance()
        self.assertEqual(self.t.actions, [480, "bb"])
        self.assertEqual(self.t.offset, 4680)
        self.assertIn("question-main-aligned", self.events)
        self.click()
        self.assertEqual(self.t.actions, [480, "bb", "ba"])

    def test_short_turn_alignment_keeps_arrow_until_real_down_motion(self):
        d = r.Direction()
        self.assertFalse(d.sample(self.w, 10))
        self.click()
        self.assertTrue(d.sample(self.w, 10.1))
        self.t.mounted.append("b")
        self.advance()
        self.assertTrue(d.sample(self.w, 10.3))
        self.t.offset += 90
        self.assertFalse(d.sample(self.w, 10.4))

    def test_declined_load_stops_after_one_attempt(self):
        self.t.accept = False
        self.click()
        self.advance()
        self.assertFalse(self.w.search)
        self.assertEqual(self.t.actions, [480])
        self.assertIn("question-main-history-rejected", self.events)

    def test_no_retry_when_a_different_question_replaces_the_target(self):
        self.t.mounted.append("b")
        self.t.respond = False
        self.click()
        self.t.mounted = ["d", "c", "a"]
        self.advance()
        self.assertEqual(self.t.actions, ["bb"])
        self.assertIn("question-main-not-aligned", self.events)

    def test_slow_remount_expires_without_another_scroll(self):
        self.click()
        self.t.mounted.append("b")
        self.advance(r.HISTORY_TIMEOUT + 0.5)
        self.assertIsNone(self.w.search)
        self.assertEqual(self.t.actions, [480])
        self.assertIn("question-skipped-history-timeout", self.events)

    def test_no_skip_past_several_newly_visible_prompts(self):
        self.t.positions["a"] = 4600
        self.t.positions["b"] = 4960
        self.click()
        self.t.mounted.extend(["b", "a"])
        self.advance()
        self.assertEqual(self.t.actions, [480, "bb"])

    def test_side_navigation_also_works_while_generating(self):
        self.t.panel = SIDE
        self.w = r.Watcher(self.t, self.t.guard, WIN, True, self.events.append)
        self.w.panel, self.w.mode = SIDE, "busy"
        self.target = self.w.question_target()
        self.click()
        self.t.mounted.append("b")
        self.advance()
        self.advance()
        self.assertIn("question-side-aligned", self.events)
        self.assertEqual(self.w.mode, "cold")

    def test_no_scroll_when_at_first_with_small_leading_padding(self):
        self.t.offset = self.t.positions["c"] = 32
        self.click()
        self.assertIn("question-main-at-first", self.events)
        self.assertFalse(self.t.actions)

    def test_no_action_in_dry_run(self):
        self.w.apply = False
        with self.assertRaises(r.Skip):
            self.click()
        self.assertFalse(self.t.actions)

    def test_transient_empty_rows_are_not_the_start(self):
        self.t.mounted.clear()
        self.click()
        self.advance(0.14)
        self.assertEqual(self.t.actions, [])
        self.t.mounted = ["c", "b"]
        self.advance(0.1)
        self.assertEqual(self.t.actions, ["bb"])

    def test_empty_transcript_stays_put(self):
        self.t.mounted.clear()
        self.click()
        self.advance(0.42)
        self.assertEqual(self.t.actions, [])
        self.assertIsNone(self.w.search)

    def test_duplicate_click_during_mount_does_not_scroll_twice(self):
        self.click()
        self.click()
        self.advance(0.11)
        self.assertEqual(self.t.actions, [480])
        self.t.mounted.append("b")
        self.advance(0.07)
        self.assertEqual(self.t.actions, [480, "bb"])

    def test_delayed_mount_cannot_page_forever(self):
        self.click()
        for _ in range(12):
            self.advance(0.31)
        self.assertEqual(len(self.t.actions), r.MAX_HISTORY_STEPS)
        self.assertIsNone(self.w.search)

    def test_switching_window_cancels_the_search(self):
        self.click()
        self.t.window = (55, 100)
        self.t.mounted.append("b")
        self.advance()
        self.assertEqual(self.t.actions, [480])
        self.assertIsNone(self.w.search)

    def test_reused_root_with_different_content_does_not_cross_chats(self):
        self.click()
        self.t.content = "other"
        self.t.mounted.append("b")
        self.advance()
        self.assertEqual(self.t.actions, [480])
        self.assertIsNone(self.w.search)

    def test_panel_switch_cancels_the_search(self):
        self.click()
        self.t.panel = dataclasses.replace(MAIN, root="other")
        self.advance()
        self.assertEqual(self.t.actions, [480])
        self.assertIsNone(self.w.search)

    def test_manual_movement_cancels_the_search(self):
        self.click()
        self.t.offset += 150
        self.t.mounted.append("b")
        self.advance()
        self.assertEqual(self.t.actions, [480])
        self.assertIsNone(self.w.search)

    def test_height_estimate_updates_do_not_shift_the_original_boundary(self):
        self.click()
        self.t.height += 200
        self.t.offset += 200
        for key in self.t.positions:
            self.t.positions[key] += 200
        self.t.mounted.append("b")
        self.advance()
        self.assertEqual(self.t.actions, [480, "bb"])

    def test_direct_request_acknowledged_but_still_at_same_offset(self):
        self.t.mounted.append("b")
        self.t.respond = False
        self.click()
        self.advance()
        self.advance()
        self.assertEqual(self.t.actions, ["bb", 320])
        self.assertEqual(self.t.offset, 4680)
        self.assertIn("question-main-corrected", self.events)
        self.assertIn("question-main-aligned", self.events)

    def test_rejected_scroll_is_never_retried(self):
        self.t.accept = False
        self.t.mounted.append("b")
        self.click()
        self.advance()
        self.assertEqual(self.t.actions, ["bb"])

    def test_no_correction_after_reader_moved_or_response_is_late(self):
        self.t.mounted.append("b")
        self.t.respond = False
        self.click()
        self.t.offset -= 42
        self.advance()
        self.click()
        self.advance(1.5)
        self.assertEqual(self.t.actions, ["bb", "bb"])

    def test_click_does_not_transfer_to_a_moved_control(self):
        self.t.box = (412, 505, 52)
        with self.assertRaisesRegex(r.Skip, "moved-button"):
            self.click()
        self.assertFalse(self.t.actions)

    def test_minor_slot_rounding_does_not_drop_a_valid_click(self):
        self.t.box = (411, 642, 53)
        self.click()
        self.assertEqual(self.t.actions, [480])


class ArrowTest(unittest.TestCase):
    def test_small_gesture_and_rebound(self):
        d = r.Direction()
        self.assertFalse(d.update(MAIN, -200, 900, 1))
        self.assertFalse(d.update(MAIN, -199, 900, 1.1))
        self.assertTrue(d.update(MAIN, -198, 900, 1.2))
        self.assertTrue(d.update(MAIN, -200, 900, 1.3))
        self.assertFalse(d.update(MAIN, -250, 900, 1.4))

    def test_virtual_reflow_and_expiry(self):
        d = r.Direction()
        self.assertFalse(d.update(MAIN, -5200, 9200, 1))
        self.assertTrue(d.update(MAIN, -5000, 8100, 1.1))
        self.assertFalse(d.update(MAIN, -5000, 8100, 4.4))

    def test_one_bad_layout_sample_keeps_the_gesture_in_the_same_pane(self):
        t = Transcript()
        panes = r.Panes(None, ("test", "app"), t.guard, WIN, True, lambda s: None, True)
        view = r.MainReader(t, t.guard, WIN, True)
        panes.readers = [view]
        panes.due = [0]
        with patch.object(r.time, "monotonic", return_value=10) as now:
            panes.poll()
            t.offset -= 50
            t.gutter = 14
            t.box = None
            now.return_value += 0.1
            panes.poll()
            self.assertIsNone(panes.targets[0])
            t.box = BOX
            now.return_value += 0.1
            panes.poll()
            target = panes.targets[0]
            self.assertIsNotNone(target)
            panes.click(target)
            self.assertIsNotNone(view.search)
            panes.down(target)
            self.assertIsNone(view.search)
            self.assertIsNone(panes.targets[0])

    def test_wheel_on_child_distinguishes_up_and_down(self):
        b = UpButton.__new__(UpButton)
        b.win = SimpleNamespace(id=3)
        b.target = object()
        for detail, direction in ((4, "up"), (5, "down")):
            event = SimpleNamespace(window=b.win, type=r.X.ButtonPress, detail=detail)
            self.assertEqual(b._event(event), (direction, b.target))
            event.send_event = True
            self.assertIsNone(b._event(event))

    def test_only_a_linked_nonmodal_prompt_preview_is_exempt(self):
        t = r.Tree(None, ("test", "app"))
        attributes = {
            "dialog": dict(
                tag="div",
                id="preview",
                **{"class": "z-50 outline-hidden", "xml-roles": "dialog"},
            ),
            "marker": dict(
                tag="button",
                id="preview-marker",
                **{"class": "cursor-interaction h-2.5 w-9"},
            ),
        }
        t.attrs = attributes.__getitem__
        t.state = Mock(return_value=0)
        t.call = Mock(return_value=[(2, [("test", "marker")])])
        t.role = Mock(return_value="push button")
        self.assertTrue(t.is_marker_preview("dialog"))
        t.state.return_value = r.MODAL
        self.assertFalse(t.is_marker_preview("dialog"))
        t.state.return_value = 0
        attributes["marker"]["id"] = "other"
        self.assertFalse(t.is_marker_preview("dialog"))
        t.call.return_value = []
        self.assertFalse(t.is_marker_preview("dialog"))
