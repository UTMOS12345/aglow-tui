"""Unit tests for work.py: standard library only, always in a temporary vault."""

import json
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest import mock

import aglow
import work

DAY = date(2026, 12, 21)
OPT = work.options({})


def at(hhmm, day=DAY):
    return datetime.combine(day, datetime.strptime(hhmm, "%H:%M").time())


def block(start, end, label, source=""):
    return {"start": start, "end": end, "label": label, "source": source}


BLOCKS = [
    block("06:00", "06:40", "Wake up · stretching + running"),
    block("08:00", "11:00", "Engineering", "skills"),
    block("11:00", "11:15", "Walk + water"),
    block("11:15", "13:00", "CS"),
    block("13:00", "13:30", "Meeting + lunch"),
    block("13:30", "15:00", "Physics", "physics"),
    block("15:00", "15:20", "Gym"),
    block("15:20", "16:00", "CS"),
    block("16:50", "18:30", "Dinner · review"),
    block("18:30", "20:25", "CPU (Main) · evening", "main"),
    block("20:30", "21:30", "Flex · CS/Eng/CPU · reading"),
    block("21:30", "22:00", "Stretch · reading · sleep"),
    block("22:00", "06:00", "Sleep"),
]
CS, CS2, PHYSICS, Main = BLOCKS[3], BLOCKS[7], BLOCKS[5], BLOCKS[9]


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.vault = root / "vault"
        for d in ("01_Daily", "99_System"):
            (self.vault / d).mkdir(parents=True)
        paths = ("timeline", "holiday_roadmap", "maker_dashboard", "main_plan", "physics_plan")
        self.cfg = {"paths": {"vault": self.vault, **{p: root / p for p in paths}}, "home": {"brief_horizon_days": 14}}
        self.conf = {"schedule": BLOCKS}
        for target, name, value in ((work.memory.qwen, "STATE", root / "state"), (work, "load_conf", lambda: self.conf)):
            p = mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)

    def text(self, day=DAY):
        return work.daily(self.cfg, day).read_text(encoding="utf-8")

    def run_block(self, b, begin, end, result="done", day=DAY, k=1, **said):
        work.start(self.cfg, b, k, at(begin, day))
        work.finish(self.cfg, result, until=at(end, day), **said)


class Kinds(unittest.TestCase):
    def test_kinds(self):
        for label, source, want in [
                ("Wake up · stretching + running", "", ("fixed", "")), ("Meeting + lunch + gym", "", ("fixed", "")),
                ("Review + sleep", "", ("fixed", "")), ("Walk + water", "", ("rest", "rest")),
                ("Flex · CS/Eng/CPU · reading", "", ("flex", "flex")), ("CS / Team", "", ("work", "CS")),
                ("CPU (Main) · evening", "main", ("work", "Main")), ("Main 2 · HDLBits", "", ("work", "Main")),
                ("Engineering · build v1", "skills", ("work", "Engineering")), ("Physics (optional)", "physics", ("work", "Physics")),
                ("Log + weekly review", "", ("fixed", "")), ("Essay", "", ("work", "Other")),
                ("Gymnastics reading", "", ("work", "Other"))]:
            self.assertEqual(work.kind(block("08:00", "09:00", label, source), OPT), want, label)

    def test_times(self):
        self.assertEqual(work.span(BLOCKS[-1]), (1320, 1800))
        self.assertEqual([work.dur(m) for m in (0, 45, 60, 92.4)], ["0m", "45m", "1h", "1h32"])
        self.assertEqual(work.keys([CS, PHYSICS, CS2]), [("CS", 1), ("Physics", 1), ("CS", 2)])


class Logging(Base):
    def test_start_finish(self):
        work.start(self.cfg, Main, now=at("18:40"))
        self.assertEqual(work.read_log(self.cfg).running.label, Main["label"])
        with self.assertRaises(ValueError):
            work.start(self.cfg, CS, now=at("18:41"))
        work.finish(self.cfg, "part", "vectors", "part\nselect --> x", "modules", until=at("20:12"))
        log = work.read_log(self.cfg)
        e, = log.entries
        self.assertIsNone(log.running)
        self.assertEqual((e.minutes, e.planned, e.result, e.next), (92, 115, "part", "modules"))
        self.assertIn("- [/] 18:40–20:12 **CPU (Main) · evening** (1h32, plan 1h55) · did: vectors · stuck: part select --› x · next: modules",
                      self.text())

    def test_the_end_can_be_corrected_but_not_before_the_start(self):
        work.start(self.cfg, CS, now=at("11:20"))
        with self.assertRaises(ValueError):
            work.finish(self.cfg, "done", until=at("11:00"))
        with self.assertRaises(ValueError):
            work.finish(self.cfg, "maybe")
        work.finish(self.cfg, "done", at=at("11:15"), until=at("12:15"))
        self.assertEqual(work.read_log(self.cfg).entries[0].minutes, 60)

    def test_past_midnight_belongs_to_the_day_it_began(self):
        work.start(self.cfg, block("23:30", "00:30", "CS"), now=at("23:40"))
        work.finish(self.cfg, "done", until=at("00:20", DAY + timedelta(1)))
        e, = work.read_log(self.cfg).day(DAY)
        self.assertEqual((e.minutes, e.planned), (40, 60))

    def test_only_ticked_counts_as_planned_and_says_so(self):
        work.record(self.cfg, CS, day=DAY)
        work.record(self.cfg, PHYSICS, result="no", day=DAY, stuck="too tired")
        have, rough = work.real(work.read_log(self.cfg), DAY)
        self.assertEqual((have, rough), ({"CS": 105, "Physics": 0}, True))
        self.assertIn("(~1h45)", self.text())
        self.assertIn("- [-] 13:30–15:00 **Physics** · stuck: too tired", self.text())

    def test_two_blocks_with_one_name(self):
        work.record(self.cfg, CS2, k=2, day=DAY)
        self.assertEqual(list(work.read_log(self.cfg).of(DAY)), [("CS", 2)])

    def test_undo_step_by_step(self):
        self.run_block(CS, "11:15", "12:00")
        self.assertIn("end of CS", work.undo(self.cfg))
        self.assertEqual(work.read_log(self.cfg).running.label, "CS")
        self.assertIn("running", self.text())
        work.undo(self.cfg)
        self.assertEqual(work.read_log(self.cfg).entries, [])
        self.assertNotIn("CS", work.aglow.log_lines(self.text()))
        self.assertEqual(work.undo(self.cfg), "nothing to undo")

    def test_untick_takes_the_whole_entry(self):
        self.run_block(CS, "11:15", "12:00")
        work.untick(self.cfg, work.read_log(self.cfg).entries[0])
        self.assertEqual(work.read_log(self.cfg).entries, [])

    def test_notes_go_to_the_running_block(self):
        work.note(self.cfg, "before", now=at("11:00"))
        work.start(self.cfg, CS, now=at("11:15"))
        work.note(self.cfg, "pointer = address", now=at("11:30"))
        with self.assertRaises(ValueError):
            work.note(self.cfg, "  \n")
        lines = work.log_block(work.read_log(self.cfg), DAY)
        self.assertEqual([l.startswith("    - ") for l in lines], [False, False, True])

    def test_broken_lines_do_not_stop_the_rest(self):
        work.record(self.cfg, CS, day=DAY)
        with open(work.log_path(self.cfg), "a", encoding="utf-8") as f:
            f.write('{"half\n{"day": "2026-12-21", "t": "2026-12-21T10:00:00", "do": "finish"}\n[]\n')
        work.record(self.cfg, PHYSICS, day=DAY)
        log = work.read_log(self.cfg)
        self.assertEqual((len(log.entries), log.bad), (2, 3))


class Note(Base):
    def test_his_own_lines_stay(self):
        aglow.append_log(self.cfg, DAY, "written by hand")
        work.record(self.cfg, CS, day=DAY)
        aglow.append_log(self.cfg, DAY, "later, by hand")
        work.record(self.cfg, PHYSICS, day=DAY)
        t = self.text()
        self.assertEqual(t.count("aglow:log:start"), 1)
        self.assertLess(t.index("Physics**"), t.index("written by hand"))
        self.assertLess(t.index("later, by hand"), t.index("## Reflection"))

    def test_note_without_a_log_section(self):
        p = work.daily(self.cfg, DAY)
        p.write_text("# mine\ntext\n", encoding="utf-8")
        work.record(self.cfg, CS, day=DAY)
        self.assertTrue(p.read_text(encoding="utf-8").startswith("# mine\ntext\n\n## Log\n<!-- aglow:log:start -->\n- [x]"))

    def test_reflection(self):
        work.reflect(self.cfg, DAY, "good start", "")
        self.assertEqual(work.answers(self.cfg, DAY), ["good start", ""])
        work.reflect(self.cfg, DAY, "good start", "sleep earlier")
        self.assertIn("## Reflection\n- Went well: good start\n- Change tomorrow: sleep earlier\n", self.text())

    def test_long_answer_by_hand_is_not_flattened(self):
        work.reflect(self.cfg, DAY, "", "")
        p = work.daily(self.cfg, DAY)
        p.write_text(p.read_text(encoding="utf-8").replace("- Went well:\n", "- Went well: one\n    - two\n    - three\n"), encoding="utf-8")
        work.reflect(self.cfg, DAY, work.answers(self.cfg, DAY)[0], "earlier")
        self.assertIn("- Went well: one\n    - two\n    - three\n- Change tomorrow: earlier\n", self.text())

    def test_reflection_missing_or_without_questions(self):
        p = work.daily(self.cfg, DAY)
        p.write_text("## Log\n-\n\n## Reflection\nfree words\n", encoding="utf-8")
        work.reflect(self.cfg, DAY, "a", "b")
        self.assertEqual(p.read_text(encoding="utf-8"), "## Log\n-\n\n## Reflection\nfree words\n- Went well: a\n- Change tomorrow: b\n")
        p.write_text("only this\n", encoding="utf-8")
        work.reflect(self.cfg, DAY, "a", "")
        self.assertEqual(work.answers(self.cfg, DAY), ["a", ""])
        self.assertTrue(p.read_text(encoding="utf-8").startswith("only this\n\n## Reflection\n"))

    def test_diary_is_added_not_replaced(self):
        work.diary(self.cfg, "first\n\n## not a section", at("21:00"))
        work.reflect(self.cfg, DAY, "x", "y")
        work.diary(self.cfg, "second", at("21:30"))
        t = self.text()
        self.assertEqual((t.count("## Diary"), t.count("### not a section")), (1, 1))
        self.assertLess(t.index("first"), t.index("**21:30** second"))
        self.assertEqual(work.answers(self.cfg, DAY), ["x", "y"])

    def test_private_is_only_appended(self):
        p = work.private(self.cfg, "secret", at("21:00"))
        p.chmod(0o200)                                     # cannot be read, still works
        work.private(self.cfg, "more", at("22:00"))
        p.chmod(0o600)
        self.assertEqual(p.read_text(encoding="utf-8"), "\n### 21:00\n\nsecret\n\n### 22:00\n\nmore\n")
        self.assertEqual(p.relative_to(self.vault).parts[0], "06_Private")
        self.assertFalse(work.daily(self.cfg, DAY).exists())

    def test_must_do_for_tomorrow_waits_for_its_note(self):
        tomorrow = date.today() + timedelta(1)
        work.must(self.cfg, tomorrow, "finish the counter")
        self.assertFalse(work.daily(self.cfg, tomorrow).exists())
        self.assertIn("★ finish the counter", work.brief(self.cfg, tomorrow))


class Next(Base):
    def test_next_is_the_bridge_and_done_clears_it(self):
        self.run_block(Main, "18:30", "19:30", "part", next="modules")
        carry = lambda n=1, area="Main": work.carry(work.read_log(self.cfg), area, today=DAY + timedelta(n))
        self.assertEqual(carry(), ("modules", 1))
        self.assertEqual(carry(8), ("", 0))                # left alone for a week = dropped
        self.assertEqual(carry(area="CS"), ("", 0))
        self.run_block(Main, "18:30", "19:30", "no", DAY + timedelta(1), next="modules")
        self.assertEqual(carry(), ("modules", 2))
        self.assertIn("Main: next modules (not finished 2 times: smaller, or drop it?)", work.brief(self.cfg, DAY + timedelta(2)))
        self.run_block(Main, "18:30", "19:30", "done", DAY + timedelta(2))
        self.assertEqual(carry(3), ("", 0))

    def test_usual_needs_five_measured_blocks(self):
        for i in range(5):
            self.assertIsNone(work.usual(work.read_log(self.cfg), "CS", DAY + timedelta(9)))
            work.start(self.cfg, CS2, now=at("15:00", DAY + timedelta(i)))
            work.finish(self.cfg, "done", until=at("16:00", DAY + timedelta(i)))
        self.assertAlmostEqual(work.usual(work.read_log(self.cfg), "CS", DAY + timedelta(9)), 1.5)

    def test_current(self):
        i = lambda t, done=(): work.current(BLOCKS, at(t), done, OPT)
        self.assertEqual(BLOCKS[i("11:30")], CS)
        self.assertEqual(BLOCKS[i("13:10")], PHYSICS)          # lunch: the next one
        self.assertEqual(BLOCKS[i("11:30", {("CS", 1)})], PHYSICS)
        self.assertIsNone(i("21:45"))

    def test_main_gap(self):
        self.cfg["paths"]["main_plan"].write_text(
            "## Day-by-day schedule\n\n| Day | Hours | Do | Check |\n|---|---|---|---|\n| Mon Dec 21 | 3 | counter | M0 |\n", encoding="utf-8")
        self.assertEqual(work.gap(self.cfg, self.conf, work.Log(), DAY), "Main has 1h55 in the schedule, its plan says 3h")
        self.conf = {"schedule": [block("08:00", "11:00", "Main", "main")]}
        self.assertEqual(work.gap(self.cfg, self.conf, work.Log(), DAY), "")


class Replan(Base):
    def go(self, now, blocks=BLOCKS):
        plan = work.replan(blocks, at(now), work.read_log(self.cfg), DAY, OPT)
        self.sound(blocks, plan, now)
        return plan

    def sound(self, blocks, plan, now):
        """What must hold for every plan."""
        fixed = [b for b in blocks if work.kind(b, OPT)[0] == "fixed"]
        self.assertEqual([b for b in plan.after if work.kind(b, OPT)[0] == "fixed"], fixed)
        new = [b for b in plan.after if b not in blocks]
        log = work.read_log(self.cfg)
        walls = [work.span(b) for b in fixed]
        for b in new:
            s, e = work.span(b)
            if log.running and b["label"] == log.running.label:
                continue
            self.assertGreaterEqual(s, work.mins(now), b)
            self.assertLessEqual(e, 21 * 60 + 30, b)
            self.assertFalse([w for w in walls if s < w[1] and w[0] < e], b)
        live = sorted(work.span(b) for b in plan.after if work.span(b)[0] >= work.mins(now))
        for a, b in zip(live, live[1:]):
            self.assertLessEqual(a[1], b[0])

    def minutes(self, plan, label, now):
        return sum(work.length(b) for b in plan.after if b["label"] == label and work.mins(b["start"]) >= work.mins(now))

    def test_late_start_cuts_flex_first_and_keeps_main_whole(self):
        plan = self.go("12:02")
        self.assertIn("Flex · CS/Eng/CPU · reading", plan.cut)
        self.assertEqual(self.minutes(plan, Main["label"], "12:02"), 115)
        self.assertGreaterEqual(self.minutes(plan, "Physics", "12:02"), 45)
        self.assertNotIn("Physics", plan.cut)

    def test_a_small_delay_moves_only_what_it_must(self):
        self.run_block(BLOCKS[1], "08:00", "11:20")
        plan = self.go("11:32")                              # 105 min of CS, 88 min until lunch
        self.assertEqual((plan.cut, plan.shorter), ([], []))
        self.assertIn(PHYSICS, plan.after)
        self.assertIn(Main, plan.after)
        self.assertEqual(self.minutes(plan, "CS", "11:32"), 145)

    def test_nothing_to_do_when_on_time(self):
        plan = self.go("06:10")
        self.assertEqual((plan.after, plan.cut, plan.shorter), (BLOCKS, [], []))

    def test_very_late_only_main_is_left(self):
        plan = self.go("19:30")
        self.assertGreaterEqual(self.minutes(plan, Main["label"], "19:30"), 115)
        self.assertEqual(set(plan.cut), {"Engineering", "CS", "Physics", "Flex · CS/Eng/CPU · reading"})

    def test_crumbs_between_the_holes_never_cost_main(self):
        for m in range(11 * 60, 19 * 60, 5):
            plan = self.go(work.clock(m))
            self.assertEqual(self.minutes(plan, Main["label"], work.clock(m)), 115, work.clock(m))

    def test_main_keeps_its_time_when_the_morning_was_missed(self):
        for t in ("16:30", "17:40"):
            self.assertIn(Main, self.go(t).after)

    def test_the_must_do_is_first_and_whole(self):
        work.must(self.cfg, DAY, "Physics")
        plan = self.go("18:35")
        rest = [b["label"] for b in plan.after if work.mins(b["start"]) >= 18 * 60 + 35]
        self.assertEqual(rest[0], "Physics")
        self.assertEqual(self.minutes(plan, "Physics", "18:35"), 90)

    def test_logged_blocks_stay_and_the_running_one_gets_its_real_time(self):
        self.run_block(BLOCKS[1], "08:00", "11:30")
        work.start(self.cfg, CS, now=at("11:40"))
        plan = self.go("12:00")
        self.assertIn(BLOCKS[1], plan.after)
        self.assertIn({**CS, "start": "11:40", "end": "13:25"}, plan.after)
        self.assertNotIn("Engineering", plan.cut)

    def test_after_bedtime_everything_is_cut(self):
        plan = self.go("22:30")
        self.assertEqual([b for b in plan.after if b not in BLOCKS], [])
        self.assertIn(Main["label"], plan.cut)

    def test_every_five_minutes_of_the_day(self):
        for m in range(0, 24 * 60, 5):
            self.go(work.clock(m))

    def test_save_and_undo(self):
        saved = {}
        plan = self.go("12:00")
        work.accept(self.cfg, DAY, BLOCKS, plan, saved.__setitem__)
        self.assertEqual(saved[DAY], plan.after)
        self.assertIn("new plan, cut: Flex", self.text())
        conf = {"schedule": BLOCKS, "days": {DAY.isoformat(): plan.after}}
        self.assertEqual(work.planned(conf, work.read_log(self.cfg), DAY, OPT)["Engineering"], 180)    # still the first plan
        self.assertIn("changed", work.undo(self.cfg, {"schedule": BLOCKS}, saved.__setitem__))
        self.assertIn("new plan", work.undo(self.cfg, conf, saved.__setitem__))
        self.assertEqual(saved[DAY], BLOCKS)


class Week(Base):
    def test_table_with_old_ticks_and_measured_blocks(self):
        monday = date(2026, 12, 21)
        aglow.append_log(self.cfg, monday, "[x] 15:12 Physics: ch. 26")
        aglow.append_log(self.cfg, monday, "[x] 15:15 Physics: ch. 26")          # ticked twice: counts once
        aglow.append_log(self.cfg, monday, "[x] 15:16 Meeting + lunch")
        self.run_block(Main, "18:30", "20:00", "part", monday + timedelta(1), stuck="part select")
        with mock.patch.object(work, "date", mock.Mock(wraps=date, today=lambda: monday + timedelta(1))):
            out = "\n".join(work.week(self.cfg, monday))
        self.assertIn("| Mon 21 | 1h55 | 0m | 8h50 | ~1h30 | 1 / 0 / 0 | — |", out)
        self.assertIn("| Tue 22 | 1h55 | 1h30 | 8h50 | 1h30 | 0 / 1 / 0 | — |", out)
        self.assertIn("| Wed 23 | — |", out)
        self.assertIn("Main 1h30 of 3h50", out)
        self.assertIn("Tue CPU (Main) · evening: part select", out)

    def test_a_ticked_block_is_not_counted_again_when_measured(self):
        aglow.append_log(self.cfg, DAY, "[x] 15:12 Physics")
        self.run_block(PHYSICS, "13:30", "14:30")
        with mock.patch.object(work, "date", mock.Mock(wraps=date, today=lambda: DAY)):
            self.assertIn("| Mon 21 | 1h55 | 0m | 8h50 | 1h | 1 / 0 / 0 |", "\n".join(work.week(self.cfg, DAY)))


if __name__ == "__main__":
    unittest.main()
