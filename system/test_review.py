"""The memory view and the review screen, driven like a user in a dashboard without a terminal.

Needs textual: ../.venv/bin/python -m unittest test_review   (skipped with the system python)
"""

import re
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest import mock

import memory

try:
    import textual  # noqa: F401
    import tui
    import review
except ImportError:
    tui = None


@unittest.skipUnless(tui, "textual is not installed for this python")
class Dashboard(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        for d in ("00_Inbox", "01_Daily", "03_Knowledge", "99_System"):
            (root / "vault" / d).mkdir(parents=True)
        (root / "vault" / "03_Knowledge" / "Kalda.md").write_text(
            "# PR 5 – Block\n\n**Problem.** Find the friction.\n\n**Solution.**\n\nthe secret\n\n^idea-7\n")
        none = root / "none"
        self.cfg = {"paths": {"vault": root / "vault", **{k: none for k in (
            "timeline", "holiday_roadmap", "maker_dashboard", "main_plan", "physics_plan", "ib_plan", "ib_tasks", "ib_sync")}},
            "home": {"countdown_items": 5, "brief_horizon_days": 14}, "memory": {"new_per_day": 2}}
        for p in (mock.patch.object(tui.aglow, "load_config", return_value=self.cfg), mock.patch.object(tui, "CONF", root / "tui.json"),
                  mock.patch.object(tui, "STATE", root / "tui_state.json"), mock.patch.object(tui.qwen, "STATE", root / "state"),
                  mock.patch.object(tui.qwen, "status", return_value="stopped"), mock.patch.object(tui.qwen, "healthy", return_value=False),
                  mock.patch.object(tui.NotesPlate, "sync_filed"), mock.patch.object(tui.convert, "staged", return_value=[]),
                  mock.patch.object(tui.convert, "jobs", return_value=[]), mock.patch.object(tui.convert, "rechecks", return_value=[]),
                  mock.patch.object(tui.convert, "fresh_entries", return_value=[]), mock.patch.object(tui.convert, "progress", return_value=None),
                  mock.patch.object(review, "open_file")):
            p.start()
            self.addCleanup(p.stop)

    def add(self, *a, **kw):
        return memory.add(self.cfg, "Physics", *a, **kw)

    def text(self, app, ident):
        """What a widget shows."""
        shown = app.screen.query_one(ident).content
        with app.console.capture() as out:
            app.console.print(shown)
        return re.sub(r"\s+", " ", re.sub(r"\x1b\[[0-9;]*m", "", out.get()))

    async def test_a_whole_review(self):
        clue = self.add("What tells you to change the frame?", "The support *accelerates*: $a \\neq 0$", "clue", "[[Kalda#^idea-7]]")
        fact = self.add("Which force is the biggest one?", "$F = \\mu N$", "fact")
        pr = self.add("PR 5, both limits", "", "problem", "[[Kalda#PR 5 – Block]]", ideas="[[Kalda#^idea-7]]")
        app = tui.AglowApp()
        async with app.run_test(size=(140, 45)) as pilot:
            self.assertIn("2 cards, 1 problem", app.memory_line)
            await pilot.press("equals_sign", "enter")
            await pilot.pause()
            self.assertIsInstance(app.screen, review.ReviewScreen)
            self.assertIn("change the frame", self.text(app, "#review-q"))
            await pilot.press("3")                                  # no grade before the answer is open
            self.assertEqual(memory.read_log(self.cfg)[0], [])
            self.assertNotIn("accelerates", self.text(app, "#review-a"))
            await pilot.press("space")
            self.assertIn("accelerates", self.text(app, "#review-a"))
            self.assertIn("3 good (2 days)", self.text(app, "#review-keys"))
            await pilot.press("3", "space", "1")                    # good, then the fact is forgotten
            self.assertIn("today", self.text(app, "#review-said"))
            self.assertIn("biggest", self.text(app, "#review-q"))   # and asked again
            await pilot.press("space", "3")
            shown = self.text(app, "#review-q")
            self.assertIn("Find the friction", shown)
            self.assertNotIn("secret", shown)
            await pilot.press("x")
            self.assertEqual(len(memory.read_log(self.cfg)[0]), 3)  # it waits for the letter
            await pilot.press("i")
            self.assertIn("1 card tomorrow", self.text(app, "#review-said"))
            self.assertIn("Done for today", self.text(app, "#review-q"))
            await pilot.press("u")
            self.assertIn("Find the friction", self.text(app, "#review-q"))
            await pilot.press("y", "escape")
            await pilot.pause()
            self.assertEqual(app.memory_line, "")
        entries, bad = memory.read_log(self.cfg)
        self.assertEqual(([(e["id"], e.get("g") or e["mark"]) for e in entries], bad),
                         ([(clue.id, 3), (fact.id, 1), (fact.id, 3), (pr.id, "ok")], 0))

    async def test_write_an_answer(self):
        c = self.add("What tells you to change the frame?", "")
        app = tui.AglowApp()
        async with app.run_test(size=(140, 45)) as pilot:
            await pilot.press("equals_sign", "enter")
            await pilot.pause()
            self.assertIsInstance(app.screen, review.AnswerScreen)
            await pilot.press(*"fast", "escape")
            self.assertIn("Not saved", self.text(app, "#answer-hint"))
            await pilot.press("ctrl+s")
            await pilot.pause()
            self.assertEqual(memory.load(self.cfg)[0].body, "fast")
            self.assertEqual(memory.load(self.cfg)[0].id, c.id)
            self.assertIn("1 card", app.memory_line)

    async def fill(self, app, pilot, *fields):
        """Fill a form: one enter after every field."""
        await pilot.pause()
        for text in fields:
            app.focused.insert_text_at_cursor(text)
            await pilot.press("enter")
        await pilot.pause()

    async def test_new_card_and_new_problem(self):
        app = tui.AglowApp()
        async with app.run_test(size=(140, 45)) as pilot:
            await pilot.press("equals_sign", "a")
            await self.fill(app, pilot, "Why does it fall", "clue", "Kalda#Idea 7", "")
            app.focused.insert("gravity")
            await pilot.press("ctrl+s")
            await pilot.pause()
            c = memory.load(self.cfg)[0]
            self.assertEqual((c.q, c.kind, c.body, c.source, c.topic), ("Why does it fall", "clue", "gravity", "[[Kalda#Idea 7]]", "Physics"))
            await pilot.press("p")
            await self.fill(app, pilot, "Zhou no 4", "x I", "Kalda#Idea 7", "", "")
            p = memory.plan(self.cfg)
            pr = next(x for x in p.all if x.kind == "problem")
            self.assertEqual(p.redos[pr.id].due, memory.learning_day() + timedelta(days=3))
            await pilot.press("p")
            await self.fill(app, pilot, "Bad one", "very well", "", "", "")
            self.assertEqual(len(memory.load(self.cfg)), 2)        # refused with a message, nothing half written
            await pilot.press("p")
            await self.fill(app, pilot, "Merge sort from memory", "", "", "", "CS")
            self.assertEqual([c.topic for c in memory.load(self.cfg) if c.kind == "problem"], ["Physics", "CS"])

    async def test_one_subject(self):
        """s goes through the subjects; the list, the review and new cards follow it."""
        self.cfg["memory"] = {"new_per_day": 2, "order": ["Physics"]}
        self.add("What tells you to change the frame?", "The support accelerates")
        cs = memory.add(self.cfg, "CS", "What does this print, and why?", "[[7], [7]]: one list twice", "hard", "[[Kalda#PR 5 – Block]]",
                        given="```python\ngrid = [[0]] * 2   # $x$ and $y$\ngrid[0][0] = 7\nprint(grid)\n```")
        memory.add(self.cfg, "CS", "Which sort is stable, and why?")
        app = tui.AglowApp()
        async with app.run_test(size=(170, 48)) as pilot:
            await pilot.press("equals_sign")
            plate = app.query_one("#v-memory").query_one(tui.MemoryPlate) if app.query("#v-memory") else app.screen.query_one(tui.MemoryPlate)
            self.assertEqual(len(plate.cards), 3)
            self.assertIn("Subject", [str(c.label) for c in plate.table.ordered_columns])
            await pilot.press("s", "s")
            self.assertEqual((plate.only, {c.topic for c in plate.cards.values()}), ("CS", {"CS"}))
            await pilot.press("enter")
            await pilot.pause()
            shown = self.text(app, "#review-q")
            self.assertIn("grid = [[0]] * 2 # $x$ and $y$", shown)            # code stays letter by letter
            self.assertIn("1 card left", self.text(app, "#review-title"))
            await pilot.press("space", "3")
            self.assertIn("Done for today", self.text(app, "#review-q"))       # physics waits, it is not in this review
            await pilot.press("escape")
            await pilot.pause()
            self.assertEqual([e["id"] for e in memory.read_log(self.cfg)[0]], [cs.id])
            await pilot.press("a")
            await self.fill(app, pilot, "Which loop is the slow one here", "", "", "")
            await pilot.press("escape")
            self.assertEqual(memory.load(self.cfg)[2].topic, "CS")
            await pilot.press("s")
            self.assertEqual((plate.only, len(plate.cards)), ("", 4))

    async def test_as_a_panel_on_the_dashboard(self):
        """w customizes the dashboard from every panel, so the memory panel must not take that key."""
        self.add("What tells you to change the frame?", "The support accelerates")
        lay = {"split": "columns", "groups": [{"size": 4, "panels": [{"name": "memory", "size": 4}, {"name": "schedule", "size": 4}]}]}
        tui.CONF.write_text(tui.json.dumps({**tui.DEFAULTS, "dashboard": lay}))
        app = tui.AglowApp()
        async with app.run_test(size=(140, 45)) as pilot:
            await pilot.pause()
            plate = app.query_one("#dash").query_one(tui.MemoryPlate)
            plate.table.focus()
            await pilot.pause()
            await pilot.press("w")
            await pilot.pause()
            self.assertTrue(app.query_one(tui.Dashboard).editing)
            await pilot.press("w", "enter")
            await pilot.pause()
            self.assertIsInstance(app.screen, review.ReviewScreen)

    async def test_graphs(self):
        c = self.add("What tells you to change the frame?", "The support accelerates", "clue")
        self.add("Why is it so?", "")
        self.add("PR 5, both limits", "", "problem")
        memory.grade(self.cfg, c, 3, 20, memory.learning_day() - timedelta(days=1))
        app = tui.AglowApp()
        async with app.run_test(size=(170, 48)) as pilot:
            await pilot.press("equals_sign")
            await pilot.pause()
            shown = self.text(app, "#memory .graphs")
            for word in ("COMING", "PR 5, both limits", "1 question without your answer", "WHAT YOU KNOW", "YOUR DAYS", "last answers"):
                self.assertIn(word, shown)
            self.assertIn("streak 1 day", self.text(app, "#memory .memory-top"))
            app.query_one("#memory DataTable").move_cursor(row=2)
            await pilot.pause()
            self.assertIn("known today · next: tomorrow", self.text(app, "#memory #memory-info"))
            await pilot.press("0")
            await pilot.pause()
            self.assertIn("PR 5, both limits · 15 min", self.text(app, "#calendar #cal-day"))

    async def test_narrow_window_switches_between_list_and_graphs(self):
        self.add("What tells you to change the frame?", "The support accelerates", "clue")
        app = tui.AglowApp()
        async with app.run_test(size=(90, 30)) as pilot:
            await pilot.press("equals_sign")
            await pilot.pause()
            graphs, cards = app.query_one("#memory").query_one(tui.MemoryGraphs), app.query_one("#memory DataTable")
            self.assertEqual((graphs.display, cards.region.width > 60), (False, True))
            await pilot.press("g")
            await pilot.pause()
            self.assertEqual((graphs.display, app.focused), (True, graphs))
            await pilot.press("g")
            await pilot.pause()
            self.assertEqual((graphs.display, app.focused), (False, cards))

    async def test_reminder_key(self):
        app = tui.AglowApp()
        with mock.patch.object(memory, "set_reminder", return_value="reminder on") as setter:
            async with app.run_test(size=(140, 45)) as pilot:
                await pilot.press("equals_sign", "t")
                await self.fill(app, pilot, "21:15")
            setter.assert_called_once_with(self.cfg, "21:15")

    async def test_empty_view(self):
        app = tui.AglowApp()
        async with app.run_test(size=(140, 45)) as pilot:
            await pilot.press("equals_sign", "enter", "e", "o", "k")
            self.assertIn("No cards yet", self.text(app, "#memory-info"))


if __name__ == "__main__":
    unittest.main()
