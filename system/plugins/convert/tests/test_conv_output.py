"""Tests for conv_output.py: Qwen is a fake."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from pack import PACK

from aglow_plugin_convert import conv_common as cc
from aglow_plugin_convert import conv_output as o

NOTE = """---
tags: [x]
---
## Break-even

Break-even output is fixed costs divided by contribution: $Q = \\frac{FC}{c}$.[^c1]

A bakery with rent 6000 and contribution 3 needs 2000 loaves.

> [!question] Gap: Why does the cost line not start at zero?

[^c1]: ✅ ok 777.
"""


class OutputTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.vault = Path(tmp.name).resolve() / "vault"
        (self.vault / "03_Knowledge/Business").mkdir(parents=True)
        self.note = self.vault / "03_Knowledge/Business/Break even.md"
        self.note.write_text(NOTE, encoding="utf-8")
        for k, v in {"VAULT": self.vault, "STAGING": self.vault / "00_Inbox/converted"}.items():
            p = mock.patch.object(cc, k, v)
            p.start()
            self.addCleanup(p.stop)

    def chat(self, *lines):
        self.prompts = []

        def chat(prompt, **kw):
            self.prompts.append(prompt)
            return json.dumps({"lines": list(lines)}), ""
        return chat

    def test_cards_need_a_place_in_the_note(self):
        chat = self.chat({"q": "Break-even output?", "a": "$Q = \\frac{FC}{c}$", "from": "$Q = \\frac{FC}{c}$"},
                         {"q": "How many loaves?", "a": "2000", "from": "contribution 3 needs 2000 loaves"},
                         {"q": "Who found it?", "a": "Someone", "from": "found by someone else"},
                         {"q": "How many loaves then?", "a": "2500", "from": "contribution 3 needs 2000 loaves"})
        said = o.make("cards", "break even", chat)
        self.assertIn("2 lines in 03_Knowledge/Business/_study/Break even – cards.md", said)
        self.assertIn("2 more were thrown away", said)
        md = (self.note.parent / "_study/Break even – cards.md").read_text(encoding="utf-8")
        self.assertIn("Break-even output? :: $Q = \\frac{FC}{c}$\n", md)
        self.assertEqual((self.note.parent / "_study/Break even – cards.tsv").read_text(encoding="utf-8"),
                         "Break-even output?\t\\(Q = \\frac{FC}{c}\\)\nHow many loaves?\t2000\n")
        self.assertNotIn("777", self.prompts[0])                                 # marks are not the note
        self.assertEqual(self.note.read_text(encoding="utf-8"), NOTE)

    def test_practice_has_hints_his_gaps_and_no_answers(self):
        chat = self.chat({"level": "hard", "q": "Rent 9000, contribution 3?", "hint": "divide", "from": "fixed costs divided by contribution"},
                         {"level": "easy", "q": "What is contribution?", "hint": "price", "from": "divided by contribution"})
        o.make("practice", "Break even", chat, pdf=False)
        md = (self.note.parent / "_study/Break even – practice.md").read_text(encoding="utf-8")
        self.assertLess(md.index("What is contribution?"), md.index("Rent 9000"))
        self.assertIn("- [ ] Why does the cost line not start at zero?", md)

    def test_again_keeps_the_old_one_and_unclear_names_are_refused(self):
        chat = self.chat({"part": "Results", "text": "A bakery needs 2000 loaves.", "from": "contribution 3 needs 2000 loaves"})
        o.make("summary", "Break even", chat, pdf=False)
        o.make("summary", "Break even", chat, pdf=False)
        self.assertEqual(len(list((self.note.parent / "_study").glob("*summary*"))), 2)
        (self.note.parent / "Break even 2.md").write_text("x", encoding="utf-8")
        o.find("Break even")                                                     # the exact name wins
        for bad in ("break", "nothing"):
            with self.assertRaises(cc.Refused):
                o.find(bad)
        with self.assertRaises(cc.Refused):
            o.make("poem", "Break even", chat)


class CardTests(unittest.TestCase):
    def test_the_same_card_in_other_words_is_left_out(self):
        self.assertTrue(o.alike("What is the uncertainty of the ruler used to measure length?", "What is the uncertainty in length measurement?"))
        self.assertFalse(o.alike("What is the mass of the ball?", "Which angle was used?"))


if __name__ == "__main__":
    unittest.main()
