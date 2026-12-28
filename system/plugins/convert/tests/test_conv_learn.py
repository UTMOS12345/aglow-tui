"""Tests for conv_learn.py."""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from pack import PACK

from aglow_plugin_convert import conv_common as cc
from aglow_plugin_convert import conv_learn as l


class LearnTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        for k, v in {"VAULT": root / "vault", "STATE": root / "state"}.items():
            p = mock.patch.object(cc, k, v)
            p.start()
            self.addCleanup(p.stop)

    def test_small_replacements_only(self):
        old = "The force $\\mu_o N$ holds the rod.\n\nA long sentence about nothing at all here.\n\nv = 12 m/s\n"
        new = "The force $\\mu_0 N$ holds the bar.\n\nSomething completely different was typed instead now.\n\nv = 13 m/s\n"
        self.assertEqual(l.compare(old, new), [("o", "0"), ("rod", "bar")])
        self.assertEqual(l.compare("text[^c1]\n\n[^c1]: ✅ x", "text"), [])               # marks are not his words

    def test_twice_makes_one_suggestion_and_only_a_tick_makes_a_rule(self):
        self.assertEqual(l.learn("PR 1", "the rod is long", "the bar is long"), [])
        self.assertFalse(l.path().exists())
        self.assertEqual(l.learn("PR 2", "one rod here", "one bar here"), ["bar"])
        self.assertEqual(l.learn("PR 3", "one rod here", "one bar here"), [])
        text = l.path().read_text(encoding="utf-8")
        self.assertEqual(text.count("write “bar”, not “rod”"), 1)
        self.assertEqual((l.rules(), l.prompt()), ([], ""))
        l.path().write_text(text.replace("- [ ]", "- [x]").replace("## Rules\n", "## Rules\n- Use SI units\n"), encoding="utf-8")
        self.assertEqual(l.rules(), ["Use SI units", "write “bar”, not “rod”"])
        self.assertIn("- Use SI units\n", l.prompt())

    def test_a_deleted_suggestion_stays_deleted_and_his_text_stays(self):
        self.assertTrue(l.sent_back("PR 1", "keep my order"))
        l.path().write_text(l.path().read_text(encoding="utf-8").replace("- [ ] keep my order", "") + "\n## My own part\nhello\n", encoding="utf-8")
        self.assertFalse(l.sent_back("PR 2", "Keep my order"))
        self.assertTrue(l.sent_back("PR 2", "shorter titles"))
        text = l.path().read_text(encoding="utf-8")
        self.assertTrue(text.endswith("## My own part\nhello\n"))
        self.assertLess(text.index("shorter titles"), text.index("## My own part"))


if __name__ == "__main__":
    unittest.main()
