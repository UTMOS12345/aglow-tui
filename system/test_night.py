"""Tests for the night shift (night.py). Task T2 from docs/night-plan.md.

Every test patches night.QUEUE (and night.STATE where relevant) to a temp folder,
so the real queue and state files are never touched.
"""

import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest import mock

import night


class NightTest(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp_dir.cleanup)
        self.tmp = Path(self.tmp_dir.name)
        # Never touch the real queue or state file.
        self.queue = self.tmp / "queue.md"
        self.state = self.tmp / "state" / "night.json"
        for target, new in (("QUEUE", self.queue), ("STATE", self.state)):
            p = mock.patch.object(night, target, new)
            p.start()
            self.addCleanup(p.stop)
        # Files that really wait in the note converter's drop folder must not change these tests.
        self.convert_task = night.convert_task
        p = mock.patch.object(night, "convert_task", return_value=[])
        p.start()
        self.addCleanup(p.stop)

    # ---------- 1. TASK regex ----------

    def test_task_matches_ask(self):
        m = night.TASK.match("- [ ] ask :: hi")
        self.assertIsNotNone(m)
        self.assertEqual(m.groups(), ("ask", "", "hi"))

    def test_task_matches_summarize_with_files(self):
        m = night.TASK.match("- [ ] summarize a.md b.md :: focus")
        self.assertIsNotNone(m)
        self.assertEqual(m.groups(), ("summarize", "a.md b.md", "focus"))

    def test_task_matches_work_with_run(self):
        m = night.TASK.match("- [ ] work /x run :: task")
        self.assertIsNotNone(m)
        self.assertEqual(m.groups(), ("work", "/x run", "task"))

    def test_convert_task(self):
        self.assertEqual(night.TASK.match("- [ ] convert :: the drop folder").groups(), ("convert", "", "the drop folder"))
        self.assertIsNone(night.check("convert", ""))
        self.assertIn("no files", night.check("convert", "a.md"))

    def test_convert_is_queued_only_when_files_wait(self):
        import convert
        day = date(2026, 12, 26)
        with mock.patch.object(convert, "jobs", return_value=[]), mock.patch.object(convert, "queue", return_value=[]):
            with mock.patch.object(convert, "drop_entries", return_value=[Path("a.pdf")]):
                line = self.convert_task(day)[0]
                self.assertIsNotNone(night.TASK.match(line))
                self.assertIn("(auto convert Dec 26)", line)
            with mock.patch.object(convert, "drop_entries", return_value=[]):
                self.assertEqual(self.convert_task(day), [])
                with mock.patch.object(convert, "rechecks", return_value=[1]):      # a draft with open facts
                    for left, lines in ((0, 0), (20, 1)):
                        with mock.patch.object(convert.cc, "budget_left", return_value=left):
                            self.assertEqual(len(self.convert_task(day)), lines)
            with mock.patch.object(convert, "drop_entries", side_effect=OSError):
                self.assertEqual(self.convert_task(day), [])

    def test_convert_result_goes_to_the_report(self):
        import convert
        done = [{"title": "J", "status": "ready", "notes": [{}], "warnings": []},
                {"title": "K", "status": "failed", "notes": [], "warnings": [], "error": "x"}]
        with mock.patch.object(convert, "run_all", return_value=done), mock.patch.object(convert, "report", return_value="R"):
            self.assertEqual(night.run_task("convert", "", "t", date(2026, 12, 26)),
                             (False, "1 note(s) ready for your OK, 1 job(s) failed", None, "R"))

    def test_task_does_not_match_done_task(self):
        self.assertIsNone(night.TASK.match("- [x] ask :: hi"))

    def test_task_does_not_match_unknown_kind(self):
        self.assertIsNone(night.TASK.match("- [ ] foo :: bar"))

    # ---------- 2. check() ----------

    def test_check_ask_needs_no_files(self):
        self.assertIsNone(night.check("ask", ""))

    def test_check_summarize_needs_a_file(self):
        self.assertIsNotNone(night.check("summarize", ""))

    def test_check_summarize_missing_file(self):
        self.assertIsNotNone(night.check("summarize", str(self.tmp / "missing.md")))

    def test_check_summarize_existing_file(self):
        f = self.tmp / "notes.md"
        f.write_text("hello", encoding="utf-8")
        self.assertIsNone(night.check("summarize", str(f)))

    def test_check_work_needs_git_repo(self):
        folder = self.tmp / "repo"
        folder.mkdir()
        problem = night.check("work", str(folder))
        self.assertIsNotNone(problem)
        self.assertIn("git", problem)

    def test_check_work_with_git_dir_and_run(self):
        repo = self.tmp / "repo"
        repo.mkdir()
        (repo / ".git").mkdir()
        self.assertIsNone(night.check("work", str(repo) + " run"))

    def test_check_work_two_folders(self):
        a, b = self.tmp / "a", self.tmp / "b"
        a.mkdir()
        b.mkdir()
        self.assertIsNotNone(night.check("work", f"{a} {b}"))

    def test_check_quoted_path_with_space(self):
        f = self.tmp / "my notes.md"
        f.write_text("hello", encoding="utf-8")
        self.assertIsNone(night.check("summarize", f'"{f}"'))

    # ---------- 3. morning_date ----------

    def test_morning_date_after_noon_is_tomorrow(self):
        self.assertEqual(night.morning_date(datetime(2026, 12, 24, 23, 0)), date(2026, 12, 25))

    def test_morning_date_in_the_morning_is_today(self):
        self.assertEqual(night.morning_date(datetime(2026, 12, 25, 1, 0)), date(2026, 12, 25))

    # ---------- 4. add() and pending() ----------

    def test_add_writes_task_and_pending_returns_it(self):
        line = night.add("ask :: hi")
        self.assertEqual(line, "- [ ] ask :: hi")
        self.assertEqual(night.pending(), ["- [ ] ask :: hi"])
        self.assertIn("- [ ] ask :: hi", self.queue.read_text(encoding="utf-8"))

    def test_add_nonsense_raises(self):
        with self.assertRaises(ValueError):
            night.add("nonsense")

    # ---------- 5. mark() ----------

    def test_mark_changes_only_the_given_line(self):
        night.add("ask :: hi")
        night.add("ask :: bye")
        night.mark("- [ ] ask :: hi", "x", "done note")
        lines = self.queue.read_text(encoding="utf-8").splitlines()
        self.assertIn("- [x] ask :: hi  → done note", lines)
        self.assertIn("- [ ] ask :: bye", lines)

    # ---------- 6. auto_tasks ----------

    def _auto(self, asic):
        with mock.patch.object(night.aglow, "read_asic_today", return_value=asic):
            return night.auto_tasks(date(2026, 12, 24))

    def test_auto_tasks_with_asic_plan(self):
        lines = self._auto({"hours": "3", "do": "Ben Eater videos", "check": "M0 done"})
        self.assertEqual(len(lines), 1)
        self.assertIn("(auto ", lines[0])
        self.assertIn("Ben Eater videos", lines[0])

    def test_auto_tasks_rest_day(self):
        self.assertEqual(self._auto({"do": "Rest day", "hours": "0", "check": "-"}), [])

    def test_auto_tasks_no_plan(self):
        self.assertEqual(self._auto(None), [])

    def test_auto_tasks_disabled(self):
        with mock.patch.dict(night.NIGHT, {"auto_practice": False}):
            self.assertEqual(self._auto({"do": "Ben Eater videos", "hours": "3", "check": "M0 done"}), [])

    # ---------- 7. add_auto() ----------

    def test_add_auto_no_duplicate(self):
        day = date(2026, 12, 24)
        asic = {"hours": "3", "do": "Ben Eater videos", "check": "M0 done"}
        with mock.patch.object(night.aglow, "read_asic_today", return_value=asic):
            first = night.add_auto(day)
            second = night.add_auto(day)
        self.assertEqual(len(first), 1)
        self.assertEqual(second, [])
        text = self.queue.read_text(encoding="utf-8")
        self.assertEqual(text.count("(auto "), 1)


class AnswerAndReportTest(unittest.TestCase):
    def test_answer_keeps_first_reply(self):
        calls = []
        def chat(prompt, max_tokens, think):
            calls.append(think); return "result", "[m1]"
        self.assertEqual(night.answer("q", chat), ("result", "[m1]"))
        self.assertEqual(calls, [True])

    def test_empty_reply_retries_without_thinking(self):
        replies = iter([("", "[m1]"), ("second", "[m2]")])
        calls = []
        def chat(prompt, max_tokens, think):
            calls.append(think); return next(replies)
        text, meta = night.answer("q", chat)
        self.assertEqual(text, "second")
        self.assertEqual(calls, [True, False])
        self.assertIn("without thinking", meta)

    def test_two_empty_replies_raise(self):
        with self.assertRaises(RuntimeError):
            night.answer("q", lambda prompt, max_tokens, think: ("  ", "[m]"))

    def test_cut_off_self_check_keeps_draft(self):
        draft = "full draft " * 50
        with mock.patch.object(night, "answer", return_value=("corrected but cut " * 40, "[m2]")):
            text, meta = night.self_check("task", draft, "[m1]")
        self.assertTrue(text.startswith(draft))
        self.assertIn("cut off", text)

    def test_complete_self_check_replaces_draft(self):
        final = "corrected " * 50 + "\n## Self-check\n- fixed one number"
        with mock.patch.object(night, "answer", return_value=(final, "[m2]")):
            text, meta = night.self_check("task", "draft " * 50, "[m1]")
        self.assertEqual(text, final)

    def test_second_report_same_night_appends(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(night, "VAULT", Path(d)):
            line = "- [ ] ask :: first task"
            p = night.write_report(date(2026, 12, 25), [("done", line, "1 min", None, "")])
            p2 = night.write_report(date(2026, 12, 25), [("done", "- [ ] ask :: second task", "2 min", None, "")])
            self.assertEqual(p, p2)
            text = p.read_text()
            self.assertIn("first task", text)
            self.assertIn("second task", text)
            self.assertIn("# Later run", text)
            self.assertEqual(text.count("tags: [night]"), 1)


if __name__ == "__main__":
    unittest.main()
