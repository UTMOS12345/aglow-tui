"""Tests for the step check: no AI, no network."""
import unittest

from pack import PACK

from aglow_plugin_convert import conv_steps as cs


def note(*formulas):
    return "\n\n".join(f"$$\n{f}\n$$" if not f.startswith("#") and "$" not in f else f for f in formulas) + "\n"


def states(*formulas, **kw):
    return [r["status"] for r in cs.check(note(*formulas), **kw)]


class Reading(unittest.TestCase):
    def value(self, tex, **z):
        return cs.value(cs.Reader(tex).whole(), z)

    def test_formulas(self):
        self.assertAlmostEqual(self.value(r"\frac{1}{2}m v^2", m=2, v=3), 9)
        self.assertAlmostEqual(self.value(r"\tfrac 12 h^2", h=4), 8)
        self.assertAlmostEqual(self.value(r"\cos 60^\circ \cdot l", l=2), 1)
        self.assertAlmostEqual(self.value(r"\sqrt[3]{8a}", a=1), 2)
        self.assertAlmostEqual(self.value(r"l\sin\varphi_1\omega^2", l=1, phi_1=0.5, omega=3), 9 * 0.479425538604203)
        self.assertAlmostEqual(self.value(r"\left(\underbrace{a b}_{F_\theta}\right)^2", a=2, b=3), 36)
        self.assertAlmostEqual(self.value(r"\arcsin\!\left(\frac{x}{2}\right)", x=1), 0.5235987755982989)

    def test_what_it_does_not_read(self):
        for tex in (r"f(x)", r"y(-t)", r"a/b/c", r"\nabla \times B", r"\overline{AB}"):
            with self.assertRaises(cs.NoParse, msg=tex):
                cs.Reader(tex).whole()

    def test_statements(self):
        got = cs.statements("Text $a = b$ and\n\n$$\nF = ma = mg \\quad (1)\n$$\n\n> $$\n> x = y\n> $$\n")
        self.assertEqual([(s.line, s.block) for s in got], [(1, False), (3, True), (3, True)])     # callouts are left out
        md = "---\ntags: [a]\n---\n> note $x=1$\n\n$$\na = b\n$$\n"
        s, = cs.statements(md)
        self.assertEqual(md[s.span[0]:s.span[1]], "$$\na = b\n$$")


class Steps(unittest.TestCase):
    def test_a_solution(self):
        self.assertEqual(states("N = mg\\cos\\alpha - F\\sin\\theta", "F\\cos\\theta + mg\\sin\\alpha - \\mu N = 0",
                                "F = \\frac{mg(\\mu\\cos\\alpha - \\sin\\alpha)}{\\cos\\theta + \\mu\\sin\\theta}"), ["new", "new", "ok"])

    def test_one_root_of_a_square(self):
        self.assertEqual(states("mg = m\\omega^2\\frac{R}{9}", "\\omega = 3\\sqrt{\\frac{g}{R}}"), ["new", "ok"])
        self.assertNotIn("ok", states("mg = m\\omega^2\\frac{R}{9}", "\\omega = -3\\sqrt{\\frac{g}{R}}"))
        self.assertNotIn("ok", states("mg = m\\omega^2\\frac{R}{9}", "\\omega = 2\\sqrt{\\frac{g}{R}}"))

    def test_inequalities(self):
        self.assertEqual(states("\\mu m(\\omega^2 R - g\\sin\\alpha) \\geq mg\\cos\\alpha",
                                "\\omega^2 R \\geq \\mu^{-1} g\\cos\\alpha + g\\sin\\alpha"), ["new", "ok"])
        r = cs.check(note("a + b < c", "c - b < a"))[1]
        self.assertEqual((r["status"], r["kind"]), ("slip", "direction"))
        self.assertEqual(states("N = mg\\cos\\alpha + ma\\sin\\alpha", "N > 0", "g + a\\tan\\alpha > 0"), ["new", "new", "ok"])

    def test_approximations(self):
        self.assertEqual(states("$v \\ll u$", "V = u\\sqrt{1 - \\frac{2v}{u} + \\left(\\frac{v}{u}\\right)^2}", "V = u\\sqrt{1 - \\frac{2v}{u}}",
                                "V = u - v"), ["new", "ok", "ok"])
        self.assertNotEqual(states("$v \\ll u$", "V = u\\sqrt{1 - \\frac{2v}{u}}", "V = u - 2v")[-1], "ok")
        self.assertEqual(states("\\sin x \\approx x", "\\ln(1-u) \\approx -u", "(1+x)^a \\approx 1 + ax"), ["ok"] * 3)

    def test_always_true_lines_prove_nothing(self):
        self.assertNotEqual(states("\\mu N = mg\\sin\\theta", "a(b + c) = ab + ac", "\\mu N = 2mg\\sin\\theta")[-1], "ok")

    def test_a_repeated_line_does_not_prove_itself(self):
        self.assertEqual(states("F = 3ma", "F = 3ma"), ["new", "new"])

    def test_zero_hides_mistakes(self):
        self.assertNotEqual(states("\\alpha = 0", "a = g\\cos\\alpha", "a = g\\cos\\alpha + 7g\\sin\\alpha")[-1], "ok")


class Slips(unittest.TestCase):
    """Real slips from a solved notebook."""

    def one(self, *formulas, **kw):
        bad = [r for r in cs.check(note(*formulas), **kw) if r["status"] == "slip"]
        self.assertEqual(len(bad), 1, bad)
        return bad[0]

    def test_letter_in_the_wrong_place(self):
        r = self.one("\\sqrt{(mg\\cos\\alpha\\cos\\theta)^2 + (mg\\sin\\alpha)^2} \\leq \\mu(m\\omega^2 r - mg\\cos\\alpha\\sin\\theta)",
                     "\\omega^2 R \\geq g\\cos\\alpha(\\sqrt{\\cos^2\\theta + \\tan^2\\alpha} + \\mu\\sin\\theta)")
        self.assertEqual((r["kind"], r["what"]), ("letter", "mu"))
        self.assertIn("$\\mu$", r["hint"])

    def test_factor(self):
        lines = ["F = Mg + \\frac{2}{3}\\rho g R^3", "F = \\rho g R \\cdot \\pi R^2", "(\\rho g R)\\pi R^2 = Mg + \\frac{2}{3}\\pi\\rho g R^3"]
        self.assertEqual(self.one(*lines)["kind"], "number")
        self.assertNotIn("slip", states(*lines, solution=False))       # in a lesson the lines may be different cases

    def test_sign(self):
        self.assertEqual(self.one("r = -\\frac{\\frac{1}{4}\\frac{R}{3}}{1 - \\frac{1}{4}} = \\frac{R}{9}")["kind"], "sign")

    def test_series(self):
        self.assertEqual(self.one("(1+x)^a \\approx 1 + ax + \\frac{a(a-1)}{2}")["kind"], "series")

    def test_units(self):
        r = self.one("U_1 = mgh", "U_0 = mgH - \\frac{G M m}{(h+r)^2}", "H = \\frac{G M}{g(r+h)}")
        self.assertEqual(r["kind"], "units")
        self.assertNotIn("slip", states("U_1 = mgh", "U_0 = mgH - \\frac{G M m}{h+r}", "H = \\frac{G M}{g(r+h)}"))

    def test_no_false_alarm(self):
        for lines in (["\\mu N = mg\\sin\\theta", "\\mu N = Q\\sin\\theta"],                 # two laws, not a rewriting
                      ["F = Mg + \\rho g V", "F = \\rho g R \\cdot \\pi R^2"],
                      ["r = 1", "T = r^{3/2}"], ["T = 30^{3/2}"], ["f(-x) = f(x)"], ["\\lambda = 2", "a = 3\\lambda"],
                      ["F_f = mg\\sin\\alpha - ma\\cos\\alpha", "N = mg\\cos\\alpha + ma\\sin\\alpha", "N > 0"]):
            self.assertNotIn("slip", states(*lines), lines)
        lesson = "E = \\frac{\\sigma}{2\\varepsilon_0}", "Between two plates:", "E = \\frac{\\sigma}{\\varepsilon_0}"
        self.assertNotIn("slip", [r["status"] for r in cs.check("\n\n".join(x if x[0] == "B" else f"$$\n{x}\n$$" for x in lesson), solution=False)])


class SumTests(unittest.TestCase):
    """Calculations without letters."""

    def slips(self, md):
        return [r["tex"] for r in cs.check(md) if r["status"] == "slip" and r["kind"] == "sum"]

    def test_wrong_sums(self):
        for tex in (r"N = m_2 a = 3 \times 4 = 15\,\mathrm{N}", r"3 \cdot 4 = 15", r"\frac{20}{5} = 5", r"7 + 8 = 16", r"12^2 = 124", r"\sqrt{16} = 5",
                    r"\frac{4\pi^2}{4.03} = 8.90\,\mathrm{m/s^2}", r"3 - 5 = 2"):
            self.assertEqual(len(self.slips(f"$$\n{tex}\n$$")), 1, tex)
        for box in ("> [!example] Bakery\n> Then $6000 / 3 = 3000$ loaves.", "> [!note] Added by AI\n> $$\n> 2 \\cdot 6 = 13\n> $$", "So $6 \\cdot 7 = 43$."):
            self.assertEqual(len(self.slips(box)), 1, box)

    def test_right_or_unclear_ones_give_no_mark(self):
        for tex in (r"\frac{28}{9.8} = 2.86\,\mathrm{s}", r"\frac{4\pi^2}{4.03} = 9.80", r"3.1 \times 2.2 = 6.9", r"2 \times 500 = 1\,\mathrm{kg}",
                    r"3 \times 400\,000 = 1\,200\,000", r"450 000 + 50 000 = 500 000", r"101 + 1 = 110", r"\sin 53^\circ = 0.8", r"20\% \cdot 50 = 10",
                    r"6.63 \times 10^{-34} \cdot 3 \times 10^8 / (4 \times 10^{-7}) = 3.1\,\mathrm{eV}", r"0.5 \times 3 = 1.5\,\mathrm{kN}", r"5 = 6", r"\pi = 3",
                    r"3.10 - 2.28 = 0.82", r"\frac{1}{3} = 0.33", r"2^{10} = 1024", r"25 + 273 = 298\,\mathrm{K}", r"1{,}200 \times 2 = 2{,}400", r"2 \times 3 \approx 7",
                    r"100 \times 1.609 = 100\,\mathrm{miles}", r"3 \times 4 = 12\,\mathrm{m/s^2} = 1200\,\mathrm{cm/s^2}", r"|3 - 5| = 2", r"17 \bmod 5 = 2"):
            self.assertEqual(self.slips(f"$$\n{tex}\n$$"), [], tex)
        self.assertEqual(self.slips("> [!warning] Disputed fact\n> The note says $3 \\cdot 4 = 15$."), [])


if __name__ == "__main__":
    unittest.main()
