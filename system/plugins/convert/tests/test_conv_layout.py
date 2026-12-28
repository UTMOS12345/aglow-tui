"""Tests for the layout step: no AI."""
import unittest
import unittest.mock

from pack import PACK

from aglow_plugin_convert import conv_layout as cl

PROBLEM = r"""![[a-fig-1.png]]
*Block on an incline*

### Setup

What is the least force $F$?

## Idea 5: Force balance can sometimes be resolved vectorially without projecting anything onto axes.

Using **Idea 5** we get:

$$
N = mg\cos\alpha
$$

$f$ ← friction force

> [!question] Gap: Why is the force horizontal?

$$
F = \mu mg
$$

> [!quote]- Original pages
> ![[a-001.jpg]]
"""

TIDY = r"""**Problem.** What is the least force $F$?

![[a-fig-1.png]]
*Block on an incline*

> [!tip] Idea 5
> Force balance can sometimes be resolved vectorially without projecting anything onto axes.

**Solution.** Using **Idea 5** we get:

$$
N = mg\cos\alpha
$$

$f$ – friction force

$$
\boxed{F = \mu mg}
$$

> [!question] Gap
> Why is the force horizontal?

> [!quote]- Original pages
> ![[a-001.jpg]]
"""


class Problems(unittest.TestCase):
    def tidy(self, md, lesson=False):
        new, bad = cl.tidy(md, lesson)
        self.assertEqual(bad, [])
        self.assertEqual(cl.tidy(new, lesson), (new, []), "a second run changes nothing")
        return new

    def test_a_problem(self):
        self.assertEqual(self.tidy(PROBLEM), TIDY)

    def test_front_matter_stays(self):
        self.assertTrue(self.tidy("---\ntags: [a]\n---\n" + PROBLEM).startswith("---\ntags: [a]\n---\n**Problem.**"))

    def test_the_end_of_an_idea(self):
        got = self.tidy("Find $x$.\n\n## Idea 25\n\nThe surface is equi-potential.\n\nLet us consider two points:\n\n$$\nU = mgh\n$$\n\nDone.\n")
        self.assertIn("> [!tip] Idea 25\n> The surface is equi-potential.\n\n**Solution.** Let us consider two points:", got)
        got = self.tidy("Find $x$.\n\n## Idea 20: Taylor series\n\n$$\nf(x) = 1\n$$\n\nFor instance:\n\n$$\ng = 2\n$$\n\n## a)\n\ntext\n")
        self.assertIn("> [!tip] Idea 20 – Taylor series\n> $$\n> f(x) = 1\n> $$\n>\n> For instance:\n>\n> $$\n> g = 2\n> $$\n\n## a)", got)

    def test_a_box_that_names_itself_again(self):
        got = self.tidy("Find $x$.\n\n**Method 3** (differential calculus): Divide the object.\n")
        self.assertIn("> [!tip] Method 3 – differential calculus\n> Divide the object.", got)
        self.assertIn("> [!tip] Method 3 – differential calculus\n> Divide the object.",
                      self.tidy("Find $x$.\n\n> [!tip] Method 3\n> **Method 3** (differential calculus): Divide the object.\n"))

    def test_a_problem_without_its_question(self):
        got = self.tidy("![[a.png]]\n\n$$\nF = ma\n$$\n")
        self.assertIn("**Solution.**\n\n$$\n\\boxed{F = ma}\n$$\n\n> [!question] Gap\n> What is the question of this problem?", got)

    def test_what_is_not_an_answer(self):
        for tex in (r"F = \int x\,dx", r"V = 3 \quad [?]", r"a + b = c + d", r"\angle EBO = ?"):
            self.assertNotIn("boxed", self.tidy(f"Find $x$.\n\n$$\n{tex}\n$$\n"), tex)
        self.assertEqual(self.tidy("Find $x$.\n\n$$\n\\boxed{x = 1}\n$$\n\n$$\ny = 2\n$$\n").count("boxed"), 1)

    def test_footnotes_stay_with_their_formula(self):
        self.assertIn("\\boxed{F = ma}\n$$\n[^c1]", self.tidy("Find $F$.\n\n$$\nF = ma\n$$\n[^c1]\n\n[^c1]: ok\n"))

    def test_code_is_left_alone(self):
        code = "```\n## Idea 5: a.\n\nx ← $y$\n```"
        self.assertIn(code, self.tidy(f"Find $x$.\n\n{code}\n"))

    def test_nothing_gets_lost(self):
        self.assertEqual(cl.lost("a word $x$ ![[p.png]]", "a word $x$ ![[p.png]]"), [])
        self.assertEqual(cl.lost("a word $x$ ![[p.png]]", "a $x$"), ["lost: ![[p.png]]", "lost: word"])
        self.assertEqual(cl.lost("a $x$", "a $x$ $y$"), ["new: y"])
        with unittest.mock.patch.object(cl, "problem", lambda blocks: blocks[1:]):
            new, bad = cl.tidy("one\n\ntwo\n")
        self.assertEqual((new, bad), ("one\n\ntwo\n", ["lost: one"]))


class NoQuestion(unittest.TestCase):
    def test_words_that_lead_to_a_formula_are_no_question(self):
        md = "From the equilibrium condition:\n\n![[a.png]]\n*A square*\n\n$$\na = b\n$$\n"
        new, bad = cl.tidy(md)
        self.assertEqual(bad, [])
        self.assertEqual(new, "![[a.png]]\n*A square*\n\n**Solution.** From the equilibrium condition:\n\n$$\n\\boxed{a = b}\n$$\n\n" + cl.NO_QUESTION + "\n")
        self.assertEqual(cl.tidy(new), (new, []))


class Lessons(unittest.TestCase):
    def test_theory(self):
        md = "### Laws\n\n#### Fact 5: Newton's 3rd law\n\nA and B.\n\n$\\vec F$ ← net force.\n\n> [!tip] Idea 1: Balance\n> Do it.\n"
        new, bad = cl.tidy(md, lesson=True)
        self.assertEqual(bad, [])
        self.assertEqual(new, "## Laws\n\n### Fact 5 – Newton's 3rd law\n\nA and B.\n\n$\\vec F$ – net force.\n\n### Idea 1 – Balance\n\nDo it.\n")

    def test_arrows(self):
        for before, after in (("**Potential energy** →", "**Potential energy**:"), ("← the gravity force.", "(the gravity force)"),
                              ("$u_i$ → is the velocity", "$u_i$ is the velocity"), ("($f$ ← friction force)", "($f$ – friction force)"),
                              ("$2T = Mg$ ← ↔ Tension", "$2T = Mg$ – Tension"), ("vault → hub → phone", "vault → hub → phone"),
                              ("$A$ → $B$", "$A$ → $B$"), ("← As tension", "As tension")):
            self.assertEqual(cl.arrows(before), after)


class Links(unittest.TestCase):
    NOTES = [("Laws", "## Fact 2 – Law\n\nWords.\n"), ("PR 1", "> [!tip] Idea 5\n> Like Idea 5 and Fact 2.\n\nUse **Idea 5**, $Fact 2$, idea 7.\n\n## About Idea 5\n")]

    def test_links(self):
        got = dict(cl.link(self.NOTES))
        self.assertEqual(got["Laws"], self.NOTES[0][1])
        self.assertEqual(got["PR 1"], "> [!tip] Idea 5\n> Like Idea 5 and [[Laws#Fact 2 – Law|Fact 2]].\n\n^idea-5\n\n"
                                      "Use **[[#^idea-5|Idea 5]]**, $Fact 2$, idea 7.\n\n## About Idea 5\n")
        self.assertEqual(cl.link(list(got.items())), list(got.items()))

    def test_out_and_in_again(self):
        md = cl.link(self.NOTES)[1][1]
        plain, links = cl.unlink(md)
        self.assertIn("Use **Idea 5**, $Fact 2$", plain)
        self.assertEqual(cl.put_links(plain, links), md)

    def test_list_for_the_first_page(self):
        got = cl.short_texts("> [!tip] Idea 5 – Balance\n> Words.\n\n> [!tip] Idea 6\n> " + "word " * 30 + "\n\n## Fact 2\n\nIt is $a = b$.[^c1]\n")
        self.assertEqual((got["Idea 5"], got["Fact 2"]), ("Balance", "It is $a = b$."))
        self.assertTrue(got["Idea 6"].endswith("word …"))


class HeadingTests(unittest.TestCase):
    def test_the_question_under_its_own_heading_is_seen(self):
        md = "## The question\n\nA block slides down. Find its speed.\n\n**Drawing**\n\n## Drawing\n\n## Solution\n\n$$\nv^2 = 2gh\n$$\n"
        out = cl.tidy(md.replace("**Drawing**\n\n", ""))[0]
        self.assertTrue(out.startswith("**Problem.** A block slides down. Find its speed."), out)
        self.assertNotIn("Drawing", out)
        self.assertNotIn("Gap", out)


if __name__ == "__main__":
    unittest.main()
