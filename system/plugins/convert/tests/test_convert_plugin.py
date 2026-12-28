"""The place of the note converter in Aglow: its tool, command, night task and screen, and that all of it is gone when it is off."""

import asyncio
import contextlib
import io
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

from pack import HERE, PACK

import control
import night
import plugins
from aglow_plugin_convert import conv_output, convert
from world import World

try:
    import tui
except ImportError:
    tui = None

DAY = date(2026, 12, 26)


def switch(case, *on):
    reg = plugins.Registry(on, [HERE.parent])
    tmp = tempfile.TemporaryDirectory()
    case.addCleanup(tmp.cleanup)
    for target, name, new in ((plugins, "_current", reg), (convert.cc, "STATE", Path(tmp.name)), (convert, "drop_entries", lambda: []), (convert, "jobs", lambda: []), (convert, "queue", lambda: [])):
        p = mock.patch.object(target, name, new)
        p.start()
        case.addCleanup(p.stop)
    return reg


class PlaceTest(unittest.TestCase):
    def setUp(self):
        self.reg = switch(self, "convert")
        self.w = World(self)
        self.c = self.w.control()

    def test_it_loads_and_is_off_by_default(self):
        self.assertEqual((self.reg.loaded(), self.reg.problems)[1], {})
        self.assertIn("convert", control.names())
        switch(self)
        self.assertNotIn("convert", control.names())
        self.assertIsNone(night.match("- [ ] convert :: x"))

    def test_levels(self):
        self.assertEqual([control.level("convert", {"action": a}) for a in ("make", "approve", "start", "reject", "drop", None)],
                         [control.DO, control.ASK, *[control.HARD] * 4])

    def test_problems_are_said_before_he_is_asked(self):
        self.assertIn("action is", self.c.problem("convert", {}))
        self.assertIn("a kind", self.c.problem("convert", {"action": "make", "note": "x"}))
        self.assertTrue(self.c.problem("convert", {"action": "approve", "note": "no such draft"}))
        self.assertIsNone(self.c.problem("convert", {"action": "start"}))

    def test_actions(self):
        with mock.patch.object(convert, "approve", return_value="filed") as approve, mock.patch.object(conv_output, "make", return_value="made") as make:
            self.assertEqual(self.c.run("convert", {"action": "approve", "note": "Plates", "folder": "03_Knowledge"}), "filed")
            self.assertEqual(self.c.run("convert", {"action": "make", "note": "Plates", "kind": "cards"}), "made")
        self.assertEqual((approve.call_args[0], make.call_args[0]), (("Plates", "03_Knowledge"), ("cards", "Plates")))
        self.assertIn("nothing new", self.c.run("convert", {"action": "start"}))
        self.assertEqual(self.c.describe("convert", {"action": "drop", "note": "P"}), "throw the draft “P” away (originals stay)")
        with mock.patch.object(convert, "drop_entries", return_value=[Path("a.pdf")]), mock.patch("subprocess.Popen") as go:
            self.assertIn("1 job(s)", self.c.run("convert", {"action": "start"}))
        self.assertEqual(go.call_args[0][0][-2:], ["run", "convert"])
        with mock.patch.object(convert, "approve", side_effect=PACK.conv_common.Refused("not that folder")), self.assertRaisesRegex(control.Refused, "not that folder"):
            self.c.run("convert", {"action": "approve", "note": "P"})

    def test_look_and_signal(self):
        self.assertIn("OK", self.c.run("look", {"what": "convert"}))
        with mock.patch.object(convert, "staged", return_value=[1, 2]):
            self.assertIn("2 converted notes wait for your OK", [s.text for s in self.c.signals()])

    def test_drafts_are_closed_for_the_agent_and_the_rules_are_open(self):
        with self.assertRaisesRegex(control.Refused, "a draft of the converter"):
            self.c.writable(self.w.vault / "00_Inbox/converted/a/b.md")
        self.c.writable(self.w.vault / "99_System/Converter rules.md")

    def test_queued_only_when_files_wait(self):
        with mock.patch.object(convert, "drop_entries", return_value=[Path("a.pdf")]):
            line, = night.plugin_tasks(DAY)
            self.assertEqual(night.match(line)[1], "convert")
            self.assertIn("(auto convert Dec 26)", line)
        self.assertEqual(night.plugin_tasks(DAY), [])
        with mock.patch.object(convert, "rechecks", return_value=[1]):      # a draft with open facts
            for left, who, lines in ((0, "claude", 0), (20, "claude", 1), (0, "qwen", 1)):      # the local model has no limit
                with mock.patch.object(convert.cc, "budget_left", return_value=left), mock.patch.dict(convert.cc.OPTIONS, {"fact_checker": who}):
                    self.assertEqual(len(night.plugin_tasks(DAY)), lines)
        with mock.patch.object(convert, "drop_entries", side_effect=OSError):
            self.assertEqual(night.plugin_tasks(DAY), [])

    def test_night_result_goes_to_the_report(self):
        done = [{"title": "J", "status": "ready", "notes": [{}], "warnings": []},
                {"title": "K", "status": "failed", "notes": [], "warnings": [], "error": "x"}]
        with mock.patch.object(convert, "run_all", return_value=done), mock.patch.object(convert, "report", return_value="R"):
            self.assertEqual(night.run_task("convert", "", "t", DAY), (False, "1 note(s) ready for your OK, 1 job(s) failed", None, "R"))

    def test_command(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(plugins.run(["convert", "help"]), 0)
        self.assertIn("aglow convert approve", out.getvalue())


@unittest.skipUnless(tui, "Textual is not installed for this Python")
class ScreenTest(unittest.IsolatedAsyncioTestCase):
    async def test_the_screen(self):
        from test_tui import DashboardTest
        asyncio.get_running_loop().set_debug(False)
        switch(self, "convert")
        self.write = lambda data: self.conf.write_text(__import__("json").dumps(data), encoding="utf-8")
        DashboardTest.setUp(self)
        app = tui.AglowApp()
        async with app.run_test(size=(150, 45)) as pilot:
            await pilot.press("minus")
            await pilot.pause()
            self.assertEqual((app.view, app.views["convert"], app.plugins.problems), ("convert", "-", {}))
            self.assertTrue(app.query_one("#convert-info").render().plain.strip())
            self.assertEqual(app.ui_view("drafts"), "he sees the view convert now")
            for key in ("enter", "a", "r", "d"):               # nothing is there: the keys must not crash
                await pilot.press(key)
                await pilot.pause()
            self.assertEqual((app.is_running, app.plugins.problems), (True, {}))


if __name__ == "__main__":
    unittest.main()
