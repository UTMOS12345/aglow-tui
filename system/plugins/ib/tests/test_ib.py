"""Tests for the IB plugin: marks, targets, coming tasks, the sync script, and its place in Aglow."""

import json
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path

import plugins

IB = Path(__file__).resolve().parents[1]
plugins.Plugin(IB).module()
from aglow_plugin_ib import school  # noqa: E402

TODAY = date(2027, 1, 20)


def task(title, due, subject="Physics", **kw):
    return {"title": title, "subject": subject, "due_at": due + "T10:00", "category": "Summative",
            "task_type": "Test", "weight": 20.0, "open": True, "awaiting_grade": False, "excused": False, **kw}


def grade(subject, percent, grade_, need, target, **kw):
    return {"subject": subject, "percent": percent, "grade": grade_, "coverage": 50.0,
            "next": [{"grade": target, "needed": need}] if need is not None else [], "diploma": True, **kw}


class IBTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)         # Windows: a script in the background still has its file
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "plan.json"
        self.tasks = Path(tmp.name) / "tasks.json"
        self.tasks.write_text('{"generated_at": "2027-01-20T08:00:00+05:00"}', encoding="utf-8")
        self.data = {"generated_at": "2027-01-20T08:00:00+05:00", "tasks": [], "exams": [], "milestones": [],
                     "grades": [grade("Physics", 85.5, 6, 90.6, 7),
                                grade("English B SL", 100.0, 7, 85.1, 7),
                                grade("French G3 SL", None, None, None, None),
                                grade("Theory of knowledge Core", 100.0, 7, 86.7, 7, diploma=False)]}

    def read(self):
        self.path.write_text(json.dumps(self.data), encoding="utf-8")
        return school.read(self.path, self.tasks, TODAY)

    def test_missing_or_broken_file(self):
        self.assertIsNone(school.read(self.path, self.tasks, TODAY))
        self.path.write_text("{half", encoding="utf-8")
        self.assertIsNone(school.read(self.path, self.tasks, TODAY))
        self.assertIsNone(school.read(None, None, TODAY))
        self.assertEqual(school.render(None), ["_IB data not found._"])

    def test_total_leaves_out_unmarked_and_core(self):
        ib = self.read()
        self.assertEqual((ib["total"], ib["out_of"]), (13, 14))

    def test_goals(self):
        goals = {s["subject"]: school.goal_text(s) for s in self.read()["subjects"]}
        self.assertEqual(goals, {"Physics": "91% → 7", "English B": "85% keeps 7", "French": "—",
                                 "TOK": "87% keeps 7"})

    def test_goal_uses_the_highest_step_and_says_when_impossible(self):
        self.data["grades"][0]["next"] = [{"grade": 6, "needed": 68.4}, {"grade": 7, "needed": 104.0}]
        self.assertEqual(school.goal_text(self.read()["subjects"][0]), "7 is out of reach")

    def test_tasks_are_sorted_into_groups(self):
        self.data["tasks"] = [
            task("later", "2027-02-10"), task("today", "2027-01-20"),
            task("posted, not open", "2027-01-25", open=False, awaiting_grade=True),
            task("late", "2027-01-18"), task("dropped", "2026-10-22"),
            task("sat it", "2027-01-10", open=False, awaiting_grade=True),
            task("ancient", "2026-10-02", open=False, awaiting_grade=True),
            task("excused", "2027-01-11", open=False, awaiting_grade=True, excused=True),
            task("graded", "2027-01-12", open=False), task("no date", "", due_at=None)]
        ib = self.read()
        titles = {k: [r["title"] for r in ib[k]] for k in ("coming", "late", "old", "waiting")}
        self.assertEqual(titles, {"coming": ["today", "posted, not open", "later"], "late": ["late"],
                                  "old": ["dropped"], "waiting": ["sat it"]})

    def test_weight_and_aim_only_for_work_that_counts(self):
        self.data["tasks"] = [task("a", "2027-01-21"), task("b", "2027-01-22", category="Formative"),
                              task("c", "2027-01-23", excused=True)]
        rows = self.read()["coming"]
        self.assertEqual([(school.weight(r), school.aim(r)) for r in rows],
                         [("20% Test", "91%"), ("0% Test", "—"), ("0% Test", "—")])

    def test_exams_and_milestones(self):
        self.data["exams"] = [{"name": "Midterm II", "subject": "Physics", "date": "2027-01-30"},
                              {"name": "old", "subject": "Physics", "date": "2027-01-02"}]
        self.data["milestones"] = [
            {"name": "CAS", "step": "log", "due": "2027-02-15", "status": "todo", "confirmed": False},
            {"name": "EE", "step": "done", "due": "2027-02-16", "status": "done"},
            {"name": "EE", "step": "far", "due": "2027-10-15", "status": "todo"}]
        rows = self.read()["coming"]
        self.assertEqual([(r["title"], r["approx"], school.aim(r)) for r in rows],
                         [("Midterm II", False, "91%"), ("log", True, "—")])

    def test_next_line(self):
        self.assertEqual(school.next_line(self.read()), "nothing due · biggest gap: Physics 86% now, 91% → 7")
        self.data["tasks"] = [task("dropped", "2026-10-22"), task("A4", "2027-01-23")]
        self.assertEqual(school.next_line(self.read()), "in 3d: Physics: A4 (20% Test, aim 91%)")

    def test_stale(self):
        self.assertFalse(self.read()["stale"])
        self.tasks.write_text('{"generated_at": "2027-01-18T08:00:00+05:00"}', encoding="utf-8")
        ib = self.read()  # the plan is from today, but ManageBac was read two days ago
        self.assertEqual((ib["stale"], ib["synced"]), (True, "2027-01-18 08:00"))
        self.tasks.unlink()
        self.assertEqual((self.read()["stale"], self.read()["synced"]), (True, "never"))

    def test_sync_result(self):
        res = school.sync_result
        self.assertEqual(res(0, "", "a", "b"), (True, "IB data updated"))
        self.assertFalse(res(0, "", "a", "a")[0])
        self.assertIn("already running", res(0, "Another weekly run is already active.", "a", "a")[1])
        self.assertIn("Log in again", res(2, "", "a", "a")[1])
        self.assertIn("exit 1", res(1, "", "a", "a")[1])

    def test_home_section(self):
        self.data["tasks"] = [task("A4", "2027-01-23")]
        text = "\n".join(school.render(self.read()))
        self.assertIn("| Physics | 86% | 6 | 50% | 91% → 7 |", text)
        self.assertIn("- Jan 23 · Physics: A4 — 20% Test, aim 91%", text)

    def test_sync_runs_the_script_and_says_what_is_new(self):
        root = self.path.parent
        self.data["grades"][0].update(percent=80.0)
        self.read()
        new = {**self.data, "tasks": [task("Lab 4", "2027-01-23")]}
        new["grades"] = [{**self.data["grades"][0], "percent": 82.5}, *self.data["grades"][1:]]
        (root / "new.json").write_text(json.dumps(new), encoding="utf-8")
        script = root / "sync.py"
        s = school.School(self.path, self.tasks, script, root / "state")
        self.assertEqual(s.sync(), (False, "there is no sync script (sync under [plugin.ib] in your settings)"))
        script.write_text(f"import shutil, pathlib\nshutil.copy({str(root / 'new.json')!r}, {str(self.path)!r})\npathlib.Path({str(self.tasks)!r}).write_text('{{\"generated_at\": \"new\"}}')\n", encoding="utf-8")
        ok, said = s.sync()
        self.assertTrue(ok, said)
        self.assertIn("Physics: 80.0% → 82.5%", said)
        script.write_text("raise SystemExit(2)\n", encoding="utf-8")
        self.assertIn("login expired", s.sync()[1])
        with s.running:
            self.assertEqual(s.sync(), (False, "the update is already running"))
        script.write_text("import time\ntime.sleep(5)\n", encoding="utf-8")
        self.assertIn("in the background", s.sync(lambda: True)[1])
        self.assertFalse(s.running.locked())

    def test_everything_it_adds(self):
        today = date.today()
        self.data["tasks"] = [task("Pendulum", today.isoformat())]
        self.path.write_text(json.dumps(self.data), encoding="utf-8")
        reg = plugins.Registry(["ib"], [IB.parent], {"ib": {"plan": str(self.path), "tasks": str(self.tasks), "sync": "/x/sync.sh"}})
        self.assertIn("Pendulum", reg.look("ib"))
        self.assertIn("today: Physics: Pendulum", reg.task("ib", today))
        self.assertEqual([len(lines) > 0 for hook in plugins.LINES for _, lines in reg.lines(hook, today)], [True] * 3)
        (_, found), = reg.call("signal", datetime.combine(today, datetime.min.time()))
        self.assertEqual(found[0][:2], ("Pendulum", "IB today: Physics: Pendulum"))
        self.assertEqual((reg.names("action"), reg.names("source"), reg.aliases()["grades"], reg.problems), (["ib_sync"], ["ib"], "ib", {}))
        self.path.unlink()
        self.assertEqual((reg.look("ib"), reg.lines("brief", today)[0][1]), ("IB data not found", []))
        self.assertIn("no readable file", reg.call("check")[0][1][0])


if __name__ == "__main__":
    unittest.main()
