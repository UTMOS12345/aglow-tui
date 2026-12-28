"""Tests for conv_format.py: every repair and every check, and that good text is left alone."""

import random
import time
import unittest

from pack import PACK

from aglow_plugin_convert.conv_format import fix, inline_maths, lint

FM = "---\ntags: [x]\n---\n"
GOOD = FM + r"""
> [!info] Idea
>
> A capacitor holds $+q$ and $-q$.

## Field

Between the plates $E=\sigma/\varepsilon_0$, so for $2\pi r$ and $5\,\mathrm{m}$:

$$
\begin{aligned}
C &= \frac{q}{V} \\
  &= \varepsilon_0 A/d
\end{aligned}
$$

| Case | $\lvert x\rvert$ |
| -- | :--: |
| a -- b | $x \vert y$ |

1. first
   - nested, costs \$5

> [!example]- Worked
> $$
> F = 3
> $$
> done

```python
x = "$$ not maths -- "
#not a heading
```
"""


def errors(md, names=None):
    return [(i, m) for i, level, m in lint(md, names) if level == "error"]


def messages(md, names=None):
    return " | ".join(m for _, _, m in lint(md, names))


class FixTests(unittest.TestCase):
    def check(self, src, want):
        self.assertEqual(fix(src), want)
        self.assertEqual(fix(want), want, "not stable")

    def test_formula_block_stays_in_its_list_item(self):
        for before, after in {
                "1. First\n   $$x=2$$\n2. Second\n": "1. First\n   $$\n   x=2\n   $$\n2. Second\n",
                "- a\n    - b\n      $$\n      y=1\n      $$\n    - d\n": None,
                "- a\n  $$\ny=1\n$$\n": "- a\n  $$\n  y=1\n  $$\n",
                "> - q\n>   $$x=2$$\n": "> - q\n>   $$\n>   x=2\n>   $$\n",
                "$$\n\\begin{aligned}\n  a &= b\n\\end{aligned}\n$$\n": None,
                "$$x=2$$\n": "$$\nx=2\n$$\n"}.items():
            self.assertEqual(fix(before), after or before)
            self.assertEqual(fix(after or before), after or before)

    def test_good_note_only_loses_what_it_should(self):
        self.assertEqual(fix(GOOD), GOOD.replace("| a -- b |", "| a – b |"))
        self.assertEqual(errors(GOOD), [])

    def test_endings_and_trailing_spaces(self):
        self.check("a  \r\nb\r\n\r\n", "a\nb\n")
        self.check("```\nx  \n```", "```\nx  \n```\n")
        self.check("", "\n")

    def test_wrapper(self):
        self.check("```markdown\n## A\n\n```py\nx\n```\n\nend\n```\n", "## A\n\n```py\nx\n```\n\nend\n")
        self.check("```\n## A\n```", "## A\n")
        both = "```\ncode one\n```\n\ntext\n\n```\ncode two\n```\n"  # starts and ends with code, but is not wrapped
        self.check(both, both)

    def test_latex_delimiters(self):
        self.check(r"so \( x+1 \) and `\(code\)`", "so $x+1$ and `\\(code\\)`\n")
        self.check("a \\[ x = 1 \\] b", "a\n$$\nx = 1\n$$\nb\n".replace("\nx", "\n x"))
        self.check("\\[\nx \\\\[4pt]\ny\n\\]", "$$\nx \\\\[4pt]\ny\n$$\n")
        self.check("an open \\[ stays", "an open \\[ stays\n")

    def test_display_maths(self):
        self.check("$$x=1$$", "$$\nx=1\n$$\n")
        self.check("before $$x=1$$ after", "before\n$$\nx=1\n$$\nafter\n")
        self.check("> > a $$x$$", "> > a\n> > $$\n> > x\n> > $$\n")
        self.check("$$\n\na\n\nb\n$$", "$$\na\nb\n$$\n")
        self.check("> $$\n>\n> a\n> $$", "> $$\n> a\n> $$\n")
        self.check("$$ a \\\\\nb $$\ntext", "$$\n a \\\\\nb\n$$\ntext\n")

    def test_display_maths_in_table_and_list_becomes_inline(self):
        self.check("| a | $$x^2$$ |\n| - | - |", "| a | $x^2$ |\n| - | - |\n")
        self.check("- item $$ y $$", "- item $y$\n")

    def test_inline_maths_and_money(self):
        self.check("$ x = 1 $ and $ 2\\pi r $", "$x = 1$ and $2\\pi r$\n")
        for money in ("costs $5 and $10\n", "from $5 to $7, or 10$ and 20$ each\n", "\\$5 and $x$\n", "$1,000 now. $3k later\n",
                      "| Cost ($) | rate (%) | value ($) |\n"):
            self.check(money, money)
            self.assertEqual(errors(money), [], money)
        self.assertEqual(inline_maths("$5 and $x$")[0], [(7, 10)])

    def test_a_sign_takes_its_number_into_the_formula(self):
        for bad, good in ((r"Ruler ($\pm$1 mm)", r"Ruler ($\pm 1$ mm)"), (r"$\pm$0.2 s and $\approx$ 5 m, $x$", r"$\pm 0.2$ s and $\approx$ 5 m, $x$"),
                          (r"$x$ is $\pm 1$ mm", r"$x$ is $\pm 1$ mm"), (r"`$\pm$1`", r"`$\pm$1`"), ("it costs $5 and $10", "it costs $5 and $10")):
            self.assertEqual(fix(bad).strip(), good)

    def test_unclosed_maths_is_reported_not_rewritten(self):
        src = "## A\n\ntext $$x=1\n\nmore $ y $\n"
        self.assertEqual(fix(src), src)
        self.assertTrue(errors(src))

    def test_headings(self):
        self.check("# Title\ntext\n##Part\nmore\n# Second", "text\n\n## Part\n\nmore\n\n## Second\n")
        self.check("#physics #lens\n\n\n## A\n\n\n\nb", "#physics #lens\n\n## A\n\nb\n")
        self.check("> ## in a quote\n> b", "> ## in a quote\n> b\n")
        self.check("```\n# comment\n```", "```\n# comment\n```\n")

    def test_callout_lines(self):
        self.check("> [!info] T\nlost line\n$$\nx\n$$\n\nfree", "> [!info] T\n> lost line\n> $$\n> x\n> $$\n\nfree\n")
        self.check("> plain quote\nlazy", "> plain quote\nlazy\n")
        self.check("> [!info] T\n> a\n## H", "> [!info] T\n> a\n\n## H\n")

    def test_dashes_and_blank_lines(self):
        self.check("a -- b `c -- d` $x -- y$ --flag", "a – b `c -- d` $x -- y$ --flag\n")
        self.check("a\n\n\n\n\nb\n\n\nc", "a\n\nb\n\n\nc\n")
        self.check("```\na\n\n\n\nb\n```", "```\na\n\n\n\nb\n```\n")
        self.check("---\na: b -- c\n---\nx", "---\na: b -- c\n---\nx\n")

    def test_code_block_in_a_callout_that_just_ends(self):
        self.check("> [!tip] T\n> ```\n> x\n\n# Not code\ny", "> [!tip] T\n> ```\n> x\n\ny\n")

    def test_random_text_is_stable_and_loses_nothing(self):
        """Any mix of tricky pieces: a second pass changes nothing, and no letter disappears (H1 title aside)."""
        rng = random.Random(7)
        bits = ["$", "$$", "\\(", "\\)", "\\[", "\\]", "`", "```", "> ", "> [!info] T", "\n", "\n", "\n\n", "|", "##", "## ", "- ",
                " -- ", "abc", "x=1", "$5", "\\$", " ", "word", "\\\\", "---", "~~~", "#tag", "10$"]
        for _ in range(4000):
            src = "".join(rng.choice(bits) for _ in range(rng.randint(1, 25)))
            once = fix(src)
            self.assertEqual(fix(once), once, repr(src))
            letters = [c for c in src if c.isalnum()]
            self.assertEqual([c for c in once if c.isalnum()], letters, repr(src))
            lint(src, set())


class LintTests(unittest.TestCase):
    def test_maths_errors_with_line_numbers(self):
        self.assertEqual(errors("a\n$$\nx\n$$\n\n$$\ny")[0][0], 6)
        self.assertEqual(errors("a\nis $x + 1 here")[0][0], 2)
        self.assertIn("\\vert", messages("| $|x|$ | b |"))
        self.assertIn("\\vert", messages("> | $a \\| b$ |"))
        self.assertEqual(errors("| $x$ | $y$ |"), [])
        self.assertIn("aligned", messages("$$\na \\\\\nb\n$$"))
        self.assertIn("aligned", messages("$$a \\\\ b$$"))
        self.assertEqual(errors("$$\n\\begin{aligned}\na \\\\\nb\n\\end{aligned}\n$$"), [])
        self.assertIn("newcommand", messages("$$\n\\newcommand{\\x}{y}\n$$"))
        self.assertIn("newcommand", messages("$\\def\\x{y}$"))

    def test_code_is_ignored(self):
        self.assertEqual(errors("`$x` and `{{fig-1}}` and `[[No]]`\n\n```\n$ $$ [[No]]\n```", set()), [])
        self.assertIn("never closed", messages("```\nx"))

    def test_links(self):
        names = {"Real", "folder/Deep", "pic.png", "02 Note"}
        ok = "[[Real]] [[real|r]] [[Real#Part|p]] [[Deep]] [[folder/Deep.md]] ![[pic.png|300]] [[#Here]] [[^b]]\n| [[02 Note\\|n]] |"
        self.assertEqual(errors(ok, names), [])
        self.assertIn("Fake", messages("[[Fake|x]]", names))
        self.assertIn("gone.png", messages("![[gone.png]]", names))
        self.assertEqual(errors("[[Fake]]"), [])  # without names links are not checked

    def test_leftovers_and_warnings(self):
        self.assertTrue(errors("see {{fig-3}}"))
        text = messages("# H1\n\na<br>b\n\nx -- y\n\n> [!foo] T\n\nTODO later")
        for part in ("no frontmatter", "H1", "<br>", "dash", "[!foo]", "TODO"):
            self.assertIn(part, text)
        calm = messages(FM + "\nif a < b and c > d, use <file> or $a<b>c$\n\n> [!NOTE]- T\n\n- [[A]]\n")
        self.assertEqual(calm, "")

    def test_speed(self):
        for piece in (GOOD.split("---\n", 2)[2], "$ " * 40 + "\n", "`" * 3 + " $x$ | > \\( \\[ \n", "word " * 40 + "\n"):
            text = piece * (200_000 // len(piece))
            t0 = time.process_time()                    # not the clock: other programs may be busy
            lint(fix(text), {"a"})
            self.assertLess(time.process_time() - t0, 2, repr(piece[:20]))


if __name__ == "__main__":
    unittest.main()
