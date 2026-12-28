"""Tests for the one PDF of a notebook."""
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from pack import PACK

import machine

from aglow_plugin_convert import conv_book

LAWS = "---\ntags: [a]\n---\n## Laws\n\n### Fact 2 – Newton's 2nd law\n\n$$\nF = ma\n$$\n[^c1]\n\n[^c1]: ✅ Morin, p. 71.\n\n> [!quote]- Original pages\n> ![[one.jpg]]\n"
ROD = ("**Problem.** Find $F$.\n\n![[rod.png]]\n*A rod*\n\n![[rod.png]]\n*The same rod*\n\n> [!tip] Idea 5 – Balance\n> Words with [[Laws#Fact 2 – Newton's 2nd law|Fact 2]].\n\n^idea-5\n\n"
       "**Solution.** By [[#^idea-5|Idea 5]], see [[Laws]] and [[Elsewhere]]:\n\n$$\nN = mg\n$$\n[^c1]\n\n$$\n\\boxed{F = \\mu mg}\n$$\n[^c1]\n\n"
       "> [!warning] Disputed\n> About: $F$\n> A sign does not fit.\n\n[^c1]: ✅ Step check: follows from the lines before it.\n\n"
       "> [!quote]- Original pages\n> ![[one.jpg]]\n> ![[two.jpg]]\n")
INDEX = "---\ntags: [overview]\n---\n**Theory:** [[Laws]]\n\n## Ideas\n\n- [[PR 1 – Rod#^idea-5|Idea 5]] – Balance\n\n## Problems\n\n| Problem | Facts |\n|:--|:--|\n| [[PR 1 – Rod]] | Idea 5 |\n"


class Assemble(unittest.TestCase):
    def test_all_in_one_text(self):
        md, book = conv_book.assemble([("Laws", LAWS), ("PR 1 – Rod", ROD)], conv_book.index_of(INDEX))
        self.assertIn("# Ideas, facts and methods\n\n## Ideas\n\n- [[#@idea-5|Idea 5]] – Balance\n\n# Laws\n", md)
        self.assertIn("[^n1-c1]: ✅ Morin", md)
        self.assertIn("[^n2-c1]: ✅ Step check", md)
        self.assertIn("Words with [[#@fact-2|Fact 2]].", md)
        self.assertIn("By [[#@idea-5|Idea 5]], see [[#@note-2|Laws]] and [[Elsewhere]]:", md)
        for gone in ("Original pages", "^idea-5\n", "tags:", "| Problem |"):
            self.assertNotIn(gone, md)
        self.assertEqual([(p["name"], p["n"], p["of"]) for p in book["photos"]], [("one.jpg", 1, "Laws, PR 1"), ("two.jpg", 2, "PR 1")])
        self.assertEqual(book["photos_of"], ["", r"photo \hyperlink{photo-1}{1}", r"photos \hyperlink{photo-1}{1}, \hyperlink{photo-2}{2}"])
        self.assertEqual(conv_book.numbers([1, 2, 3, 7]), r"photos \hyperlink{photo-1}{1}–\hyperlink{photo-3}{3}, \hyperlink{photo-7}{7}")

    def test_without_a_list(self):
        md, book = conv_book.assemble([("A & B", "text\n")])
        self.assertEqual((md, book), ("# A & B\n\ntext\n", {"index": False, "photos_of": [""], "photos": []}))
        self.assertEqual(conv_book.escape("a_b & 5 % {x} \\input"), r"a\_b \& 5 \% \{x\} input")


@unittest.skipUnless(all(map(machine.installed, ("xelatex", "pandoc", *["bwrap"] * (not machine.WINDOWS)))), "needs pandoc and xelatex")
class Real(unittest.TestCase):
    def test_the_pdf(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / "files").mkdir()
            for name, size in (("one.jpg", "300x500"), ("two.jpg", "300x500"), ("rod.png", "400x200")):
                subprocess.run([machine.tool("magick"), "-size", size, "xc:gray80", str(tmp / "files" / name)], check=True)
            r = conv_book.make("My book", [("Laws", LAWS), ("PR 1 – Rod", ROD)], tmp / "out", (tmp / "files",), INDEX, "3 facts checked")
            self.assertEqual((r["ok"], r["warnings"]), (True, []))
            text = subprocess.run([machine.tool("pdftotext"), "-layout", r["pdf"], "-"], capture_output=True, text=True, check=True, encoding="utf-8").stdout
            tex = Path(r["tex"]).read_text(encoding="utf-8")
        for words in ("My book", "3 facts checked", "Contents", "Ideas, facts and methods", "Sources of the checks", "Morin, p. 71", "Photo 1: Laws, PR 1"):
            self.assertIn(words, text)
        self.assertNotIn("Step check", text)                               # only a tick
        self.assertIn("F = ma\n\\tag*{\\notetick{1}}\n\\]", tex)           # the mark stands beside the formula
        self.assertIn("N = mg\n\\tag*{\\steptick{}}\n\\]\n\\[\n\\boxed", tex)  # no empty line between formulas
        self.assertIn("\\figurepair{", tex)
        for link in ("\\jump{idea-5}{Idea 5}", "\\jump{fact-2}{Fact 2}", "\\jump{note-2}{Laws}"):
            self.assertIn(link, tex)
        for spot in ("\\spot{idea-5}", "\\spot{fact-2}", "\\spot{note-2}"):
            self.assertEqual(tex.count(spot), 1, spot)


if __name__ == "__main__":
    unittest.main()
