"""Unit tests for aglow.py — standard library unittest only.

All tests use a temporary vault directory; load_config() is never called.
"""

import os
import re
import tempfile
import threading
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

import aglow

TODAY = date(2026, 12, 24)


class TempVaultMixin:
    """Provides a fresh temp vault and a fake cfg pointing at it."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.vault = Path(self._tmp.name)
        self.cfg = {"paths": {"vault": self.vault}}

    def tearDown(self):
        self._tmp.cleanup()


# ---------- 1. plain() ----------

class TestPlain(unittest.TestCase):

    def test_strips_bold(self):
        self.assertEqual(aglow.plain("**important**"), "important")

    def test_strips_italic(self):
        self.assertEqual(aglow.plain("some *italic* words"), "some italic words")

    def test_strips_link_keeps_text(self):
        self.assertEqual(aglow.plain("[Google](https://google.com)"), "Google")

    def test_unescaped_pipe_becomes_plain_pipe(self):
        self.assertEqual(aglow.plain("a \\| b"), "a | b")

    def test_strips_surrounding_whitespace(self):
        self.assertEqual(aglow.plain("  **hi**  "), "hi")

    def test_combined_markdown(self):
        self.assertEqual(
            aglow.plain("**bold** and *it* and [txt](http://x.y)"),
            "bold and it and txt")

    def test_plain_text_unchanged(self):
        self.assertEqual(aglow.plain("no markdown here"), "no markdown here")


class TestPhysicsToday(TempVaultMixin, unittest.TestCase):

    PLAN = """---
start: 2026-12-28
---
#### Week 1 · 28 Dec – 3 Jan · Light as rays

| Day | Task |
|---|---|
| **Mon** | Read ch. 26 |
| **Sat morning** | **Set:** 3 problems |
| **Sat afternoon** | **Contest #1.** *Get: a CD* |
| **Done when** | you can derive Snell's law |

#### Week 2 · 4 Jan – 10 Jan · Light as waves

| Day | Task |
|---|---|
| **Mon** | Read ch. 29 |
| **Done when** | gratings |
"""

    def plan(self, text):
        path = self.vault / "plan.md"
        path.write_text(text, encoding="utf-8")
        self.cfg["paths"]["physics_plan"] = path

    def test_weekday(self):
        self.plan(self.PLAN)
        self.assertEqual(aglow.read_physics_today(self.cfg, date(2026, 12, 28)),
                         {"week": 1, "topic": "Light as rays", "do": "Read ch. 26",
                          "check": "you can derive Snell's law"})

    def test_saturday_has_both_parts(self):
        self.plan(self.PLAN)
        self.assertEqual(aglow.read_physics_today(self.cfg, date(2027, 1, 2))["do"],
                         "morning: Set: 3 problems · afternoon: Contest #1. Get: a CD")

    def test_moving_start_shifts_the_weeks(self):
        self.plan(self.PLAN.replace("2026-12-28", "2027-01-04"))
        self.assertEqual(aglow.read_physics_today(self.cfg, date(2027, 1, 4))["week"], 1)

    def test_outside_the_plan(self):
        self.assertIsNone(aglow.read_physics_today(self.cfg, date(2026, 12, 28)))  # not configured
        self.plan(self.PLAN)
        self.assertIsNone(aglow.read_physics_today(self.cfg, date(2026, 12, 27)))
        self.assertIsNone(aglow.read_physics_today(self.cfg, date(2027, 1, 11)))


# ---------- 2. shorten() ----------

class TestShorten(unittest.TestCase):

    def test_shorter_than_limit_unchanged(self):
        self.assertEqual(aglow.shorten("hello", 10), "hello")

    def test_exactly_at_limit_unchanged(self):
        self.assertEqual(aglow.shorten("hello", 5), "hello")

    def test_longer_gets_ellipsis_and_length_n(self):
        out = aglow.shorten("abcdefghij", 5)
        self.assertEqual(len(out), 5)
        self.assertTrue(out.endswith("…"))

    def test_longer_keeps_prefix(self):
        out = aglow.shorten("abcdefghij", 5)
        self.assertTrue(out.startswith("abcd"))

    def test_trailing_spaces_rstripped_before_ellipsis(self):
        out = aglow.shorten("abcd    xyz", 5)
        self.assertEqual(out, "abcd…")

    def test_empty_string(self):
        self.assertEqual(aglow.shorten("", 5), "")


# ---------- 3. infer_year() ----------

class TestInferYear(unittest.TestCase):

    def test_jan_5_goes_to_next_year(self):
        self.assertEqual(aglow.infer_year(1, 5, TODAY), date(2027, 1, 5))

    def test_dec_20_stays_this_year(self):
        self.assertEqual(aglow.infer_year(12, 20, TODAY), date(2026, 12, 20))
    def test_feb_29_skips_non_leap_years(self):
        # 2026 and 2027 are not leap years; only 2028-02-29 is valid.
        # BUG: infer_year returns None instead of 2028-02-29 because the
        # strict `<` comparison never replaces the first valid candidate
        # (2028-02-29, farthest away) once best is set.
        self.assertEqual(aglow.infer_year(2, 29, TODAY), date(2028, 2, 29))

    def test_feb_29_from_leap_year_today(self):
        today = date(2028, 1, 1)
        self.assertEqual(aglow.infer_year(2, 29, today), date(2028, 2, 29))

    def test_same_day_as_today(self):
        self.assertEqual(aglow.infer_year(12, 24, TODAY), TODAY)


# ---------- 4. parse_day_range() ----------

class TestParseDayRange(unittest.TestCase):

    def test_dec_26_27_same_month(self):
        self.assertEqual(aglow.parse_day_range("Dec 26–27", TODAY),
                         (date(2026, 12, 26), date(2026, 12, 27)))

    def test_jan_11_15_crosses_new_year(self):
        self.assertEqual(aglow.parse_day_range("Jan 11–15", TODAY),
                         (date(2027, 1, 11), date(2027, 1, 15)))

    def test_single_day_with_weekday_prefix(self):
        self.assertEqual(aglow.parse_day_range("Wed Dec 23", TODAY),
                         (date(2026, 12, 23), date(2026, 12, 23)))

    def test_dec_30_to_jan_2_crosses_year(self):
        self.assertEqual(aglow.parse_day_range("Dec 30 – Jan 2", TODAY),
                         (date(2026, 12, 30), date(2027, 1, 2)))

    def test_explicit_year_used(self):
        self.assertEqual(aglow.parse_day_range("Dec 7–12, 2026", TODAY),
                         (date(2026, 12, 7), date(2026, 12, 12)))

    def test_early_feb_2027_is_none(self):
        self.assertIsNone(aglow.parse_day_range("Early Feb 2027", TODAY))

    def test_no_date_is_none(self):
        self.assertIsNone(aglow.parse_day_range("no date here", TODAY))

    def test_markdown_bold_stripped(self):
        self.assertEqual(aglow.parse_day_range("**Jan 5**", TODAY),
                         (date(2027, 1, 5), date(2027, 1, 5)))

    def test_hyphen_dash(self):
        self.assertEqual(aglow.parse_day_range("Dec 26-27", TODAY),
                         (date(2026, 12, 26), date(2026, 12, 27)))

    def test_em_dash(self):
        self.assertEqual(aglow.parse_day_range("Dec 26—27", TODAY),
                         (date(2026, 12, 26), date(2026, 12, 27)))
    def test_invalid_date_returns_none(self):
        # BUG: "Feb 30" does not exist. infer_year returns None (no valid
        # year in {2025, 2026, 2027}), and parse_day_range then crashes with
        # AttributeError on `start.year` instead of returning None.
        self.assertIsNone(aglow.parse_day_range("Feb 30", TODAY))


# ---------- 5. table_rows() ----------

class TestTableRows(unittest.TestCase):

    def test_yields_cell_lists(self):
        lines = ["| a | b |", "| c | d |"]
        self.assertEqual(list(aglow.table_rows(lines)),
                         [["a", "b"], ["c", "d"]])

    def test_skips_separator_row(self):
        lines = ["| a | b |", "|---|---|", "| c | d |"]
        self.assertEqual(list(aglow.table_rows(lines)),
                         [["a", "b"], ["c", "d"]])

    def test_skips_non_table_lines(self):
        lines = ["some text", "| x | y |", "more text"]
        self.assertEqual(list(aglow.table_rows(lines)), [["x", "y"]])

    def test_cells_are_stripped(self):
        lines = ["|  a  |  b  |"]
        self.assertEqual(list(aglow.table_rows(lines)), [["a", "b"]])

    def test_alignment_separator_with_colons_skipped(self):
        lines = ["| a |", "|:---:|", "| b |"]
        self.assertEqual(list(aglow.table_rows(lines)), [["a"], ["b"]])


# ---------- 6. replace_block() ----------

class TestReplaceBlock(unittest.TestCase):

    def test_replaces_only_between_markers(self):
        text = ("before\n<!-- name:start -->\nold\n<!-- name:end -->\nafter\n")
        out = aglow.replace_block(text, "name", "NEW")
        self.assertEqual(out, "before\n<!-- name:start -->\nNEW\n<!-- name:end -->\nafter\n")

    def test_leaves_other_blocks_untouched(self):
        text = ("<!-- a:start -->\nkeep\n<!-- a:end -->\n"
                "<!-- b:start -->\nold\n<!-- b:end -->\n")
        out = aglow.replace_block(text, "b", "new")
        self.assertIn("<!-- a:start -->\nkeep\n<!-- a:end -->", out)
        self.assertIn("<!-- b:start -->\nnew\n<!-- b:end -->", out)
        self.assertNotIn("old", out)

    def test_multiline_body(self):
        text = "<!-- x:start -->\nold\n<!-- x:end -->"
        out = aglow.replace_block(text, "x", "line1\nline2")
        self.assertEqual(out, "<!-- x:start -->\nline1\nline2\n<!-- x:end -->")

    def test_missing_block_returns_text_unchanged(self):
        text = "nothing here"
        self.assertEqual(aglow.replace_block(text, "name", "body"), text)

    def test_replaces_only_first_occurrence(self):
        text = ("<!-- n:start -->\n1\n<!-- n:end -->\n"
                "<!-- n:start -->\n2\n<!-- n:end -->")
        out = aglow.replace_block(text, "n", "X")
        self.assertEqual(out.count("X"), 1)
        self.assertIn("2", out)


# ---------- 7. capture() ----------

class TestCapture(TempVaultMixin, unittest.TestCase):

    def test_creates_inbox_file_with_frontmatter(self):
        path = aglow.capture(self.cfg, "buy milk", TODAY)
        self.assertEqual(path, self.vault / "00_Inbox" / "2026-12-24.md")
        text = path.read_text(encoding="utf-8")
        self.assertTrue(text.startswith("---"))
        self.assertIn("tags: [inbox]", text)
        self.assertIn("# Inbox 2026-12-24", text)

    def test_appends_todo_line_with_timestamp(self):
        path = aglow.capture(self.cfg, "buy milk", TODAY)
        lines = path.read_text(encoding="utf-8").splitlines()
        todo_lines = [l for l in lines if l.startswith("- [ ]")]
        self.assertEqual(len(todo_lines), 1)
        self.assertRegex(todo_lines[0], r"^- \[ \] \d{2}:\d{2} buy milk$")

    def test_two_calls_give_two_lines(self):
        path = aglow.capture(self.cfg, "first", TODAY)
        aglow.capture(self.cfg, "second", TODAY)
        text = path.read_text(encoding="utf-8")
        self.assertEqual(text.count("- [ ]"), 2)
        self.assertIn("first", text)
        self.assertIn("second", text)

    def test_different_days_go_to_different_files(self):
        p1 = aglow.capture(self.cfg, "note one", date(2026, 12, 24))
        p2 = aglow.capture(self.cfg, "note two", date(2026, 12, 25))
        self.assertNotEqual(p1, p2)
        self.assertIn("note one", p1.read_text(encoding="utf-8"))
        self.assertNotIn("note one", p2.read_text(encoding="utf-8"))


# ---------- 8. inbox_count() ----------

class TestInboxCount(TempVaultMixin, unittest.TestCase):

    def test_counts_only_unchecked(self):
        inbox = self.vault / "00_Inbox"
        inbox.mkdir(parents=True)
        (inbox / "2026-12-24.md").write_text(
            "- [ ] one\n- [x] done\n- [ ] two\n", encoding="utf-8")
        self.assertEqual(aglow.inbox_count(self.cfg), 2)

    def test_empty_inbox_is_zero(self):
        (self.vault / "00_Inbox").mkdir(parents=True)
        self.assertEqual(aglow.inbox_count(self.cfg), 0)

    def test_counts_across_multiple_files(self):
        inbox = self.vault / "00_Inbox"
        inbox.mkdir(parents=True)
        (inbox / "a.md").write_text("- [ ] a1\n- [ ] a2\n", encoding="utf-8")
        (inbox / "b.md").write_text("- [x] b1\n", encoding="utf-8")
        self.assertEqual(aglow.inbox_count(self.cfg), 2)


# ---------- write_safe() ----------

class TestWriteSafe(unittest.TestCase):

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.note = self.dir / "note.md"

    def files(self):
        return sorted(p.name for p in self.dir.iterdir())

    def test_new_and_existing_file(self):
        aglow.write_safe(self.note, "bir\n")
        aglow.write_safe(self.note, "o‘zbek ✅\n")
        self.assertEqual(self.note.read_text(encoding="utf-8"), "o‘zbek ✅\n")
        self.assertEqual(self.files(), ["note.md"])

    def test_crash_while_writing_keeps_the_old_note(self):
        self.note.write_text("old text\n", encoding="utf-8")
        with mock.patch.object(aglow.os, "fsync", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                aglow.write_safe(self.note, "new text\n")
        self.assertEqual(self.note.read_text(encoding="utf-8"), "old text\n")
        self.assertEqual(self.files(), ["note.md"])       # no temp file left behind

    def test_a_note_that_could_not_be_read_is_never_overwritten(self):
        """A sync program has the note for a moment. `read(...) or ""` plus one line would be the end of the note."""
        self.note.write_text("his text\n", encoding="utf-8")
        with mock.patch.object(aglow.machine, "read", side_effect=PermissionError):
            text = (aglow.read(self.note) or "") + "one line\n"
        with self.assertRaisesRegex(PermissionError, "note.md could not be read"):
            aglow.write_safe(self.note, text)
        self.assertEqual((self.note.read_text(encoding="utf-8"), self.files()), ("his text\n", ["note.md"]))
        aglow.write_safe(self.note, aglow.read(self.note) + "one line\n")                  # now it can be read
        self.assertEqual(self.note.read_text(encoding="utf-8"), "his text\none line\n")
        self.assertIsNone(aglow.read(self.dir / "nothing.md"))
        aglow.write_safe(self.dir / "nothing.md", "new\n")                                 # not there is not locked

    def test_permissions_and_links_are_kept(self):
        self.note.write_text("old\n", encoding="utf-8")
        self.note.chmod(0o640)
        link = self.dir / "link.md"
        link.symlink_to(self.note)
        aglow.write_safe(link, "new\n")
        self.assertTrue(link.is_symlink())
        self.assertEqual(self.note.read_text(encoding="utf-8"), "new\n")
        if os.name != "nt":                      # Windows knows only "read-only"
            self.assertEqual(self.note.stat().st_mode & 0o777, 0o640)

    @unittest.skipIf(getattr(os, "geteuid", lambda: 1)() == 0, "root may write everything")
    def test_read_only_note_is_refused(self):
        self.note.write_text("locked\n", encoding="utf-8")
        self.note.chmod(0o444)
        with self.assertRaises(PermissionError):
            aglow.write_safe(self.note, "new\n")
        self.assertEqual(self.note.read_text(encoding="utf-8"), "locked\n")

    def test_writers_at_the_same_time_never_mix(self):
        texts = [c * 200_000 for c in "abcd"]
        errors = []

        def write(text):
            try:
                for _ in range(5):
                    aglow.write_safe(self.note, text)
            except Exception as e:
                errors.append(e)
        threads = [threading.Thread(target=write, args=(t,)) for t in texts]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])
        self.assertIn(self.note.read_text(encoding="utf-8"), texts)
        self.assertEqual(self.files(), ["note.md"])


# ---------- 9. append_log() ----------

class TestAppendLog(TempVaultMixin, unittest.TestCase):

    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(aglow, "build_brief", return_value=["brief"])
        self.addCleanup(patcher.stop)
        patcher.start()

    def test_creates_note_with_log_line(self):
        aglow.append_log(self.cfg, TODAY, "did a thing")
        path = self.vault / "01_Daily" / "2026-12-24.md"
        text = path.read_text(encoding="utf-8")
        self.assertIn("## Log\n- did a thing", text)

    def test_empty_placeholder_removed(self):
        aglow.append_log(self.cfg, TODAY, "logged")
        text = (self.vault / "01_Daily" / "2026-12-24.md").read_text(encoding="utf-8")
        log_section = text.split("## Log\n", 1)[1].split("\n## ", 1)[0]
        self.assertNotIn("\n-\n", "\n" + log_section + "\n")
        self.assertEqual([l for l in log_section.splitlines() if l.strip() == "-"], [])

    def test_second_call_adds_second_line(self):
        aglow.append_log(self.cfg, TODAY, "first")
        aglow.append_log(self.cfg, TODAY, "second")
        text = (self.vault / "01_Daily" / "2026-12-24.md").read_text(encoding="utf-8")
        self.assertIn("- first", text)
        self.assertIn("- second", text)
        self.assertEqual(text.count("- first"), 1)
        self.assertEqual(text.count("- second"), 1)

    def test_crash_keeps_the_daily_note(self):
        aglow.append_log(self.cfg, TODAY, "first")
        path = self.vault / "01_Daily" / "2026-12-24.md"
        before = path.read_text(encoding="utf-8")
        with mock.patch.object(aglow.os, "fsync", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                aglow.append_log(self.cfg, TODAY, "second")
        self.assertEqual(path.read_text(encoding="utf-8"), before)

    def test_reflection_section_kept(self):
        aglow.append_log(self.cfg, TODAY, "note")
        text = (self.vault / "01_Daily" / "2026-12-24.md").read_text(encoding="utf-8")
        self.assertIn("## Reflection", text)
        self.assertIn("- Went well:", text)
        self.assertIn("- Change tomorrow:", text)
        # Reflection must come after the log line
        self.assertLess(text.index("- note"), text.index("## Reflection"))

    def test_brief_block_filled(self):
        aglow.append_log(self.cfg, TODAY, "x")
        text = (self.vault / "01_Daily" / "2026-12-24.md").read_text(encoding="utf-8")
        self.assertIn("<!-- aglow:brief:start -->\nbrief\n<!-- aglow:brief:end -->", text)

    def test_focus_block_untouched(self):
        aglow.append_log(self.cfg, TODAY, "x")
        text = (self.vault / "01_Daily" / "2026-12-24.md").read_text(encoding="utf-8")
        self.assertIn("<!-- claude:focus:start -->\n<!-- claude:focus:end -->", text)


if __name__ == "__main__":
    unittest.main()


class TestFocusAndWeek(TempVaultMixin, unittest.TestCase):
    """Added by Claude for read_focus / log_lines / week_stats."""

    def note(self, d, log="-", refl_ok=""):
        path = self.vault / "01_Daily" / f"{d.isoformat()}.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(aglow.DAILY_TEMPLATE.format(iso=d.isoformat())
                        .replace("## Log\n-\n", f"## Log\n{log}\n")
                        .replace("- Went well:", f"- Went well:{refl_ok}"), encoding="utf-8")

    def test_focus_empty_and_filled(self):
        self.note(TODAY)
        self.assertEqual(aglow.read_focus(self.cfg, TODAY), [])
        p = self.vault / "01_Daily" / f"{TODAY.isoformat()}.md"
        p.write_text(aglow.replace_block(p.read_text(encoding="utf-8"), "claude:focus", "1. Main\n2. HDLBits"), encoding="utf-8")
        self.assertEqual(aglow.read_focus(self.cfg, TODAY), ["1. Main", "2. HDLBits"])

    def test_log_lines_skip_placeholder(self):
        self.assertEqual(aglow.log_lines(aglow.DAILY_TEMPLATE.format(iso="x")), [])
        self.assertEqual(aglow.log_lines("## Log\n- [x] 09:00 Main: a\n- note\n\n## Reflection\n- b"),
                         ["[x] 09:00 Main: a", "note"])

    def test_week_stats_a_block_ticked_twice_counts_once(self):
        self.note(TODAY, log="- [x] 15:12 Main: a\n- [x] 15:15 Main: a\n<!-- aglow:log:start -->\n- [x] 18:00–19:00 **CS** (1h)\n<!-- aglow:log:end -->")
        conf = {"schedule": [], "days": {TODAY.isoformat(): [{"start": "13:20", "end": "14:50", "label": "Main"}]}}
        day = aglow.week_stats(self.cfg, date(2026, 12, 21), conf)[3]
        self.assertEqual((day["blocks"], day["main_h"], day["logs"]), (["Main"], 1.5, 3))

    def test_holiday_table_with_two_projects(self):
        self.cfg["paths"]["holiday_roadmap"] = self.vault / "plan.md"
        (self.vault / "plan.md").write_text(
            "## Day by day: Robot + Website (2026-12-27)\n\n| Date | Robot (~1 h) | Website (~1 h) |\n|---|---|---|\n"
            "| **Dec 28** | G1: range - and budget | One page |\n| **Jan 1** | - | Apply |\n| **Jan 12** | Off | Off |\n"
            "| **Jan 15-17** | - | - (Main only) |\n", encoding="utf-8")
        do = lambda *d: (aglow.read_holiday_today(self.cfg, date(*d)) or {}).get("do")
        self.assertEqual(do(2026, 12, 28), "Robot: G1: range - and budget · Website: One page")
        self.assertEqual([do(2027, 1, d) for d in (1, 12, 16)], ["Website: Apply", "Off", None])

    def test_week_stats_blocks_and_reflection(self):
        monday = date(2026, 12, 21)
        self.note(monday, log="- [x] 09:00 Main: nandgame\n- [x] 13:00 Skills: phone", refl_ok=" focused")
        self.note(monday + aglow.timedelta(days=1))  # empty template: not reflected
        with mock.patch.object(aglow, "block_hours", return_value={"Main": 3.0}):
            days = aglow.week_stats(self.cfg, monday)
        self.assertEqual(days[0]["blocks"], ["Main", "Skills"])
        self.assertEqual(days[0]["main_h"], 3.0)
        self.assertTrue(days[0]["reflected"])
        self.assertFalse(days[1]["reflected"])
        self.assertFalse(days[2]["note"])
