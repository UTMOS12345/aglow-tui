"""Unit tests for ics.py — standard library unittest only.

Deadlines are built by hand; no config is loaded and no real files are touched.
"""

import re
import unittest
from datetime import date, datetime

import aglow
import ics

STAMP = datetime(2026, 12, 24, 12, 0, 0)


def dl(start, end=None, milestone="Milestone", tier="", approx=False):
    return aglow.Deadline(start, end or start, approx, milestone, tier)


def lines_of(text):
    return text.split("\r\n")


# ---------- 1. escape() ----------

class TestEscape(unittest.TestCase):

    def test_escapes_backslash(self):
        self.assertEqual(ics.escape(r"a\b"), r"a\\b")

    def test_escapes_semicolon(self):
        self.assertEqual(ics.escape("a;b"), r"a\;b")

    def test_escapes_comma(self):
        self.assertEqual(ics.escape("a,b"), r"a\,b")

    def test_escapes_newline(self):
        self.assertEqual(ics.escape("a\nb"), r"a\nb")

    def test_plain_text_unchanged(self):
        self.assertEqual(ics.escape("hello world"), "hello world")


# ---------- 2. fold() ----------

class TestFold(unittest.TestCase):

    def test_short_line_untouched(self):
        line = "SUMMARY:short"
        self.assertEqual(ics.fold(line), line)

    def test_line_of_exactly_75_untouched(self):
        line = "x" * 75
        self.assertEqual(ics.fold(line), line)

    def test_200_char_line_splits_and_rejoins(self):
        line = "x" * 200
        folded = ics.fold(line)
        parts = folded.split("\r\n")
        self.assertGreater(len(parts), 1)
        for part in parts:
            self.assertLessEqual(len(part), 75)
        rejoined = parts[0] + "".join(p[1:] for p in parts[1:])
        self.assertEqual(rejoined, line)

    def test_continuation_lines_start_with_space(self):
        folded = ics.fold("y" * 160)
        for part in folded.split("\r\n")[1:]:
            self.assertTrue(part.startswith(" "))

    def test_multibyte_characters_not_split(self):
        line = "⭐" * 100
        folded = ics.fold(line)
        for part in folded.split("\r\n"):
            self.assertLessEqual(len(part), 75)
            self.assertNotIn("\ufffd", part)  # no replacement chars


# ---------- 3. build_ics() ----------

class TestBuildIcs(unittest.TestCase):

    def test_crlf_line_endings(self):
        text = ics.build_ics([dl(date(2026, 12, 25))], STAMP)
        self.assertIn("\r\n", text)
        self.assertNotIn("\n\n", text)  # no bare LF-only breaks
        for line in lines_of(text):
            self.assertNotIn("\n", line)

    def test_header_lines(self):
        text = ics.build_ics([], STAMP)
        lines = lines_of(text)
        self.assertEqual(lines[0], "BEGIN:VCALENDAR")
        self.assertIn("VERSION:2.0", lines)
        self.assertIn("PRODID:-//Aglow//deadlines//EN", lines)
        self.assertIn("X-WR-CALNAME:Aglow deadlines", lines)
        self.assertEqual(lines[-1], "END:VCALENDAR")

    def test_one_vevent_per_deadline(self):
        deadlines = [dl(date(2026, 12, 25)), dl(date(2027, 1, 2)), dl(date(2027, 2, 3))]
        text = ics.build_ics(deadlines, STAMP)
        self.assertEqual(text.count("BEGIN:VEVENT"), 3)
        self.assertEqual(text.count("END:VEVENT"), 3)

    def test_one_day_deadline_dtend_is_start_plus_one(self):
        text = ics.build_ics([dl(date(2026, 12, 25))], STAMP)
        self.assertIn("DTSTART;VALUE=DATE:20261225", text)
        self.assertIn("DTEND;VALUE=DATE:20261226", text)

    def test_range_dec30_jan2_dtend_is_20270103(self):
        text = ics.build_ics([dl(date(2026, 12, 30), date(2027, 1, 2))], STAMP)
        self.assertIn("DTSTART;VALUE=DATE:20261230", text)
        self.assertIn("DTEND;VALUE=DATE:20270103", text)

    def test_dtstamp_format(self):
        text = ics.build_ics([dl(date(2026, 12, 25))], STAMP)
        self.assertIn("DTSTAMP:20261224T120000Z", text)

    def test_uid_stable_for_same_input(self):
        a = ics.build_ics([dl(date(2026, 12, 25), milestone="EA")], STAMP)
        b = ics.build_ics([dl(date(2026, 12, 25), milestone="EA")], STAMP)
        uid_a = re.search(r"UID:(\S+)", a).group(1)
        uid_b = re.search(r"UID:(\S+)", b).group(1)
        self.assertEqual(uid_a, uid_b)
        self.assertRegex(uid_a, r"^[0-9a-f]{16}@aglow$")

    def test_uid_differs_for_different_milestones(self):
        a = ics.build_ics([dl(date(2026, 12, 25), milestone="EA")], STAMP)
        b = ics.build_ics([dl(date(2026, 12, 25), milestone="Other")], STAMP)
        self.assertNotEqual(re.search(r"UID:(\S+)", a).group(1),
                            re.search(r"UID:(\S+)", b).group(1))

    def test_summary_is_escaped(self):
        text = ics.build_ics([dl(date(2026, 12, 25), milestone="a, b; c")], STAMP)
        self.assertIn("SUMMARY:a\\, b\\; c", text)

    def test_starred_milestone_gets_valarm(self):
        text = ics.build_ics([dl(date(2026, 12, 25), milestone="⭐ EA deadline")], STAMP)
        self.assertIn("BEGIN:VALARM", text)
        self.assertIn("ACTION:DISPLAY", text)
        self.assertIn("DESCRIPTION:⭐ EA deadline", text)
        self.assertIn("TRIGGER:-P3D", text)
        self.assertIn("END:VALARM", text)

    def test_unstarred_milestone_gets_no_valarm(self):
        text = ics.build_ics([dl(date(2026, 12, 25), milestone="plain deadline")], STAMP)
        self.assertNotIn("VALARM", text)

    def test_valarm_description_is_escaped(self):
        text = ics.build_ics([dl(date(2026, 12, 25), milestone="⭐ a,b")], STAMP)
        self.assertIn("DESCRIPTION:⭐ a\\,b", text)

    def test_all_lines_within_75_characters(self):
        long_ms = "⭐ " + "long milestone text " * 10
        text = ics.build_ics([dl(date(2026, 12, 25), milestone=long_ms)], STAMP)
        for line in lines_of(text):
            self.assertLessEqual(len(line), 75)


if __name__ == "__main__":
    unittest.main()