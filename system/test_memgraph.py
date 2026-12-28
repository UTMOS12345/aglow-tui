"""Unit tests for memgraph.py: the graphs of the memory system, as plain text."""

import unittest
from datetime import date, timedelta

try:
    import memgraph as g
except ImportError:                      # rich is missing for this python
    g = None
import fsrs
import memory
from memory import Card, Day, Plan, Redo, State

DAY = date(2026, 12, 28)


def on(n):
    return DAY + timedelta(days=n)


def card(i, kind="hard", body="yes", topic="Physics", **kw):
    return Card(f"Question {i}", f"{topic} cards", None, kind, f"m-{i:06d}", body, **kw)


@unittest.skipUnless(g, "rich is not installed for this python")
class Graphs(unittest.TestCase):
    def plan(self, cards, entries=(), today=DAY):
        p = Plan(all=cards, today=today, log=list(entries))
        p.states, p.redos, p.called = memory.replay(p.log)
        return p

    def assertFits(self, text, width):
        for line in text.plain.splitlines():
            self.assertLessEqual(len(line), width, line)

    def test_words(self):
        self.assertEqual([g.span(n) for n in (1, 2, 20, 21, 46, 163, 400)],
                         ["1 day", "2 days", "20 days", "3 weeks", "7 weeks", "5 months", "1 year"])
        self.assertEqual([memory.when(on(n), DAY) for n in (-3, 0, 1, 2)], ["today", "today", "tomorrow", "Dec 30 · 2 d"])

    def test_bars(self):
        self.assertEqual([g.bar(x, 4) for x in (0, 0.5, 1, 2)], ["", "██", "████", "████"])
        self.assertEqual(g.meter(0.5, 4), "██░░ 50%")
        self.assertEqual(sum(g.fill([1, 0, 200, 1], 10)), 10)
        self.assertEqual(g.fill([1, 0, 200, 1], 10), [1, 0, 8, 1])      # one weak card stays visible
        self.assertEqual(g.fill([1, 1, 1, 1, 1], 8).count(0), 0)

    def test_coming(self):
        pr = card(1, "problem", "")
        days = [Day(DAY, [card(2)], [pr], 960), Day(on(1), rest=True), Day(on(2)), Day(on(3), [card(2), card(3)], [], 120)]
        lines = g.coming(days, DAY, 70, 25).plain.splitlines()
        self.assertRegex(lines[0], r"^ today .*▒.* 16 min  1 card · Question 1$")
        self.assertIn("rest day", lines[1])
        self.assertRegex(lines[2], r"^ Wed Dec 30 ·$")
        self.assertRegex(lines[3], r"^ Thu Dec 31 .* 2 min  2 cards: Physics$")
        self.assertNotIn("▒", lines[3])
        for w in (30, 40, 56, 120):
            self.assertFits(g.coming(days, DAY, w, 25), max(w, 40))

    def test_coming_when_it_is_empty(self):
        self.assertIn("as soon as it has your answer", g.coming([Day(DAY), Day(on(1))], DAY, 60, 25).plain)
        far = [Day(on(i)) for i in range(20)] + [Day(on(20), [], [card(1, "problem", "")], 900)]
        self.assertIn("Nothing for 20 days. Next: Sun Jan 17, Question 1", g.coming(far, DAY, 80, 25, 8).plain)
        self.assertIn("✓ done", g.coming([Day(DAY), Day(on(1), [card(1)], [], 60)], DAY, 60, 25, done=True).plain)

    def test_the_curve_falls_to_ninety_percent_on_the_due_day(self):
        grid = g.plot(lambda x: 1 - x / 10, 0, 10, 10, 5, 0, 1)
        top = [min(r for r in range(5) if grid[r][c] != " ") for c in range(10)]
        self.assertEqual(top, sorted(top))
        s = fsrs.first(3)[0]
        t = g.curve([(DAY, 3, s)], on(fsrs.interval(s)), DAY, 60)
        self.assertFits(t, 60)
        for word in ("100%", " 90%", "today", "Dec 30", "▲", "△"):
            self.assertIn(word, t.plain)

    def test_the_curve_in_strange_cases(self):
        s, _ = fsrs.first(1)
        same_day = [(DAY, 1, s), (DAY, 1, s), (DAY, 3, s)]
        long = [(on(-3000 + 100 * i), 3, 40.0) for i in range(30)]
        for past, due, today in ((same_day, on(1), DAY), (long, on(1), DAY), ([(on(-900), 1, 0.001)], on(-900), DAY), ([(DAY, 4, 36500.0)], on(36500), DAY)):
            for w in (20, 110):
                self.assertFits(g.curve(past, due, today, w), max(w, 20))

    def test_dream_is_what_fsrs_plans(self):
        past, due = g.dream(DAY)
        self.assertEqual([(d - DAY).days for d, _, _ in past] + [(due - DAY).days], [0, 2, 13, 59])       # 2, 11, 46 days

    def test_stations_of_a_problem(self):
        pr = card(1, "problem", "")
        say = lambda entries, **kw: g.path(self.plan([Card(**{**vars(pr), **kw})], entries), Card(**{**vars(pr), **kw}), 80).plain.splitlines()
        new = say([])
        self.assertEqual((new[0].count("◉"), new[0].count("●"), new[2].split()), (1, 0, ["today", "if", "missed", "~Jan", "11", "~Mar", "12"]))
        miss = say([{"day": on(-1), "id": pr.id, "mark": "fail", "why": "I"}])
        self.assertEqual((miss[0].count("●"), miss[2].split()[:6]), (1, ["Dec", "27", "Dec", "30", "·", "2"]))
        self.assertIn("× not solved (I)", miss[3])
        first = say([{"day": DAY, "id": pr.id, "mark": "ok"}])
        self.assertIn("not needed", first[2])
        self.assertEqual(first[0].count("●"), 2)
        done = say([{"day": on(i - 80), "id": pr.id, "mark": "ok"} for i in (0, 14, 74)])
        self.assertEqual(done[0].count("●"), 4)

    def test_what_you_know(self):
        cards = [card(1), card(2), card(3, body=""), card(4), card(5, topic="IB CS")]
        p = self.plan(cards, [{"day": DAY, "id": cards[0].id, "g": 4}, {"day": DAY, "id": cards[1].id, "g": 1}])
        p.states[cards[0].id].s = 30
        self.assertEqual([memory.level(p, c) for c in cards], ["strong", "weak", "no answer", "new", "new"])
        t = g.know(p, 60)
        self.assertRegex(t.plain.splitlines()[0], r"^ Physics █+▒+░+·+ 100%$")
        self.assertRegex(t.plain.splitlines()[1], r"^ IB CS   ░+   –$")
        self.assertFits(t, 60)
        self.assertEqual(g.know(self.plan([]), 60).plain, "")

    def test_subjects(self):
        cards = [card(1), card(2, topic="CS"), card(3, topic="CS"), card(4, topic="Business")]
        rows = [x.split()[0] for x in g.know(self.plan(cards), 60, ["Physics", "Business"]).plain.splitlines()[:3]]
        self.assertEqual(rows, ["Physics", "Business", "CS"])
        day = Day(DAY, cards[:3], [card(5, "problem")])
        self.assertEqual(g.contents(day), "3 cards: CS, Physics · Question 5")
        self.assertEqual(g.contents(day, width=25), "3 cards · Question 5")
        self.assertEqual(g.contents(day, width=12), "3 cards · Q…")

    def test_your_days(self):
        c = card(1)
        entries = [{"day": on(-7), "id": c.id, "g": 3, "s": 60}, {"day": on(-1), "id": c.id, "g": 1, "s": 60}, {"day": DAY, "id": c.id, "g": 3, "s": 60},
                   {"day": DAY, "id": "m-gone00", "g": 3, "s": 60}]
        for w in (30, 60):
            t = g.did(self.plan([c], entries), w)
            self.assertFits(t, max(w, 34))
            self.assertIn("Dec 27 × forgot", t.plain)
        self.assertIn("The first one is yours today", g.did(self.plan([c]), 60).plain)

    def test_headline(self):
        c = card(1)
        p = self.plan([c], [{"day": on(-1), "id": c.id, "g": 3, "s": 60}])
        self.assertEqual(g.headline(p, lambda d: False, "reminder 20:30").plain, " nothing due   │  streak 1 day  │  0 strong  │  1 learning  │  reminder 20:30")


if __name__ == "__main__":
    unittest.main()
