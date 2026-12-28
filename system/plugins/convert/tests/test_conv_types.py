"""Tests for conv_types.py: no model calls."""

import unittest

from pack import PACK

from aglow_plugin_convert import conv_types as t


class DetectTests(unittest.TestCase):
    def test_order_of_the_signs(self):
        no = lambda *a, **k: self.fail("Qwen was asked")
        self.assertEqual(t.detect("x", chat=no, given="essay"), "essay")
        self.assertEqual([t.detect("x", unit=u, chat=no) for u in ("PR 3", "Lab 2", "Lesson 4", "Mavzu 1", "Project 2")],
                         ["problems", "lab", "lesson", "lesson", "general"])
        self.assertEqual(t.detect("# Aim\nfind g\n## Procedure\nx\nData:\n1 2\n", chat=no), "lab")
        self.assertEqual(t.detect("Attendees:\nA, B\n\nAction items\n- x", chat=no), "meeting")
        self.assertEqual(t.detect("Loops\n```python\nfor i in range(10):\n    print(i)\n```\n", chat=no), "code")

    def test_qwen_decides_the_rest_and_never_fails_the_note(self):
        self.assertEqual(t.detect("The poem", chat=lambda p, **k: ('{"type": "Essay"}', "")), "essay")
        for bad in (lambda p, **k: ('{"type": "novel"}', ""), lambda p, **k: ("?", ""), lambda p, **k: 1 / 0):
            self.assertEqual(t.detect("text", chat=bad), "general")


class QuoteTests(unittest.TestCase):
    SOURCE = 'He says: "The boy went to the river and nevr came back" (p. 12). And «Shamol esdi, daraxtlar egildi» too.'

    def test_a_changed_quotation_is_put_back(self):
        note = "- “The boy went to the river and never came back” (p. 12)\n- “Shamol esdi, daraxtlar egildi”\n"
        md, warnings, what = t.check("essay", self.SOURCE, note)
        self.assertIn("“The boy went to the river and nevr came back”", md)
        self.assertIn("“Shamol esdi, daraxtlar egildi”", md)                     # other quotation marks are fine
        self.assertEqual((len(warnings), what), (1, "2 of 2 quotations as in the source"))

    def test_made_up_and_missing_quotations_are_reported(self):
        md, warnings, what = t.check("essay", self.SOURCE, "“Every man is an island in the sea of time”")
        self.assertEqual(what, "0 of 2 quotations as in the source")
        self.assertTrue(warnings[0].startswith("NOT IN YOUR SOURCE"))
        self.assertEqual(sum("missing" in w for w in warnings), 2)

    def test_poem_as_a_quote_block_is_not_missing(self):
        self.assertEqual(t.check("essay", '"first line of it / second line of it"', "> first line of it\n> second line of it\n")[1], [])


class CodeTests(unittest.TestCase):
    def test_changed_lines_and_mistakes(self):
        source = "```python\ndef area(r)\n    return 3.14 * r ** 2\n```\n"
        self.assertEqual(t.code_check(source, source)[0], [])
        gone, wrong = t.code_check(source, "```python\ndef area(radius):\n    return 3.14 * r ** 2\n```")
        self.assertEqual((gone, wrong), (["def area(r)"], []))
        self.assertIn("line 1", t.check("code", source, source)[1][0])
        self.assertEqual(t.code_check("", "```python\n>>> print 1\n```\n```sql\nselect\n```")[1], [])


class OtherTests(unittest.TestCase):
    def test_meeting_names_and_dates(self):
        source = "We met with Aziza Karimova on 12.01.2027.\nThen Bobur calls at 15:30."
        self.assertEqual(t.lost_people(source, "- [ ] call – Bobur – 15:30, Aziza Karimova"), ["12.01.2027"])
        self.assertIn("1 missing", t.check("meeting", source, "Aziza Karimova, Bobur, 15:30")[2])

    def test_lab_rows(self):
        rows = "| t | s |\n|---|---|\n| 1.0 | 2.50 |\n| 2.0 | 5.10 |\n"
        self.assertEqual(t.check("lab", rows, rows)[1], [])
        self.assertEqual(len(t.check("lab", rows, rows.replace("| 2.0 | 5.10 |\n", ""))[1]), 1)
        note, warnings, _ = t.check("lab", "\n# pendulum 14.11.2026 w/ Timur\n24 g", "## Setup\n\n24 g")
        self.assertEqual((note, warnings), ("*pendulum 14.11.2026 w/ Timur*\n\n## Setup\n\n24 g", []))
        self.assertEqual(t.check("lab", "pendulum 14.11.2026 w/ Timur", note)[0], note)
        self.assertIn("Timur", t.check("lab", "pendulum\nthe lengths were measured by Timur", "Pendulum")[1][0])

    def test_a_plain_lesson_has_nothing_to_say(self):
        self.assertEqual(t.check("lesson", "F = ma", "$F = ma$"), ("$F = ma$", [], ""))


if __name__ == "__main__":
    unittest.main()
