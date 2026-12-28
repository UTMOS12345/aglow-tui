"""The work log in the real dashboard, driven by key presses, at a fixed time. Run it with the project's Python:

    ../.venv/bin/python -m unittest test_workview          (in system/)

Everything is in a temp folder, like in test_tui.py.
"""

import json
import unittest
from datetime import date, datetime, timedelta
from unittest import mock

try:
    import textual  # noqa: F401
except ModuleNotFoundError:
    tui = None
else:
    import test_tui
    import tui
    import workview
import work

DAY = date(2026, 12, 21)
BLOCKS = [{"start": s, "end": e, "label": l, "source": src} for s, e, l, src in [
    ("08:00", "10:00", "Physics", "physics"), ("10:00", "12:00", "CS", ""), ("12:00", "12:30", "Meeting + lunch", ""),
    ("13:00", "15:00", "Main", "main"), ("15:00", "16:00", "CS", ""), ("20:00", "21:00", "Flex", ""), ("22:00", "06:00", "Sleep", "")]]


class Clock(datetime):
    at = datetime(2026, 12, 21, 13, 10)

    @classmethod
    def now(cls, tz=None):
        return cls.at if tz is None else cls.at.astimezone(tz)


class Today(date):
    @classmethod
    def today(cls):
        return Clock.at.date()


@unittest.skipUnless(tui, "Textual is not installed for this Python")
class WorkTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        test_tui.DashboardTest.setUp(self)
        self.write({"schedule": BLOCKS, "shortcuts": [], "schedule_format": "list"})
        root = self.conf.parent
        (root / "vault/99_System").mkdir()
        self.cfg = tui.aglow.load_config()
        self.set_clock("13:10")
        for target, name, value in [(tui, "datetime", Clock), (tui, "date", Today), (work, "datetime", Clock), (work, "date", Today), (tui.aglow, "date", Today),
                                    (tui.memory, "datetime", Clock), (tui.qwen, "STATE", root / "state"),
                                    (work, "load_conf", lambda: json.loads(self.conf.read_text(encoding="utf-8")))]:
            p = mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)

    write, saved, run_app = (getattr(test_tui.DashboardTest, n) for n in ("write", "saved", "run_app")) if tui else (None,) * 3
    asyncSetUp = test_tui.DashboardTest.asyncSetUp if tui else None

    def set_clock(self, hhmm, days=0):
        h, m = map(int, hhmm.split(":"))
        Clock.at = datetime(2026, 12, 21, h, m) + timedelta(days=days)

    def log(self):
        return work.read_log(self.cfg)

    def note(self, day=DAY):
        return work.daily(self.cfg, day).read_text(encoding="utf-8")

    def bar(self, app):
        return app.query_one("#status").render().plain

    def table(self, app):
        t = app.query_one("#schedule DataTable")
        return [[str(c) for c in t.get_row_at(i)] for i in range(t.row_count)]

    async def choose(self, pilot, row):
        await pilot.press("2")
        pilot.app.query_one("#schedule DataTable").move_cursor(row=row)

    async def test_start_and_finish_with_b(self):
        async with self.run_app() as pilot:
            self.assertIn("○ Main since 13:00", self.bar(pilot.app))
            await pilot.press("b")
            self.assertEqual(self.log().running.label, "Main")
            self.set_clock("14:40")
            pilot.app.tick()
            self.assertIn("▶ Main 1h30/2h (b)", self.bar(pilot.app))
            await pilot.press("b", "p", *"gates", "enter", *"latch", "enter", *"mux", "enter")
            await pilot.pause()
            e, = self.log().entries
            self.assertEqual((e.minutes, e.result, e.did, e.stuck, e.next), (90, "part", "gates", "latch", "mux"))
            self.assertIn("- [/] 13:10–14:40 **Main** (1h30, plan 2h) · did: gates · stuck: latch · next: mux", self.note())
            self.assertNotIsInstance(pilot.app.screen, workview.FinishScreen)
            row = self.table(pilot.app)[3]
            self.assertEqual((row[0], row[3]), ("[/]", "1h30 · did: gates · stuck: latch · next: mux"))

    async def test_next_step_is_the_task_tomorrow(self):
        work.start(self.cfg, BLOCKS[3], now=Clock.at)
        work.finish(self.cfg, "part", next="mux", until=Clock.at + timedelta(minutes=30))
        self.set_clock("09:00", 1)
        async with self.run_app() as pilot:
            self.assertTrue(self.table(pilot.app)[3][3].startswith("next: mux"))
            self.assertEqual(self.table(pilot.app)[3][0], "[ ]")

    async def test_wrong_times_and_letters_in_the_text(self):
        async with self.run_app() as pilot:
            await pilot.press("b")
            self.set_clock("14:00")
            await pilot.press("b", "ctrl+s")
            self.assertIsInstance(pilot.app.screen, workview.FinishScreen)          # no result yet
            await pilot.press("d", *"dpn")
            pilot.app.screen.query_one("#w_until").value = "12:00"
            await pilot.press("ctrl+s")
            self.assertIsInstance(pilot.app.screen, workview.FinishScreen)
            pilot.app.screen.query_one("#w_until").value = "13:50"
            await pilot.press("ctrl+s")
            await pilot.pause()
            e, = self.log().entries
            self.assertEqual((e.did, e.result, e.minutes), ("dpn", "done", 40))

    async def test_escape_keeps_the_clock_running(self):
        async with self.run_app() as pilot:
            await pilot.press("b", "b", "escape")
            self.assertIsNotNone(self.log().running)

    async def test_forgotten_clock(self):
        work.start(self.cfg, BLOCKS[3], now=Clock.at)
        self.set_clock("09:00", 1)
        async with self.run_app() as pilot:
            await pilot.press("b", "d", "ctrl+s")
            await pilot.pause()
            e, = self.log().entries
            self.assertEqual((e.day, e.minutes), (DAY, 120))                         # the planned length, not 20 hours

    async def test_past_block_is_written_down_and_the_next_one_started(self):
        async with self.run_app() as pilot:
            await self.choose(pilot, 0)
            await pilot.press("enter", "d", "ctrl+s")
            await pilot.pause()
            e, = self.log().entries
            self.assertEqual((e.label, f"{e.at:%H:%M}", e.minutes), ("Physics", "08:00", 120))
            await self.choose(pilot, 1)
            await pilot.press("enter", "n", *"tired", "ctrl+s")
            await pilot.pause()
            e = self.log().entries[1]
            self.assertEqual((e.result, e.stuck, e.at, e.minutes), ("no", "tired", None, 0))
            await self.choose(pilot, 3)
            await pilot.press("enter")
            await self.choose(pilot, 4)
            await pilot.press("enter", "d", "ctrl+s")                                # ends Main, then starts the second CS
            await pilot.pause()
            r = self.log().running
            self.assertEqual((r.label, r.k), ("CS", 2))
            self.assertEqual([row[0] for row in self.table(pilot.app)], ["[x]", "[-]", "[ ]", "[x]", "▶▶", "[ ]", "[ ]"])

    async def test_tick_untick_must_undo(self):
        async with self.run_app() as pilot:
            await self.choose(pilot, 2)
            await pilot.press("x")
            self.assertEqual(self.table(pilot.app)[2][0], "[x]")
            await pilot.press("x")
            self.assertEqual((self.table(pilot.app)[2][0], self.log().entries), ("[ ]", []))
            pilot.app.query_one("#schedule DataTable").move_cursor(row=3)
            await pilot.press("m")
            self.assertTrue(self.table(pilot.app)[3][2].startswith("★ "))
            await pilot.press("u")
            self.assertFalse(self.table(pilot.app)[3][2].startswith("★ "))

    async def test_late_and_back(self):
        async with self.run_app() as pilot:
            await self.choose(pilot, 0)
            await pilot.press("l")
            self.assertIsInstance(pilot.app.screen, workview.ReplanScreen)
            self.assertIn("not logged: Physics, CS", pilot.app.screen.picture().plain)
            await pilot.press("escape")
            self.assertNotIn("days", self.saved())
            await pilot.press("l", "enter")
            await pilot.pause()
            new = self.saved()["days"][DAY.isoformat()]
            self.assertIn({**BLOCKS[3], "start": "13:10", "end": "15:10"}, new)
            self.assertIn("new plan", self.note())
            self.assertEqual(self.saved()["schedule"], BLOCKS)
            await pilot.press("u")
            self.assertEqual(self.saved()["days"][DAY.isoformat()], BLOCKS)

    async def test_diary(self):
        async with self.run_app() as pilot:
            work.record(self.cfg, BLOCKS[0], day=DAY)
            self.set_clock("00:30", 1)                                               # still the evening of Dec 21
            await pilot.press("j", *"good", "enter", *"sleep", "enter", *"mux", "enter", *"a b", "ctrl+s")
            await pilot.pause()
            self.assertIn("- Went well: good\n- Change tomorrow: sleep\n", self.note())
            self.assertIn("## Diary\n**00:30** a b\n", self.note())
            self.assertEqual(self.log().must, {DAY + timedelta(1): "mux"})
            await pilot.press("j")
            self.assertEqual(pilot.app.screen.query_one("#d_well").value, "good")
            await pilot.press(*"secret", "escape")
            self.assertIsInstance(pilot.app.screen, workview.DiaryScreen)            # one warning first
            await pilot.press("ctrl+r")
            await pilot.pause()
            self.assertNotIn("secret", self.note())
            private, = (self.cfg["paths"]["vault"] / "06_Private/Diary").iterdir()
            self.assertIn("secret", private.read_text(encoding="utf-8"))

    async def test_diary_that_cannot_be_saved_comes_back(self):
        async with self.run_app() as pilot:
            await pilot.press("j", "tab", "tab", "tab", *"words")
            with mock.patch.object(work, "diary", side_effect=OSError("disk full")):
                await pilot.press("ctrl+s")
                await pilot.pause()
            self.assertEqual(pilot.app.screen.query_one("#d_text").text, "words")

    async def test_note_and_panel(self):
        async with self.run_app() as pilot:
            await pilot.press("b", "i", *"idea", "enter")
            await pilot.pause()
            self.assertIn("    - 13:10 idea", self.note())
            await pilot.press("w", "a")
            await pilot.pause()
            t = pilot.app.screen.query_one("#panel-list")
            t.move_cursor(row=t.get_row_index("work"))
            await pilot.press("enter", "w")
            await pilot.pause()
            shown = pilot.app.query_one("#work-now").render().plain
            self.assertIn("▶▶ Main", shown)
            self.assertIn("not logged: Physics, CS, CS", shown)

    async def test_cursor_follows_now_until_he_moves_it(self):
        async with self.run_app() as pilot:
            await pilot.press("2")
            t = pilot.app.query_one("#schedule DataTable")
            self.assertEqual(t.cursor_row, 3)
            self.set_clock("15:30")
            pilot.app.reload_all()
            self.assertEqual(t.cursor_row, 4)
            await pilot.press("up", "up")
            self.set_clock("20:30")
            pilot.app.reload_all()
            self.assertEqual(t.cursor_row, 2)

    async def test_blocks_changed_in_the_file_are_shown(self):
        async with self.run_app() as pilot:
            await pilot.press("2")
            self.write({**self.saved(), "days": {DAY.isoformat(): BLOCKS[:2]}})
            pilot.app.reload_all()
            self.assertEqual(len(self.table(pilot.app)), 2)


@unittest.skipUnless(tui, "Textual is not installed for this Python")
class Times(unittest.TestCase):
    def test_near(self):
        base = datetime(2026, 12, 21, 23, 50)
        self.assertEqual(workview.near("0:20", base), datetime(2026, 12, 22, 0, 20))
        self.assertEqual(workview.near("2340", base), datetime(2026, 12, 21, 23, 40))
        for bad in ("", "25:00", "x"):
            with self.assertRaises(ValueError):
                workview.near(bad, base)

    def test_bar(self):
        self.assertEqual([workview.bar(*a, 4) for a in ((0, 60), (30, 60), (60, 60), (120, 60))], ["░░░░", "██░░", "████", "██▓▓"])


if __name__ == "__main__":
    unittest.main()
