"""Tests for conv_facts.py: a fake Wikipedia and a fake Qwen."""

import io
import json
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

from pack import PACK

from aglow_plugin_convert import conv_common as cc
from aglow_plugin_convert import conv_facts as f

FRAC = "<mfrac><mi>L</mi><mi>g</mi></mfrac>"
HTML = f"""<div><style>x</style><p>The <b>period</b> is<sup class="reference">[1]</sup> <math><mstyle><mi>T</mi><mo>≈</mo><mn>2</mn><mi>π</mi>
<msqrt>{FRAC}</msqrt><mspace width="2em"/><msub><mi>θ</mi><mn>0</mn></msub><mo>≪</mo><mn>1</mn></math> for small swings.</p>
<h2>Energy</h2><p>E = mc<sup>2</sup></p><div class="navbox">links</div><h2>References</h2><p>Smith 1999</p></div>"""


def claim(**kw):
    return {"id": "c1", "claim": r"The period of a pendulum of length $L$ is $T = 2\pi\sqrt{\frac{L}{g}}$.", "quote": r"T = 2\pi\sqrt{\frac{L}{g}}", "type": "formula",
            "search": "period of a simple pendulum", "asks": "period of a simple pendulum", "context": "", "check": "look up", "importance": 1, **kw}


class WikipediaTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for p in (mock.patch.object(cc, "STATE", Path(tmp.name)), mock.patch.object(f.time, "sleep", lambda s: self.slept.append(s))):
            p.start()
            self.addCleanup(p.stop)
        self.slept, self.asked = [], []

    def web(self, *answers):
        left = list(answers)

        def urlopen(request, timeout):
            self.asked.append(request)
            a = left.pop(0)
            if isinstance(a, Exception):
                raise a
            return io.BytesIO(json.dumps(a).encode())
        return mock.patch.object(f.urllib.request, "urlopen", urlopen)

    def test_an_article_becomes_text_with_formulas(self):
        with self.web({"parse": {"title": "Pendulum", "text": HTML}}):
            title, sections = f.article("Pendulum")
        self.assertEqual([h for h, _ in sections], ["", "Energy"])
        self.assertIn(r"$T\approx 2\pi \sqrt{\frac{L}{g}}\quad \theta _{0}\ll 1$ for small swings.", sections[0][1])
        self.assertIn("The period is ", sections[0][1])
        self.assertEqual(f.ck.compare_formulas(f.ck.sides(claim()["quote"]), f.formulas(sections[0][1])), "same")
        self.assertIn("T≈ 2π √((L)/(g))", f.spoken(sections[0][1]))

    def test_only_a_few_words_leave_the_laptop(self):
        with self.web({"query": {"search": [{"title": "Pendulum"}]}}, {"parse": {"title": "Pendulum", "text": HTML}}):
            pages = f.lookup("Pendulum (period)", claim())
        self.assertEqual((pages[0]["book"], pages[0]["url"]), ("Wikipedia: Pendulum", "https://en.wikipedia.org/wiki/Pendulum"))
        self.assertGreater(pages[0]["score"], 20)
        sent = " ".join(r.full_url for r in self.asked)
        self.assertNotIn("length", sent)
        self.assertEqual({r.get_header("User-agent") for r in self.asked}, {f.AGENT})
        for bad in ("my homework about pendulums", "a@b.com", "F = 3 N", "one two three four five six seven", "", None):
            self.assertNotRegex(f.clean_topic(bad), r"my|@|\d|=|seven")

    def test_too_fast_means_wait_as_long_as_it_says(self):
        slow = lambda s: urllib.error.HTTPError("u", 429, "slow", {"Retry-After": s}, None)
        with self.web(slow("30"), {"ok": 1}):
            self.assertEqual(f.fetch({"a": 1}), {"ok": 1})
        self.assertGreater(max(self.slept), 25)
        with self.web():                            # remembered: no second request
            self.assertEqual(f.fetch({"a": 1}), {"ok": 1})
        with self.web(slow("9999")), self.assertRaises(OSError):
            f.fetch({"a": 2})
        with self.web({"error": {"info": "too busy"}}, {"ok": 2}):
            self.assertRaises(OSError, f.fetch, {"a": 3})
            self.assertEqual(f.fetch({"a": 3}), {"ok": 2})


class SettleTests(unittest.TestCase):
    PAGE = [{"book": "Wikipedia: Pendulum", "page": "Period", "text": "", "tex": "", "url": "https://en.wikipedia.org/wiki/Pendulum"}]

    def look(self, verdict, opinion="unsure", maths="", second="wrong"):
        c = claim(maths=maths, trail={"opinion": {"verdict": opinion}})
        with mock.patch.object(f.ck, "book_check", lambda *a, **k: {"verdict": verdict, "source": "Wikipedia: Pendulum, Period", "quote": "T = 2π√(L/g)"}), \
                mock.patch.object(f.ck, "second_opinion", lambda *a: second):
            found = f.on_wikipedia(c, "Pendulum", None, lambda t, c: self.PAGE)
        return found and found["status"]

    def test_wikipedia_needs_no_objection(self):
        self.assertEqual([self.look("supports"), self.look("supports", opinion="wrong"), self.look("supports", maths="wrong")], ["ok", None, None])
        self.assertEqual([self.look("contradicts"), self.look("contradicts", opinion="right"), self.look("contradicts", second="unsure"),
                          self.look("contradicts", maths="ok"), self.look("none")], ["disputed", None, None, None, None])

    def work(self, *answers, **kw):
        md = "**Problem.** A pendulum.\n\nFirst line.\n\n$$\nT = 2\\pi\\sqrt{\\frac{L}{g}}\n$$\n\nLater secret line."
        left, self.prompts = list(answers), []

        def chat(prompt, **k):
            self.prompts.append(prompt)
            return left.pop(0), ""
        c = claim(span=(md.index("T ="), md.index("\n$$\n\nLater")), **kw)
        found = f.work_out(c, md, chat)
        return found and found["status"]

    def test_a_step_needs_two_equal_results(self):
        good, other = r"... RESULT: $T = 2\pi\sqrt{L/g}$", r"RESULT: $T = 2\pi\sqrt{g/L}$"
        self.assertEqual(self.work(good, good), "ok")
        self.assertNotIn("sqrt", self.prompts[0].split("RESULT as")[0])         # his result is not shown
        self.assertNotIn("Later secret", self.prompts[0])
        self.assertIn("First line.", self.prompts[0])
        self.assertIsNone(self.work(good, other))
        self.assertIsNone(self.work(other, other))
        self.assertIsNone(self.work("RESULT: NOT ENOUGH"))
        self.assertIsNone(self.work(good, good, asks=""))
        self.assertIsNone(self.work(good, good, maths="wrong"))
        self.assertEqual(self.prompts, [])                                       # code said no: not even tried

    def test_against_a_quick_opinion_three_results_must_agree(self):
        good, other = r"RESULT: $T = 2\pi\sqrt{L/g}$", r"RESULT: $T = 2\pi\sqrt{g/L}$"
        against = {"trail": {"opinion": {"verdict": "wrong"}}}
        self.assertEqual(self.work(good, good, good, **against), "ok")
        self.assertEqual(len(self.prompts), 3)
        self.assertIsNone(self.work(good, good, other, **against))

    def test_a_small_space_ends_the_angle(self):
        self.assertEqual(f.spaced(r"T = R \sin\alpha \, Mg"), r"T = R \sin(\alpha)\, Mg")
        self.assertEqual(f.spaced(r"R\sin\alpha\,(M+m) + \cos x"), r"R\sin(\alpha)\,(M+m) + \cos x")
        c = claim(quote=f.spaced(r"T_M = R \sin\alpha \, Mg"))
        self.assertTrue(f.form_of(c))
        self.assertEqual([f.same_result(c, f"RESULT: ${r}$")[0] for r in (r"T_M = MgR\sin\alpha", r"T_M = MgR\cos\alpha", r"T_M = R\sin(\alpha M g)")],
                         ["same", "other", "other"])

    def test_both_sides_of_an_equation_count(self):
        answer = r"RESULT: $T_y l = \lambda g l \frac{l}{2}$"
        his = lambda right: f.same_result(claim(quote=r"\lambda g l \cdot \frac{l}{2} = " + right), answer)[0]
        self.assertEqual(his(r"T_y l"), "same")
        self.assertNotIn("same", [his(r"2 T_y l"), his(r"T_y \, 2l"), his(r"T_y l^2"), his(r"T_x l")])

    def test_the_nearest_drawing_is_shown(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch("aglow_plugin_convert.conv_readers.small", lambda path, side: path.name):
            for name in ("one.png", "two.png"):
                (Path(tmp) / name).touch()
            text = "![[one.png]] a ![[two.png|300]] b ![[gone.png]]"
            self.assertEqual(f.drawings(text, ["/nowhere", tmp]), ["two.png"])
            self.assertEqual(f.drawings("no picture", [tmp]), [])

    def test_sorting_and_what_waits(self):
        claims = [claim(id="c1"), claim(id="c2"), claim(id="c3"), claim(id="c4")]
        sort = json.dumps([{"id": "c1", "kind": "general", "topic": "Pendulum"}, {"id": "c2", "kind": "step"}, {"id": "c3", "kind": "given"}])
        with mock.patch.object(f, "on_wikipedia", lambda c, t, chat, find: {"status": "ok", "topic": t}), mock.patch.object(f, "work_out", lambda c, md, chat, folders: None):
            day = f.settle_open(claims, "", lambda p, **k: (sort, ""))
            self.assertEqual(day, {"c1": {"status": "ok", "topic": "Pendulum"}})
            self.assertEqual([bool(c.get("asked")) for c in claims], [True, False, True, False])      # the step waits for the night
            f.settle_open(claims[1:2], "", lambda p, **k: self.fail("it is sorted already"), steps=True)
            self.assertTrue(claims[1]["asked"])
        off = [claim(kind="general", topic="Pendulum")]
        with mock.patch.object(f, "on_wikipedia", side_effect=OSError("no internet")):
            f.settle_open(off, "", lambda p, **k: ("", ""))
        self.assertFalse(off[0].get("asked"))


if __name__ == "__main__":
    unittest.main()
