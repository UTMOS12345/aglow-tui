#!/usr/bin/env python3
"""What the agent can do in Aglow: levels, rules, every action, and taking it back."""

import json
import os
import shutil
import subprocess
import unittest
from datetime import date, datetime, timedelta
from unittest import mock

import control
from control import ASK, DO, HARD, LOOK, Refused, level
import work as worklog
from world import TODAY, World


class LevelTests(unittest.TestCase):
    def test_every_tool_has_code_and_a_level(self):
        for t in control.TOOLS:
            self.assertTrue(hasattr(control.Control, f"_{t['name']}"), t["name"])
            actions = t["parameters"]["properties"].get("action", {}).get("enum") or [None]
            for a in actions:
                self.assertIn(level(t["name"], {"action": a}), (LOOK, DO, ASK, HARD), (t["name"], a))
        for name in control.VIEWS_TEXT.split(" | "):
            self.assertTrue(hasattr(control.Control, f"see_{name}"), name)

    def test_who_is_asked(self):
        self.assertEqual(level("recall", {}), LOOK)
        self.assertEqual(level("capture", {}), DO)
        self.assertEqual(level("schedule", {"action": "remove"}), ASK)
        self.assertEqual(level("schedule", {"action": "add", "every_day": True}), ASK)
        self.assertEqual(level("night", {"action": "add", "task": "ask :: x"}), DO)
        self.assertEqual(level("night", {"action": "add", "task": "- [ ] work ~/x run :: y"}), ASK)
        for name, a in [("aglow_code", {"action": "merge"}), ("open", {"what": "https://x.org/?q=secret"}), ("no_such_tool", {})]:
            self.assertEqual(level(name, a), HARD)
        self.assertEqual([control.asks(x, "ask") for x in (LOOK, DO, ASK, HARD)], [False, True, True, True])
        self.assertEqual([control.asks(x, "normal") for x in (LOOK, DO, ASK, HARD)], [False, False, True, True])
        self.assertEqual([control.asks(x, "full") for x in (LOOK, DO, ASK, HARD)], [False, False, False, True])

    def test_clock_and_day(self):
        self.assertEqual([control.clock(x) for x in ("17", "5pm", "17.30", "7:5", "12am", "25", "noon", None)],
                         ["17:00", "17:00", "17:30", "07:05", "00:00", None, None, None])
        sunday = date(2026, 12, 27)
        self.assertEqual(control.parse_day("monday", sunday), date(2026, 12, 28))
        self.assertEqual(control.parse_day("Sun", sunday), sunday)
        with self.assertRaises(Refused):
            control.parse_day("next year")


class Case(unittest.TestCase):
    def setUp(self):
        self.w = World(self)
        self.c = self.w.control()

    def do(self, name, **a):
        """As the chat does it: check, then run."""
        problem = self.c.problem(name, a)
        self.assertIsNone(problem)
        return self.c.run(name, a)

    def no(self, name, **a):
        problem = self.c.problem(name, a)
        self.assertIsInstance(problem, str, f"{name} {a} should be refused")
        return problem


class ScheduleTests(Case):
    def day(self, d=TODAY):
        return [f"{b['start']}-{b['end']} {b['label']}" for b in control.aglow.day_schedule(json.loads(self.w.conf.read_text(encoding="utf-8")), d)]

    def test_add_changes_one_day_only(self):
        self.do("schedule", action="add", label="Gym", start="5pm", end="18")
        self.assertIn("17:00-18:00 Gym", self.day())
        self.assertNotIn("17:00-18:00 Gym", self.day(TODAY + timedelta(days=1)))
        self.assertEqual(self.day()[-1], "22:00-06:00 Sleep")
        self.assertEqual(self.c.run("undo", {}), "taken back: add block: 17:00–18:00 Gym")
        self.assertNotIn("days", {k: v for k, v in json.loads(self.w.conf.read_text(encoding="utf-8")).items() if v and k == "days"})
        self.assertEqual(len(self.day()), 3)

    def test_a_clash_is_asked(self):
        a = {"action": "add", "label": "CS", "start": "10:00", "end": "12:00"}
        self.assertEqual(level("schedule", a, self.c), ASK)
        self.assertIn("08:00–11:00 Main", self.c.describe("schedule", a))
        self.c.run("schedule", a)
        self.assertNotIn("⚠", self.w.journal.entries()[0]["what"])
        self.c.run("undo", {})
        night = {"action": "add", "label": "Film", "start": "23:00", "end": "23:30"}      # inside the block over midnight
        self.assertEqual(level("schedule", night, self.c), ASK)
        self.assertEqual(level("schedule", {**a, "start": "11:00"}, self.c), DO)

    def test_move_keeps_the_length_and_remove(self):
        self.do("schedule", action="move", label="main", start="09:30")
        self.assertIn("09:30-12:30 Main", self.day())
        self.do("schedule", action="remove", label="lunch", date="tomorrow")
        self.assertNotIn("13:00-14:00 Lunch", self.day(TODAY + timedelta(days=1)))
        self.assertIn("13:00-14:00 Lunch", self.day())
        self.assertIn("which block", self.no("schedule", action="remove", label="football"))

    def test_two_blocks_with_one_name(self):
        self.do("schedule", action="add", label="Main", start="15:00", end="16:00")
        self.assertIn("15:00 Main", self.no("schedule", action="remove", label="Main"))
        self.do("schedule", action="remove", label="15:00 Main")
        self.assertEqual(self.day(), ["08:00-11:00 Main", "13:00-14:00 Lunch", "22:00-06:00 Sleep"])

    def test_tick_logs_and_undo_unticks(self):
        self.assertIn("ticked", self.do("schedule", action="tick", label="main"))
        self.assertEqual(worklog.read_log(self.w.cfg).of(TODAY)[("Main", 1)].result, "done")
        self.assertIn("- [x] 08:00–11:00 **Main** (~3h)", self.w.read(f"01_Daily/{TODAY}.md"))
        self.assertIn("already", self.do("schedule", action="tick", label="main"))
        lines = worklog.log_path(self.w.cfg).read_text(encoding="utf-8")
        self.c.run("undo", {})
        self.assertEqual(self.c.finished(), set())
        self.assertTrue(worklog.log_path(self.w.cfg).read_text(encoding="utf-8").startswith(lines))        # the log only grows
        self.assertNotIn("**Main**", self.w.read(f"01_Daily/{TODAY}.md"))
        with self.assertRaises(Refused):
            self.c.run("schedule", {"action": "tick", "label": "main", "date": "tomorrow"})

    def test_tick_takes_the_one_that_is_open(self):
        for start, end in (("00:00", "00:01"), ("00:02", "00:03"), ("23:58", "23:59")):
            self.do("schedule", action="add", label=f"CS part {start[-1]}", start=start, end=end)
        self.assertIn("which block", self.no("schedule", action="tick", label="CS"))       # two have begun
        self.do("schedule", action="tick", label="CS part 0")
        self.assertIn("CS part 2", self.do("schedule", action="tick", label="CS"))

    def test_a_second_block_with_the_same_name_is_a_move(self):
        self.assertIn("use action move", self.no("schedule", action="add", label="sleep", start="21:30", end="23:59", every_day=True))
        self.do("schedule", action="move", label="sleep", start="21:30", every_day=True)
        self.assertIn("21:30-05:30 Sleep", self.day(TODAY + timedelta(days=1)))
        self.do("schedule", action="add", label="Main", start="15:00", end="16:00")         # not on top of the other one: fine

    def test_changes_made_by_others_meanwhile_stay(self):
        disk = json.loads(self.w.conf.read_text(encoding="utf-8"))
        disk["shortcuts"].append({"key": "z", "label": "Claude added this", "cmd": "true"})
        self.w.conf.write_text(json.dumps(disk), encoding="utf-8")
        self.do("schedule", action="add", label="Gym", start="17:00", end="18:00")
        self.assertEqual(len(json.loads(self.w.conf.read_text(encoding="utf-8"))["shortcuts"]), 2)


class WorkTests(Case):
    """The work log: the clock of a block, notes, must-do and a new plan; the file only grows."""

    def at(self, h, m=0):
        """The control layer believes it is this time today."""
        now = datetime(TODAY.year, TODAY.month, TODAY.day, h, m)

        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return cls(now.year, now.month, now.day, now.hour, now.minute)
        for module in (control, worklog):
            p = mock.patch.object(module, "datetime", Clock)
            p.start()
            self.addCleanup(p.stop)

    def entry(self, label="Main", k=1):
        return worklog.read_log(self.w.cfg).of(TODAY).get((label, k))

    def test_start_and_end(self):
        self.c = self.w.control("ok I stop, M0 works, stuck on the reset, next write the testbench")
        self.at(8, 5)
        self.assertIn("the clock runs: Main", self.do("work", action="start"))
        self.assertIn("the clock runs for Main since 08:05", self.c.line())
        self.assertIn("end it first", self.no("work", action="start", label="Main"))
        self.at(9, 35)
        self.assertIn("not what he said", self.no("work", action="end", result="done", did="finished the whole processor design"))
        said = self.do("work", action="end", result="part", did="M0 works", stuck="the reset", next="write the testbench")
        self.assertIn("partly: Main, 1h30 (plan 3h)", said)
        self.assertEqual((self.entry().did, self.entry().stuck, self.entry().next), ("M0 works", "the reset", "write the testbench"))
        self.assertIn("next: write the testbench", self.c.run("look", {"what": "day"}))
        self.assertIn("Main 1h30 of 3h", self.c.run("look", {"what": "work"}))
        self.assertIn("Main 1h30 of 3h", self.c.run("look", {"what": "history", "date": "today"}))
        self.c.run("undo", {})
        self.assertEqual(self.entry().result, "")                       # it runs again
        self.c.run("undo", {})
        self.assertIsNone(self.entry())

    def test_write_down_what_is_over(self):
        self.at(12)
        self.do("work", action="end", label="main", result="done", start="8:10", end="10:40")
        self.assertEqual(self.entry().minutes, 150)
        self.assertIn("which block", self.no("work", action="end", label="football"))
        with self.assertRaises(Refused):
            self.c.run("work", {"action": "end", "label": "Main", "date": "tomorrow"})

    def test_a_block_is_not_a_note(self):
        self.at(21)
        self.assertIn("use action end", self.no("work", action="note", text="Main from 9 to 10:30, only half", result="part"))
        self.do("schedule", action="add", label="Main 2", start="19:45", end="20:45")
        self.do("work", action="end", label="main", result="part", start="20:00", end="20:40")
        self.assertEqual(self.entry("Main 2").minutes, 40)

    def test_forgotten_clock(self):
        self.at(8)
        self.do("work", action="start")
        self.at(20)
        self.assertIn("forgot the clock", self.no("work", action="end"))
        self.assertEqual([s.key for s in self.c.signals(control.datetime.now())][0], "running")
        self.do("work", action="end", end="10:30")
        self.assertEqual(self.entry().minutes, 150)

    def test_must_and_note(self):
        self.do("work", action="must", text="finish M0")
        self.assertIn("★ must-do: finish M0", self.c.line())
        self.do("work", action="must", text="write the testbench", date="tomorrow")
        self.assertIn("write the testbench", worklog.read_log(self.w.cfg).must[TODAY + timedelta(days=1)])
        self.do("work", action="note", text="the LED blinks")
        self.assertIn("the LED blinks", self.c.run("look", {"what": "day"}))
        self.c.run("undo", {"n": 3})
        self.assertNotIn("★", self.c.line())
        self.assertNotIn("the LED blinks", self.c.run("look", {"what": "day"}))

    def test_a_new_plan_is_shown_first(self):
        self.at(8)
        self.assertIn("on time", self.no("work", action="late"))
        self.at(10)                                                     # two hours of the Main block are gone
        self.assertEqual(level("work", {"action": "late"}, self.c), ASK)
        self.assertIn("→", self.c.detail("work", {"action": "late"}))
        before = control.aglow.day_schedule(self.w.ctx.conf, TODAY)
        self.do("work", action="late")
        after = control.aglow.day_schedule(json.loads(self.w.conf.read_text(encoding="utf-8")), TODAY)
        self.assertNotEqual(before, after)
        self.assertIn({"start": "22:00", "end": "06:00", "label": "Sleep", "source": ""}, after)
        self.c.run("undo", {})
        self.assertEqual(control.aglow.day_schedule(json.loads(self.w.conf.read_text(encoding="utf-8")), TODAY), before)
        self.assertEqual(worklog.read_log(self.w.cfg).replans, {})

    def test_undo_after_he_took_it_back_himself(self):
        self.do("work", action="note", text="one")
        worklog.undo(self.w.cfg)
        lines = worklog.log_path(self.w.cfg).read_text(encoding="utf-8")
        self.c.run("undo", {})
        self.assertEqual(worklog.log_path(self.w.cfg).read_text(encoding="utf-8"), lines)

    def test_days_before_the_log(self):
        old = TODAY - timedelta(days=1)
        self.w.write(f"01_Daily/{old}.md", "# x\n\n## Log\n- [x] 10:55 Main: M0\n- 12:00 tired\n\n## Reflection\n- Went well: slept\n")
        self.assertIn("[x] 08:00–11:00  Main", self.c.run("look", {"what": "day", "date": "yesterday"}))
        self.assertIn("Main 3h of 3h", self.c.run("look", {"what": "work", "date": "yesterday"}))
        out = self.c.run("look", {"what": "history", "date": "yesterday"})
        self.assertIn("Main 3h of 3h", out)
        self.assertIn("tired", out)
        self.assertIn("Went well: slept", out)
        self.assertIn("already", self.do("schedule", action="tick", label="Main", date="yesterday"))


class NoteTests(Case):
    def test_create_is_marked_and_found(self):
        self.assertIn("created", self.do("note", action="create", note="Slit ideas", folder="03_Knowledge/Physics", text="A razor blade gives a clean edge."))
        text = self.w.read("03_Knowledge/Physics/Slit ideas.md")
        self.assertIn("ai-draft", text)
        self.assertIn("not checked yet", text)
        self.assertIn("razor blade", self.c.run("recall", {"query": "razor blade edge"}))
        self.assertIn("exists", self.no("note", action="create", note="Slit ideas", folder="03_Knowledge/Physics", text="again"))
        self.assertIn("exists", self.no("note", action="create", note="Friction", folder="00_Inbox", text="x"))
        self.c.run("undo", {})
        self.assertFalse((self.w.vault / "03_Knowledge/Physics/Slit ideas.md").exists())

    def test_his_own_words_are_not_marked(self):
        self.c = self.w.control("please save this: The slit must be parallel to the grooves!")
        self.do("note", action="create", note="Slit", text="The slit must be parallel to the grooves.")
        self.assertNotIn("ai-draft", self.w.read("00_Inbox/Slit.md"))

    def test_append_under_a_heading(self):
        self.do("note", action="append", note="Friction", heading="idea 6", text="Check it with mu = 0.")
        text = self.w.read("03_Knowledge/Physics/Friction.md")
        self.assertLess(text.index("> Check it with mu = 0."), text.index("## Wedge"))
        self.assertIn(control.AI_NOTE, text)
        self.do("note", action="append", note="Life", heading="Later", text="- learn to weld")
        self.assertIn("- learn to cook soup\n- learn to weld\n\n## Rules", self.w.read("02_Areas/Life.md"))
        with self.assertRaisesRegex(Refused, "It has: Friction"):
            self.c.run("note", {"action": "append", "note": "Friction", "heading": "Banana", "text": "x"})

    def test_edit_needs_one_place(self):
        self.assertIn("stands 0 times", self.no("note", action="edit", note="Life", old="sleep at 23:00", new="x"))
        self.do("note", action="edit", note="Life", old="sleep at 22:00", new="sleep at 21:45")
        self.assertIn("21:45", self.w.read("02_Areas/Life.md"))
        self.assertIn("marked", self.no("note", action="edit", note="Friction", old="# Friction\n", new="# Friction\n" + "a long new paragraph " * 9))

    def test_rename_moves_the_links(self):
        self.do("note", action="move", note="Friction", title="Friction angle")
        self.assertIn("[[Friction angle#Idea 6|idea 6]]", self.w.read("03_Knowledge/Physics/Ladder.md"))
        self.c.run("undo", {})
        self.assertIn("[[Friction#Idea 6|idea 6]]", self.w.read("03_Knowledge/Physics/Ladder.md"))
        self.assertTrue((self.w.vault / "03_Knowledge/Physics/Friction.md").exists())
        self.assertFalse((self.w.vault / "03_Knowledge/Physics/Friction angle.md").exists())

    def test_places_it_never_writes(self):
        out = self.w.root / "outside.md"
        out.write_text("x", encoding="utf-8")
        for path in ["06_Private/new.md", "Home.md", "02_Areas/Memory/Physics cards.md", "99_System/deadlines.md", f"01_Daily/{TODAY}.md", "../outside.md", ".obsidian/x.md",
                     "03_Knowledge/x.py", str(self.w.hub / "Timeline.md")]:
            with self.assertRaises(Refused, msg=path):
                self.c.writable(self.w.vault / path)
        for folder in ("06_Private", "../..", "/etc", "etc", "vault/06_Private"):
            self.assertIsNotNone(self.c.problem("note", {"action": "create", "note": "x", "folder": folder, "text": "y"}), folder)
        self.assertIn("read-only", self.no("note", action="edit", note="Timeline", old="# Plan", new="# My plan"))

    def test_generated_blocks_stay(self):
        self.w.write("05_Reviews/2026-W52.md", "# W\n<!-- aglow:week:start -->\n- total 5 h\n<!-- aglow:week:end -->\n\n## Goals\n-\n")
        self.assertIn("generated", self.no("note", action="edit", note="2026-W52", old="total 5 h", new="total 50 h"))
        self.do("note", action="append", note="2026-W52", heading="Goals", text="- finish M3")

    def test_physics_plan_always_asks(self):
        self.w.write("02_Areas/Study plan.md", "# Plan\nweek 1\n")
        self.w.cfg["paths"]["physics_plan"] = self.w.vault / "02_Areas/Study plan.md"
        self.assertEqual(level("note", {"action": "edit", "note": "Study plan"}, self.c), ASK)
        self.assertEqual(level("note", {"action": "edit", "note": "Life"}, self.c), DO)


class DailyInboxCardTests(Case):
    def test_focus_and_log(self):
        self.do("daily", part="focus", text="1. **Main (08:00):** M0. Done when: register works\n2. Physics")
        self.assertEqual(len(control.aglow.read_focus(self.w.cfg, TODAY)), 2)
        self.do("work", action="note", text="fixed the clock divider")
        self.assertRegex(self.w.read(f"01_Daily/{TODAY}.md"), r"- \d\d:\d\d fixed the clock divider")
        self.assertIn("fixed the clock divider", self.c.run("look", {"what": "day"}))

    def test_reflection_only_in_his_words(self):
        self.assertIn("own words", self.no("daily", part="went_well", text="You were very productive"))
        self.c = self.w.control("what went well: I finished the adder alone. Tomorrow I start earlier")
        self.do("daily", part="went_well", text="I finished the adder alone.", date="today")
        self.do("daily", part="change_tomorrow", text="Tomorrow I start earlier", date="today")
        self.assertIn("- Went well: I finished the adder alone.\n- Change tomorrow: Tomorrow I start earlier", self.w.read(f"01_Daily/{TODAY}.md"))
        self.assertIn("own words", self.no("daily", part="diary", text="A calm and focused day"))
        self.do("daily", part="diary", text="I finished the adder alone", date="today")
        self.assertRegex(self.w.read(f"01_Daily/{TODAY}.md"), r"## Diary\n+\*\*\d\d:\d\d\*\* I finished the adder alone")

    def test_inbox_tick_and_file(self):
        self.assertIn("2 inbox", f"{len(self.c.open_items())} inbox")
        self.do("inbox", action="file", item="the summer school", note="Life", heading="Later")
        self.assertIn("read about the summer school", self.w.read("02_Areas/Life.md"))
        self.assertIn("- [x] 11:00 read about the summer school → [[Life]]", self.w.read(f"00_Inbox/{TODAY}.md"))
        self.do("inbox", action="tick", item="black tape")
        self.assertEqual(self.c.open_items(), [])
        self.c.run("undo", {"n": 2})
        self.assertEqual(len(self.c.open_items()), 2)
        self.assertNotIn("the summer school", self.w.read("02_Areas/Life.md"))

    def test_card_has_no_answer_from_the_model(self):
        self.assertIn("he writes the answers", self.no("card", question="Why does a long wire stretch more?", answer="Because k = EA/L"))
        said = self.do("card", question="Why does a long wire of the same material stretch more?", source="Ladder")
        self.assertIn("He writes the answer", said)
        cards = control.memory.load(self.w.cfg)
        self.assertEqual([c.draft for c in cards], [True, True])
        self.assertIn("HE writes them", self.c.run("look", {"what": "cards"}))
        self.do("card", question="What does a latch keep when enable is low?", topic="physics")          # an old subject, not a second file
        self.assertEqual(len(control.memory.files(self.w.cfg)), 1)
        self.c.run("undo", {})
        self.c.run("undo", {})
        self.assertEqual(len(control.memory.load(self.w.cfg)), 1)

    def test_card_with_his_answer(self):
        self.c = self.w.control("make a card, the answer is: more length means each part stretches")
        self.do("card", question="Why does a long wire stretch more than a short one?", answer="more length means each part stretches")
        self.assertFalse(control.memory.load(self.w.cfg)[-1].draft)

    def test_capture_and_memory(self):
        self.do("capture", text="try a longer\nslit")
        self.assertIn("try a longer slit", self.w.read(f"00_Inbox/{TODAY}.md"))
        self.assertIn("never store", self.no("remember", fact="my password is 123"))
        self.do("remember", fact="He uses Icarus Verilog")
        self.assertEqual(self.c.run("remember", {"fact": "He uses Icarus  Verilog"}), "already remembered")
        self.do("forget", text="icarus")
        self.assertNotIn("Icarus", self.c.memory_text())


class UndoTests(Case):
    def test_what_he_wrote_later_stays(self):
        self.do("note", action="edit", note="Life", old="sleep at 22:00", new="sleep at 21:45")
        p = self.w.vault / "02_Areas/Life.md"
        p.write_text(p.read_text(encoding="utf-8").replace("# Life\n", "# Life\nmy new line\n"), encoding="utf-8")
        self.c.run("undo", {})
        self.assertIn("my new line", p.read_text(encoding="utf-8"))
        self.assertIn("sleep at 22:00", p.read_text(encoding="utf-8"))

    def test_a_clash_changes_nothing(self):
        self.do("note", action="edit", note="Life", old="sleep at 22:00", new="sleep at 21:45")
        p = self.w.vault / "02_Areas/Life.md"
        p.write_text(p.read_text(encoding="utf-8").replace("21:45", "20:00"), encoding="utf-8")
        with self.assertRaisesRegex(Refused, "same place"):
            self.c.run("undo", {})
        self.assertIn("20:00", p.read_text(encoding="utf-8"))

    def test_stops_at_a_clash_and_says_so(self):
        self.do("note", action="edit", note="Life", old="sleep at 22:00", new="sleep at 21:45")
        self.do("capture", text="fine")
        p = self.w.vault / "02_Areas/Life.md"
        p.write_text(p.read_text(encoding="utf-8").replace("21:45", "20:00"), encoding="utf-8")
        said = self.c.run("undo", {"n": 2})
        self.assertIn("taken back: inbox: fine", said)
        self.assertIn("but not further", said)
        self.assertNotIn("fine", self.w.read(f"00_Inbox/{TODAY}.md"))

    def test_newest_first_even_within_one_second(self):
        for i in range(12):
            self.do("capture", text=f"thought {i}")
        self.assertEqual(self.c.run("undo", {"n": 3}).splitlines(), [f"taken back: inbox: thought {i}" for i in (11, 10, 9)])

    def test_nothing_twice(self):
        self.do("capture", text="one")
        self.assertIn("taken back", self.c.run("undo", {}))
        self.assertEqual(self.c.run("undo", {}), "nothing to undo")
        self.assertIn("(taken back)", self.c.run("look", {"what": "changes"}))


class LookTests(Case):
    def test_every_view_answers(self):
        with mock.patch.object(control.worker, "list_jobs", return_value="no jobs yet"), mock.patch("doctor.run_checks", return_value=[]):
            for what in control.VIEWS_TEXT.split(" | "):
                out = self.c.run("look", {"what": what})
                self.assertTrue(out.strip(), what)
                self.assertNotIn("flamingo", out)
        self.assertIn("look at one of", self.c.run("look", {"what": "moon"}))

    def test_history_of_one_day(self):
        for d, text in ((TODAY, "worked on the adder"), (TODAY - timedelta(days=1), "yesterday's thing")):
            self.w.write(f"01_Daily/{d}.md", f"# x\n\n## Log\n- 10:00 {text}\n\n## Reflection\n")
        one, week = self.c.run("look", {"what": "history", "date": "today"}), self.c.run("look", {"what": "history"})
        self.assertIn("adder", one)
        self.assertNotIn("yesterday's thing", one)
        self.assertIn("yesterday's thing", week)

    def test_days_left_are_counted_now(self):
        self.assertIn("2 days left", self.c.days_left("when is the space camp deadline?"))
        self.assertIn("space camp", self.c.days_left("which deadlines do I have?"))

    def test_now_and_next(self):
        at = lambda h, m=0: datetime(TODAY.year, TODAY.month, TODAY.day, h, m)  # noqa: E731
        self.assertEqual([b["label"] for b in self.c.now_and_next(at(9))], ["Main", "Lunch"])
        self.assertEqual(self.c.now_and_next(at(23))[0]["label"], "Sleep")
        self.assertEqual(self.c.now_and_next(at(3))[0]["label"], "Sleep")
        self.assertIsNone(self.c.now_and_next(at(12))[0])

    def test_signals(self):
        found = {s.key.split("-")[0]: s for s in self.c.signals(datetime(TODAY.year, TODAY.month, TODAY.day, 9))}
        self.assertIn("Send the space camp form", found["deadline"].text)
        self.assertEqual(found["focus"].ask, "/morning")
        self.assertIn("2 open", found["inbox"].text)
        self.assertIn("one card answer to write: Physics", found["answers"].text)
        self.assertNotIn("evening", found)
        with mock.patch.object(control.worklog, "read_log", side_effect=ValueError("broken")):             # one broken part, the others are there
            keys = [s.key for s in self.c.signals(datetime(TODAY.year, TODAY.month, TODAY.day, 21))]
        self.assertIn("broken", keys)
        self.assertIn("evening", keys)

    def test_rest_day_is_quiet_but_not_blind(self):
        with mock.patch.object(control.aglow, "render_today", return_value=["- Rest day"]):
            self.assertEqual([s.key for s in self.c.signals()], ["rest"])                       # the deadline is in 2 days
            p = self.w.hub / "Timeline.md"
            soon = TODAY + timedelta(days=1)
            p.write_text(p.read_text(encoding="utf-8") + f"| {soon:%b} {soon.day}, {soon.year} | 1 | Pay the fee | A |\n", encoding="utf-8")
            self.assertEqual([s.text for s in self.c.signals()][1:], [f"{control.aglow.days_label(control.aglow.read_deadlines(self.w.cfg, TODAY)[0][0], TODAY)}: Pay the fee"])

    def test_read_file_by_name_and_section(self):
        out = self.c.run("read_file", {"path": "Friction", "section": "wedge"})
        self.assertIn("steeper than the friction angle", out)
        self.assertNotIn("arctan", out)
        self.assertIn("Headings:", self.c.run("read_file", {"path": "Friction", "section": "banana"}))
        self.assertIn("Ladder", self.c.run("links", {"note": "Friction"}))

    def test_the_wrong_scope_is_said(self):
        out = self.c.run("recall", {"query": "space camp form", "where": "physics"})
        self.assertIn("nothing in “physics”", out)
        self.assertIn("Timeline", out)

    def test_private_does_not_exist(self):
        for a in ({"path": str(self.w.vault / "06_Private/diary.md")}, {"path": "diary"}):
            with self.assertRaises(Refused):
                self.c.run("read_file", a)
        self.assertNotIn("06_Private", self.c.run("list_dir", {"path": str(self.w.vault)}))
        for program in (shutil.which("rg"), None):                    # with ripgrep and without it
            with self.subTest(program), mock.patch.object(control.shutil, "which", lambda p: program):
                self.assertEqual(self.c.run("grep", {"pattern": "flamingo", "path": str(self.w.vault)}), "no matches")
        self.assertNotIn("flamingo", self.c.run("recall", {"query": "secret flamingo"}))
        with self.assertRaises(Refused):
            self.c.run("read_file", {"path": "/etc/passwd"})


    def test_grep(self):
        self.w.write("03_Knowledge/a b.md", "one\nTwo Servos: 5 V\n" + "servo\n" * 9)
        self.w.write("03_Knowledge/code.py", "servo = 1\n")
        for program in (shutil.which("rg"), None):
            with self.subTest(program), mock.patch.object(control.shutil, "which", lambda p: program):
                here = str(self.w.vault / "03_Knowledge")
                found = self.c.run("grep", {"pattern": "servos?:", "path": here})
                self.assertRegex(found, r"a b\.md:2:Two Servos: 5 V$")
                self.assertEqual(self.c.run("grep", {"pattern": "servo", "path": here, "glob": "*.md"}).count("a b.md"), 5)
                self.assertNotIn("code.py", self.c.run("grep", {"pattern": "servo", "path": here, "glob": "*.md"}))
                self.assertIn("code.py:1:", self.c.run("grep", {"pattern": "servo", "path": here}))
                self.assertIn("a b.md:2:", self.c.run("grep", {"pattern": "Servos", "path": f"{here}/a b.md"}))         # one file
                self.assertEqual(self.c.run("grep", {"pattern": "SERVO", "path": here}), "no matches")

    @unittest.skipIf(os.name == "nt" or not shutil.which("rg"), "no such name there, or no ripgrep")
    def test_grep_in_a_folder_with_a_colon(self):
        """The name of the file ends at the end of the name, not at the first colon: else a private folder is not seen as one (Windows: C:)."""
        secret = self.w.vault / "x: y/06_Private/diary.md"
        secret.parent.mkdir(parents=True)
        secret.write_text("a flamingo\n", encoding="utf-8")
        real = subprocess.run
        with mock.patch.object(control.qwen, "PRIVATE", [*control.qwen.PRIVATE, secret.parent]), \
                mock.patch.object(control.subprocess, "run", lambda cmd, **kw: real([c for i, c in enumerate(cmd) if "06_Private" not in c and cmd[min(i + 1, len(cmd) - 1)][:1] != "!"], **kw)):
            self.assertEqual(self.c.run("grep", {"pattern": "flamingo", "path": str(self.w.vault)}), "no matches")


class SystemTests(Case):

    def test_shortcuts(self):
        self.assertIn("already used", self.no("shortcut", action="add", key="n", label="X", cmd="sh -c true"))
        self.assertIn("case-sensitive", self.no("shortcut", action="add", key="k", label="X", cmd="no-such-program-xyz"))
        self.do("shortcut", action="add", key="k", label="KiCad", cmd="sh -c true")
        with mock.patch.object(control, "run_detached") as run:
            self.do("shortcut", action="run", label="nand")
        run.assert_called_once_with("xdg-open x")
        self.do("shortcut", action="remove", key="k")
        self.assertEqual([s["key"] for s in self.w.ctx.conf["shortcuts"]], ["n"])

    def test_night_queue(self):
        self.do("night", action="add", task="ask :: Ten questions on latches")
        self.assertIn("bad format", self.no("night", action="add", task="do something"))
        self.assertIn("latches", self.c.run("look", {"what": "night"}))
        self.do("night", action="remove", task="latches")
        self.assertNotIn("latches", self.c.run("look", {"what": "night"}))

    def test_worker_never_in_a_hub(self):
        with mock.patch.object(control, "HUBS", [self.w.hub]):
            self.assertIn("hub", self.no("worker", action="start", task="t", folder=str(self.w.hub)))
        self.assertIn("does not exist", self.no("worker", action="start", task="t", folder="/no/such"))

    def test_open(self):
        with mock.patch.object(control, "open_outside") as out:
            self.c.run("open", {"what": "Friction"})
            self.assertTrue(out.call_args[0][0].startswith("obsidian://open?path="))
        self.w.write("04_Sources/School calendar.md", "# x\n")
        with mock.patch.object(control, "open_outside") as out, self.assertRaisesRegex(Refused, "dashboard"):       # a view, never a file with a name like it
            self.c.run("open", {"what": "my calendar"})
        out.assert_not_called()
        self.assertIn("only http", self.no("open", what="file:///etc/passwd"))
        with self.assertRaises(Refused):
            self.c.run("open", {"what": str(self.w.vault / "06_Private/diary.md")})


if __name__ == "__main__":
    unittest.main()
