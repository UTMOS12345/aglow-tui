import os
import json
import random
import shutil
import sqlite3
import tempfile
import sys
import unittest
from pathlib import Path
from unittest import mock

from pack import PACK

import machine

from aglow_plugin_convert import conv_check as cc_
from aglow_plugin_convert import conv_common as cc

NOTE = """---
tags: [physics]
---
## Pendulum

For small angles the period is

$$
T = 2\\pi\\sqrt{\\frac{L}{g}}
$$

where $L$ is the length. It takes $2.01\\,\\mathrm{s}$ for one metre.\x20\x20
Next line with a [^1] footnote ^block-1

> [!example] Stone
> It falls $20\\,\\mathrm{m}$.
>
> $$
> v = 19.8
> $$
>
> So the speed is $19.8\\,\\mathrm{m/s}$.
Glued line of the callout.

| a | b |
|---|---|
| radius | $6.37\\times10^{6}$ |

- one item with $k=1$
- second item
## Next
```python
x = 5  # speed 5 m/s
```
Last words.

[^1]: his own footnote
"""


def claim(cid, quote, status="ok", method="book", source="Morin, p. 101", note="n", **kw):
    return {"id": cid, "quote": quote, "claim": quote, "type": "fact", "status": status, "method": method,
            "source": source, "note": note, "search": "", "context": quote, "importance": 1, **kw}


def setUpModule():
    """Slow, and it needs LaTeX, image tools and a sandbox of its own: not inside a worker's sandbox.
    /night-review runs it on the merged code."""
    if os.environ.get("AGLOW_SANDBOX"):
        raise unittest.SkipTest("runs outside the worker sandbox")


class PlainText(unittest.TestCase):
    def test_no_sign_disappears(self):
        """A card or a draft in the terminal must not say something else than the note."""
        for tex, want in ((r"\mu \leq 3", "μ ≤ 3"), (r"a \neq \frac{1}{2}", "a ≠ (1)/(2)"), (r"P(A \mid B) \approx 0.5", "P(A | B) ≈ 0.5"),
                          (r"O(n \log n)", "O(n log n)"), (r"30^\circ \pm 1^{\circ}", "30° ± 1°"), (r"1 + \cdots + n \to \infty", "1 + … + n → ∞"),
                          (r"2 \times 3 \cdot x", "2 × 3 · x"), (r"d\sin\theta = m\lambda", "dsinθ = mλ"), (r"\mystery x", "x")):
            self.assertEqual(cc_.plain(tex), want)


class ScanTest(unittest.TestCase):
    def kinds(self, md):
        return [ln.kind for ln in cc_.scan(md)[0]]

    def test_kinds(self):
        lines, unclosed = cc_.scan(NOTE)
        self.assertFalse(unclosed)
        by = {ln.text: ln.kind for ln in lines}
        self.assertEqual(by["tags: [physics]"], "front")
        self.assertEqual(by["T = 2\\pi\\sqrt{\\frac{L}{g}}"], "math")
        self.assertEqual(by["> v = 19.8"], "math")
        self.assertEqual(by["> [!example] Stone"], "title")
        self.assertEqual(by["| radius | $6.37\\times10^{6}$ |"], "table")
        self.assertEqual(by["x = 5  # speed 5 m/s"], "code")
        self.assertEqual(by["## Next"], "heading")
        self.assertEqual(by["Last words."], "text")
        self.assertEqual(by["[^1]: his own footnote"], "def")

    def test_glued_line_belongs_to_the_callout(self):
        lines, _ = cc_.scan(NOTE)
        glued = next(ln for ln in lines if ln.text.startswith("Glued"))
        self.assertGreater(glued.group, 0)

    def test_unclosed_block(self):
        self.assertTrue(cc_.scan("text\n```\ncode")[1])
        self.assertTrue(cc_.scan("text\n$$\nx")[1])
        self.assertFalse(cc_.scan("> ```\n> code\n\ntext")[1])

    def test_wikilink_alias_is_not_a_table(self):
        self.assertEqual(self.kinds("see [[a|b]] here"), ["text"])

    def test_readable_leaves_out_gaps_code_and_frontmatter(self):
        md = NOTE + "\n> [!question] Gap: why?\n> is it 42?\n"
        text = "\n".join(t for _, t in cc_.readable(md))
        for word in ("tags:", "x = 5", "Gap", "42"):
            self.assertNotIn(word, text)
        self.assertIn("2.01", text)

    def test_long_note_is_split(self):
        md = "\n\n".join(f"## S{i}\n\n" + "Some words here. " * 60 for i in range(20))
        parts = cc_.readable(md)
        self.assertGreater(len(parts), 3)
        self.assertTrue(all(len(t) <= cc_.SECTION_CHARS + 200 for _, t in parts))


class MarkTest(unittest.TestCase):
    def test_only_insertions(self):
        claims = [claim("c1", "T = 2\\pi\\sqrt{\\frac{L}{g}}"),
                  claim("c2", "It takes $2.01\\,\\mathrm{s}$ for one metre."),
                  claim("c3", "v = 19.8", "disputed", "maths", "Maths check (number)", "Calculated again: 19.6."),
                  claim("c4", "the speed is $19.8\\,\\mathrm{m/s}$", "ok", "maths", "Maths check (number)", "number: 19.8"),
                  claim("c5", "one item with $k=1$", "disputed", "web", "https://nist.gov/x", "It says k = 2."),
                  claim("c6", "Last words.", "ok", "web", "https://en.wikipedia.org/wiki/Pendulum_(mechanics)"),
                  claim("c7", "Next line", "unverified", "none", "", "")]
        marked, skipped = cc_.mark(NOTE, claims)
        self.assertEqual(skipped, [])
        self.assertEqual(cc_.strip_marks(marked), NOTE)
        it = iter(marked)                                   # the note is a subsequence of the result
        self.assertTrue(all(ch in it for ch in NOTE))
        self.assertNotIn("c7", marked)
        rows = marked.split("\n")
        self.assertIn("where $L$ is the length. It takes $2.01\\,\\mathrm{s}$ for one metre.[^c2]  ", rows)
        i = rows.index("[^c1]")                             # the formula's mark: right below its closing $$
        self.assertEqual((rows[i - 1], rows[i + 1]), ("$$", ""))
        self.assertIn("> So the speed is $19.8\\,\\mathrm{m/s}$.[^c4]", rows)
        self.assertIn("[^c1]: ✅ Morin, p. 101.", rows)
        self.assertIn("[^c6]: ✅ [en.wikipedia.org](<https://en.wikipedia.org/wiki/Pendulum_(mechanics)>).", rows)

    def test_nothing_goes_into_blocks(self):
        quotes = ["T = 2\\pi", "2.01", "falls $20", "v = 19.8", "19.8\\,", "Glued", "radius", "$k=1$", "second",
                  "speed 5 m/s", "Last words", "tags", "Pendulum", "his own"]
        for status in ("ok", "disputed"):
            claims = [claim(f"c{n}", q, status) for n, q in enumerate(quotes, 1)]
            marked, _ = cc_.mark(NOTE, claims)
            self.assertEqual(cc_.strip_marks(marked), NOTE)
            for ln in cc_.scan(marked)[0]:
                if ln.kind in ("math", "code", "front", "heading", "title") and "Disputed" not in ln.text:
                    self.assertNotRegex(ln.text, r"\[\^c\d+\]")
            before = [ln.text for ln in cc_.scan(NOTE)[0] if ln.kind in ("math", "code", "front")]
            after = [ln.text for ln in cc_.scan(marked)[0] if ln.kind in ("math", "code", "front")]
            self.assertEqual(before, after)

    def test_table_marks_stay_in_the_cell_with_the_value(self):
        md = "| Material | $\\kappa$ |\n| --- | --- |\n| Paper | 3.7 |\n| Water (20 °C) | 80 |\n| [[a\\|b]] | 5 | x |\n\nNext text."
        claims = [claim("c1", "| Paper | 3.7 |", type="number", results=[3.7]),
                  claim("c2", "| Water (20 °C) | 80 |", type="number", results=[80]),
                  claim("c3", "5", type="number", results=[5])]
        marked, skipped = cc_.mark(md, claims)
        rows = marked.split("\n")
        self.assertEqual(rows[2:5], ["| Paper | 3.7[^c1] |", "| Water (20 °C) | 80[^c2] |", "| [[a\\|b]] | 5[^c3] | x |"])
        self.assertIn("Next text.", rows)
        self.assertEqual(skipped, [])
        self.assertEqual(cc_.strip_marks(marked), md)

    def test_a_mark_does_not_cover_unconfirmed_words(self):
        md = "If it stays connected, $V$ is fixed and the charge grows by $\\kappa$. Else **$q$ is fixed** now.  \nNext."
        one = [claim("c1", "$V$ is fixed"), claim("c2", "the charge grows by $\\kappa$", "unverified"),
               claim("c3", "$q$ is fixed")]
        marked, _ = cc_.mark(md, one)
        self.assertIn("$V$ is fixed[^c1] and the charge grows by $\\kappa$. Else **$q$ is fixed**[^c3] now.  \n", marked)
        self.assertEqual(cc_.strip_marks(marked), md)
        one[1]["status"] = "ok"                             # everything is confirmed: the end of the line
        self.assertIn(" now.[^c1][^c2][^c3]  \n", cc_.mark(md, one)[0])
        for quote, there in (("the charge grows", "grows[^c1] by"), ("the charge grows by $\\ka", "$\\kappa$.[^c1] Else"),
                             ("stays conn", "connected,[^c1] $V$")):
            marked, _ = cc_.mark(md, [claim("c1", quote), claim("c2", "Else", "unverified")])
            self.assertIn(there, marked)

    def test_formula_marks_go_under_the_formula(self):
        cases = {
            "A:\n\n$$\nE = 1\n$$\n\nwith density\n\n$$\nu = 2\n$$\n": "A:\n\n$$\nE = 1\n$$\n[^c1]\n\nwith density",
            "$$\nE = 1\n$$\nwhere E is": "$$\nE = 1\n$$\n[^c1]\n \nwhere E is",
            "$$E = 1$$\n \nx": "$$E = 1$$\n[^c1]\n \n \nx",
            "> [!note] N\n> $$\n> E = 1\n> $$\n> text": "> $$\n> [^c1]\n>  \n> text",
            "> $$E = 1$$\n>  \n> x": "> $$E = 1$$\n> [^c1]\n>  \n>  \n> x",
            "> $$E = 1$$\n\nx": "> $$E = 1$$\n> [^c1]\n\nx",
            "- item\n  $$\n  E = 1\n  $$\n- item": "  $$\n  [^c1]\n   \n- item",
            "$$\nE = 1\n$$\n$$\nu = 2\n$$": "$$\nE = 1\n$$\n[^c1]\n \n$$\nu = 2\n$$",
            "$$E = 1$$": "$$E = 1$$\n[^c1]\n\n[^c1]: ",
        }
        for md, part in cases.items():
            marked, skipped = cc_.mark(md, [claim("c1", "E = 1")])
            self.assertIn(part, marked)
            self.assertEqual(skipped, [])
            self.assertEqual(cc_.strip_marks(marked), md, repr(md))
            both, _ = cc_.mark(md, [claim("c1", "E = 1"), claim("c2", "E = 1", "disputed"), claim("c3", "E = 1")])
            self.assertIn("[^c1][^c3]", both)
            self.assertEqual(cc_.strip_marks(both), md, repr(md))

    def test_strip_restores_random_notes(self):
        rng = random.Random(1)
        pieces = ["text $x=1$ here", "", " ", "$$", "$$a=2$$", "> quote", ">", ">  ", "> $$", "> [!note] T", "- item 3",
                  "| a | 4 |", "|---|---|", "## H", "```", "word ^id", "end  ", "[^1]: own", "  $$", "costs $5"]
        done = 0
        for _ in range(4000):
            md = "\n".join(rng.choice(pieces) for _ in range(rng.randint(1, 12)))
            quotes = [q for q in ("x=1", "a=2", "quote", "item 3", "| 4", "word", "end", "costs", "T") if q in md]
            claims = [claim(f"c{n}", q, rng.choice(["ok", "disputed", "unverified"]), results=[4]) for n, q in enumerate(quotes, 1)]
            marked, _ = cc_.mark(md, claims)
            done += marked != md
            self.assertEqual(cc_.strip_marks(marked), md, repr(md))
        self.assertGreater(done, 500)

    def test_disputed_box_after_the_whole_callout(self):
        marked, _ = cc_.mark(NOTE, [claim("c1", "It falls $20", "disputed")])
        rows = marked.split("\n")
        i = rows.index("> [!warning] Disputed")
        self.assertEqual(rows[i - 2:i], ["Glued line of the callout.", ""])
        self.assertEqual(rows[i + 3], "")

    def test_box_before_a_line_without_gap(self):
        md = "- item one\n- item two\n## Next\ntext"
        marked, _ = cc_.mark(md, [claim("c1", "item two", "disputed")])
        rows = marked.split("\n")
        self.assertEqual(rows[rows.index("## Next") - 1].strip(), "")
        self.assertEqual(cc_.strip_marks(marked), md)

    def test_claim_in_a_heading_is_only_reported(self):
        md = "## E = 1\n\nOther."
        self.assertEqual(cc_.mark(md, [claim("c1", "E = 1")]), (md, ["c1"]))

    def test_endings_and_empty(self):
        for md in ("One claim.", "One claim.\n", "One claim.\n\n\n", "> One claim.", "- One claim. ^id"):
            for status in ("ok", "disputed"):
                marked, _ = cc_.mark(md, [claim("c1", "One claim.", status)])
                self.assertNotEqual(marked, md)
                self.assertEqual(cc_.strip_marks(marked), md, repr(md))
        self.assertEqual(cc_.mark("x", []), ("x", []))

    def test_unclosed_code_gets_no_marks(self):
        md = "One claim.\n\n```\ncode"
        self.assertEqual(cc_.mark(md, [claim("c1", "One claim.")]), (md, ["c1"]))

    def test_untrusted_text_stays_on_its_line(self):
        evil = "bad\n\n# Big\n[[06_Private/x]] <script> `rm` $x"
        marked, _ = cc_.mark("One claim.", [claim("c1", "One claim.", "disputed", "web", "https://a.org", evil)])
        self.assertEqual(marked.count("\n"), 4)
        self.assertNotIn("[[", marked)
        self.assertNotIn("<script>", marked)
        self.assertEqual(cc_.strip_marks(marked), "One claim.")


class LatexTest(unittest.TestCase):
    def pretty(self, tex):
        return [s["pretty"].replace(" ", "") for s in cc_.sides(tex)]

    def test_simple(self):
        self.assertEqual(self.pretty(r"$E=\frac{\sigma}{2\varepsilon_0}$"), ["((sigma)/(2*epsilon_0))"])
        self.assertEqual(self.pretty(r"$U = mgh$"), ["m*g*h"])
        self.assertEqual(self.pretty(r"$K=\tfrac12 mv^2$"), ["((1)/(2))*m*(v)**(2)"])

    def test_unclear_is_not_guessed(self):
        for tex in (r"$a = h/mv$", r"$F=\frac{dp}{dt}$", r"$y = \sin a b$", r"$F = \vec{q} v$", r"$x = 3^\circ$",
                    r"$\int x dx$", r"$x = a^10$"):
            self.assertEqual(cc_.sides(tex), [], tex)

    def test_numbers(self):
        def values(t):
            return [v for v, _ in cc_.numbers_in(t)]
        self.assertAlmostEqual(values(r"$1.602\times10^{-19}\,\mathrm{C}$")[0] / 1.602e-19, 1)
        self.assertAlmostEqual(values("1.602 × 10⁻¹⁹ C")[0] / 1.602e-19, 1)
        self.assertEqual(values("299 792 458 m/s"), [299792458])
        self.assertEqual(cc_.numbers_in("9.81")[0], (9.81, 0.01))


class ExtractTest(unittest.TestCase):
    def run_with(self, md, items):
        return cc_.extract_claims(md, chat=lambda p, **k: ("```json\n" + (items if isinstance(items, str)
                                                                         else json.dumps(items)) + "\n```", "meta"))

    def test_quote_must_be_in_the_note(self):
        got = self.run_with(NOTE, [
            {"quote": "one item  with $k=1$", "claim": "k is $k=1$", "type": "number"},
            {"quote": "one item with $k=2$", "claim": "k = 2", "type": "number"},
            {"quote": "x = 5", "claim": "x is 5", "type": "number"},
            {"quote": "tags", "claim": "tags", "type": "fact"},
            {"quote": "Glued line of the callout.", "claim": "Glued", "type": "odd"}])
        self.assertEqual([(c["id"], c["quote"], c["type"]) for c in got],
                         [("c1", "Glued line of the callout.", "fact"), ("c2", "one item with $k=1$", "number")])

    def test_latex_with_single_backslashes(self):
        raw = r'[{"quote": "T = 2\pi\sqrt{\frac{L}{g}}", "claim": "Period: $T = 2\pi\sqrt{\frac{L}{g}}$", "type": "formula"}]'
        got = self.run_with(NOTE, raw)
        self.assertEqual(got[0]["quote"], "T = 2\\pi\\sqrt{\\frac{L}{g}}")
        self.assertIn("\\frac{L}{g}", got[0]["claim"])

    def test_silent_correction_is_undone(self):
        md = "The period is $T = 2\\pi\\sqrt{\\frac{g}{L}}$ and takes 3.5 s."
        got = self.run_with(md, [{"quote": "$T = 2\\pi\\sqrt{\\frac{g}{L}}$", "type": "formula",
                                  "claim": "The period is $T = 2\\pi\\sqrt{\\frac{L}{g}}$", "asks": "period of a pendulum"},
                                 {"quote": "takes 3.5 s", "claim": "It takes 2.0 s for a swing", "type": "number"}])
        self.assertIn("\\frac{g}{L}", got[0]["claim"])
        self.assertNotIn("\\frac{L}{g}", got[0]["claim"])
        self.assertIn("3.5", got[1]["claim"])

    def test_cap_and_order(self):
        md = "\n\n".join(f"Fact number {i} is true." for i in range(40))
        items = [{"quote": f"Fact number {i} is true.", "claim": f"Fact number {i} is true.", "type": "fact",
                  "importance": 1 if i > 30 else 3} for i in range(40)]
        got = self.run_with(md, items)
        self.assertLessEqual(len(got), cc_.MAX_CLAIMS)
        self.assertEqual([c["span"][0] for c in got], sorted(c["span"][0] for c in got))
        self.assertIn("Fact number 1 is true.", [c["quote"] for c in got])

    def test_question_gap_is_skipped(self):
        md = "Fine.\n\n> [!question] Gap: is it 42 N?\n"
        self.assertEqual(self.run_with(md, [{"quote": "is it 42 N", "claim": "It is 42 N", "type": "number"}]), [])

    def test_dead_server(self):
        def dead(*a, **k):
            raise OSError("no server")
        self.assertEqual(cc_.extract_claims(NOTE, chat=dead), [])


GOOD = """from sympy import *
from given import C, report
claimed = {claimed}
t = symbols("t", positive=True)
computed = {computed}
report(claimed, computed, "number")
"""


class VetTest(unittest.TestCase):
    def test_good(self):
        problem, facts = cc_.vet(GOOD.format(claimed="2.02", computed="solve(Eq(C.g*t**2/2, 20), t)[0]"), [20])
        self.assertIsNone(problem)
        self.assertEqual(facts["memory"], [])

    def test_refused(self):
        bad = {
            "only a print": 'print("RESULT ok fine")',
            "nothing computed": GOOD.format(claimed="2.02", computed="2.02"),
            "uses the claim": GOOD.format(claimed="2.02", computed="claimed*1"),
            "files": GOOD.format(claimed="2.02", computed='float(open("/etc/passwd").read())*1'),
            "import": "import os\n" + GOOD.format(claimed="2.02", computed="1.01*2"),
            "dunder": GOOD.format(claimed="2.02", computed="().__class__*2"),
            "syntax": "claimed = (",
            "two claims": GOOD.format(claimed="2.02", computed="1.01*2") + "claimed = 3\n",
        }
        for name, code in bad.items():
            self.assertTrue(cc_.vet(code)[0], name)

    def test_real_derivation(self):
        head = "from sympy import *\nfrom given import C, report\nT, w, g, L = symbols('T w g L')\nclaimed = 2*pi*sqrt(g/L)\n"
        for body, good in (("computed = 2*pi/solve(Eq(w**2, g/L), w)[0]", True),
                           ("w0 = solve(w**2 - g/L, w)[0]\nx = 2*pi/w0\ncomputed = simplify(x)", True),
                           ("w0 = solve(w**2 - g/L, w)[0]\ncomputed = 2*pi*sqrt(L/g)", False),
                           ("computed = solve(Eq(T, 2*pi*sqrt(L/g)), T)[0]", False)):
            problem, facts = cc_.vet(head + body + "\nreport(claimed, computed, 'derivation')")
            self.assertIsNone(problem)
            self.assertEqual(facts["derived"], good, body)

    def test_a_chain_of_steps_is_a_derivation(self):
        head = "from sympy import *\nfrom given import C, report\nq, A, d, eps0, C1, T, L, g = symbols('q A d eps0 C1 T L g')\nclaimed = eps0*d/A\n"
        end = "\nreport(claimed, computed, 'derivation')"
        steps = "s = q/A\nE = s/eps0\nV = E*d\n"
        for body, good in ((steps + "computed = solve(Eq(C1, q/V), C1)[0]", True), (steps + "computed = q/V", True),
                           (steps + "computed = eps0*A/d", False),                         # the steps are not used
                           ("w = sqrt(g/L)\nT0 = 2*pi/w\ncomputed = solve(Eq(T, T0), T)[0]", False),
                           ("a = A\nb = a\nc = b\ncomputed = eps0*c/d", False)):         # new names are no steps
            self.assertEqual(cc_.vet(head + body + end)[1]["derived"], good, body)

    def test_tidy_script(self):
        code = "claimed = 1/a\nx = solve(a - 1/b, b)[0]\nreport(claimed, 1/x, 'derivation')"
        self.assertTrue(cc_.tidy_script(code).endswith("computed = 1 / x\nreport(claimed, computed, 'derivation')"))
        for same in ("claimed = 2\nreport(claimed, claimed*1, 'number')", "report(claimed, computed)", "x = (", "", "f(a, b)"):
            self.assertEqual(cc_.tidy_script(same), same)

    def test_number_from_memory(self):
        _, facts = cc_.vet(GOOD.format(claimed="2.02", computed="8.854*3"), [20])
        self.assertEqual(facts["memory"], [8.854])


@unittest.skipUnless((machine.WINDOWS or shutil.which("bwrap")) and cc.VENV_PY.exists(), "needs a sandbox and the venv")
class SandboxTest(unittest.TestCase):
    def test_a_forgotten_symbol_is_declared(self):
        head = "from sympy import *\nfrom given import C, report\nA, d = symbols('A d', positive=True)\n"
        r = cc_.run_script(head + "claimed = eps0*A/d\ncomputed = solve(x*d - eps0*A, x)[0]\nreport(claimed, computed, 'derivation')")
        self.assertEqual(r["out"].get("verdict"), "ok", r["stderr"][-300:])
        r = cc_.run_script(head + "claimed = lamda*A\ncomputed = [k*A for k in (sigma, 2)][0]\nprint(computed, pi)")
        self.assertEqual(r["stdout"].split(), ["A*sigma", "pi"], r["stderr"][-300:])

    def test_no_home_files(self):
        root = Path(__file__).resolve().parents[4]
        secret = root / "README.md"
        self.assertTrue(secret.exists())
        r = cc_.run_script(f"print(len(open({str(secret)!r}).read()))")
        self.assertNotEqual(r["code"], 0)
        self.assertIn("PermissionError" if machine.WINDOWS else "FileNotFoundError", r["stderr"])
        if machine.WINDOWS:                                                     # there the folder is seen, but not what is in it
            self.assertIn("PermissionError", cc_.run_script(f"import os\nos.listdir({str(Path.home())!r})")["stderr"])
            return
        seen = "import os\nprint(sorted(os.listdir({0!r})) if os.path.isdir({0!r}) else [])"      # the system's Python: there is no home at all
        way = {p for d in (root, Path(sys.executable).resolve()) if d.is_relative_to(Path.home()) for p in d.relative_to(Path.home()).parts[:1]}
        self.assertLessEqual(set(eval(cc_.run_script(seen.format(str(Path.home())))["stdout"])), way | {".local"})      # only the way to the interpreter
        self.assertEqual(eval(cc_.run_script(seen.format(str(root)))["stdout"]), [".venv"])

    def test_no_network(self):
        import socket
        with socket.create_server(("127.0.0.1", 0)) as server:                  # reachable from here …
            port = server.getsockname()[1]
            socket.create_connection(("127.0.0.1", port), timeout=2).close()
            r = cc_.run_script("import socket\nsocket.create_connection(('127.0.0.1', %d), timeout=2)" % port)
        self.assertNotEqual(r["code"], 0)                                       # … but not from the sandbox
        self.assertIn("Error" if machine.WINDOWS else "refused", r["stderr"])
        r = cc_.run_script("import socket\nsocket.create_connection(('1.1.1.1', 53), timeout=2)")
        self.assertIn("Error" if machine.WINDOWS else "unreachable", r["stderr"])

    def test_limits(self):
        self.assertIn("MemoryError", cc_.run_script("x = bytearray(4 * 10**9)")["stderr"])
        self.assertEqual(cc_.run_script("import time\ntime.sleep(20)", timeout=1)["stderr"], "timeout")
        self.assertLessEqual(len(cc_.run_script("while True: print('x' * 1000)")["stdout"]), 20_000)
        self.assertNotEqual(cc_.run_script(f"open({'C:/Windows/Temp/x' if machine.WINDOWS else '/usr/lib/x'!r}, 'w')")["code"], 0)

    def check(self, claimed, computed, quote, what="number", setup="", **more):
        code = GOOD.format(claimed=claimed, computed=computed).replace('"number"', f'"{what}"') \
            .replace("claimed =", setup + "\nclaimed =", 1)
        eqs = cc_.equations(quote)
        given = {"numbers": cc_.numbers_in(quote), "sides": [r["python"] for e in eqs for r in e["right"]],
                 "turned": [[e["left"]["python"], [r["python"] for r in e["right"]]] for e in eqs
                            if e["left"] and e["left"]["kind"] == "formula"], **more}
        return cc_.run_script(code, given)["out"]

    def test_numbers(self):
        fall = "solve(Eq(C.g*t**2/2, 20), t)[0]"
        self.assertEqual(self.check("2.02", fall, "2.02 s")["verdict"], "ok")
        self.assertEqual(self.check("2.4", fall, "2.4 s")["verdict"], "wrong")
        self.assertEqual(self.check("8.85e-12", "C.eps0", r"8.85\times10^{-12}", "constant")["verdict"], "ok")
        self.assertEqual(self.check("8.95e-12", "C.eps0", r"8.95\times10^{-12}", "constant")["verdict"], "wrong")

    def test_formulas_and_copy(self):
        setup = 'L, g, w = symbols("L g w", positive=True)'
        right = "2*pi/solve(Eq(w**2, g/L), w)[0]"
        wrong_note = r"$T = 2\pi\sqrt{\frac{g}{L}}$"
        r = self.check("2*pi*sqrt(g/L)", right, wrong_note, "derivation", setup)
        self.assertEqual((r["verdict"], r["copy"]), ("wrong", "same"))
        r = self.check("2*pi*sqrt(L/g)", right, wrong_note, "derivation", setup)    # silently corrected copy
        self.assertEqual((r["verdict"], r["copy"]), ("ok", "different"))


    def test_lists(self):
        q = "$C = 177$ pF, $q = 2.12$ nC"
        r = self.check("[177e-12, 2.12e-9]", "[C.eps0*0.02/0.001, C.eps0*0.02/0.001*12]", q)
        self.assertEqual((r["verdict"], r["claimed_values"]), ("ok", [177e-12, 2.12e-9]))
        r = self.check("[177e-12, 3.12e-9]", "[C.eps0*0.02/0.001, C.eps0*0.02/0.001*12]", q, other=["1.771e-10", "2.125e-9"])
        self.assertEqual((r["verdict"], len(r["values"]), r["agrees"]), ("wrong", 1, True))
        setup, chain = 'C1, V, q = symbols("C1 V q", positive=True)', r"$U = \frac{1}{2}C_1V^2 = \frac{q^2}{2C_1}$"
        self.assertEqual(self.check("C1*V**2/2", "integrate(C1*V, V)", chain, "derivation", setup)["copy"], "partial")
        r = self.check("[C1*V**2/2, q**2/(2*C1)]", "[integrate(C1*V, V), integrate(q/C1, q)]", chain, "derivation", setup)
        self.assertEqual((r["verdict"], r["copy"]), ("ok", "same"))

    def test_a_direction_sign_is_no_other_answer(self):
        r = self.check("14.0", "-sqrt(2*9.81*20)", "$v = 14.0$ m/s", other=["19.8057062484527"])
        self.assertEqual((r["verdict"], r["agrees"]), ("wrong", True))
        self.assertEqual(self.check("19.8", "-sqrt(2*9.81*20)", "$v = 19.8$ m/s")["verdict"], "unknown")
        self.assertEqual(self.check("-1.60e-19", "C.e", "$q = -1.60\\times10^{-19}$ C", "constant")["verdict"], "unknown")

    def test_capacitance_c(self):
        """In a script C is the class of constants, so the note's C is called C1 there."""
        setup, q = 'C1, V, q = symbols("C1 V q", positive=True)', "$U = \\frac{1}{2}CV^2$"
        r = self.check("C1*V**2/2", "integrate(q/C1, (q, 0, C1*V))", q, "derivation", setup)
        self.assertEqual((r["verdict"], r["copy"]), ("ok", "same"))
        r = self.check("C1*V**2", "integrate(q/C1, (q, 0, C1*V))", "$U = CV^2$", "derivation", setup)
        self.assertEqual((r["verdict"], r["copy"]), ("wrong", "same"))

    def test_tiny_numbers_are_not_all_equal(self):
        setup, q = 'T = symbols("T", positive=True)', "$K = \\frac{3}{2}k_BT$"
        r = self.check("1.5*C.k_B*T", "0.5*C.k_B*T", q, "derivation", setup)
        self.assertNotEqual(r["verdict"], "ok")

    def test_left_side_that_is_an_expression(self):
        """1/C = 1/C1 + 1/C2 is right although the script finds C itself."""
        setup = 'Ca, Cb, X = symbols("C_1 C_2 X", positive=True)'
        found = "solve(Eq(1/X, 1/Ca + 1/Cb), X)[0]"
        r = self.check("1/Ca + 1/Cb", found, r"$\frac{1}{C} = \frac{1}{C_1} + \frac{1}{C_2}$", "derivation", setup)
        self.assertEqual(r["verdict"], "ok")
        r = self.check("Ca + Cb", found, r"$\frac{1}{C} = C_1 + C_2$", "derivation", setup)
        self.assertEqual(r["verdict"], "unknown")                   # not proven wrong this way, but never ok


def script(claimed, computed, what="number", extra=""):
    return "```python\nfrom sympy import *\nfrom given import C, report\n%s\nclaimed = %s\ncomputed = %s\n" \
           "report(claimed, computed, %r)\n```" % (extra, claimed, computed, what)


class MathsCheckTest(unittest.TestCase):
    """maths_check with a fake sandbox: what do we do with the script's result?"""

    def go(self, answers, outs, c):
        answers, outs = iter(answers), iter(outs)

        def run(code, given=None, timeout=20):
            out = next(outs)
            return {"code": 0, "stdout": f"RESULT {out['verdict']} x\n", "stderr": "", "out": out}
        with mock.patch.object(cc_, "run_script", run):
            return cc_.maths_check(c, lambda p, **k: (next(answers), ""))

    def test_number(self):
        c = claim("c1", "it takes 2.02 s", type="number")
        ok = {"verdict": "ok", "why": "w", "symbolic": False, "values": [2.019], "claimed_values": [2.02]}
        r = self.go([script("2.02", "sqrt(2*20/9.81)")], [ok, {"verdict": "wrong"}], c)
        self.assertEqual((r["verdict"], r["strength"]), ("ok", "strong"))
        r = self.go([script("2.02", "sqrt(2*20/9.81)")], [ok, ok], c)       # also ok with a changed claim
        self.assertEqual(r["verdict"], "unknown")

    def test_claimed_number_must_come_from_the_claim(self):
        c = claim("c1", "it takes 2.5 s", type="number")
        ok = {"verdict": "ok", "why": "w", "symbolic": False, "values": [2.02], "claimed_values": [2.02]}
        r = self.go([script("2.02", "sqrt(2*20/9.81)")] * 2, [ok, ok, {"verdict": "wrong"}], c)
        self.assertEqual(r["strength"], "weak")

    def test_all_results_must_be_checked(self):
        c = claim("c1", "C = 177 pF and q = 2.12 nC", type="number", results=[177.0, 2.12])
        half = {"verdict": "ok", "why": "w", "symbolic": False, "values": [2.12e-9], "claimed_values": [2.12e-9]}
        full = {**half, "values": [1.77e-10, 2.12e-9], "claimed_values": [1.77e-10, 2.12e-9]}
        s = script("2.12e-9", "1.77e-10*12")
        self.assertEqual(self.go([s, s], [half, half, {"verdict": "wrong"}], c)["strength"], "weak")
        self.assertEqual(self.go([s, s], [half, full, {"verdict": "wrong"}], c)["strength"], "strong")

    def test_chain_must_be_checked_completely(self):
        c = claim("c1", "$U = \\frac{1}{2}CV^2 = \\frac{q^2}{2C}$", type="formula")
        s = script("C1*V**2/2", "integrate(C1*V, V)", extra="C1, V = symbols('C1 V')")
        part = {"verdict": "ok", "why": "w", "symbolic": True, "copy": "partial"}
        self.assertEqual(self.go([s, s], [part, part, {"verdict": "wrong"}], c)["strength"], "weak")

    def test_a_refused_result_never_counts_as_strong(self):
        """First script: "ok", but about another formula, so it is sent back. The second one is unusable."""
        c = claim("c1", "$T = 2\\pi\\sqrt{\\frac{g}{L}}$", type="formula")
        s = script("2*pi*sqrt(L/g)", "2*pi/solve(w**2 - g/L, w)[0]", extra="g, L, w = symbols('g L w')")
        other = {"verdict": "ok", "why": "w", "symbolic": True, "copy": "different"}
        self.assertEqual(self.go([s, "import os"], [other], c)["strength"], "weak")

    def test_constants_in_a_formula_are_symbols(self):
        c = claim("c1", "$K = \\frac{3}{2}k_BT$", type="formula")
        s = script("1.5*C.k_B*T", "integrate(1.5*C.k_B, (T, 0, T))", extra="T = symbols('T')")
        r = self.go([s, s, s], [], c)                       # refused before it is run
        self.assertEqual(r["strength"], "weak")
        self.assertIn("symbols", r["why"])

    def test_every_script_gets_three_tries(self):
        good = script("2.02", "sqrt(2*20/9.81)")
        r = {"verdict": "ok", "why": "w", "symbolic": False, "values": [2.019], "claimed_values": [2.02]}
        c = claim("c1", "$t = 2.02$ s from 20 m, g = 9.81", type="number", results=[2.02], check="calculate")
        for bad, strength in ((2, "strong"), (3, "weak")):
            codes = ["x = 1", "report(2.02, 1)", "import os"][:bad] + [good]
            self.assertEqual(self.go(codes, [r, {"verdict": "wrong"}], c)["strength"], strength)

    def test_a_script_error_is_told_as_it_is(self):
        """Two claims, one result: the next try must hear that, not something about numbers."""
        c = claim("c1", "$U = \\frac{1}{2}CV^2 = \\frac{q^2}{2C}$", type="formula")
        s = script("[C1*V**2/2, q**2/(2*C1)]", "integrate(C1*V, V)", extra="C1, V, q = symbols('C1 V q')")
        out = {"verdict": "unknown", "why": "ValueError: claimed and computed are lists of different length", "symbolic": False}
        self.assertIn("lists of different length", self.go([s, s, s], [out, out, out], c)["why"])

    def test_recalled_formula_is_weak(self):
        c = claim("c1", "$E = \\frac{1}{2}mv^2$", type="formula")
        ok = {"verdict": "ok", "why": "w", "symbolic": True, "copy": "same", "computed": "m*v**2/2"}
        r = self.go([script("m*v**2/2", "m*v**2/2", extra="m, v = symbols('m v')")], [ok, {"verdict": "wrong"}], c)
        self.assertEqual(r["strength"], "weak")

    def test_no_script_and_nonsense(self):
        c = claim("c1", "x 5", type="number")
        self.assertEqual(self.go(["NO SCRIPT"], [], c)["verdict"], "unknown")
        self.assertEqual(self.go(['print("RESULT ok")'] * 2, [], c)["verdict"], "unknown")


PAGE = {"book": "Morin", "page": "p. 101", "text": "The period of the simple pen-\ndulum is T = 2π √ L/g , for small angles.",
        "score": 1, "pdf": 119, "cgs": False}


class BookCheckTest(unittest.TestCase):
    RIGHT = "$T = 2\\pi\\sqrt{\\frac{L}{g}}$"
    WRONG = "$T = 2\\pi\\sqrt{\\frac{g}{L}}$"
    QUOTE = "period of the simple pendulum is T = 2π √ L/g"

    def go(self, answers, c=None, pages=(PAGE,), **kw):
        answers = iter(answers)
        return cc_.book_check(c or claim("c1", self.RIGHT, type="formula"),
                              lambda p, **k: (next(answers), ""), lambda q, k=4: list(pages), **kw)

    def judge(self, quote=QUOTE, verdict="supports", n=1):
        return json.dumps({"passage": n, "book_quote": quote, "verdict": verdict})

    def test_formula_is_compared_in_code(self):
        r = self.go([self.judge(), "RESULT: $T = 2\\pi\\sqrt{l/g}$"])
        self.assertEqual((r["verdict"], r["source"]), ("supports", "Morin, p. 101"))
        self.assertIn("simple pen- dulum is", r["quote"])                     # the page's own characters
        r = self.go([self.judge(), "RESULT: $T = 2\\pi\\sqrt{l/g}$"], claim("c1", self.WRONG, type="formula"))
        self.assertEqual(r["verdict"], "contradicts")                         # although the judge said "supports"
        self.assertEqual(r["gives"], "$T = 2\\pi\\sqrt{l/g}$")                # readable, unlike the PDF's text
        for other in ("NOT GIVEN", "$\\omega = \\sqrt{k/m}$", "something"):
            self.assertEqual(self.go([self.judge(), "RESULT: " + other], tries=1)["verdict"], "none")

    def test_quote_must_contain_the_number(self):
        page = {**PAGE, "book": "Purcell", "text": "Most liquids have a small constant, but " + "of course " * 30
                + "water is a spectacular exception. " + "Then we go on " * 30 + "The dielectric constant is 80 for water."}
        c = claim("c1", "| Water (20 °C) | 80 |", type="number", results=[80])
        weak = [self.judge("water is a spectacular exception."), "WORDS: \"water is a spectacular exception.\"\nRESULT: 80"]
        self.assertEqual(self.go(weak, c, [page], tries=1)["verdict"], "none")
        good = [self.judge("water is a spectacular exception."),
                "WORDS: \"The dielectric constant is 80 for water.\"\nRESULT: 80"]
        r = self.go(good, c, [page], tries=1)
        self.assertEqual(r["verdict"], "supports")
        self.assertIn("80", r["quote"])

    def test_same_digits_as_in_the_book(self):
        water = claim("c1", "| Water (20 °C) | 80 |", type="number", results=[80])
        earth = claim("c1", "$R = 6.37\\times10^{6}$ m", type="number", results=[6.37e6])
        for c, text, good in ((water, "The constant is 80 for water", True), (water, "about 80.4 at 20 degrees", True),
                              (water, "see Table 8 for water", False), (water, "it is 78.5 at 25 degrees", False),
                              (water, "a constant of 800", True),       # only the power of ten differs: units
                              (earth, "a radius of 6.37 × 10 6 m", True), (earth, "a radius of 6,371 km", True),
                              (earth, "a radius of 6.42 thousand km", False), (earth, "about 6 thousand km", False)):
            self.assertEqual(cc_.book_shows(c, text), good, text)

    def test_quote_must_contain_the_formula(self):
        c = claim("c1", self.RIGHT, type="formula")
        page = {**PAGE, "text": "For small angles the motion of the pendulum is simple harmonic motion. " + "Words " * 60
                + PAGE["text"]}
        said = "RESULT: $T = 2\\pi\\sqrt{l/g}$"
        self.assertEqual(self.go([self.judge("the motion of the pendulum is simple harmonic motion"), said],
                                 c, [page], tries=1)["verdict"], "none")
        side = cc_.sides("$I = \\frac{2}{5}MR^2$")[0]
        self.assertFalse(cc_.shows_formula(side, "for a solid sphere, ksphere = 2/5R."))
        self.assertTrue(cc_.shows_formula(side, "a uniform sphere has I = 2 5 M R2 about its centre"))
        v = cc_.sides(r"$v_e = \sqrt{\frac{2GM}{R}}$")[0]
        self.assertTrue(cc_.shows_formula(v, "The escape velocity is given by  v= 2GM , R (1.17) where M and R are"))

    def test_a_misprint_is_not_cited_as_the_right_formula(self):
        """Kleppner & Kolenkow p. 36 prints sqrt(g/L); the model that reads the page repairs it silently."""
        text = "The period of a simple pendulum of length L is T 0 = 2π g/L, where g is the acceleration of gravity."
        page = {**PAGE, "text": text}
        answers = [self.judge("The period of a simple pendulum of length L is T 0 = 2π g/L"), "RESULT: $T = 2\\pi\\sqrt{L/g}$"]
        for note in (self.RIGHT, self.WRONG):
            self.assertEqual(self.go(answers, claim("c1", note, type="formula"), [page], tries=1)["verdict"], "none")
        # K&K p. 105: the first fraction belongs to a broken line, the formula follows the right way up
        broken = {**PAGE, "text": "The period T of the motion is given by ωT = 2π, or 2π T= g/l = 2π l . g"}
        answers[0] = self.judge("The period T of the motion is given by ωT = 2π, or 2π T= g/l = 2π l . g")
        r = self.go(answers, claim("c1", self.WRONG, type="formula"), [broken], tries=1)
        self.assertEqual(r["verdict"], "contradicts")

    def test_words_must_contain_the_left_side_too(self):
        c = claim("c1", "$\\omega = \\sqrt{\\frac{k}{m}}$", type="formula")
        self.assertFalse(cc_.book_shows(c, "a mass on a spring: we have U = 12 kx2 K = 12 m x2 and k . m"))
        self.assertTrue(cc_.book_shows(c, "the angular frequency is ω = k/m for a spring"))

    def test_every_formula_of_a_chain_is_needed(self):
        c = claim("c1", "$U = \\frac{1}{2}CV^2 = \\frac{q^2}{C}$", type="formula")
        page = {**PAGE, "text": "The energy stored in the capacitor is U = 1 2 C V 2 = q 2 / 2 C in all cases."}
        q = "stored in the capacitor is U = 1 2 C V 2 = q 2 / 2 C"
        self.assertEqual(self.go([self.judge(q), "RESULT: $U = \\frac{1}{2}CV^2$"], c, [page], tries=1)["verdict"], "none")
        r = self.go([self.judge(q), "RESULT: $U = \\frac{1}{2}CV^2 = \\frac{q^2}{2C}$"], c, [page], tries=1)
        self.assertEqual(r["verdict"], "contradicts")

    def test_every_part_of_a_fact_needs_words(self):
        page = {**PAGE, "text": "With the battery connected the potential difference between the plates was exactly the "
                                "same. The charge on the plates is greater by the factor κ than before."}
        c = claim("c1", "If the battery stays connected, $V$ is fixed and the charge grows by $\\kappa$.")
        first = self.judge("the potential difference between the plates was exactly the same")
        one = 'PART: V is fixed | PAGE SAYS: "potential difference between the plates was exactly the same"\n'
        r = self.go([first, one + "PART: the charge grows | PAGE SAYS: NONE\nANSWER: yes"], c, [page], tries=1)
        self.assertEqual(r["verdict"], "none")
        r = self.go([first, one + 'PART: the charge grows | PAGE SAYS: "charge on the plates is greater by the factor κ"\n'
                                  "ANSWER: yes"], c, [page], tries=1)
        self.assertEqual(r["verdict"], "supports")
        self.assertIn("greater by the factor", r["quote"])
        self.assertEqual(self.go([first, one + "ANSWER: no"], c, [page], tries=1)["verdict"], "none")
        self.assertEqual(self.go([first, "ANSWER: yes"], c, [page], tries=1)["verdict"], "none")

    def test_the_answer_is_not_shown_to_the_reader(self):
        prompts = []

        def chat(p, **k):
            prompts.append(p)
            return (self.judge() if len(prompts) == 1 else "RESULT: NOT GIVEN"), ""
        c = claim("c1", self.WRONG, type="formula", asks="period T of a pendulum")
        cc_.book_check(c, chat, lambda q, k=4: [PAGE])
        self.assertNotIn("frac{g}{L}", prompts[1])
        self.assertEqual(cc_.blind("the value T = 5 s", "T = 5 s"), "")
        self.assertEqual(cc_.blind("the period in s", "T = 5 s"), "the period in s")

    def test_number(self):
        page = {**PAGE, "text": "We take the mean radius of the Earth to be 6.37 × 106 m in this problem."}
        quote = "mean radius of the Earth to be 6.37 × 106 m"
        for said, verdict in (("6.37 × 10^6 m", "supports"), ("6.37 × 10^4 m", "contradicts"), ("NOT GIVEN", "none")):
            r = self.go([self.judge(quote), "RESULT: " + said], claim("c1", "$6.37\\times10^{6}$ m", type="number"), [page],
                        tries=1)
            self.assertEqual(r["verdict"], verdict)

    def test_invented_quote(self):
        lie = self.judge("every student knows this formula by heart")
        self.assertEqual(self.go([lie, "RESULT: $T = 2\\pi\\sqrt{l/g}$"], tries=1)["verdict"], "none")
        r = self.go([lie, 'WORDS: "The period of the simple pendulum is T = 2π √ L/g"\nRESULT: $T = 2\\pi\\sqrt{l/g}$'])
        self.assertEqual(r["verdict"], "supports")

    def test_no_pages_or_bad_answer(self):
        self.assertEqual(self.go([], pages=())["verdict"], "none")
        self.assertEqual(self.go(["no idea"])["verdict"], "none")
        self.assertEqual(self.go([self.judge("x", n=9)])["verdict"], "none")

    def test_second_page_is_tried_once(self):
        c = claim("c1", self.RIGHT, type="formula")
        other = {**PAGE, "book": "Kleppner & Kolenkow"}
        r = self.go([self.judge(), "RESULT: NOT GIVEN", self.judge(), "RESULT: $T = 2\\pi\\sqrt{l/g}$"], c, [PAGE, other])
        self.assertEqual((r["verdict"], r["source"]), ("supports", "Kleppner & Kolenkow, p. 101"))
        self.assertEqual(self.go([self.judge(verdict="not covered")], c, [PAGE, other])["verdict"], "none")

    def test_other_units_are_no_contradiction(self):
        r = self.go([self.judge(), "RESULT: $T = 2\\pi\\sqrt{l/g}$"], claim("c1", self.WRONG, type="formula"),
                    [{**PAGE, "cgs": True}])
        self.assertEqual(r["verdict"], "none")


class CheckClaimTest(unittest.TestCase):
    """The rules for a verdict, with ready-made maths and book results."""
    OK = {"verdict": "ok", "strength": "strong", "what": "number", "why": "", "computed": ["2"], "values": [2.0]}
    WRONG = {"verdict": "wrong", "strength": "strong", "what": "number", "why": "", "computed": ["3"], "values": [3.0]}
    NONE = {"verdict": "unknown", "strength": "weak", "what": "", "why": ""}
    NO_BOOK = {"verdict": "none", "source": "", "quote": ""}

    def go(self, maths=(), book=None, opinion="right", second="wrong", kind="number"):
        maths = iter(maths)
        c = claim("c1", "the value is 2", type=kind)
        with mock.patch.object(cc_, "maths_check", lambda *a, **k: dict(next(maths))), \
                mock.patch.object(cc_, "book_check", lambda *a, **k: book or self.NO_BOOK), \
                mock.patch.object(cc_, "second_opinion", lambda *a, **k: second):
            cc_.check_claim(c, None, {"verdict": opinion, "right": "r"})
        self.last, self.unused = c, len(list(maths))
        return c["status"], c["method"]

    def book(self, verdict):
        return {"verdict": verdict, "source": "Morin, p. 1", "quote": "q"}

    def test_number(self):
        self.assertEqual(self.go([self.OK]), ("ok", "maths"))
        self.assertEqual(self.go([self.OK, self.OK], opinion="wrong"), ("ok", "maths"))
        self.assertEqual(self.go([self.OK, self.WRONG], opinion="wrong"), ("unverified", "none"))

    def test_one_wrong_script_is_not_enough(self):
        self.assertEqual(self.go([self.WRONG, self.NONE, self.NONE]), ("unverified", "none"))
        self.assertEqual(self.go([self.WRONG, self.OK]), ("unverified", "none"))
        other = {**self.WRONG, "agrees": False}
        self.assertEqual(self.go([self.WRONG, other, other]), ("unverified", "none"))
        third = [self.WRONG, other, {**self.WRONG, "agrees": True}]
        self.assertEqual(self.go(third, opinion="wrong"), ("disputed", "maths"))
        self.assertEqual((self.go(third), self.unused), (("unverified", "none"), 1))    # opinion "right": stop after two

    def test_constant_against_the_table_needs_no_second_script(self):
        table = {**self.WRONG, "what": "constant", "only_constant": True}
        self.assertEqual(self.go([table], opinion="wrong"), ("disputed", "maths"))
        self.assertEqual(self.last["source"], "Standard value")
        self.assertEqual(self.go([table], opinion="wrong", second="right"), ("unverified", "none"))
        self.assertEqual(self.go([table, self.NONE]), ("unverified", "none"))           # opinion "right": it does

    def test_two_agreeing_scripts(self):
        two = [self.WRONG, {**self.WRONG, "agrees": True}]
        self.assertEqual(self.go(two), ("disputed", "maths"))
        self.assertEqual(self.go(two, second="right"), ("unverified", "none"))
        self.assertEqual(self.go(two, opinion="wrong", second="right"), ("unverified", "none"))

    def test_book(self):
        self.assertEqual(self.go([self.NONE], self.book("supports")), ("ok", "book"))
        for no in ("wrong", "unsure"):                      # a page can have a misprint
            self.assertEqual(self.go([self.NONE], self.book("supports"), opinion=no), ("unverified", "none"))
        self.assertEqual(self.go([self.WRONG, self.NONE, self.NONE], self.book("supports")), ("ok", "book"))
        self.assertNotIn("maths", self.last["note"])        # the maths did not confirm it
        self.assertEqual(self.go([self.WRONG, self.NONE, self.NONE], self.book("supports"), "unsure"), ("unverified", "none"))
        two = [self.WRONG, {**self.WRONG, "agrees": True}]
        self.assertEqual(self.go(two, self.book("supports"), second="right"), ("unverified", "none"))
        self.assertEqual(self.go([self.NONE], self.book("contradicts")), ("unverified", "none"))
        self.assertEqual(self.go([self.NONE], self.book("contradicts"), opinion="wrong"), ("disputed", "book"))
        self.assertEqual(self.go([self.WRONG, self.NONE, self.NONE], self.book("contradicts")), ("disputed", "book"))

    def test_formula(self):
        d = {**self.OK, "symbolic": True, "what": "derivation"}
        self.assertEqual(self.go([d], kind="formula"), ("ok", "maths"))                    # derived + opinion
        self.assertEqual(self.go([d, d], opinion="unsure", kind="formula"), ("ok", "maths"))
        self.assertEqual(self.go([d, self.NONE], opinion="unsure", kind="formula"), ("unverified", "none"))
        self.assertEqual(self.go([d, d], opinion="wrong", kind="formula"), ("unverified", "none"))
        self.assertEqual(self.go([d, d], self.book("supports"), opinion="wrong", kind="formula"), ("unverified", "none"))

    def test_no_hunches(self):
        self.go([self.NONE], opinion="wrong", second="wrong")        # one opinion without a source says nothing in the note
        self.assertEqual(self.last["note"], "not found in the books and not calculable")

    def test_only_what_can_be_computed_goes_to_the_maths(self):
        self.assertFalse(cc_.checkable(claim("c1", "| Paper | 3.7 |", type="number", check="look up")))
        self.assertFalse(cc_.checkable(claim("c1", "The unit is the farad.")))
        self.assertTrue(cc_.checkable(claim("c1", "$U = mgh$", type="formula", check="derive")))


class TableTest(unittest.TestCase):
    """Many rows of the same kind: one script, in the real sandbox."""
    MD = """## Why a DVD

Its spiral track repeats every $0.74\\,\\mu\\mathrm{m}$.

$$
d\\sin\\theta_m = m\\lambda
$$

My cat is 3 years old.

## Angles

For a DVD, first order ($m = 1$):

| Light | $\\lambda$ (nm) | $\\theta$ |
|:--|:--|:--|
| violet laser | 405 | $33.2^\\circ$ |
| mercury blue | 436 | $36.1^\\circ$ |
| green laser | 532 | $46.0^\\circ$ |
| red laser | 650 | $61.4^\\circ$ |

End."""
    CODE = """from sympy import *
from given import C, report
claimed = {claimed}
d = {d}
computed = [deg(asin(lam*1e-9/d)) for lam in (405, 436, 532, 650)]
report(claimed, computed, "number")"""

    def first_row(self, md):
        answer = json.dumps([{"quote": "| violet laser | 405 | $33.2^\\circ$ |", "type": "number", "results": ["33.2"],
                              "claim": "For $d = 0.74$ µm and $m = 1$, light of 405 nm leaves at $33.2^\\circ$.",
                              "check": "calculate", "asks": "diffraction angle"}])
        return cc_.extract_claims(md, lambda p, **k: (answer, ""))

    def go(self, md, *codes):
        codes, said = iter(codes), []
        out = cc_.check_tables(md, self.first_row(md), lambda p, **k: (next(codes), ""), said.append)
        return out, said

    def test_given_values_from_another_section(self):
        c = self.first_row(self.MD)[0]
        self.assertFalse(c["vague"])                        # 0.74 stands in the note, so the sentence is accepted
        self.assertIn("0.74", c["context"])
        self.assertIn("sin", c["context"])
        lie = self.MD.replace("0.74", "0.75")               # here the sentence would bring in a number of its own
        c = self.first_row(lie)[0]
        self.assertTrue(c["vague"])
        self.assertTrue(c["claim"].startswith("Light: violet laser; $\\lambda$ (nm): 405; $\\theta$: $33.2^\\circ$"))

    def test_one_script_marks_all_rows(self):
        out, said = self.go(self.MD, self.CODE.format(claimed="[33.2, 36.1, 46.0, 61.4]", d="0.74e-6"))
        self.assertEqual([c["status"] for c in out], ["ok"] * 4)
        self.assertEqual(said, ["table: 4 of 4 rows calculated again with one script"])
        for n, c in enumerate(out, 1):
            c["id"] = f"c{n}"
        marked, skipped = cc_.mark(self.MD, out)
        self.assertIn("| mercury blue | 436 | $36.1^\\circ$[^c2] |\n", marked)
        self.assertEqual((skipped, cc_.strip_marks(marked)), ([], self.MD))

    def test_a_wrong_row_is_left_for_the_careful_check(self):
        md = self.MD.replace("46.0", "49.0")
        out, _ = self.go(md, self.CODE.format(claimed="[33.2, 36.1, 49.0, 61.4]", d="0.74e-6"))
        self.assertEqual([c.get("status") for c in out], ["ok", "ok", None, "ok"])
        self.assertEqual(out[2]["results"], [49.0])

    def test_invented_data_or_a_corrected_list_settles_nothing(self):
        lie = self.CODE.format(claimed="[33.2, 36.1, 46.0, 61.4]", d="0.78e-6")
        out, said = self.go(self.MD, lie, lie)
        self.assertEqual((len(out), out[0].get("status"), said), (1, None, []))
        md = self.MD.replace("46.0", "49.0")
        repaired = self.CODE.format(claimed="[33.2, 36.1, 46.0, 61.4]", d="0.74e-6")
        self.assertEqual(len(self.go(md, repaired, repaired)[0]), 1)
        self.assertEqual(len(self.go(self.MD, "NO SCRIPT")[0]), 1)

    def test_the_audit_can_stop_a_table(self):
        code = self.CODE.format(claimed="[33.2, 36.1, 46.0, 61.4]", d="0.74e-6")
        audits = []
        for verdict, n in (("right", 4), ("wrong", 0)):
            def chat(prompt, **k):
                if prompt.startswith("List the checkable"):
                    return json.dumps([{"quote": "| green laser | 532 |", "claim": "x", "type": "number", "results": []}]), ""
                if prompt.startswith("You are a strict"):
                    audits.append(prompt)
                    return json.dumps([{"id": "c1", "right_statement": "r", "verdict": verdict}]), ""
                return (code if "result columns of a table" in prompt else "NO SCRIPT"), ""
            with tempfile.TemporaryDirectory() as tmp:
                r = cc_.check_note(self.MD, Path(tmp), chat=chat, web=False, search=lambda q, k=4: [])
            self.assertEqual([c["status"] for c in r["claims"]].count("ok"), n)
        self.assertEqual([a.count("(in the note: |") for a in audits], [1, 1])      # one row stands for all of them

    def test_tables_without_a_calculation(self):
        lines, _ = cc_.scan("| Material | k |\n|---|---|\n| Paper | 3.7 |\n| Water | 80 |")
        self.assertIsNone(cc_.number_table(lines, 2))       # one number column: nothing to calculate from
        lines, _ = cc_.scan("| D | d | 400 nm | Order |\n|---|---|---|---|\n| CD | 1.6 | 14.5° | $m = 1, 2$ |\n"
                            "| DVD | 0.74 | 32.7° | $m = 1$ |\n| Blu-ray | 0.32 | – | – |")
        self.assertEqual(cc_.number_table(lines, 3), [(2, 1.6, [(14.5, 0.1)]), (3, 0.74, [(32.7, 0.1)])])


class RoughTest(unittest.TestCase):
    def test_rough_numbers(self):
        self.assertEqual(cc_.rough_in(r"$N \approx 1350$, so $\Delta\lambda \approx 0.4\,\mathrm{nm}$, about 20 or 3.7"), [0.4, 20.0])

    def test_tolerance(self):
        def verdict(claimed, computed, quote):
            code = f"from sympy import *\nfrom given import C, report\nclaimed = {claimed}\ncomputed = {computed}*1.0\n" \
                   "report(claimed, computed, 'number')"
            return cc_.run_script(code, {"numbers": cc_.numbers_in(quote), "rough": cc_.rough_in(quote)})["out"]["verdict"]
        for computed, wanted in (("4.07e-10", "ok"), ("4.36e-10", "ok"), ("4.9e-10", "unknown"), ("1.885e-10", "wrong")):
            self.assertEqual(verdict("0.4e-9", computed, r"$\Delta\lambda \approx 0.4$ nm"), wanted)
        self.assertNotEqual(verdict("20.0", "21.9", "20.0 m"), "ok")             # an exact number stays strict
        self.assertEqual(verdict("20", "21.9", r"$\approx 20$ m"), "ok")

    def test_invented_values_are_noticed(self):
        head = "from sympy import *\nfrom given import C, report\nclaimed = 33.2\n"
        for line, found in (("computed = deg(asin(405e-9/780e-9))", [780e-9]), ("computed = deg(asin(405e-9/8.0e-7))", [8e-7]),
                            ("computed = deg(asin(405e-9/0.74e-6))", []), ("computed = 1.5*405/12", [])):
            problem, facts = cc_.vet(head + line + "\nreport(claimed, computed, 'number')", [405, 0.74, 33.2])
            self.assertIsNone(problem)
            self.assertEqual(facts["memory"], found, line)


class SecondRoundTest(unittest.TestCase):
    """convert.recheck: later web results are added to a draft that has marks, formatted maths and the callout."""
    MD = """## Discs

| Disc | d | Lines |
| --- | --- | --- |
| CD | 1.6 | 625 |
| DVD | 0.74 | 1350 |

It has $V$ fixed and the charge grows. The rest is open.

$$
C = \\frac{q}{V}
$$

> [!note] N
> $$
> E = 1
> $$
> Text here.

Sodium is near 589 nm.
"""
    PAGES = "\n> [!quote]- Original pages\n> ![[a.jpg]]\n"

    def later(self, cid, quote, status="ok", kind="fact"):
        return {"id": cid, "quote": quote, "claim": quote, "type": kind, "status": status, "method": "web",
                "source": "https://a.org/b", "note": "It says so.", "asked": True}

    def first(self):
        marked, skipped = cc_.mark(self.MD, [claim("c1", "| CD | 1.6 | 625 |", type="number", results=[625]),
                                             claim("c2", "$V$ fixed"), claim("c3", "rest", "unverified"),
                                             claim("c4", "C = \\frac{q}{V}"), claim("c5", "E = 1")])
        self.assertEqual(skipped, [])
        return marked + self.PAGES

    def test_second_round(self):
        note = self.first()
        news = [self.later("c6", "| CD | 1.6 | 625 |", kind="number"), self.later("c7", "It has $V$ fixed and the charge grows."),
                self.later("c8", "$$C = \\frac{q}{V}$$"), self.later("c9", "$$E = 1$$"),
                self.later("c10", "Sodium is near 589 nm.", "disputed"), self.later("c11", "The author changed this.")]
        marked, skipped = cc_.mark(note, news)
        self.assertEqual(skipped, ["c11"])
        for part in ("| CD | 1.6 | 625[^c1][^c6] |", "$V$ fixed[^c2] and the charge grows.[^c7] The rest is open.\n",
                     "\n$$\n[^c4][^c8]\n\n", "\n> $$\n> [^c5][^c9]\n", "> [!warning] Disputed\n> About: Sodium is near 589 nm.\n",
                     "[^c5]: ✅ Morin, p. 101.\n[^c6]: ✅ [a.org](<https://a.org/b>).\n"):
            self.assertIn(part, marked)
        self.assertTrue(marked.endswith("[^c9]: ✅ [a.org](<https://a.org/b>).\n" + self.PAGES))
        self.assertEqual(cc_.strip_marks(marked), self.MD + self.PAGES)
        self.assertEqual(cc_.mark(marked, news)[0], marked)                 # a third time adds nothing

    def test_formula_block_as_a_quote(self):
        show = lambda q: cc_.show_quote({"quote": q}, False)
        self.assertEqual(show("$$\n(1+x)^a \\approx 1\n$$"), "$(1+x)^a \\approx 1$")
        self.assertEqual(show("$a$ and $ b $ too"), "$a$ and $b$ too")
        self.assertEqual(show("costs 5 units"), "costs 5 units")

    def test_a_changed_sentence_is_not_found_in_our_own_box(self):
        note, _ = cc_.mark(self.MD, [claim("c1", "Sodium is near 589 nm.", "disputed")])
        note = note.replace("Sodium is near 589 nm.\n\n>", "Sodium has two lines.\n\n>", 1)
        self.assertIn("About: Sodium is near 589 nm.", note)
        self.assertEqual(cc_.mark(note, [self.later("c2", "Sodium is near 589 nm.")]), (note, ["c2"]))

    def test_first_marks_on_a_note_that_has_only_the_callout(self):
        note = self.MD + self.PAGES
        marked, _ = cc_.mark(note, [self.later("c1", "The rest is open.")])
        self.assertIn("The rest is open.[^c1]\n", marked)
        self.assertEqual(cc_.strip_marks(marked), note)

    def test_two_rounds_on_random_notes(self):
        rng = random.Random(2)
        pieces = ["text $x=1$ here and more", "", " ", "$$\na=2\n$$", "$$a=2$$", "> quote", "> $$\n> b=3\n> $$", "> [!note] T",
                  "- item 3", "| a | 4 |\n|---|---|\n| b | 5 |", "## H", "```\ncode\n```", "word ^id", "end  ", "[^1]: own"]
        quotes = ("x=1", "$$a=2$$", "quote", "b=3", "item 3", "| b | 5 |", "word", "end")
        for _ in range(1500):
            md = "\n".join(rng.choice(pieces) for _ in range(rng.randint(1, 10))) + rng.choice(["", "\n"])
            ids, rounds = iter(range(1, 99)), md
            for _ in range(2):
                some = [self.later(f"c{next(ids)}", q, rng.choice(["ok", "disputed"])) for q in quotes if rng.random() < 0.5]
                rounds, _ = cc_.mark(rounds, some)
            back = cc_.strip_marks(rounds)                  # only lines without any text may differ
            self.assertEqual([x for x in back.split("\n") if x.strip()], [x for x in md.split("\n") if x.strip()], repr((md, rounds)))


class WebTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        for p in (mock.patch.object(cc, "STATE", Path(self.tmp.name)),
                  mock.patch.dict(cc.OPTIONS, {"web_checks": 3})):
            p.start()
            self.addCleanup(p.stop)
        self.prompts = []

    def ask(self, items, error=None):
        def ask(prompt, folder=None, tools=(), **k):
            self.prompts.append((prompt, tools))
            return {"text": json.dumps(items), "error": error, "cost": 0}
        return ask

    def test_ok_needs_a_link(self):
        claims = [claim("c1", "a"), claim("c2", "b"), claim("c3", "c")]
        got, _ = cc_.web_check(claims, self.ask([
            {"id": 1, "status": "ok", "reason": "says so", "url": "https://physics.nist.gov/x"},
            {"id": 2, "status": "ok", "reason": "says so", "url": ""},
            {"id": 3, "status": "ok", "reason": "says so", "url": "javascript:alert(1)"},
            {"id": 0, "status": "ok", "url": "https://a.org"}, {"id": 99, "status": "ok", "url": "https://a.org"}]))
        self.assertEqual(list(got), ["c1"])
        self.assertEqual(self.prompts[0][1], ("WebSearch", "WebFetch"))

    def test_personal_claims_stay_home(self):
        user = Path.home().name
        claims = [claim("c1", f"{user} measured 5 m"), claim("c2", "mail a.b@example.com"), claim("c3", "my result is 5"),
                  claim("c4", "light is fast")]
        for c in claims:
            c.update(context="SECRET CONTEXT", section="SECRET TITLE")
        _, warnings = cc_.web_check(claims, self.ask([]))
        self.assertEqual(len(self.prompts), 1)
        sent = self.prompts[0][0]
        for word in (user + " ", "example.com", "my result", "SECRET"):
            self.assertNotIn(word, sent)
        self.assertIn("light is fast", sent)
        self.assertTrue(warnings)

    def test_budget(self):
        claims = [claim(f"c{i}", f"claim number {i}") for i in range(5)]
        _, warnings = cc_.web_check(claims, self.ask([]))
        self.assertIn("claim number 2", self.prompts[0][0])
        self.assertNotIn("claim number 3", self.prompts[0][0])
        self.assertTrue(any("budget" in w for w in warnings))
        self.assertEqual(cc.budget_left("web_checks"), 0)
        cc_.web_check(claims, self.ask([]))
        self.assertEqual(len(self.prompts), 1)

    def test_asked(self):
        """convert.recheck looks up the claims that were never asked on a later night."""
        claims = [claim(f"c{n}", f"claim number {n} is true") for n in (1, 2, 3, 4)]
        cc_.web_check(claims, self.ask([]))                 # budget 3: the fourth one waits
        self.assertEqual([bool(c.get("asked")) for c in claims], [True, True, True, False])

    def test_a_failed_call_does_not_count_as_asked(self):
        c = claim("c1", "light is fast")
        cc_.web_check([c], self.ask([], error="limit reached"))
        self.assertFalse(c.get("asked"))

    def test_error(self):
        got, warnings = cc_.web_check([claim("c1", "a")], self.ask([], error="limit reached"))
        self.assertEqual(got, {})
        self.assertIn("limit reached", warnings[0])


class CheckNoteTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        p = mock.patch.object(cc, "STATE", Path(self.tmp.name))
        p.start()
        self.addCleanup(p.stop)

    def chat(self, prompt, **k):
        if prompt.startswith("List the checkable"):
            return json.dumps([{"quote": "Light is fast.", "claim": "Light is fast.", "type": "fact"},
                               {"quote": "Sound is slow.", "claim": "Sound is slow.", "type": "fact"},
                               {"quote": "Glass is wet.", "claim": "Glass is wet.", "type": "fact"}]), ""
        if prompt.startswith("You are a strict"):
            return json.dumps([{"id": "c5", "verdict": "right", "right_statement": "x"}]), ""
        if prompt.startswith("Find out whether"):
            if "Glass" in prompt:
                raise OSError("server gone")
            return json.dumps({"passage": 1, "book_quote": "pendulum is T = 2π √ L/g , for small",
                               "verdict": "supports" if "Light" in prompt else "not covered"}), ""
        return 'PART: all | PAGE SAYS: "pendulum is T = 2π √ L/g , for small"\nANSWER: yes', ""

    def ask(self, prompt, **k):
        return {"text": '[{"id": 1, "status": "disputed", "reason": "It says no.", "url": "https://a.org/b"}]',
                "error": None, "cost": 0}

    def test_open_facts_go_to_the_local_model_and_claude_is_optional(self):
        from aglow_plugin_convert import conv_facts
        md, asked = "Light is fast. Sound is slow.\n\nGlass is wet.\n", []

        def local(claims, md, chat, log=None):
            for c in claims:
                c.update(kind="general", asked=True)
            return {claims[0]["id"]: {"status": "ok", "method": "derived", "source": "Worked out again", "note": "twice"}}

        def claude(prompt, **k):
            asked.append(prompt)
            return self.ask(prompt)
        for who, want in (("qwen", ["derived", "none", "none"]), ("qwen+claude", ["derived", "none", "web"])):
            with mock.patch.object(conv_facts, "settle_open", local), mock.patch.dict(cc.OPTIONS, {"fact_checker": who}):
                r = cc_.check_note(md, self.tmp.name, chat=self.chat, ask=claude, search=lambda q, k=4: [PAGE])
            self.assertEqual(sorted(c["method"] for c in r["claims"]), want)
            self.assertIn("✅ Worked out again: twice.", r["md"])
        self.assertEqual(len(asked), 1)
        self.assertEqual(asked[0].count('"claim":'), 2)             # one is settled already

    @mock.patch.dict(cc.OPTIONS, {"fact_checker": "claude"})
    def test_whole_run(self):
        md = "Light is fast. Sound is slow.\n\nGlass is wet. His own.[^c4]\n\n[^c4]: mine\n"
        r = cc_.check_note(md, self.tmp.name, chat=self.chat, ask=self.ask, search=lambda q, k=4: [PAGE])
        self.assertEqual([(c["id"], c["status"], c["method"]) for c in r["claims"]],
                         [("c5", "ok", "book"), ("c6", "disputed", "web"), ("c7", "unverified", "none")])
        self.assertEqual(r["summary"], "3 claims: 1 checked, 1 disputed, 1 not settled")
        self.assertEqual(set(r["claims"][0]), {"id", "quote", "claim", "type", "status", "method", "source", "note",
                                               "asked"})
        self.assertEqual(cc_.strip_marks(r["md"]), md)
        self.assertIn("Light is fast.[^c5] Sound is slow.", r["md"])
        self.assertIn("[^c4]: mine", r["md"])
        self.assertTrue((Path(self.tmp.name) / "check.json").exists())

    def test_steps_of_a_solution(self):
        """Lines that follow from the lines before need no AI; a slip gets a box, all right lines share one footnote."""
        md = ("Balance: $$\nN = mg\\cos\\alpha\n$$\n\n$$\nf = \\mu N\n$$\n\n$$\nf = \\mu mg\\cos\\alpha\n$$\n\n"
              "$$\n\\frac{f}{m} = \\mu g\\cos\\alpha\n$$\n\n$$\n\\frac{f}{m} = 2\\mu g\\cos\\alpha\n$$\n")
        asked = []
        def chat(prompt, **k):
            asked.append(prompt)
            return (json.dumps([{"quote": "f = \\mu mg\\cos\\alpha", "claim": "The friction is $f = \\mu mg\\cos\\alpha$", "type": "formula"}])
                    if prompt.startswith("List the checkable") else "[]"), ""
        r = cc_.check_note(md, self.tmp.name, chat=chat, web=False, search=lambda q, k=4: [], solution=True)
        self.assertEqual([(c["id"], c["status"], c["method"]) for c in r["claims"]],
                         [("c1", "ok", "steps"), ("c1", "ok", "steps"), ("c3", "disputed", "steps")])
        self.assertEqual(r["summary"], "3 claims: 2 checked, 1 disputed, 0 not settled; 2 of 5 formula lines follow from the lines before")
        self.assertEqual(r["md"].count("[^c1]: ✅ Step check: follows from the lines before it."), 1)
        self.assertEqual(r["md"].count("$$\n[^c1]"), 2)
        self.assertIn("> About: $\\frac{f}{m} = 2\\mu g\\cos\\alpha$\n> A number (a factor such as 2 or π) does not fit.", r["md"])
        self.assertEqual(cc_.strip_marks(r["md"]), md)
        self.assertEqual(len(asked), 1)                 # only the list of claims

    def test_no_web(self):
        def never(*a, **k):
            raise AssertionError("asked the web")
        r = cc_.check_note("Sound is slow.", self.tmp.name, chat=self.chat, ask=never, web=False, search=lambda q, k=4: [])
        self.assertEqual(r["claims"][0]["status"], "unverified")
        self.assertEqual(r["md"], "Sound is slow.")

    def test_private_workdir(self):
        with self.assertRaises(cc.Refused):
            cc_.check_note("x", cc_.qwen.PRIVATE[0] / "x", chat=self.chat, web=False)


class BooksTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.books = Path(self.tmp.name) / "books"
        self.books.mkdir()
        p = mock.patch.object(cc_, "BOOKS", Path(self.tmp.name) / "state")
        p.start()
        self.addCleanup(p.stop)
        self.texts = {}
        p = mock.patch.object(cc_, "pdf_texts", lambda path: self.texts[path.name])
        p.start()
        self.addCleanup(p.stop)

    def add(self, name, texts):
        (self.books / name).write_text(name + str(len(texts)), encoding="utf-8")
        self.texts[name] = texts

    def quiet(self, *a):
        pass

    def filler(self, i, printed):
        return f"{printed}\n\nCHAPTER\n\nplain text about topic{i} that fills the page with some more words to index it"

    def test_index_search_and_page_numbers(self):
        pages = [self.filler(i, i - 4) for i in range(1, 30)]
        pages[19] = "A chapter opening without a number: the brachistochrone is a cycloid, as Bernoulli showed long ago."
        self.add("An Introduction to Mechanics - Kleppner.pdf", pages)
        self.add("savchenko.pdf", ["русский текст"] * 5)
        r = cc_.build_books(self.books, log=self.quiet)
        self.assertEqual((r["books"], r["pages"]), (1, 29))

        def down(body):
            raise OSError("no Ollama")
        hit = cc_.search_books("brachistochrone cycloid", k=2, post=down)[0]
        self.assertEqual((hit["book"], hit["page"], hit["pdf"]), ("Kleppner & Kolenkow", "p. 16", 20))
        self.assertIn("Bernoulli", hit["text"])
        self.assertEqual(cc_.search_books("", post=down), [])
        self.assertEqual(cc_.search_books('" OR * (', post=down), [])
        self.assertEqual(cc_.build_books(self.books, log=self.quiet)["updated"], [])
        self.add("An Introduction to Mechanics - Kleppner.pdf", pages + ["new last page about gyroscopes and precession of tops"])
        self.assertEqual(cc_.build_books(self.books, log=self.quiet)["updated"], ["Kleppner & Kolenkow"])
        self.assertEqual(cc_.search_books("gyroscopes", post=down)[0]["page"], "PDF p. 30")

    def test_scan_is_read_by_ocr_and_resumed(self):
        self.add("Purcell scan.pdf", [""] * 3)
        r = cc_.build_books(self.books, log=self.quiet)
        self.assertEqual(r["need_ocr"], ["Purcell scan.pdf"])
        done = []

        def page(path, i, out):
            if i == 2 and len(done) < 3:
                done.append("fail")
                raise OSError("bad page")
            done.append(i)
            out.write_text(f"scanned page {i} on capacitors with 3 statvolt of potential difference between plates", encoding="utf-8")
        with mock.patch.object(cc_, "ocr_page", page):
            self.assertEqual(cc_.ocr_books(self.books, log=self.quiet, jobs=1), 2)
            self.assertEqual(cc_.ocr_books(self.books, log=self.quiet, jobs=1), 1)
        self.assertEqual(cc_.build_books(self.books, log=self.quiet)["need_ocr"], [])
        hit = cc_.search_books("capacitors", post=mock.Mock(side_effect=OSError))[0]
        self.assertTrue(hit["cgs"])
        self.assertEqual(hit["book"], "Purcell")

    def test_embeddings_are_mixed_in(self):
        self.add("Morin.pdf", ["The pendulum swings slowly from side to side in the long evening of the experiment.",
                               "Capacitors store charge on two plates that are close together, with a field between."])
        cc_.build_books(self.books, log=self.quiet)
        calls = []

        def post(body):
            calls.append(len(body["input"]))
            return {"embeddings": [[1.0, 5.0 if "apacitor" in t or "condenser" in t else 0.0] for t in body["input"]]}
        self.assertEqual(cc_.embed_books(log=self.quiet, post=post), 2)
        self.assertEqual(cc_.embed_books(log=self.quiet, post=post), 0)
        self.assertEqual(cc_.search_books("condenser", post=post)[0]["pdf"], 2)

    def test_lookup_pages_are_left_out(self):
        index = "\n".join(f"wordy, {i + 10}" for i in range(30))
        self.assertTrue(cc_.is_lookup_page(index))
        self.assertFalse(cc_.is_lookup_page("\n".join(["A normal sentence of a book about physics."] * 30)))

    def test_private_folder(self):
        with self.assertRaises(cc.Refused):
            cc_.build_books(cc_.qwen.PRIVATE[0], log=self.quiet)


if __name__ == "__main__":
    unittest.main()
