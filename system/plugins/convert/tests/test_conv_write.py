"""Tests for conv_write.py. No model calls: `chat` is a fake that returns prepared answers."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from pack import PACK

from aglow_plugin_convert import conv_common as cc
from aglow_plugin_convert import conv_write as w


def block(text, source="a.md", **kw):
    return {"source": source, "page": None, "reader": "text", "text": text, "confidence": "high", "uncertain": [],
            "page_image": None, **kw}


def replies(*answers):
    """A chat that gives these answers in turn and remembers the prompts."""
    left, prompts = list(answers), []

    def chat(prompt, **kw):
        prompts.append(prompt)
        return left.pop(0), "meta"
    chat.prompts = prompts
    return chat


class PlanTests(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(w, "folders", return_value=["04_Sources", "03_Knowledge/Physics"])
        p.start()
        self.addCleanup(p.stop)
        self.read = {"blocks": [block("one"), block("two", "b.md"), block("three", "c.md")], "figures": []}

    def test_every_source_lands_in_one_note(self):
        chat = replies('{"notes": [{"title": "Plates: a/b", "folder": "03_Knowledge/Physics", "tags": ["Physics", "E field", "7"], "sources": [1, 9]},'
                       '{"title": "Other", "folder": "../../etc", "sources": [1, 2]}]}')
        notes = w.plan(self.read, chat=chat)
        self.assertEqual([n["blocks"] for n in notes], [[1], [2, 3]])  # 3 was forgotten by the model, 1 was used twice
        self.assertEqual(notes[0]["title"], "Plates a b")
        self.assertEqual(notes[0]["tags"], ["physics", "e-field"])
        self.assertEqual(notes[1]["folder"], "04_Sources")  # not on the list

    def photo(self, n, text, **kw):
        return block(text, f"IMG_{n}.jpg", page_image=f"pages/{n}.jpg", **kw)

    def test_units_cut_a_page_and_go_on_over_pages(self):
        got = w.with_units([self.photo(1, "PR 12\nblock"), self.photo(2, "N = mg\n\n**pr13**\nball {{fig-1}}", uncertain=["N", "ball", "zz"]),
                            self.photo(3, "x = 3"), block("typed", "a.md"), block("Lab #4: springs\nEx 2.5 cm\nProblem 3 = 5", "b.md")])
        self.assertEqual([b["unit"] for b in got], ["PR 12", "probably PR 12", "PR 13", "probably PR 13", "", "Lab 4"])
        self.assertEqual(got[1]["text"] + got[2]["text"], "N = mg\n\n**pr13**\nball {{fig-1}}")      # nothing is lost
        self.assertEqual((got[1]["uncertain"], got[2]["uncertain"]), (["N", "zz"], ["ball"]))

    def test_his_numbers_stay_in_the_titles(self):
        read = {"blocks": w.with_units([self.photo(1, "PR 12\na"), self.photo(2, "PR 13\nb"), self.photo(3, "c")])}
        answer = '{"notes": [{"title": "Incline", "sources": [1]}, {"title": "PR 13 – Tower", "sources": [2, 3]}]}'
        chat = replies(answer, '{"notes": [{"title": "Exercises", "sources": [1, 2, 3]}]}')
        self.assertEqual([n["title"] for n in w.plan(read, chat=chat)], ["PR 12 – Incline", "PR 13 – Tower"])
        self.assertIn('unit="probably PR 13"', chat.prompts[0])
        self.assertEqual([n["title"] for n in w.plan(read, chat=chat)], ["Exercises"])

    def test_notebook_out_of_order(self):
        """PR 4, PR 17, the end of PR 4, PR 5 with the start of PR 6, the end of 6, and a page about something else."""
        x = " words" * 60
        texts = ["Fact 1: F = ma" + x, "pr 4\nblock" + x, "pr 17\nrope" + x, "second way" + x, "pr5\na" + x + "\n\npr6\nb" + x,
                 "b)" + x, "Dimensional analysis" + x]
        blocks = w.with_units([self.photo(i, t) for i, t in enumerate(texts, 1)])
        self.assertEqual(w.notebook(blocks), ["PR 4", "PR 17", "PR 5", "PR 6"])
        chat = replies('{"why": "", "answer": "B"}', '{"answer": "A"}', '{"answer": "X"}',
                       '{"folder": "03_Knowledge/Physics", "parts": [{"name": "PR 4", "title": "PR 4: Sliding block", "tags": ["Friction"]}]}',
                       '{"notes": [{"title": "Laws", "folder": "x", "sources": [1]}, {"title": "Dimensions", "sources": [2]}]}')
        notes = w.plan_notebook({"blocks": blocks}, w.notebook(blocks), "My book", chat)
        self.assertIn("CANDIDATE A: PR 17", chat.prompts[0])
        self.assertIn("CANDIDATE B: PR 4", chat.prompts[0])
        self.assertEqual([(n["title"], n["blocks"]) for n in notes],
                         [("Laws", [1]), ("Dimensions", [8]), ("PR 4 – Sliding block", [2, 4]), ("PR 5 – My book", [5]),
                          ("PR 6 – My book", [6, 7]), ("PR 17 – My book", [3])])
        self.assertEqual({n["folder"] for n in notes}, {"03_Knowledge/Physics/My book"})
        self.assertEqual(sorted(b for n in notes for b in n["blocks"]), list(range(1, len(blocks) + 1)))

    def test_his_numbering_is_kept(self):
        source = "Fact 1:\nF = ma\n\nidea 12: use symmetry\n\nMethod 2 (virtual work)\n\nfrom fact 9 it follows"
        self.assertEqual(w.lost_labels(source, "## Newton\n\nF = ma, symmetry"), ["Fact 1", "Idea 12", "Method 2"])
        self.assertEqual(w.lost_labels(source, "### Fact 1: Newton\n> [!tip] **Idea 12.** symmetry\n\nmethod 2"), [])
        self.assertEqual(w.lost_labels("Fact 1: a", "**Fact 11.** a"), ["Fact 1"])
        chat = replies("## Newton\n\nF = ma and use symmetry, virtual work, it follows",
                       "## Fact 1\n\nF = ma, idea 12: use symmetry, method 2: virtual work, fact 9")
        text, gone = w.write_chunk("T", [(1, block(source))], 1, 1, [], "x", [], "", chat)
        self.assertIn("Fact 1, Idea 12, Method 2", chat.prompts[1])
        self.assertEqual((text[:9], gone), ("## Fact 1", []))

    def test_running_numbers_show_the_place(self):
        """The second solution of PR 4 defines ideas 5 and 6; the photo before it is PR 17 with idea 24."""
        x = " words" * 60
        texts = ["pr 2\nIdea 4: a" + x, "pr 4\nblock" + x, "pr 17\nidea 24: b" + x, "Idea 5: c\n\nidea 6: d\n\nusing idea 3" + x,
                 "pr 5\nidea 7: e" + x, "pr 18\nidea 25: f" + x]
        blocks = w.with_units([self.photo(i, t) for i, t in enumerate(texts, 1)])
        home = {k: b["unit"] for k, b in enumerate(blocks) if not b["unit"].startswith("probably")}
        self.assertEqual(w.between(blocks, home, 3), (2, 5))
        self.assertEqual(w.continues(blocks, home, 3, replies()), "PR 4")               # certain: Qwen is not asked
        blocks[2]["text"] = "pr 17\nno idea"                                         # numbers that contradict: not used
        blocks[4]["text"] = "pr 5\nidea 3: e"
        self.assertEqual(w.between(blocks, home, 3), (2, 18))
        blocks[0]["text"] = "pr 2\nidea 9: e"
        self.assertEqual(w.between(blocks, home, 3), (None, None))

    def test_a_stopped_run_goes_on(self):
        blocks, part, saves = self.misread(), {}, []
        made = []
        def note(item, read, feedback="", chat=None, find=None):
            if len(made) == 3:
                raise KeyboardInterrupt                                                  # the laptop is switched off
            made.append(item["title"])
            return {"title": item["title"], "sources": [read["blocks"][i - 1]["source"] for i in item["blocks"]], "warnings": []}
        chat = replies('{"same": false}', "{}")
        with mock.patch.object(w, "write_note", note):
            with self.assertRaises(KeyboardInterrupt):
                w.write_job({"blocks": blocks}, "B", chat=chat, part=part, save=lambda: saves.append(json.dumps(part)))
            again = json.loads(saves[-1])
            made.clear()
            made_before = [n["title"] for n in again["notes"].values()]
            with mock.patch.object(w, "write_note", lambda item, *a: made.append(item["title"]) or {"title": item["title"], "sources": [
                    "x"], "warnings": []}):
                fresh = {"blocks": self.misread()}
                out = w.write_job(fresh, "B", chat=replies(), part=again)                # nothing is asked again
        self.assertEqual(len(made_before), 3)
        self.assertEqual([n["title"] for n in out["notes"]], [f"PR {n} – B" for n in range(1, 9)])
        self.assertEqual(made, [f"PR {n} – B" for n in range(4, 9)])
        self.assertTrue(fresh["blocks"][5]["text"].startswith("pr 7\n"))                 # the corrected label is kept

    def misread(self, unsure_first=False):
        x = " words" * 60
        blocks = [self.photo(i, t + x) for i, t in enumerate(["pr 1\n", "pr 4\nblock", "pr 2\n", "pr 3\n", "pr 5\nend\n\npr 6\n",
                                                                "pr 4\ncart", "pr 8\n"], 1)]
        blocks[1 if unsure_first else 5]["uncertain"] = ["pr 4"]
        return blocks

    def test_misread_label(self):
        blocks = self.misread()
        said = w.settle_labels(blocks, replies('{"why": "cart, block", "same": false}'))
        self.assertTrue(blocks[5]["text"].startswith("pr 7\ncart"))
        self.assertTrue(blocks[1]["text"].startswith("pr 4\nblock"))
        self.assertIn("taken as PR 7", said[blocks[5]["source"]])
        self.assertEqual(w.settle_labels(blocks, replies()), {})                        # settled: nothing left to ask
        blocks = self.misread(unsure_first=True)
        w.settle_labels(blocks, replies('{"same": false}'))
        self.assertTrue(blocks[1]["text"].startswith("pr 7\nblock"))

    def test_same_label_twice_can_be_right(self):
        for answer in ('{"same": true}', "nonsense", "[1]"):
            blocks = self.misread()
            self.assertEqual(w.settle_labels(blocks, replies(answer)), {})
            self.assertTrue(blocks[5]["text"].startswith("pr 4\ncart"))

    def test_misread_label_with_two_gaps(self):
        blocks = [b for b in self.misread() if "pr 3" not in b["text"]]
        w.settle_labels(blocks, replies('{"same": false}'))
        self.assertTrue(blocks[4]["text"].startswith("pr 7\n"))                        # PR 8 follows
        said = w.settle_labels(blocks := [b for b in self.misread() if "pr 3" not in b["text"]][:4] + [self.photo(9, "pr 9\n" + "x " * 200), self.photo(6, "pr 4\ncart" + " x" * 200)],
                               replies('{"same": false}'))
        self.assertTrue(blocks[5]["text"].startswith("pr 4\n"))
        self.assertIn("check its number", said[blocks[5]["source"]])

    def test_bad_answers_never_lose_a_page(self):
        x = " words" * 60
        blocks = w.with_units([self.photo(i, t + x) for i, t in enumerate(["pr 1\n", "pr 2\n", "more", "pr 3\n"], 1)])
        for bad in ("nonsense", '{"answer": "E"}', "[]", '{"answer": null}'):
            notes = w.plan_notebook({"blocks": blocks}, w.notebook(blocks), "B", replies(bad, bad))
            self.assertEqual([(n["title"], n["blocks"], n["folder"]) for n in notes],
                             [("PR 1 – B", [1], "04_Sources/B"), ("PR 2 – B", [2, 3], "04_Sources/B"), ("PR 3 – B", [4], "04_Sources/B")])

    def test_what_is_a_notebook(self):
        long = lambda *t: w.with_units([self.photo(i, x + " word" * 60) for i, x in enumerate(t)])
        self.assertEqual(w.notebook(long("pr 1\n", "pr 2\n")), [])                        # two: the normal plan
        self.assertEqual(w.notebook(long("pr 1\n", "lesson 2\n", "pr 3\n")), [])         # mixed kinds
        self.assertEqual(w.notebook(w.with_units([block("Ex 1. 3 km\nEx 2. 5 g\nEx 3. 2 h")])), [])  # short exercises

    def test_bad_answer_gives_one_note(self):
        for bad in ("no idea", "[]", '{"notes": "x"}', '{"notes": [5]}', "[1, 2]"):
            notes = w.plan(self.read, hint="My topic", chat=replies(bad))
            self.assertEqual([(n["title"], n["blocks"]) for n in notes], [("My topic", [1, 2, 3])], bad)


class SplitTests(unittest.TestCase):
    def test_chunks_keep_everything(self):
        text = "\n\n".join(f"Paragraph {i} " + "word " * 80 for i in range(60))
        chunks = w.split_chunks([(1, block(text)), (2, block("small"))], size=3000)
        self.assertGreater(len(chunks), 5)
        self.assertEqual("".join(b["text"] for c in chunks for _, b in c), text + "small")
        self.assertTrue(all(sum(len(b["text"]) for _, b in c) <= 3000 for c in chunks))

    def test_text_without_breaks(self):
        chunks = w.split_chunks([(1, block("x" * 7000))], size=3000)
        self.assertEqual(sum(len(b["text"]) for c in chunks for _, b in c), 7000)


class WriteTests(unittest.TestCase):
    def test_missing_numbers_trigger_one_retry(self):
        src = "Length 12.5 m, mass 340 g, time 77 s, angle 45 deg"
        chat = replies("Length 12.5 m only, and some more words here", "Length 12.5 m, mass 340 g, time 77 s, angle 45 deg.")
        text, gone = w.write_chunk("T", [(1, block(src))], 1, 1, [], "04_Sources", [], "", chat)
        self.assertEqual(gone, [])
        self.assertIn("340", chat.prompts[1])

    def test_worse_retry_is_not_used(self):
        src = "Values 11 22 33 44 55 66 and words"
        text, gone = w.write_chunk("T", [(1, block(src))], 1, 1, [], "04_Sources", [], "", replies("Values 11 22 33 are here", "nothing"))
        self.assertEqual(text, "Values 11 22 33 are here")
        self.assertEqual(gone, ["44", "55", "66"])

    def test_empty_twice_raises(self):
        with self.assertRaises(RuntimeError):
            w.write_chunk("T", [(1, block("text"))], 1, 1, [], "04_Sources", [], "", replies("", ""))

    def test_gap_rule_depends_on_the_folder(self):
        for folder, rule in (("03_Knowledge/Physics", "GAPS: this is a subject he is learning"), ("03_Knowledge/IT/DRF", w.ADDED)):
            chat = replies("text text")
            w.write_chunk("T", [(1, block("text"))], 1, 1, [], folder, [], "", chat)
            self.assertIn(rule, chat.prompts[0])
        self.assertFalse(w.is_learning("03_Knowledge/IB2"))

    def test_a_cut_page_gives_each_note_its_own_figures(self):
        page = block("PR 12\nblock {{fig-1}}\n\nPR 13\nball {{fig-2}}", "IMG_1.jpg", page_image="pages/1.jpg")
        figures = [{"id": f"fig-{i}", "file": f"figs/{i}.png", "caption": "", "source": "IMG_1.jpg", "page": 1, "whole_page": False}
                   for i in (1, 2)]
        read = {"blocks": w.with_units([page, block("more", "IMG_2.jpg", page_image="pages/2.jpg")]), "figures": figures}
        with mock.patch.object(w, "find_related", return_value=([], [])), mock.patch.object(w, "audit", return_value=[]):
            for blocks, fig, pages in (([1], "figs/1.png", ["pages/1.jpg"]), ([2, 3], "figs/2.png", ["pages/1.jpg", "pages/2.jpg"])):
                item = {"title": "T", "folder": "04_Sources", "tags": [], "blocks": blocks}
                text = " ".join(read["blocks"][i - 1]["text"] for i in blocks)
                n = w.write_note(item, read, chat=replies(text, text, text))
                self.assertEqual((n["figures"], n["pages"]), ([fig], pages))
                self.assertEqual(n["body"].count("![["), 1)

    def test_doubts_of_the_author_are_not_lost(self):
        src = "F = q^2 / (eps0 A) ??? got this from q*E with E = sigma/eps0\nplates attract\nTODO why is the range same for 30 and 60??"
        note = "> [!question] Gap: Why is the range the same for 30° and 60°?\n\ntext"
        self.assertEqual(w.lost_doubts(src, note), ["F = q^2 / (eps0 A) ??? got this from q*E with E = sigma/eps0"])
        self.assertEqual(w.lost_doubts("Is it clear? Yes.", "x"), [])  # a normal question is not a doubt
        read = {"blocks": [block(src)], "figures": []}
        item = {"title": "T", "folder": "03_Knowledge/Physics", "tags": [], "blocks": [1]}
        n = w.write_note(item, read, chat=replies(note + " 2 0", '{"added": []}'), find=lambda q, k: [])
        self.assertIn("> [!question] My doubt (from the source)\n> F = q^2 / (eps0 A) ???", n["body"])

    def test_remarks_of_the_model_do_not_pose_as_his_doubts(self):
        src = "DVD 1.35 lines per mm\nmax height H = v0^2/g   <- check?"
        mine = "> [!question] My doubt: The DVD row says 1.35, should it be 1350?"
        his = "> [!question] My doubt: Is the max height H = v0^2/g right?"
        out = w.own_doubts(src, f"{mine}\n\n{his}")
        self.assertIn("[!question] Check (AI): The DVD row", out)
        self.assertIn(his, out)

    def test_doubt_that_is_still_visible_is_not_repeated(self):
        self.assertEqual(w.lost_doubts("Geometric optics ???", "- Waves\n- Geometric optics ???"), [])
        self.assertEqual(w.lost_doubts("Geometric optics ???", "- Waves\n- Geometric optics"), ["Geometric optics ???"])

    def test_numbers_that_the_source_does_not_have(self):
        self.assertEqual(w.new_numbers("1.35 lines, d = 0.74", "1. d = 0.74, 1350 lines, 2 slits, 0.5 mm"), ["1350", "0.5"])
        self.assertEqual(w.new_numbers("L = 50m, 7,165m, x20", "50 m, 7.165 m, 20"), ["20"])

    def test_unwrap(self):
        self.assertEqual(w.unwrap("```markdown\n---\ntags: [x]\n---\n# Title\n\n## A\ntext\n```"), "## A\ntext")
        self.assertEqual(w.unwrap("## A\n```python\nx\n```"), "## A\n```python\nx\n```")

    def test_whole_note(self):
        read = {"blocks": [block("Two plates, field 88.5 {{fig-1}}", uncertain=["88.5"], page_image="pages/p.jpg", reader="claude")],
                "figures": [{"id": "fig-1", "file": "figs/x-fig-1.png", "caption": "Plates", "source": "a.md", "page": 1},
                            {"id": "fig-2", "file": "figs/x-fig-2.png", "caption": "", "source": "a.md", "page": 1}]}
        item = {"title": "T", "folder": "03_Knowledge/Physics", "tags": [], "blocks": [1]}
        chat = replies("## Field\n\nTwo plates have the field 88.5 and see [[Nope|this]].\n\n{{fig-1}}\n\n> [!question] Gap: why?",
                       '{"added": []}')
        n = w.write_note(item, read, chat=chat, find=lambda q, k: [])
        self.assertIn("![[x-fig-1.png]]\n*Plates*", n["body"])
        self.assertIn("## Figures\n\n![[x-fig-2.png]]", n["body"])  # the model dropped it, the code did not
        self.assertIn("and see this.", n["body"])
        self.assertEqual((n["gaps"], n["pages"], n["readers"]), (1, ["pages/p.jpg"], ["claude"]))
        self.assertIn("88.5", n["warnings"][0])

    def test_job_survives_one_bad_note(self):
        read = {"blocks": [block("one")], "figures": []}
        items = [{"title": "A", "folder": "x", "tags": [], "blocks": [1]}, {"title": "a", "folder": "x", "tags": [], "blocks": [1]}]
        with mock.patch.object(w, "plan", return_value=items), \
                mock.patch.object(w, "write_note", side_effect=[RuntimeError("bad"), {"title": "ok"}]):
            out = w.write_job(read, chat=replies('{"type": "general"}', '{"type": "general"}'))     # never the real model
        self.assertEqual(len(out["notes"]), 1)
        self.assertIn("bad", out["warnings"][0])
        self.assertEqual(items[1]["title"], "a (2)")
        with self.assertRaises(RuntimeError):
            w.write_job({"blocks": [], "figures": []})
        with self.assertRaises(RuntimeError):
            w.write_job({"blocks": [block("x" * (w.MAX_SOURCE + 1))], "figures": []})


class AddedTests(unittest.TestCase):
    def test_paragraph_sentence_and_protected_places(self):
        note = ("His own words. Extra sentence by the model.\n\nA whole paragraph that was added.\n\n"
                "| table row added here | 1 |\n\n$$\nx = y + zzzzzzzz\n$$\n")
        md, n = w.mark_added(note, ["Extra sentence by the model.", "A whole paragraph that was added.",
                                    "| table row added here | 1 |", "x = y + zzzzzzzz"])
        self.assertEqual(n, 2)
        self.assertIn("Extra sentence by the model. ➕", md)
        self.assertIn(f"> [!note] {w.ADDED}\n> A whole paragraph that was added.", md)
        self.assertIn("| table row added here | 1 |\n", md)
        self.assertIn("$$\nx = y + zzzzzzzz\n$$", md)

    def test_never_inside_inline_maths(self):
        md, n = w.mark_added("We know that $E = \\sigma/\\varepsilon_0$ holds here for sure.", ["E = \\sigma/\\varepsilon"])
        self.assertEqual(n, 0)

    def test_audit_keeps_only_real_quotes(self):
        quotes = w.audit("The note has this sentence.", "src",
                         chat=replies('{"added": ["The note has this sentence.", "This one is invented", 7, "short"]}'))
        self.assertEqual(quotes, ["The note has this sentence."])
        self.assertEqual(w.audit("n", "s", chat=replies("no json")), [])
        lead = "Design notes from the page:"
        self.assertEqual(w.audit(lead + " x", "s", chat=replies('{"added": ["%s"]}' % lead)), [])


    def test_reworded_source_is_not_an_addition(self):
        src = "array queue w/o circular -> wasted space at the front\nSTACK - LIFO, size 8"
        self.assertTrue(w.from_source("An array queue without circular wrapping wastes space at the front.", src))
        self.assertFalse(w.from_source("A stack follows the LIFO (Last In, First Out) principle.", src))
        self.assertFalse(w.from_source("The array queue has size 16.", src))  # a new number is always new
        self.assertFalse(w.from_source("$E = mc^2$", src))

    def test_title_heading_is_dropped_and_levels_move_up(self):
        md = "## Projectile motion\n\n### Range\n\n```\n### code\n```\n\n#### Detail\n"
        self.assertEqual(w.tidy_headings(md, "Projectile Motion"), "## Range\n\n```\n### code\n```\n\n### Detail\n")
        same = "## Range\n\ntext\n\n### Detail\n"
        self.assertEqual(w.tidy_headings(same, "Projectile Motion"), same)
        self.assertEqual(w.tidy_headings("no headings", "T"), "no headings")


class RelatedTests(unittest.TestCase):
    def test_only_vault_notes_and_close_ones_are_candidates(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(cc, "VAULT", Path(d)):
            v = Path(d)
            hits = [(0.9, v / "03_Knowledge/Physics/Caps.md"), (0.95, v / "00_Inbox/x.md"), (0.9, v / "04_Sources/night/n.md"),
                    (0.6, v / "03_Knowledge/IB/Far.md"), (0.9, Path("/elsewhere/z.md")), (0.99, v / "03_Knowledge/Knowledge index.md")]
            names, same = w.find_related("t", "x", find=lambda q, k: hits)
        self.assertEqual(names, ["Caps", "Far", "Knowledge index"])
        self.assertEqual([p.stem for _, p in same], ["Caps"])
        self.assertEqual(w.find_related("t", "x", find=mock.Mock(side_effect=OSError)), ([], []))

    def test_clean_links(self):
        md = "[[Real]] [[real|r]] [[Fake]] [[Fake|alias]] [[Fake#Part|p]] [[#Here]] ![[a.png]] ![[other.png]] [[Real\\|t]]"
        self.assertEqual(w.clean_links(md, ["Real"], {"a.png"}), "[[Real]] [[real|r]] Fake alias p [[#Here]] ![[a.png]]  [[Real\\|t]]")

    def test_figure_in_callout_and_twice(self):
        used = set()
        md = w.place_figures("> {{fig-1}}\ntext {{fig-1}} {{fig-9}}", [{"id": "fig-1", "file": "figs/a.png", "caption": "C"}], used)
        self.assertEqual(md, "> ![[a.png]]\n> *C*\ntext  ")


OLD = "---\ntags: [x]\n---\n## Idea\n\nOld idea.\n\n### Detail\n\nd\n\n## Energy\n\n```\n## not a heading\n```\n"


class MergeTests(unittest.TestCase):
    def test_sections_go_where_they_belong(self):
        new = w.insert_sections(OLD, [{"after": "## Idea", "markdown": "### New detail\nn"}, {"after": "END", "markdown": "## Last\nz"}])
        self.assertTrue(w.keeps_old(OLD, new))
        self.assertLess(new.index("### Detail"), new.index("### New detail"))
        self.assertLess(new.index("### New detail"), new.index("## Energy"))
        self.assertTrue(new.endswith("## Last\nz\n"))

    def test_keeps_old_notices_a_lost_line(self):
        self.assertFalse(w.keeps_old("a\nb\n", "a\n"))
        self.assertFalse(w.keeps_old("a\nb\n", "b\na\n"))

    def test_merge_answers(self):
        chat = replies("@@@ AFTER: ## Energy\n## Force\n\nF = 3 N\n")
        new = w.merge(OLD, "## Force\n\nF = 3 N\n\n![[f.png]]", chat)
        self.assertIn("F = 3 N", new)
        self.assertIn("![[f.png]]", new)  # figures survive even when the model forgets them
        self.assertTrue(w.keeps_old(OLD, new))
        self.assertIsNone(w.merge(OLD, "same", replies("NOTHING")))


class MultiPurposeTests(unittest.TestCase):
    def test_dates_on_top_of_pages(self):
        blocks = [{"text": "12.10.2026\n# Vectors\nA vector"}, {"text": "more"}, {"text": "Date: 12.10.2026\nagain"}, {"text": "1 September 1939 Germany attacks"}]
        self.assertEqual(w.page_dates(blocks), ["2026-10-12"])
        self.assertEqual(w.missing(w.undated(blocks[0]["text"]), "Vectors"), [])
        self.assertEqual(w.undated(blocks[3]["text"]), blocks[3]["text"])

    def test_words_that_lead_to_a_formula_are_not_ai_text(self):
        md = "> [!note] Added by AI\n> The period of a simple pendulum is\n\n$$\nT = 1\n$$\n"
        self.assertEqual(w.unbox_leads(md), "The period of a simple pendulum is\n\n$$\nT = 1\n$$\n")
        for kept in (md.replace("pendulum is", "pendulum was found in 1602 by"), md.replace("\n\n$$", "\n> and more\n\n$$"), md.replace("$$\nT = 1\n$$", "Text")):
            self.assertEqual(w.unbox_leads(kept), kept)

    def test_a_sentence_in_a_box_is_not_repeated(self):
        md = "Price up means demand down, supply up.\n\n> [!info] Key idea\n> Price up means demand down,\n> supply up.\n\nMore."
        self.assertEqual(w.once(md), md.split("\n\n", 1)[1])
        for kept in (md.replace("supply up.\n\n>", "supply up 5.\n\n>"), "```\na\n```\n\n" + md):
            self.assertEqual(w.once(kept), kept)

    def test_short_solved_problems_are_a_notebook(self):
        solved = [{"unit": f"PR {i}", "text": f"PR {i}\nA block slides down from the height h. Find its speed at the bottom.\nm g h = m v^2/2\nv = sqrt(2gh)"} for i in (1, 2, 3)]
        self.assertEqual(w.notebook(solved), ["PR 1", "PR 2", "PR 3"])
        self.assertEqual(w.notebook([{**b, "text": b["text"].split("\nm g")[0] + " Give the answer in metres per second."} for b in solved]), [])


if __name__ == "__main__":
    unittest.main()
