"""Tests for the second reading of answers and given values."""
import subprocess
import tempfile
import unittest
from pathlib import Path

from pack import PACK

import machine

from aglow_plugin_convert import conv_second as cs

NOTE = r"""**Problem.** A rope of $L = 50\,\mathrm{m}$ with $\mu = 0.6$ and $(1+x)^a \approx 1 + ax$.

**Solution.**

$$
F = Mg + \frac{2}{3}\rho g R^3
$$

$$
\boxed{H = \frac{a}{b}}
$$

$$
l = \sqrt{2} \approx \boxed{7.169\,\mathrm{m}}
$$
"""


class SecondTest(unittest.TestCase):
    def test_the_same_in_another_way(self):
        for a, b in ((r"F = \frac{mg}{2}", r"F=\tfrac12 mg"), (r"7.169\,\mathrm{m}", r"l \approx 7.169\,m"), (r"\frac{v}{2}", "v/2"),
                     (r"H = \frac{\frac{4}{3}\pi G r^3}{g(r+h)}", r"H = \frac{4\pi G r^3}{3g(h+r)}"), (r"F_{min} = \ell", r"F_{\min} = l"),
                     (r"w = v\frac{\sin\alpha}{\cos\alpha} = v\tan\alpha", r"w = v\tan\alpha"), (r"\omega^2 < \frac gl", r"\omega^2<\frac{g}{l}"),
                     (r"\alpha = \arcsin\!\left(\frac{m}{(M+m)}\,\frac{\mu}{2}\right)", r"\alpha = \arcsin\frac{m}{(M+m)}\frac{\mu}{2}")):
            self.assertTrue(cs.same(a, b), (a, b))

    def test_differences(self):
        for a, b in ((r"v = 3\sqrt{gR}", r"v = 3\sqrt{gr}"), (r"H = \frac{a}{r+h}", r"H = \frac{a}{(r+h)^2}"), ("7.169", "7.196"),
                     (r"F = \frac23\rho g R^3", r"F = \frac23\pi\rho g R^3"), (r"r = -\frac{R}{9}", r"r = \frac{R}{9}"), (r"a < b", "a > b")):
            self.assertFalse(cs.same(a, b), (a, b))

    def test_what_is_asked(self):
        qs = cs.questions(NOTE, [{"id": "c4", "type": "formula", "quote": "$$\nF = Mg + \\frac{2}{3}\\rho g R^3\n$$"}, {"id": "c5", "type": "fact", "quote": "words"}])
        self.assertEqual([(q["left"], [o["why"] for o in q["ours"]]) for q in qs],
                         [("H", ["answer"]), ("", ["answer"]), ("L", ["given"]), (r"\mu", ["given"]), ("F", ["disputed"])])

    def test_the_reader_does_not_see_our_reading(self):
        with tempfile.TemporaryDirectory() as tmp:
            for i in range(3):
                subprocess.run([machine.tool("magick"), "-size", "300x400", "xc:white", f"{tmp}/p{i}.jpg"], check=True)
            seen, paid = [], []
            def ask(prompt, folder, tools):
                seen.append((prompt, sorted(p.name for p in Path(folder).iterdir()), tools))
                return {"text": "page 1: PR 3\npage 2: none\npage 3: PR 4\nq1: H = \\frac{a}{c}\nq2: `7.169 m`\nq3: L = 50 m\nq4: ?\nq5: $ x = 2 $", "error": None}
            qs = cs.questions(NOTE)
            notes = [{"key": 1, "pages": ["p0.jpg", "p1.jpg"], "questions": qs}, {"key": 2, "pages": ["p2.jpg"], "questions": [{"left": "x", "ours": [{"tex": "x = 2", "why": "answer"}]}]}]
            found, errors = cs.look(notes, tmp, ask=ask, take=lambda kind, n: paid.append((kind, n)) or True)
        self.assertEqual((errors, paid, seen[0][1:]), ([], [("claude_pages", 2)], (["sheet-1.jpg", "sheet-2.jpg"], ("Read",))))
        self.assertIn("q1 (page 1, 2): every formula whose left side is  H\n", seen[0][0])
        self.assertIn("q5 (page 3): every formula whose left side is  x", seen[0][0])
        for ours in (r"\frac{a}{b}", "7.169", "50", "0.6"):
            self.assertNotIn(ours, seen[0][0].split("Questions")[1].split("Rules")[0])
        self.assertEqual((found[1]["numbers"], found[2]["numbers"]), ([3], [4]))
        rows = cs.compare(qs, found[1]["readings"])
        self.assertEqual([(r["state"], r.get("second")) for r in rows], [("other", r"H = \frac{a}{c}"), ("same", None), ("same", None), ("unread", None)])

    def test_the_budget_is_kept(self):
        ask = lambda *a, **k: self.fail("no budget, no call")
        self.assertEqual(cs.look([{"key": 1, "pages": ["a.jpg"], "questions": [{"left": "x", "ours": []}]}], ".", ask=ask, take=lambda *a: False), ({}, []))


if __name__ == "__main__":
    unittest.main()
