"""Unit tests for memory.py and fsrs.py: standard library only, always in a temporary vault."""

import json
import os
import tempfile
import time
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest import mock

import aglow
import fsrs
import memory

DAY = date(2026, 12, 28)


def on(n):
    return DAY + timedelta(days=n)


class Fsrs(unittest.TestCase):
    """The expected numbers are from the tests of the official py-fsrs (tests/test_basic.py)."""

    def test_memo_state(self):
        s, d = fsrs.first(1)
        for g, gap in zip([3, 3, 3, 3, 3], [0, 1, 3, 8, 21]):
            s, d = fsrs.review(s, d, g, gap)
        self.assertAlmostEqual(s, 53.62691, places=4)
        self.assertAlmostEqual(d, 6.3574867, places=4)

    def test_review_card(self):
        want = [0, 2, 11, 46, 163, 498, 0, 0, 2, 4, 7, 12, 21]
        s, d = fsrs.first(3)
        got = [0]
        for g in [3, 3, 3, 3, 3, 1, 1, 3, 3, 3, 3, 3]:
            s, d = fsrs.review(s, d, g, got[-1])
            got.append(0 if g == 1 else fsrs.interval(s))
        self.assertEqual(got, want)

    def test_repeated_easy_is_the_easiest_card(self):
        s, d = fsrs.first(4)
        for _ in range(9):
            s, d = fsrs.review(s, d, 4, 0)
        self.assertEqual(d, 1.0)

    def test_same_day_hard_does_not_weaken(self):
        s, d = fsrs.first(3)
        self.assertEqual(fsrs.review(s, d, 2, 0)[0], s)

    def test_strength_never_below_the_floor(self):
        s, d = fsrs.first(1)
        for _ in range(1000):
            s, d = fsrs.review(s, d, 1, 2)
        self.assertGreaterEqual(s, 0.001)
        self.assertLessEqual(d, 10)

    def test_ninety_percent_after_s_days(self):
        self.assertAlmostEqual(fsrs.recall(30, 30), 0.9)
        self.assertGreater(fsrs.interval(30, 0.8), fsrs.interval(30, 0.9))


class Vault(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        root = Path(self._tmp.name)
        self.vault = root / "vault"
        (self.vault / "99_System").mkdir(parents=True)
        self.cfg = {"paths": {"vault": self.vault}, "memory": {}}
        patch = mock.patch.object(memory.qwen, "STATE", root / "state")
        patch.start()
        self.addCleanup(self._tmp.cleanup)
        self.addCleanup(patch.stop)

    def add(self, q, body="an answer", kind="fact", **kw):
        return memory.add(self.cfg, "Physics", q, body, kind, **kw)

    def old(self, path):
        """As if he had saved the file a minute ago."""
        t = time.time() - 60
        os.utime(path, (t, t))

    def plan(self, n=0, **kw):
        return memory.plan(self.cfg, on(n), **kw)


class Files(Vault):
    def test_a_card_survives_the_round_trip(self):
        c = self.add("Which part of the tension is the same everywhere?", "The horizontal one.\n\n$T_x$ stays.", "fact",
                     source="[[Problems#^fact-23]]")
        got = memory.load(self.cfg)
        self.assertEqual([(x.id, x.q, x.body, x.kind, x.source, x.topic) for x in got],
                         [(c.id, c.q, "The horizontal one.\n\n$T_x$ stays.", "fact", "[[Problems#^fact-23]]", "Physics")])

    def test_an_answer_that_looks_like_the_frame_makes_no_second_card(self):
        c = self.add("Question one here please", "first\n### not a card\nkind:: problem\n^m-aaaaaa")
        got = memory.load(self.cfg)
        self.assertEqual([(x.id, x.kind) for x in got], [(c.id, "fact")])
        self.assertIn("not a card", got[0].body)

    def test_code_with_a_hash_is_part_of_the_answer(self):
        self.add("What does this print here", "```\n### x\n```\nnothing")
        self.assertEqual(len(memory.load(self.cfg)), 1)

    CODE = "```python\n# a comment\n### x\nprint(1)\n```"

    def test_a_question_with_code(self):
        a = self.add("What does this print, and why?", "", "hard", given=self.CODE)
        self.add("A second card in the file", "keep me")
        got = memory.load(self.cfg)[0]
        self.assertEqual((got.given, got.body, got.draft), (self.CODE, "", True))
        memory.answer(self.cfg, a.id, "1, because\nanswer::\nof print")
        got, other = memory.load(self.cfg)
        self.assertEqual((got.given, got.body, got.draft), (self.CODE, "1, because\n answer:\nof print", False))
        self.assertEqual(other.body, "keep me")
        self.assertNotEqual(got.text_hash, memory.Card(got.q, "", None, body=got.body).text_hash)       # other code = another card

    def test_an_open_code_block_does_not_swallow_the_next_card(self):
        self.add("Which loop is the faster one", "```\nfor x in y:")
        b = self.add("A second card in the file", "keep me")
        f = b.path
        f.write_text(f.read_text(encoding="utf-8").replace("for x in y:\n```", "for x in y:"), encoding="utf-8")        # he deleted the end in Obsidian
        self.assertEqual([c.body for c in memory.load(self.cfg)], ["```\nfor x in y:", "keep me"])

    def test_the_old_hashes_stay(self):
        """The log knows a card's text by this number, so it must not change for cards without code."""
        self.assertEqual(memory.Card("q", "d", None, body="a").text_hash, memory.hashlib.sha1(b"q\na").hexdigest()[:8])

    def test_answer_changes_only_its_card(self):
        a, b = self.add("First question of the file", ""), self.add("Second question of the file", "keep me")
        memory.answer(self.cfg, a.id, "my words")
        got = {c.id: c.body for c in memory.load(self.cfg)}
        self.assertEqual(got, {a.id: "my words", b.id: "keep me"})

    def test_cards_written_in_obsidian_get_an_id_once(self):
        f = memory.folder(self.cfg) / "Physics cards.md"
        f.parent.mkdir(parents=True)
        f.write_text("# Physics cards\n\nmy notes stay\n\n### Why is the sky blue?\nRayleigh\n\n### And a second one here?\nkind:: hard\nyes\n", encoding="utf-8")
        self.old(f)
        ids = [c.id for c in memory.load(self.cfg)]
        self.assertEqual(len(set(ids)), 2)
        self.assertEqual([c.id for c in memory.load(self.cfg)], ids)
        self.assertIn("my notes stay", f.read_text(encoding="utf-8"))

    def test_no_id_while_he_is_typing(self):
        f = memory.folder(self.cfg) / "Physics cards.md"
        f.parent.mkdir(parents=True)
        f.write_text("### Why is the sky", encoding="utf-8")
        self.assertEqual(memory.load(self.cfg), [])
        self.assertEqual(f.read_text(encoding="utf-8"), "### Why is the sky")

    def test_a_copied_card_gets_its_own_id_and_the_first_keeps_the_history(self):
        c = self.add("The original question is this")
        f = c.path
        f.write_text(f.read_text(encoding="utf-8") + f"\n### The copy with other words\nkind:: fact\n\nother\n^{c.id}\n", encoding="utf-8")
        self.old(f)
        got = memory.load(self.cfg)
        self.assertEqual(got[0].id, c.id)
        self.assertEqual(len({x.id for x in got}), 2)

    def test_bad_input(self):
        self.assertRaises(ValueError, self.add, "  ")
        self.assertRaises(ValueError, self.add, "A question that is fine", kind="poem")
        self.assertRaises(ValueError, memory.answer, self.cfg, "m-000000", "x")

    def test_topic_names_are_safe_file_names(self):
        c = memory.add(self.cfg, "../../etc/x: y", "Does the path stay inside here", "a")
        self.assertEqual(c.path.parent, memory.folder(self.cfg))


class Log(Vault):
    def test_undo_takes_the_answer_back(self):
        c = self.add("Which question is this one")
        n = memory.grade(self.cfg, c, 3, 10, on(0))
        memory.undo(self.cfg, n)
        self.assertEqual(memory.read_log(self.cfg), ([], 0))
        self.assertEqual(self.plan().cards[0].id, c.id)

    def test_a_torn_line_costs_only_that_line(self):
        c = self.add("Which question is this one")
        memory.grade(self.cfg, c, 3, 10, on(0))
        with open(memory.log_path(self.cfg), "a", encoding="utf-8") as f:
            f.write('{"n": "x", "day": "2026-12')                   # the laptop died here
        memory.grade(self.cfg, c, 3, 10, on(2))
        entries, bad = memory.read_log(self.cfg)
        self.assertEqual((len(entries), bad), (2, 1))

    def test_nonsense_lines_are_counted_not_used(self):
        memory.log_path(self.cfg).write_text('{"day": "2026-12-28", "id": "m-1", "g": 9}\n[]\nhello\n{"id": 5}\n\n', encoding="utf-8")
        self.assertEqual(memory.read_log(self.cfg), ([], 4))

    def test_after_midnight_is_still_the_evening(self):
        self.assertEqual(memory.learning_day(datetime(2026, 12, 29, 1, 30)), DAY)
        self.assertEqual(memory.learning_day(datetime(2026, 12, 29, 4, 0)), on(1))


class Today(Vault):
    def test_one_new_card_a_day(self):
        a, b = self.add("The first new question here"), self.add("The second new question here")
        self.assertEqual([c.id for c in self.plan().cards], [a.id])
        memory.grade(self.cfg, a, 3, 10, on(0))
        self.assertEqual(self.plan().cards, [])
        self.assertEqual([c.id for c in self.plan(1).cards], [b.id])

    def test_a_good_card_comes_back_on_its_day(self):
        c = self.add("When do I see you again")
        memory.grade(self.cfg, c, 3, 10, on(0))
        self.assertEqual(self.plan(1).cards, [])
        self.assertEqual([x.id for x in self.plan(2).cards], [c.id])

    def test_a_forgotten_card_stays_until_it_is_right(self):
        c = self.add("Why do I forget you")
        memory.grade(self.cfg, c, 1, 10, on(0))
        self.assertEqual([x.id for x in self.plan().cards], [c.id])
        memory.grade(self.cfg, c, 3, 10, on(0))
        self.assertEqual(self.plan().cards, [])
        self.assertEqual([x.id for x in self.plan(1).cards], [c.id])

    def test_drafts_are_never_asked(self):
        self.add("A question without an answer", "")
        p = self.plan()
        self.assertEqual((p.cards, len(p.drafts)), ([], 1))

    def many(self, n):
        self.cfg["memory"] = {"new_per_day": 99, "minutes": 999}
        cards = [self.add(f"Question number {i} of many", kind="hard") for i in range(n)]
        for c in cards:
            memory.grade(self.cfg, c, 3, 60, on(0))
        self.cfg["memory"] = {}
        return cards

    def test_the_time_limit_holds_and_new_cards_wait(self):
        self.many(15)
        new = self.add("A new one that has to wait", kind="hard")
        p = self.plan(5)
        self.assertEqual((len(p.cards), p.later), (10, 5))          # 10 minutes, 1 minute each
        self.assertNotIn(new.id, [c.id for c in p.cards])
        self.assertEqual(len(self.plan(5, extra=5).cards), 15)      # he wants to go on

    def test_time_already_used_counts(self):
        cards = self.many(15)
        for c in cards[:4]:
            memory.grade(self.cfg, c, 3, 60, on(5))
        self.assertEqual(len(self.plan(5).cards), 6)

    def test_most_forgotten_first(self):
        self.cfg["memory"] = {"new_per_day": 9}
        strong, weak = self.add("A strong card is this"), self.add("A weak card is this")
        memory.grade(self.cfg, strong, 4, 5, on(0))
        memory.grade(self.cfg, weak, 2, 5, on(0))
        self.assertEqual([c.id for c in self.plan(12).cards], [weak.id, strong.id])

    def test_a_long_card_fits_into_an_empty_day(self):
        self.cfg["memory"] = {"minutes": 3}
        c = self.add("Explain the whole thing please", kind="explain")
        self.assertEqual([x.id for x in self.plan().cards], [c.id])

    def test_a_card_he_keeps_forgetting_waits_until_it_is_rewritten(self):
        c = self.add("I will never learn this")
        n = 0
        memory.grade(self.cfg, c, 3, 10, on(0))
        for _ in range(5):
            n += 3
            memory.grade(self.cfg, c, 1, 10, on(n))
            memory.grade(self.cfg, c, 3, 10, on(n))
        p = self.plan(n + 9)
        self.assertEqual(([x.id for x in p.stuck], p.cards), ([c.id], []))
        memory.answer(self.cfg, c.id, "simpler words")
        p = self.plan(n + 9)
        self.assertEqual((p.stuck, [x.id for x in p.cards]), ([], [c.id]))

    def test_his_own_pace_after_five_answers(self):
        kinds = {"a": "hard"}
        slow = [{"id": "a", "s": 100}] * 4
        self.assertEqual(memory.paces(slow, kinds)["hard"], 60)
        self.assertEqual(memory.paces(slow + [{"id": "a", "s": 99999}], kinds)["hard"], 100)

    def test_a_deleted_card_with_history_does_no_harm(self):
        c = self.add("I will be deleted soon")
        memory.grade(self.cfg, c, 3, 10, on(0))
        c.path.unlink()
        self.assertEqual(self.plan(5).words, "")


class Problems(Vault):
    def setUp(self):
        super().setUp()
        self.clue = self.add("What tells you to change the frame", kind="clue", source="[[Kalda#^idea-7]]")
        self.fact = self.add("What is the biggest friction force", kind="fact", source="[[Kalda#Idea 7]]")
        self.other = self.add("A card about something else", kind="clue", source="[[Kalda#^idea-70]]")
        self.pr = self.add("PR 5, both limits", "", "problem", ideas="[[Kalda#^idea-7]], [[Kalda#^idea-8]]")

    def test_v5_rule(self):
        p = self.plan(0)
        self.assertEqual([x.id for x in p.problems], [self.pr.id])
        day = 0
        for gap in (14, 60):
            memory.mark(self.cfg, self.pr, "ok", today=on(day))
            self.assertEqual(self.plan(day + gap - 1).problems, [])
            self.assertEqual(len(self.plan(day + gap).problems), 1)
            day += gap
        memory.mark(self.cfg, self.pr, "ok", today=on(day))
        self.assertTrue(self.plan(day + 999).redos[self.pr.id].done)
        self.assertEqual(self.plan(day + 999).problems, [])

    def test_first_try_plus_three_days(self):
        q = self.add("Zhou W3 no. 4", "", "problem", first="2026-12-29 × I")
        self.assertNotIn(q.id, [c.id for c in memory.plan({**self.cfg, "memory": {"problems_per_day": 9}}, on(3)).problems])
        self.assertIn(q.id, [c.id for c in memory.plan({**self.cfg, "memory": {"problems_per_day": 9}}, on(4)).problems])

    def test_a_miss_starts_again(self):
        memory.mark(self.cfg, self.pr, "ok", today=on(0))
        memory.mark(self.cfg, self.pr, "hint", "A", today=on(14))
        self.assertEqual(self.plan(16).problems, [])
        r = self.plan(17).redos[self.pr.id]
        self.assertEqual((r.stage, r.due), (0, on(17)))

    def seen(self):
        for c in (self.clue, self.fact, self.other):
            memory.grade(self.cfg, c, 4, 5, on(0))

    def due(self):
        states = self.plan(1).states
        return {c.id: states[c.id].due for c in (self.clue, self.fact, self.other)}

    def test_letters_call_the_right_cards(self):
        self.seen()
        usual = self.due()
        for why, called in (("I", {self.clue.id}), ("K", {self.fact.id}), ("A", set()), ("T", set())):
            n, hit = memory.mark(self.cfg, self.pr, "fail", why, today=on(1))
            self.assertEqual({c.id for c in hit}, called, why)
            self.assertEqual({i for i, d in self.due().items() if d != usual[i]}, called, why)
            self.assertTrue(all(self.due()[i] == on(2) for i in called))
            memory.undo(self.cfg, n)
        self.assertEqual(self.due(), usual)

    def test_a_solved_problem_reviews_its_cards(self):
        self.seen()
        usual = self.due()
        memory.mark(self.cfg, self.pr, "ok", today=on(6))
        now = self.due()
        self.assertGreater(now[self.clue.id], usual[self.clue.id])
        self.assertGreater(now[self.fact.id], usual[self.fact.id])
        self.assertEqual(now[self.other.id], usual[self.other.id])

    def test_a_new_card_that_a_problem_needs_jumps_the_queue(self):
        self.assertEqual(self.plan(1).cards[0].id, self.clue.id)
        memory.mark(self.cfg, self.pr, "fail", "K", today=on(0))
        self.assertEqual(self.plan(1).cards[0].id, self.fact.id)

    def test_one_problem_a_day_and_the_most_overdue_first(self):
        late = self.add("An old one that waits", "", "problem", first="2026-12-01")
        p = self.plan(0)
        self.assertEqual(([c.id for c in p.problems], p.waiting), ([late.id], 2))
        memory.mark(self.cfg, late, "ok", today=on(0))
        self.assertEqual(self.plan(0).problems, [])

    def test_a_first_try_is_not_todays_redo(self):
        q = self.add("Zhou W3 no. 4", "", "problem", ideas="[[Kalda#^idea-7]]")
        memory.mark(self.cfg, q, "fail", "I", today=on(0), first=True)
        p = self.plan(0)
        self.assertEqual((p.solved, [c.id for c in p.problems]), (0, [self.pr.id]))
        self.assertEqual(p.redos[q.id].due, on(3))

    def test_a_miss_needs_a_letter(self):
        self.assertRaises(ValueError, memory.mark, self.cfg, self.pr, "fail")
        self.assertRaises(ValueError, memory.mark, self.cfg, self.pr, "great")

    def test_replay_gives_the_same_plan_every_time(self):
        self.seen()
        memory.mark(self.cfg, self.pr, "ok", today=on(6))
        entries, _ = memory.read_log(self.cfg)
        self.assertEqual(memory.replay(entries)[0], memory.replay(entries)[0])


class Coming(Vault):
    NO_REST = staticmethod(lambda d: False)

    def days(self, n, **kw):
        return memory.forecast(self.cfg, self.plan(), n, **{"rest": self.NO_REST, **kw})

    def test_the_forecast_is_what_really_happens(self):
        """Live the days with only right answers: every day must look like the forecast said."""
        for i in range(12):
            self.add(f"Question number {i} of twelve", kind=("hard", "fact")[i % 2], source=f"[[K#^idea-{i}]]")
        for i in range(3):
            self.add(f"PR {i}", "", "problem", ideas=f"[[K#^idea-{i}]]")
        told = self.days(40)
        for n, d in enumerate(told):
            p = self.plan(n)
            self.assertEqual(([c.id for c in p.cards], [c.id for c in p.problems]), ([c.id for c in d.cards], [c.id for c in d.problems]), d.day)
            for c in p.cards:
                memory.grade(self.cfg, c, 3, 0, on(n))
            for c in p.problems:
                memory.mark(self.cfg, c, "ok", today=on(n), cards=p.all)

    def test_a_rest_day_moves_the_work(self):
        c = self.add("Which question is this one")
        days = self.days(3, rest=lambda d: d == DAY)
        self.assertEqual([(d.rest, [x.id for x in d.cards]) for d in days], [(True, []), (False, [c.id]), (False, [])])

    def test_it_changes_nothing(self):
        c = self.add("Which question is this one")
        memory.grade(self.cfg, c, 3, 5, on(0))
        p = self.plan()
        before = (p.states[c.id].due, len(p.states[c.id].past), len(p.log))
        memory.forecast(self.cfg, p, 30, self.NO_REST)
        self.assertEqual((p.states[c.id].due, len(p.states[c.id].past), len(p.log)), before)

    def test_the_four_choices_are_what_the_answer_does(self):
        for old in (False, True):
            for g in (1, 2, 3, 4):
                c = self.add(f"Question for grade {g} {old}")
                if old:
                    memory.grade(self.cfg, c, 3, 5, on(-3))
                told = memory.choices(self.cfg, self.plan(), c)[g]
                memory.grade(self.cfg, c, g, 5, on(0))
                self.assertEqual((self.plan().states[c.id].due - DAY).days, told, (old, g))

    def test_streak(self):
        c = self.add("Which question is this one")
        self.assertEqual(memory.streak(self.plan(), self.NO_REST), 0)
        for n in (0, 1, 3):
            memory.grade(self.cfg, c, 3, 5, on(n))
        self.assertEqual(memory.streak(self.plan(4), self.NO_REST), 1)              # today still has time
        self.assertEqual(memory.streak(self.plan(4), lambda d: d == on(2)), 3)      # a rest day is no gap
        self.assertEqual(memory.streak(self.plan(5), self.NO_REST), 0)
        self.assertEqual(memory.streak(self.plan(5), lambda d: True), 3)            # and this must end


NOTE = """# PR 5 – Block
**Problem.** Find it.
> [!tip] Idea 7
> Change the frame.

^idea-7

# PR 6 – Box
> [!warning] Disputed
> A sign.

^idea-9
### Fact 16 – Amontons' law
$F = \\mu N$
### Fact 17
next
"""


class Subjects(Vault):
    def put(self, topic, n, body="yes"):
        return [memory.add(self.cfg, topic, f"{topic} question number {i}", body, "fact") for i in range(n)]

    def test_new_cards_take_turns(self):
        self.cfg["memory"] = {"order": ["Physics", "CS"]}
        for topic in ("Business", "CS", "Physics"):
            self.put(topic, 3)
        seen = []
        for n in range(9):
            new = [c for c in self.plan(n).cards if c.id not in self.plan(n).states]
            self.assertEqual(len(new), 1)
            seen.append(new[0].topic)
            for c in self.plan(n).cards:
                memory.grade(self.cfg, c, 3, 5, on(n))
        self.assertEqual(seen, ["Physics", "CS", "Business"] * 3)

    def test_two_new_cards_a_day_are_from_two_subjects(self):
        self.cfg["memory"] = {"new_per_day": 2}
        self.put("CS", 3), self.put("Business", 1)
        self.assertEqual([c.topic for c in self.plan().cards], ["Business", "CS"])

    def test_the_next_answer_comes_from_the_subject_that_waits_longest(self):
        self.cfg["memory"] = {"order": ["CS"]}
        done = self.put("CS", 1)[0]
        self.put("CS", 2, ""), self.put("Business", 1, "")
        self.assertFalse(self.plan().write)                     # today's new card has an answer
        self.assertEqual([c.topic for c in self.plan().drafts], ["Business", "CS", "CS"])
        memory.grade(self.cfg, done, 3, 5, on(0))
        self.assertFalse(self.plan().write)                     # one new card a day is enough
        self.assertTrue(self.plan(1).write)
        self.assertEqual(self.plan(1).drafts[0].topic, "Business")

    def test_one_subject_only(self):
        self.cfg["memory"] = {"new_per_day": 5}
        cs = self.put("CS", 2)
        self.put("Business", 2), self.put("Business", 1, "")
        a = memory.add(self.cfg, "cs", "Merge sort from memory", kind="problem")
        b = memory.add(self.cfg, "", "PR 5, both limits", kind="problem")
        self.assertEqual((a.topic, b.topic, a.path), ("CS", "Physics", b.path))
        p = memory.plan(self.cfg, DAY, only="CS")
        self.assertEqual(([c.id for c in p.cards], [c.id for c in p.problems], p.drafts), ([c.id for c in cs], [a.id], []))
        self.assertEqual({c.topic for c in memory.load(self.cfg)}, {"CS", "Business", "Physics"})

    def test_a_subject_has_one_name(self):
        self.put("CS", 1)
        self.assertEqual(memory.add(self.cfg, " cs ", "Which sort is stable").topic, "CS")
        self.assertEqual(memory.subjects(self.cfg), ["CS"])

    def test_add_from_the_terminal(self):
        with mock.patch.object(memory.aglow, "load_config", return_value=self.cfg), mock.patch("builtins.print") as said:
            self.assertEqual(memory.main(["add", "Business", "Why can a firm with profit run out of cash?", "--kind", "clue"]), 0)
            self.assertRaises(SystemExit, memory.main, ["add", "Business", "Why is this wrong here?", "--kind"])
            self.assertEqual(memory.main(["status"]), 0)
        c, = memory.load(self.cfg)
        self.assertEqual((c.topic, c.kind, c.draft), ("Business", "clue", True))
        self.assertIn("  Business     1 no answer", [x.args[0] for x in said.call_args_list])


class Check(Vault):
    def setUp(self):
        super().setUp()
        f = self.vault / "03_Knowledge" / "Kalda.md"
        f.parent.mkdir()
        f.write_text(NOTE, encoding="utf-8")

    def look(self, q="Why does the frame help here", **kw):
        c = self.add(q, **kw)
        return " / ".join(memory.look(self.cfg, c, memory.load(self.cfg)))

    def test_what_code_sees(self):
        self.assertEqual(self.look(source="[[Kalda#^idea-7]]"), "")
        self.assertIn("yes/no", self.look("Is friction bigger than N here"))
        self.assertIn("already", self.look("why does the frame help here?"))
        self.assertIn("two cards", self.look("What are all of these things", body="word " * 61))
        self.assertIn("is not there", self.look("Which place is this one", source="[[Nowhere]]"))
        self.assertIn("is not there", self.look("Which place is that one", source="[[Kalda#^idea-99]]"))
        self.assertIn("disputed", self.look("What is wrong with this one", source="[[Kalda#^idea-9]]"))

    def test_passage_is_only_its_section(self):
        c = self.add("What is the biggest friction force", source="[[Kalda#Fact 16]]")
        self.assertEqual(memory.passage(self.cfg, c), "### Fact 16 – Amontons' law\n$F = \\mu N$")

    def test_a_file_of_a_hub(self):
        """Engineering notes live outside the vault: a file link with a heading, spaces as %20."""
        hub = Path(self._tmp.name) / "my hub"
        hub.mkdir()
        f = hub / "phase 0.md"
        f.write_text("## 7. Latches\nold\n## 8. Clock and flip-flop\nIt copies D.\n## 9. Next\n", encoding="utf-8")
        link = f"[handbook]({f.as_uri()}#8.%20Clock%20and%20flip-flop)"
        c = self.add("What does a flip-flop do that a latch does not", source=link)
        self.assertEqual(memory.passage(self.cfg, c), "## 8. Clock and flip-flop\nIt copies D.")
        self.assertEqual(memory.note_file(self.cfg, c), f)
        self.assertEqual(memory.look(self.cfg, c), [])
        with mock.patch.object(memory.qwen, "PRIVATE", [hub]):
            self.assertIsNone(memory.passage(self.cfg, c))
        (hub / "Notes.pdf.txt").write_text("page 1\nWhat is a limit?\nIt is\nclose", encoding="utf-8")
        c.source = memory.link(f"{hub}/Notes.pdf.txt#What is a limit?")
        self.assertEqual(memory.passage(self.cfg, c), "What is a limit?\nIt is\nclose")
        c.source = memory.link(f"{hub}/Notes.pdf.txt#Nowhere")
        self.assertIsNone(memory.passage(self.cfg, c))
        c.source = memory.link(f"{f}#8. Clock and flip-flop, Kalda#Idea 7, [[Other]]")
        self.assertEqual(memory.passage(self.cfg, c), "## 8. Clock and flip-flop\nIt copies D.")
        self.assertTrue(c.source.endswith("), [[Kalda#Idea 7]], [[Other]]"))
        c.source = f"[x]({hub.as_uri()}/photo.png)"
        self.assertIsNone(memory.note_file(self.cfg, c))

    def test_a_problem_is_shown_without_its_solution(self):
        (self.vault / "03_Knowledge" / "Two.md").write_text(
            "# PR 1 – Rod\n\n**Problem.** Find the angle.\n\n![[fig-1.png]]\n*A rod*\n\n**What is it?**\n\n> [!tip] Idea 1\n> secret\n\n**Solution.**\nsecret\n", encoding="utf-8")
        pic = self.vault / "99_System" / "Attachments" / "x" / "fig-1.png"
        pic.parent.mkdir(parents=True)
        pic.write_bytes(b"")
        c = self.add("PR 1", "", "problem", source="[[Two#PR 1 – Rod]]")
        self.assertEqual(memory.statement(self.cfg, c), ("**Problem.** Find the angle.\n\n**What is it?**", pic))
        c.source = ""
        self.assertEqual(memory.statement(self.cfg, c), ("", None))

    def test_private_notes_are_never_read(self):
        f = self.vault / "06_Private" / "Diary.md"
        f.parent.mkdir()
        f.write_text("secret", encoding="utf-8")
        c = self.add("What did I write there today", source="[[Diary]]")
        self.assertIsNone(memory.passage(self.cfg, c))
        with mock.patch.object(memory.qwen, "PRIVATE", [f.parent]):
            c.source = "[[06_Private/Diary]]"
            self.assertIsNone(memory.passage(self.cfg, c))

    def test_qwen_looks_once_at_every_answer(self):
        a = self.add("Why does the frame help here", source="[[Kalda#^idea-7]]")
        self.add("A draft has no answer yet", "")
        asked = []

        def chat(prompt, **kw):
            asked.append(prompt)
            return '{"verdict": "look again", "hint": "Look at the direction."}', ""
        done = memory.check(self.cfg, memory.load(self.cfg), chat)
        self.assertEqual([(c.id, r["verdict"], r["hint"]) for c, r in done], [(a.id, "look again", "Look at the direction.")])
        self.assertIn("Change the frame.", asked[0])
        self.assertEqual(memory.check(self.cfg, memory.load(self.cfg), chat), [])
        memory.answer(self.cfg, a.id, "better words")
        self.assertEqual(len(memory.check(self.cfg, memory.load(self.cfg), chat)), 1)

    def test_a_strange_answer_of_the_model_is_not_a_verdict(self):
        self.add("Why does the frame help here")
        done = memory.check(self.cfg, memory.load(self.cfg), lambda p, **kw: ("I think it is great", ""))
        self.assertEqual(done[0][1]["verdict"], "not sure")


class Reminder(Vault):
    EVENING = datetime(2026, 12, 28, 20, 30)

    def test_once_a_day_and_only_when_something_is_left(self):
        sent = []
        send = lambda *a: sent.append(a)
        self.assertEqual(memory.remind(self.cfg, self.EVENING, send), "nothing due")
        c = self.add("Will you remind me today")
        self.assertEqual(memory.remind(self.cfg, datetime(2026, 12, 28, 7, 0), send), "too early")
        self.assertEqual(memory.remind(self.cfg, self.EVENING, send), "reminded: 1 card")
        self.assertEqual(memory.remind(self.cfg, self.EVENING, send), "already reminded")
        memory.grade(self.cfg, c, 3, 10, on(0))
        self.assertEqual(memory.remind(self.cfg, self.EVENING, send), "nothing due")
        self.assertEqual(len(sent), 1)

    def test_it_asks_for_an_answer_when_no_new_card_is_ready(self):
        sent = []
        self.add("What does `x = y` copy here, and why?", "")
        self.assertEqual(memory.remind(self.cfg, self.EVENING, lambda *a: sent.append(a)), "reminded: one answer to write")
        self.assertEqual(sent, [("Memory: one answer to write", "To write: Physics: What does x = y copy here, and why?\nOpen aglow and press =")])

    def test_not_on_a_rest_day(self):
        self.add("Will you remind me today")
        with mock.patch.object(memory.aglow, "read_physics_today", return_value={"do": "Full rest."}):
            self.assertEqual(memory.remind(self.cfg, self.EVENING, lambda *a: self.fail("sent")), "rest day")
            self.assertIsNone(memory.brief(self.cfg, DAY))

    def test_a_failed_notification_is_tried_again(self):
        self.add("Will you remind me today")
        with self.assertRaises(OSError):
            memory.remind(self.cfg, self.EVENING, mock.Mock(side_effect=OSError))
        self.assertEqual(memory.remind(self.cfg, self.EVENING, lambda *a: None), "reminded: 1 card")

        self.assertEqual(memory.remind(self.cfg, datetime(2026, 12, 29, 20, 30), lambda *a: False), "the notification did not work")
        self.assertEqual(memory.remind(self.cfg, datetime(2026, 12, 29, 20, 30), lambda *a: True), "reminded: 1 card")

    @unittest.skipIf(memory.machine.WINDOWS, "systemd")
    def test_timer_files(self):
        calls = []
        with mock.patch.object(memory, "UNITS", Path(self._tmp.name) / "units"):
            memory.timer(self.cfg, True, lambda *a: calls.append(a))
            self.assertIn("OnCalendar=*-*-* 20:30:00", (memory.UNITS / "aglow-tui-memory.timer").read_text(encoding="utf-8"))
            memory.timer(self.cfg, False, lambda *a: calls.append(a))
            self.assertEqual(list(memory.UNITS.iterdir()), [])
            with self.assertRaises(ValueError):
                memory.timer({**self.cfg, "memory": {"remind": "evening"}}, True, lambda *a: None)
        self.assertEqual(calls[1], ("enable", "--now", "aglow-tui-memory.timer"))

    def test_new_time_for_the_reminder(self):
        root, run = Path(self._tmp.name) / "system", lambda *a: None
        root.mkdir()
        conf = root / "config.toml"
        conf.write_text('[memory]\nminutes = 10\nremind = "20:30"         # one notification\n', encoding="utf-8")
        with mock.patch.object(memory, "UNITS", Path(self._tmp.name) / "units"), mock.patch.object(memory.aglow.place, "CONFIG", root):
            self.assertIsNone(memory.reminder(self.cfg))
            memory.set_reminder(self.cfg, "7:05", run)
            self.assertEqual(memory.reminder(self.cfg), "07:05")
            self.assertEqual(conf.read_text(encoding="utf-8"), '[memory]\nminutes = 10\nremind = "07:05"         # one notification\n')
            self.assertIn("07:05:00", memory.clock_file().read_text(encoding="utf-16" if memory.machine.WINDOWS else "utf-8"))
            for bad in ("25:00", "8", "in the evening"):
                self.assertRaises(ValueError, memory.set_reminder, self.cfg, bad, run)
            self.assertEqual(memory.reminder(self.cfg), "07:05")
            memory.set_reminder(self.cfg, "", run)
            self.assertIsNone(memory.reminder(self.cfg))

    def test_brief(self):
        self.assertIsNone(memory.brief(self.cfg, DAY))
        c = self.add("Will you remind me today", kind="hard")
        self.add("A question without an answer", "")
        self.assertEqual(memory.brief(self.cfg, DAY), "- **Memory:** 1 card, about 1 min (`aglow`, key `=`)")
        memory.grade(self.cfg, c, 3, 10, on(0))
        self.assertEqual(memory.brief(self.cfg, DAY), "- **Memory:** done for today ✓")
        self.assertEqual(memory.brief(self.cfg, on(1)), "- **Memory:** one answer to write: Physics (`aglow`, key `=`)")

    def test_week(self):
        self.assertIsNone(memory.week(self.cfg, DAY))
        c = self.add("Will you remind me today")
        pr = self.add("PR 5, both limits", "", "problem")
        for n, g in ((0, 3), (2, 1), (2, 3), (4, 3)):
            memory.grade(self.cfg, c, g, 30, on(n))
        memory.mark(self.cfg, pr, "fail", "I", 600, on(1))
        self.assertEqual(memory.week(self.cfg, DAY), "- **Memory:** 1 of 2 cards remembered (50 %) · 0 of 1 problems ✓ · mistakes: I ×1 · 12 min")


if __name__ == "__main__":
    unittest.main()
