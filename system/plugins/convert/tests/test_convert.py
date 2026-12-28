"""Tests for convert.py (jobs, staging, filing). Every folder is temporary; models and stages are fakes."""

import json
import os
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest import mock

from pack import PACK

from aglow_plugin_convert import conv_common as cc
from aglow_plugin_convert import conv_write
from aglow_plugin_convert import convert


def fake_read(paths, workdir, read_pages=None):
    blocks, figures = [], []
    for p in paths:
        blocks.append({"source": Path(p).name, "page": None, "reader": "text", "text": Path(p).read_text(encoding="utf-8"),
                       "confidence": "high", "uncertain": [], "page_image": None})
    (Path(workdir) / "figs").mkdir(exist_ok=True)
    (Path(workdir) / "figs" / "a-fig-1.png").write_bytes(b"png")
    figures.append({"id": "fig-1", "file": "figs/a-fig-1.png", "caption": "Two plates", "source": blocks[0]["source"],
                    "page": 1, "whole_page": False})
    return {"blocks": blocks, "figures": figures, "warnings": [], "pending": []}


def fake_job(read, hint="", feedback="", chat=None, find=None, log=None, **_):
    note = {"title": "Plates", "folder": "03_Knowledge/Physics", "tags": ["physics"], "blocks": [1],
            "body": f"## Field\n\nText {feedback}\n\n![[a-fig-1.png]]\n", "links": [], "merge_into": None,
            "figures": ["figs/a-fig-1.png"], "pages": [], "sources": [read["blocks"][0]["source"]], "readers": ["text"],
            "added": 0, "gaps": 1, "warnings": []}
    return {"notes": [note], "warnings": []}


def conv_check_real():
    """The real checker, also while `Base` puts a fake in its place."""
    return sys.modules["aglow_plugin_convert.conv_check"]


def module(name, **attrs):
    m = types.ModuleType(name)
    m.__dict__.update(attrs)
    return m


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name).resolve()
        self.vault = root / "vault"
        self.pv = root / "pv"
        for d in ("03_Knowledge/Physics", "04_Sources", "00_Inbox/convert", "99_System"):
            (self.vault / d).mkdir(parents=True)
        for d in ("04 Lessons", "attachments", "private"):
            (self.pv / d).mkdir(parents=True)
        self.drop = self.vault / "00_Inbox/convert"
        fakes = {"conv_read": module("conv_read", read_job=fake_read, read_pages_claude=lambda i, w: []),
                 "conv_format": module("conv_format", fix=lambda t: t, lint=lambda t, n=None: []),
                 "conv_check": module("conv_check", plain=lambda s: s, check_note=lambda md, d, web=True, log=None, solution=False: {
                     "md": md, "claims": [{"claim": "g is 12", "status": "disputed", "note": "books say 9.81", "source": "Morin"}],
                     "summary": "1 claim: 1 disputed", "warnings": []}),
                 "conv_export": module("conv_export", export=self.fake_export)}
        paths = {"VAULT": self.vault, "DROP": self.drop, "STAGING": self.vault / "00_Inbox/converted",
                 "ATTACH": self.vault / "99_System/Attachments", "ORIGINALS": self.vault / "99_System/Attachments/originals",
                 "STATE": root / "state", "PUBLIC_VAULT": self.pv}
        self.patches = [*(mock.patch.object(PACK, k, v) for k, v in fakes.items()), mock.patch.object(conv_write, "write_job", fake_job),
                        mock.patch.object(convert, "settled", lambda e, quiet=5: True)]
        self.patches += [mock.patch.object(cc, k, v) for k, v in paths.items()]
        self.patches.append(mock.patch.dict(cc.OPTIONS, {"fact_checker": "claude"}))      # the local one: test_conv_facts.py
        self.patches.append(mock.patch("aglow_plugin_convert.conv_book.make", self.fake_book))      # the real one is in test_conv_book.py
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        self.tmp.cleanup()

    @staticmethod
    def fake_export(md, out, assets=(), book=None):
        out = Path(out)
        out.mkdir(exist_ok=True)
        pdf = out / (Path(md).stem + ".pdf")
        pdf.write_bytes(b"%PDF")
        return {"ok": True, "tex": None, "pdf": str(pdf), "warnings": []}

    @staticmethod
    def fake_book(title, notes, out, assets, overview="", facts=""):
        pdf = Path(out) / f"{title}.pdf"
        pdf.write_bytes(b"%PDF")
        return {"ok": True, "tex": None, "pdf": str(pdf), "warnings": []}

    def run_drop(self, name="rough.md", text="field 42"):
        (self.drop / name).write_text(text, encoding="utf-8")
        return convert.run_all(log=lambda s: None)


class JobTests(Base):
    def test_drop_to_staging(self):
        job = self.run_drop()[0]
        self.assertEqual(job["status"], "ready", job.get("error"))
        md = (cc.STAGING / job["id"] / "Plates.md").read_text(encoding="utf-8")
        self.assertIn("target: 03_Knowledge/Physics", md)
        self.assertIn("checked: ", md)
        self.assertTrue((cc.STAGING / job["id"] / "files/a-fig-1.png").exists())
        self.assertTrue((self.drop / "rough.md").exists())  # originals stay until you decide
        self.assertIn("g is 12", convert.status())

    def open_facts(self, budget, answers):
        """A draft with three open facts (one with a hunch), then a later run with web checks left."""
        spent = [0]

        def web_check(claims, ask):
            batch = claims[:budget - spent[0]]
            spent[0] += len(batch)
            for c in batch:
                c["asked"] = True
            return {c["id"]: {"status": answers[c["id"]], "note": "the page says 9.81", "source": "https://a.org/x"}
                    for c in batch if c["id"] in answers}, []

        def mark(md, claims):
            gone = [c["id"] for c in claims if c["quote"] not in md]
            for c in claims:
                md = md.replace(c["quote"], f"{c['quote']}[^{c['id']}]")
            return md, gone
        claims = [{"id": f"c{i}", "claim": f"claim {i}", "quote": q, "status": "unverified", "note": note, "source": ""}
                  for i, (q, note) in enumerate([("field", ""), ("Field", ""), ("gone", "")], 1)]
        PACK.conv_check.__dict__.update(
            web_check=web_check, mark=mark, sendable=lambda c: True, check_note=lambda md, d, web=True, log=None, solution=False: {
                "md": md + "\nfield of 42\n", "claims": claims, "summary": "3 claims: 0 checked, 0 disputed, 3 not settled",
                "warnings": ["tonight's web budget is used up: 3 claims wait"]})
        return mock.patch.object(cc, "budget_left", lambda k: budget - spent[0])

    def test_open_facts_get_the_web_checks_of_a_later_night(self):
        with self.open_facts(0, {}):
            job = self.run_drop()[0]
        path = cc.STAGING / job["id"] / "Plates.md"
        self.assertEqual(len(convert.rechecks()), 1)
        path.write_text(path.read_text(encoding="utf-8") + "\nmy own line\n", encoding="utf-8")            # an edit in Obsidian must survive
        with self.open_facts(2, {"c1": "ok", "c2": "disputed"}):
            done = convert.run_all(log=lambda s: None)
            self.assertEqual([j["id"] for j in done], [job["id"]])
            self.assertEqual(convert.run_all(log=lambda s: None), [])      # nothing left to spend
        md, note = path.read_text(encoding="utf-8"), convert.load(job["id"])["notes"][0]
        self.assertIn("my own line", md)
        self.assertIn("field[^c1] of 42", md)
        self.assertIn('checked: "3 claims: 1 checked, 1 disputed, 1 not settled"', md)
        self.assertEqual(([c["id"] for c in note["open"]], [c["id"] for c in note["disputed"]]), (["c3"], ["c2"]))
        with self.open_facts(5, {"c3": "ok"}):                             # its sentence is not in the draft
            convert.run_all(log=lambda s: None)
        note = convert.load(job["id"])["notes"][0]
        self.assertEqual(note["open"], [])
        self.assertIn("not in the draft any more: claim 3", " ".join(note["warnings"]))
        self.assertEqual(convert.rechecks(), [])

    def test_open_facts_with_the_local_model_have_no_limit(self):
        from aglow_plugin_convert import conv_facts
        with self.open_facts(0, {}):
            job = self.run_drop()[0]
        seen = []

        def settle(claims, md, steps=False, **k):
            seen.append([c["id"] for c in claims])
            for c in claims:
                c.setdefault("kind", {"c1": "general", "c2": "step", "c3": "given"}[c["id"]])
                if c["kind"] != "step" or steps:
                    c["asked"] = True
            return {c["id"]: {"status": "ok", "method": "derived" if c["id"] == "c2" else "web", "source": "Worked out again", "note": "twice"}
                    for c in claims if c["id"] == "c1" or c["id"] == "c2" and steps}
        quiet = {"log": lambda s: None}
        with self.open_facts(0, {}), mock.patch.dict(cc.OPTIONS, {"fact_checker": "qwen"}), mock.patch.object(conv_facts, "settle_open", settle):
            convert.recheck(**quiet)
            note = convert.load(job["id"])["notes"][0]
            self.assertEqual([(c["id"], c["kind"]) for c in note["open"]], [("c2", "step")])
            self.assertIn("1 open facts wait for Qwen (no limit), 1 of them steps for the night", convert.status())
            convert.recheck(**quiet)                                       # by day nobody works out steps
            self.assertEqual(seen, [["c1", "c2", "c3"]])
            convert.recheck(steps=True, **quiet)
        note = convert.load(job["id"])["notes"][0]
        self.assertEqual((note["open"], note["checked"]), ([], "3 claims: 2 checked, 0 disputed, 1 not settled"))
        self.assertIn("Field[^c2]", (cc.STAGING / job["id"] / "Plates.md").read_text(encoding="utf-8"))

    def test_web_against_the_maths_check_stays_open(self):
        with self.open_facts(0, {}):
            job = self.run_drop()[0]
        cc.write_json(convert.job_dir(job["id"]) / "check-1/check.json", {"claims": [{"id": "c1", "maths": "wrong"}]})
        with self.open_facts(3, {"c1": "ok", "c2": "ok"}):
            convert.recheck(log=lambda s: None)
        md = (cc.STAGING / job["id"] / "Plates.md").read_text(encoding="utf-8")
        self.assertNotIn("[^c1]", md)
        self.assertIn("[^c2]", md)

    def test_answers_before_a_failed_call_are_kept(self):
        with self.open_facts(0, {}):
            job = self.run_drop()[0]
        with self.open_facts(1, {"c1": "ok"}):
            real, log = PACK.conv_check.web_check, []
            PACK.conv_check.web_check = lambda c, a: (real(c, a)[0], ["web check failed: offline"])
            convert.recheck(log=log.append)
        note = convert.load(job["id"])["notes"][0]
        self.assertEqual([c["id"] for c in note["open"]], ["c2", "c3"])
        self.assertIn("[^c1]", (cc.STAGING / job["id"] / "Plates.md").read_text(encoding="utf-8"))
        self.assertIn("offline", log[-1])

    def notebook(self):
        base = fake_job({"blocks": [{"source": "rough.md", "reader": "text"}]})["notes"][0]
        notes = [{**base, "title": t, "body": b, "folder": "03_Knowledge/Physics/Book", "figures": [], **u} for t, b, u in (
            ("Laws", "## Fact 1\n\nInertial systems exist.\n\n## Fact 2: Newton's 2nd law\n\nMass times acceleration.", {}),
            ("PR 1 – Rod", "Find $F$. Uses idea 3, Fact 2.", {"unit": "PR 1"}), ("PR 2 – Ball", "x", {"unit": "PR 2"}))]
        def check(md, d, web=True, log=None, solution=False):
            bad = [{"id": "c1", "claim": "x is 2", "status": "disputed", "note": "3", "source": ""}] if md.endswith(" x\n") else []
            return {"md": md, "claims": bad, "summary": "", "warnings": []}
        PACK.conv_check.check_note = check
        with mock.patch.object(conv_write, "write_job", lambda *a, **k: {"notes": notes, "warnings": [], "notebook": True}):
            return self.run_drop()[0]

    def test_notebook_gets_an_overview(self):
        job = self.notebook()
        self.assertEqual([n["title"] for n in job["notes"]], ["Laws", "PR 1 – Rod", "PR 2 – Ball", "rough – overview"])
        self.assertEqual(job["notes"][3]["problems"], [])
        md = (cc.STAGING / job["id"] / "rough – overview.md").read_text(encoding="utf-8")
        for line in ("**Theory:** [[Laws]]", "| [[PR 1 – Rod]] | Fact 2, Idea 3 |", "| [[PR 2 – Ball]] | – |",
                     "- [[Laws#Fact 1|Fact 1]] – Inertial systems exist.", "- [[Laws#Fact 2 – Newton's 2nd law|Fact 2]] – Newton's 2nd law"):
            self.assertIn(line, md)

    def test_one_pdf_for_a_notebook(self):
        made = []
        def make(title, notes, out, assets, overview="", facts=""):
            made.append(([t for t, _ in notes], facts, "**Theory:**" in overview))
            pdf = Path(out) / f"{title}.pdf"
            pdf.write_text(f"pdf {len(made)}", encoding="utf-8")
            return {"ok": True, "pdf": str(pdf), "tex": None, "warnings": []}
        with mock.patch("aglow_plugin_convert.conv_book.make", make):
            job = self.notebook()
            book = cc.STAGING / job["id"] / "rough.pdf"
            self.assertEqual((made, book.read_text(encoding="utf-8")), ([(["Laws", "PR 1 – Rod", "PR 2 – Ball"], "0 facts checked, 0 disputed, 0 open", True)], "pdf 1"))
            self.assertIn(str(book), convert.status())
            self.assertEqual(convert.refresh_books(), [])                          # nothing changed
            law = cc.STAGING / job["id"] / "Laws.md"
            law.write_text(law.read_text(encoding="utf-8") + "my own line\n", encoding="utf-8")
            self.assertEqual(convert.refresh_books(log=lambda s: None), [str(book)])   # your edit is in it
            convert.drop("PR 2 – Ball")
            for title in ("Laws", "PR 1 – Rod", "rough – overview"):
                convert.approve(title)
        self.assertEqual(made[-1][0], ["Laws", "PR 1 – Rod"])
        self.assertEqual((self.vault / "03_Knowledge/Physics/Book/_export/rough.pdf").read_text(encoding="utf-8"), f"pdf {len(made)}")

    def test_a_notebook_is_filed_as_one_note(self):
        def make(title, notes, out, assets, overview="", facts=""):
            for end in ("pdf", "tex"):
                (Path(out) / f"{title}.{end}").write_text(end, encoding="utf-8")
            (Path(out) / "rough_files").mkdir()
            (Path(out) / "rough_files/a.png").write_text("x", encoding="utf-8")
            return {"ok": True, "pdf": str(Path(out) / f"{title}.pdf"), "tex": None, "warnings": []}
        with mock.patch("aglow_plugin_convert.conv_book.make", make):
            job = self.notebook()
            law = cc.STAGING / job["id"] / "Laws.md"
            law.write_text(law.read_text(encoding="utf-8") + "my own line\n", encoding="utf-8")
            physics = self.vault / "03_Knowledge/Physics"
            (physics / "rough.md").write_text("mine", encoding="utf-8")
            with self.assertRaises(cc.Refused):                                    # never over a note of yours
                convert.approve_book("rough", to="03_Knowledge/Physics")
            self.assertEqual(((physics / "rough.md").read_text(encoding="utf-8"), len(convert.staged())), ("mine", 4))
            (physics / "rough.md").unlink()
            self.assertIn("filed: 03_Knowledge/Physics/rough.md", convert.approve_book("rough", to="03_Knowledge/Physics"))
        md = (physics / "rough.md").read_text(encoding="utf-8")
        for text in ("# Overview", "# Laws", "# PR 1 – Rod", "# PR 2 – Ball", "my own line", "[[#Laws|Laws]]", "[[#Fact 1|Fact 1]]", "source:"):
            self.assertIn(text, md)
        self.assertNotIn("target:", md)
        self.assertEqual(sorted(p.name for p in (physics / "_export").iterdir()), ["rough.pdf", "rough.tex", "rough_files"])
        self.assertFalse((physics / "Book").exists())                              # the single notes are not filed ...
        self.assertTrue((convert.job_dir(job["id"]) / "staging-rest/PR 1 – Rod.md").is_file())   # ... but not lost
        self.assertEqual((convert.staged(), convert.load(job["id"])["status"]), ([], "filed"))
        self.assertTrue((cc.ORIGINALS / job["id"]).is_dir())

    def test_a_filed_notebook_is_copied_to_the_public_vault(self):
        def make(title, notes, out, assets, overview="", facts=""):
            for end in ("pdf", "tex"):
                (Path(out) / f"{title}.{end}").write_text(end, encoding="utf-8")
            (Path(out) / "rough_files").mkdir()
            (Path(out) / "rough_files/a.png").write_text("x", encoding="utf-8")
            return {"ok": True, "pdf": str(Path(out) / f"{title}.pdf"), "tex": None, "warnings": []}
        with mock.patch("aglow_plugin_convert.conv_book.make", make):
            job = self.notebook()
            law = cc.STAGING / job["id"] / "Laws.md"
            law.write_text(law.read_text(encoding="utf-8") + "\n![[page-1.jpg]]\n", encoding="utf-8")
            (cc.STAGING / job["id"] / "files/page-1.jpg").write_text("photo", encoding="utf-8")
            with self.assertRaises(cc.Refused):
                convert.publish_book("rough", "04 Lessons")                                 # not filed yet
            convert.approve_book("rough", to="03_Knowledge/Physics")
        copy, mine = self.pv / "04 Lessons/rough.md", self.vault / "03_Knowledge/Physics/rough.md"
        for bad in ("private", "04 Lessons/../private", "attachments"):
            with self.assertRaises(cc.Refused):
                convert.publish_book("rough", bad)
        text = mine.read_text(encoding="utf-8")
        mine.write_text(text + "call +998 90 123 45 67\n", encoding="utf-8")
        with self.assertRaisesRegex(cc.Refused, "personal"):
            convert.publish_book("rough", "04 Lessons")
        mine.write_text(text + "from photo_10_2026-12-25_23-26-43.jpg\n", encoding="utf-8")                   # a date, not a phone number
        photo = cc.ATTACH / "page-1.jpg"
        photo.write_text("GPS", encoding="utf-8")
        with self.assertRaisesRegex(cc.Refused, "GPS"):
            convert.publish_book("rough", "04 Lessons")
        photo.write_text("photo", encoding="utf-8")
        convert.publish_book("rough", "04 Lessons")
        first = copy.read_text(encoding="utf-8")
        self.assertEqual(first, mine.read_text(encoding="utf-8"))
        self.assertEqual((self.pv / "attachments/page-1.jpg").read_text(encoding="utf-8"), "photo")
        for name in ("rough.pdf", "rough.tex", "rough_files/a.png"):
            self.assertTrue((self.pv / "04 Lessons/_export" / name).is_file(), name)
        mine.write_text(first + "corrected\n", encoding="utf-8")
        with mock.patch.object(convert, "vault_check", return_value=["broken link"]), self.assertRaises(cc.Refused):
            convert.publish_book("rough", "04 Lessons")
        self.assertEqual(copy.read_text(encoding="utf-8"), first)                                           # put back as it was
        convert.publish_book("rough", "04 Lessons")
        self.assertIn("corrected", copy.read_text(encoding="utf-8"))
        copy.write_text("My line at the top.\n" + copy.read_text(encoding="utf-8"), encoding="utf-8")                          # an edit in the copy stays ...
        mine.write_text(mine.read_text(encoding="utf-8") + "corrected again\n", encoding="utf-8")
        convert.publish_book("rough", "04 Lessons")
        self.assertTrue(copy.read_text(encoding="utf-8").startswith("My line at the top.\n"))
        self.assertIn("corrected again", copy.read_text(encoding="utf-8"))
        self.assertNotIn("My line", mine.read_text(encoding="utf-8"))
        convert.publish_book("rough", "04 Lessons")
        self.assertEqual(copy.read_text(encoding="utf-8").count("My line at the top."), 1)
        copy.write_text("edited there", encoding="utf-8")                                                      # ... and a clash is never guessed
        mine.write_text(mine.read_text(encoding="utf-8").replace("corrected", "changed"), encoding="utf-8")
        with self.assertRaisesRegex(cc.Refused, "edited there"):
            convert.publish_book("rough", "04 Lessons")
        self.assertEqual(copy.read_text(encoding="utf-8"), "edited there")

    def test_answers_are_read_twice(self):
        job = self.notebook()
        d, folder = convert.job_dir(job["id"]), cc.STAGING / job["id"]
        real = conv_check_real()
        for title, more in (("PR 1 – Rod", "\n$$\n\\boxed{F = 2mg}\n$$\n"), ("PR 2 – Ball", "\n$$\n\\boxed{v = 3}\n$$\n")):
            p = folder / f"{title}.md"
            p.write_text(p.read_text(encoding="utf-8") + more, encoding="utf-8")
        data = cc.read_json(d / "notes.json")
        for n in data["notes"]:
            n["pages"] = ["pages/x.jpg"]
        cc.write_json(d / "notes.json", data)
        asked = []
        def look(notes, where):
            asked.append([(n["key"], [q["left"] for q in n["questions"]]) for n in notes])
            return {2: {"readings": [["F = 2Mg"]], "numbers": [7]}, 3: {"readings": [["v=3"]], "numbers": [2]}}, []
        with mock.patch.object(PACK, "conv_check", real), mock.patch("aglow_plugin_convert.conv_second.look", look):
            changed = convert.second_look(log=lambda s: None)
            self.assertEqual(convert.second_look(log=lambda s: None), [])                  # only once
        self.assertEqual((asked, len(changed)), ([[(2, ["F"]), (3, ["v"])]], 1))
        one, two = changed[0]["notes"][1:3]
        self.assertEqual((one["twice"], two["twice"]), ("0 of 1 read the same", "1 of 1 read the same"))
        self.assertIn("the second reading found the problem number 7 on its photos, not 1", one["warnings"])
        self.assertIn("> About: $F = 2mg$\n> Your photo was read twice. The second time it was $F = 2Mg$.", (folder / "PR 1 – Rod.md").read_text(encoding="utf-8"))
        self.assertEqual(len(one["disputed"]), 1)
        self.assertNotIn("Disputed", (folder / "PR 2 – Ball.md").read_text(encoding="utf-8"))

    def test_a_single_note_has_no_book(self):
        with mock.patch("aglow_plugin_convert.conv_book.make", side_effect=AssertionError("a book")):
            self.assertNotIn("book", self.run_drop()[0])

    def test_notes_of_a_notebook_look_the_same_and_are_linked(self):
        job = self.notebook()
        md = (cc.STAGING / job["id"] / "PR 1 – Rod.md").read_text(encoding="utf-8")
        self.assertIn("**Problem.** Find $F$. Uses idea 3, [[Laws#Fact 2 – Newton's 2nd law|Fact 2]].", md)
        self.assertIn("### Fact 1\n\nInertial".replace("###", "##"), (cc.STAGING / job["id"] / "Laws.md").read_text(encoding="utf-8"))

    def test_a_stopped_check_goes_on(self):
        self.notebook()
        job = convert.jobs()[0]
        d = convert.job_dir(job["id"])
        data = cc.read_json(d / "notes.json")
        for n in data["notes"][1:]:
            del n["claims"]
        cc.write_json(d / "notes.json", data)
        job.update(status="queued", done=["read", "write"])
        convert.save(job)
        seen = []
        def check(md, d, web=True, log=None, solution=False):
            seen.append(d.name)
            if len(seen) == 2:
                raise KeyboardInterrupt
            return {"md": md, "claims": [], "summary": "", "warnings": []}
        PACK.conv_check.check_note = check
        with self.assertRaises(KeyboardInterrupt):
            convert.run_job(job["id"], log=lambda s: None)
        convert.run_job(job["id"], log=lambda s: None)
        self.assertEqual(seen, ["check-2", "check-3", "check-3"])

    def test_one_note_of_a_group_is_written_again(self):
        job = self.notebook()
        folder = cc.STAGING / job["id"]
        (folder / "Laws.md").write_text((folder / "Laws.md").read_text(encoding="utf-8") + "my own line\n", encoding="utf-8")
        convert.reject("PR 1 – Rod", "show the drawing")
        self.assertEqual(len(convert.staged()), 3)                      # the others can still be decided
        convert.approve("PR 2 – Ball")
        with self.assertRaises(cc.Refused):
            convert.reject("rough – overview")
        base = cc.read_json(convert.job_dir(job["id"]) / "notes.json")["notes"][0]
        with mock.patch.object(conv_write, "write_note", lambda item, read, feedback="", chat=None:
                               {**base, **item, "body": f"new: {feedback}"}) as _, \
                mock.patch.object(conv_write, "write_job", side_effect=AssertionError("the whole group")):
            job = convert.run_all(log=lambda s: None)[0]
        self.assertEqual([(n["title"], n["status"]) for n in job["notes"]],
                         [("Laws", "ready"), ("PR 1 – Rod", "ready"), ("PR 2 – Ball", "approved"), ("rough – overview", "ready")])
        self.assertIn("new: show the drawing", (folder / "PR 1 – Rod.md").read_text(encoding="utf-8"))
        self.assertIn("my own line", (folder / "Laws.md").read_text(encoding="utf-8"))
        self.assertNotIn("redo", convert.load(job["id"]))
        self.assertTrue(list(convert.job_dir(job["id"]).glob("old-*/PR 1 – Rod.md")))

    def test_approve_all_leaves_disputed_notes(self):
        self.notebook()
        with self.assertRaises(cc.Refused):
            convert.approve_all("nothing like this")
        out = convert.approve_all("rough")
        self.assertIn("left for you (disputed facts): PR 2 – Ball", out)
        self.assertEqual(sorted(p.name for p in (self.vault / "03_Knowledge/Physics/Book").glob("*.md")),
                         ["Laws.md", "PR 1 – Rod.md", "rough – overview.md"])
        self.assertEqual([n["title"] for _, n in convert.staged()], ["PR 2 – Ball"])

    def test_no_limits_is_for_one_run(self):
        with mock.patch.dict(cc.OPTIONS), mock.patch.object(convert, "run_all", return_value=[]) as run, mock.patch("builtins.print"):
            convert.main(["--no-limits"])
            self.assertGreater(cc.OPTIONS["claude_pages"], 1000)
            self.assertTrue(run.called)
        self.assertLess(cc.OPTIONS["claude_pages"], 1000)

    def test_topic_of_the_checker_is_not_shown(self):
        self.assertEqual(convert.readable("| CD | 625 | (topic: lines per mm (CD) on a disc)"), convert.readable("| CD | 625 |"))

    def test_a_group_is_looked_up_together(self):
        """Five notes: checked without the web first, then three at a time; a failure stops it after its round."""
        import threading
        base = fake_job({"blocks": [{"source": "rough.md", "reader": "text"}]})["notes"][0]
        notes = [{**base, "title": f"N{i}", "figures": []} for i in range(5)]
        asked, together, busy, bad = [], [0], [0], ["N9"]
        lock = threading.Lock()

        def check(md, d, web=True, log=None, solution=False):
            asked.append(web)
            return {"md": md, "claims": [{"id": "c1", "claim": d.name, "quote": "Text", "status": "unverified", "note": "", "source": ""}],
                    "summary": "1 claims: 0 checked, 0 disputed, 1 not settled", "warnings": []}

        def web_check(claims, ask):
            with lock:
                busy[0] += 1
                together[0] = max(together[0], busy[0])
            time.sleep(0.02)
            with lock:
                busy[0] -= 1
            if claims[0]["claim"] in bad:
                return {}, ["web check failed: limit"]
            claims[0]["asked"] = True
            return {"c1": {"status": "ok", "note": "", "source": "https://a.org/x"}}, []
        PACK.conv_check.__dict__.update(check_note=check, web_check=web_check, sendable=lambda c: True,
                                                  mark=lambda md, claims: (md + "marked\n", []))
        with mock.patch.object(conv_write, "write_job", lambda *a, **k: {"notes": notes, "warnings": []}), \
                mock.patch.object(cc, "budget_left", lambda k: 100):
            bad[0] = "check-2"
            job = self.run_drop()[0]
            self.assertEqual(asked, [False] * 5)
            self.assertEqual(together[0], 3)
            left = [n["title"] for n in convert.load(job["id"])["notes"] if n["open"]]
            self.assertEqual(left, ["N1", "N3", "N4"])                       # N0 and N2 came back in the same round
            bad.clear()
            convert.recheck(log=lambda s: None)
            self.assertEqual(convert.rechecks(), [])

    def test_recheck_goes_on_in_a_note_that_was_approved_meanwhile(self):
        with self.open_facts(0, {}):
            job = self.run_drop()[0]
        with self.open_facts(3, {"c1": "ok"}):
            real = PACK.conv_check.web_check
            PACK.conv_check.web_check = lambda c, a: (convert.approve("Plates"), real(c, a))[1]
            self.assertEqual([j["id"] for j in convert.recheck(log=lambda s: None)], [job["id"]])
        self.assertIn("[^c1]", (self.vault / "03_Knowledge/Physics/Plates.md").read_text(encoding="utf-8"))
        self.assertFalse((cc.STAGING / job["id"] / "Plates.md").exists())

    def test_title_like_its_own_source_file_is_not_a_collision(self):
        self.assertEqual(self.run_drop("Plates.md")[0]["notes"][0]["title"], "Plates")
        convert.reject("Plates", "again")
        self.assertEqual(convert.run_all(log=lambda s: None)[0]["notes"][0]["title"], "Plates")  # nor is the old draft

    def test_title_of_an_existing_note_is_changed(self):
        (self.vault / "03_Knowledge/Plates.md").write_text("mine", encoding="utf-8")
        self.assertEqual(self.run_drop()[0]["notes"][0]["title"], "Plates (new)")

    def test_same_content_is_not_converted_twice(self):
        self.run_drop()
        self.assertEqual(convert.run_all(log=lambda s: None), [])
        self.assertEqual(len(convert.jobs()), 1)

    def test_folder_is_one_job_with_unique_names(self):
        for sub in ("a", "b"):
            (self.drop / "motion" / sub).mkdir(parents=True)
            (self.drop / "motion" / sub / "n.md").write_text(f"text {sub}", encoding="utf-8")
        (self.drop / "motion" / ".hidden").write_text("x", encoding="utf-8")
        job = convert.run_all(log=lambda s: None)[0]
        self.assertEqual([s["name"] for s in job["sources"]], ["n.md", "b-n.md"])
        self.assertEqual([s["rel"] for s in job["sources"]], ["a/n.md", "b/n.md"])

    def test_embedded_pictures_come_along_and_are_not_pages(self):
        cc.ATTACH.mkdir(parents=True)
        (cc.ATTACH / "vault.png").write_bytes(b"from the vault")
        (self.pv / "attachments/public.png").write_bytes(b"from the public vault")
        (self.vault / "06_Private").mkdir()
        (self.vault / "06_Private/x.png").write_bytes(b"secret")
        group = self.drop / "lab"
        (group / "img").mkdir(parents=True)
        (group / "img/setup.png").write_bytes(b"setup")
        (group / "photo.jpg").write_bytes(b"a real page")
        (group / "n.md").write_text("![[vault.png|300]] ![[public.png]] ![s](img/setup.png) ![[../../../06_Private/x.png]] "
                                    "![[gone.png]] ![w](https://a.org/w.png)", encoding="utf-8")
        with mock.patch.object(cc.qwen, "PRIVATE", [self.vault / "06_Private"]):
            job, _ = convert.new_job([group], dropped="lab")
        self.assertEqual([s["name"] for s in job["sources"]], ["n.md", "photo.jpg"])  # setup.png is not a page
        src = convert.job_dir(job["id"]) / "src"
        self.assertEqual(sorted(p.relative_to(src).as_posix() for p in src.rglob("*") if p.is_file()),
                         ["img/setup.png", "n.md", "photo.jpg", "public.png", "vault.png"])
        convert.run_job(job["id"], log=lambda s: None)
        convert.approve("Plates")
        self.assertTrue((cc.ORIGINALS / job["id"] / "img/setup.png").exists())  # still moved as a whole
        self.assertFalse(group.exists())

    def test_private_and_links_refused(self):
        secret = self.vault / "06_Private"
        secret.mkdir()
        (secret / "diary.md").write_text("secret", encoding="utf-8")
        os.symlink(secret / "diary.md", self.drop / "link.md")
        self.assertEqual(convert.drop_entries(), [])
        with mock.patch.object(cc.qwen, "PRIVATE", [secret]):
            with self.assertRaises(cc.Refused):
                convert.new_job([secret / "diary.md"])

    def test_failed_stage_resumes_and_gives_up_after_three_tries(self):
        with mock.patch.object(conv_write, "write_job", side_effect=RuntimeError("model down")):
            job = self.run_drop()[0]
            self.assertEqual((job["status"], job["done"]), ("failed", ["read"]))
            self.assertIn("model down", job["error"])
            convert.run_all(log=lambda s: None)
            convert.run_all(log=lambda s: None)
            self.assertEqual(convert.queue(), [])
        with mock.patch.object(convert, "MAX_TRIES", 9), \
                mock.patch.object(PACK.conv_read, "read_job", side_effect=AssertionError("read twice")):
            self.assertEqual(convert.run_all(log=lambda s: None)[0]["status"], "ready")  # went on after 'read'

    def test_failed_check_is_reported_not_hidden(self):
        with mock.patch.object(PACK.conv_check, "check_note", side_effect=RuntimeError("boom")):
            job = self.run_drop()[0]
        self.assertEqual(job["status"], "ready")
        self.assertEqual(job["notes"][0]["checked"], "NOT CHECKED")

    def test_pages_over_budget_wait(self):
        full = fake_read
        def pending(paths, workdir, read_pages=None):
            return {**full(paths, workdir), "pending": [{"source": "x", "page": 1, "image": "p"}]}
        with mock.patch.object(PACK.conv_read, "read_job", pending), \
                mock.patch.object(cc, "budget_left", return_value=0):
            for _ in range(5):  # waiting for budget is not a failure, however long it takes
                job = (self.run_drop() if not convert.jobs() else convert.run_all(log=lambda s: None))[0]
                self.assertEqual((job["status"], job["tries"]), ("waiting", 0))
        self.assertEqual(convert.run_all(log=lambda s: None)[0]["status"], "ready")

    def test_unreadable_page_does_not_block_the_job_forever(self):
        def pending(paths, workdir, read_pages=None):
            (Path(workdir) / "pages").mkdir(exist_ok=True)
            return {**fake_read(paths, workdir), "pending": [{"source": "x.jpg", "page": 1, "image": "pages/p.jpg"}]}
        with mock.patch.object(PACK.conv_read, "read_job", pending):
            states = [self.run_drop()[0]["status"]] + [convert.run_all(log=lambda s: None)[0]["status"] for _ in range(2)]
        self.assertEqual(states, ["waiting", "waiting", "ready"])
        job = convert.jobs()[0]
        self.assertTrue(any(w.startswith("NOT READ: page 1 of x.jpg") for w in job["warnings"]))
        self.assertEqual(cc.read_json(convert.job_dir(job["id"]) / "read.json")["blocks"][-1]["page_image"], "pages/p.jpg")

    def test_folder_with_a_new_file_replaces_its_old_draft(self):
        (self.drop / "motion").mkdir()
        (self.drop / "motion/1.md").write_text("one", encoding="utf-8")
        first = convert.run_all(log=lambda s: None)[0]
        (self.drop / "motion/2.md").write_text("two", encoding="utf-8")
        second = convert.run_all(log=lambda s: None)[0]
        self.assertNotEqual(first["id"], second["id"])
        self.assertEqual(convert.load(first["id"])["status"], "replaced")
        self.assertEqual([(j["id"], n["title"]) for j, n in convert.staged()], [(second["id"], "Plates")])
        self.assertTrue(list(convert.job_dir(first["id"]).glob("replaced-*/Plates.md")))

    def test_running_job_of_another_process_is_left_alone(self):
        job = self.run_drop()[0]
        job.update(status="running", pid=1)
        convert.save(job)
        with mock.patch.object(convert.machine, "alive", return_value=True):
            self.assertEqual(convert.queue(), [])
        with mock.patch.object(convert.machine, "alive", return_value=False):
            self.assertEqual(len(convert.queue()), 1)


    def test_a_page_is_paid_for_once_even_in_a_new_job(self):
        where = Path(self.tmp.name) / "pages"
        where.mkdir()
        (where / "a.jpg").write_bytes(b"photo")
        asked = []

        def reader(images, folder):
            asked.append(len(images))
            return [{**im, "text": "read", "confidence": "high", "uncertain": [], "figures": []} for im in images]
        with mock.patch.object(PACK.conv_read, "read_pages_claude", reader), \
                mock.patch("qwen.vision_file", return_value=None):      # the same with or without the image part installed
            for source in ("x", "y"):
                out = convert.cached_reader(where)([{"source": source, "page": 1, "image": "pages/a.jpg"}], where)
                self.assertEqual((out[0]["text"], out[0]["source"]), ("read", source))
        self.assertEqual(asked, [1])


class DecisionTests(Base):
    def test_approve_files_note_pictures_pdf_and_originals(self):
        job = self.run_drop()[0]
        path = cc.STAGING / job["id"] / "Plates.md"
        path.write_text(path.read_text(encoding="utf-8") + "\nMy own edit.\n", encoding="utf-8")
        self.assertEqual(convert.approve("plates"), "filed: 03_Knowledge/Physics/Plates.md")
        md = (self.vault / "03_Knowledge/Physics/Plates.md").read_text(encoding="utf-8")
        self.assertIn("My own edit.", md)
        self.assertNotIn("target:", md)
        self.assertNotIn("job:", md)
        self.assertIn("source:", md)
        self.assertTrue((cc.ATTACH / "a-fig-1.png").exists())
        self.assertTrue((self.vault / "03_Knowledge/Physics/_export/Plates.pdf").exists())
        self.assertEqual((cc.ORIGINALS / job["id"] / "rough.md").read_text(encoding="utf-8"), "field 42")
        self.assertFalse((self.drop / "rough.md").exists())
        self.assertFalse((cc.STAGING / job["id"]).exists())
        self.assertEqual(convert.load(job["id"])["status"], "filed")

    def test_folder_is_moved_whole(self):
        (self.drop / "motion").mkdir()
        (self.drop / "motion/n.md").write_text("text", encoding="utf-8")
        (self.drop / "motion/.keep").write_text("skipped but not lost", encoding="utf-8")
        job = convert.run_all(log=lambda s: None)[0]
        convert.approve("Plates")
        self.assertEqual((cc.ORIGINALS / job["id"] / ".keep").read_text(encoding="utf-8"), "skipped but not lost")

    def test_changed_original_is_left_in_place(self):
        job = self.run_drop()[0]
        (self.drop / "rough.md").write_text("newer text", encoding="utf-8")
        convert.approve("Plates")
        self.assertEqual((self.drop / "rough.md").read_text(encoding="utf-8"), "newer text")
        self.assertEqual((cc.ORIGINALS / job["id"] / "rough.md").read_text(encoding="utf-8"), "field 42")

    def test_target_edited_in_frontmatter_and_escape_refused(self):
        job = self.run_drop()[0]
        path = cc.STAGING / job["id"] / "Plates.md"
        good = path.read_text(encoding="utf-8")
        for bad in ("../../outside", "06_Private", "/etc", "01_Daily"):
            path.write_text(good.replace("target: 03_Knowledge/Physics", f"target: {bad}"), encoding="utf-8")
            with self.assertRaises(cc.Refused, msg=bad):
                convert.approve("Plates")
        path.write_text(good.replace("target: 03_Knowledge/Physics", "target: 04_Sources"), encoding="utf-8")
        self.assertEqual(convert.approve("Plates"), "filed: 04_Sources/Plates.md")

    def test_never_overwrites_a_note(self):
        self.run_drop()
        there = self.vault / "03_Knowledge/Physics/Plates.md"
        there.write_text("mine", encoding="utf-8")
        with self.assertRaises(cc.Refused):
            convert.approve("Plates")
        self.assertEqual(there.read_text(encoding="utf-8"), "mine")

    def test_reject_writes_again_with_the_reason(self):
        self.run_drop()
        convert.reject("Plates", "keep my drawing labels")
        job = convert.run_all(log=lambda s: None)[0]
        self.assertEqual(job["status"], "ready")
        self.assertIn("keep my drawing labels", (cc.STAGING / job["id"] / "Plates.md").read_text(encoding="utf-8"))
        self.assertTrue(list(convert.job_dir(job["id"]).glob("old-*")))  # the first version is kept

    def test_drop_keeps_originals_and_does_not_come_back(self):
        self.run_drop()
        convert.drop("Plates")
        self.assertTrue((self.drop / "rough.md").exists())
        self.assertEqual(convert.run_all(log=lambda s: None), [])

    def test_find_note_needs_one_match(self):
        self.run_drop()
        with self.assertRaises(cc.Refused):
            convert.find_note("nothing like this")
        self.assertEqual(convert.find_note("1")[1]["title"], "Plates")


class MergeTests(Base):
    def setUp(self):
        super().setUp()
        self.old = self.vault / "03_Knowledge/Physics/Capacitors.md"
        self.old.write_text("---\ntags: [physics]\n---\n## Idea\n\nOld words.\n", encoding="utf-8")

        def job(read, **kw):
            out = fake_job(read)
            out["notes"][0]["merge_into"] = str(self.old)
            return out
        for p in (mock.patch.object(conv_write, "write_job", job),
                  mock.patch.object(conv_write, "merge", lambda old, new: old + "\n## New part\n\nNew words.\n")):
            p.start()
            self.patches.append(p)

    def test_merge_proposal_then_approve(self):
        job = self.run_drop()[0]
        self.assertEqual(job["notes"][0]["title"], "Capacitors (merge proposal)")
        self.assertNotIn("New words", self.old.read_text(encoding="utf-8"))  # nothing happens before your OK
        convert.approve("Capacitors")
        self.assertEqual(self.old.read_text(encoding="utf-8"), "---\ntags: [physics]\n---\n## Idea\n\nOld words.\n\n## New part\n\nNew words.\n")
        backup = json.loads((convert.job_dir(job["id"]) / "backup-1.json").read_text(encoding="utf-8"))
        self.assertNotIn("New words", backup["text"])

    def test_merge_refused_when_the_note_changed_meanwhile(self):
        self.run_drop()
        self.old.write_text(self.old.read_text(encoding="utf-8") + "typed later\n", encoding="utf-8")
        with self.assertRaises(cc.Refused):
            convert.approve("Capacitors")
        self.assertIn("typed later", self.old.read_text(encoding="utf-8"))


class PublicTests(Base):
    def edit(self, extra):
        job = self.run_drop()[0]
        path = cc.STAGING / job["id"] / "Plates.md"
        path.write_text(path.read_text(encoding="utf-8") + extra, encoding="utf-8")

    def test_copy_has_no_originals_or_dead_links(self):
        self.edit("\nSee [[Some private note]].\n\n> [!quote]- Original pages\n> ![[page-1.jpg]]\n")
        with mock.patch.object(convert.subprocess, "run") as run:
            convert.approve("Plates", public="04 Lessons")
        self.assertIn("-strip", run.call_args_list[0][0][0])
        md = (self.pv / "04 Lessons/Plates.md").read_text(encoding="utf-8")
        for gone in ("Original pages", "page-1", "[[Some", "source:", "job:", "reader:"):
            self.assertNotIn(gone, md)
        self.assertTrue(convert.staged())  # still waits for your own vault

    def test_disputed_facts_block_the_copy(self):
        self.edit("\n> [!warning] Disputed\n> About: $g$\n")
        with self.assertRaisesRegex(cc.Refused, "1 disputed"):
            convert.approve("Plates", public="04 Lessons")

    def test_personal_data_blocks_the_copy(self):
        self.edit("\nWrite to someone@example.com\n")
        with self.assertRaises(cc.Refused):
            convert.approve("Plates", public="04 Lessons")
        self.assertFalse((self.pv / "04 Lessons/Plates.md").exists())

    def test_only_numbered_folders(self):
        self.run_drop()
        for bad in ("private", "../x", "", "attachments", "04 Lessons/../private"):
            with self.assertRaises(cc.Refused, msg=bad):
                convert.approve("Plates", public=bad)

    def test_checker_errors_undo_the_copy(self):
        self.run_drop()
        with mock.patch.object(convert.subprocess, "run"), \
                mock.patch.object(convert, "vault_check", return_value=["broken link"]):
            with self.assertRaises(cc.Refused):
                convert.approve("Plates", public="04 Lessons")
        self.assertFalse((self.pv / "04 Lessons/Plates.md").exists())


class FrontmatterTests(unittest.TestCase):
    def test_roundtrip_and_strip(self):
        fm = convert.frontmatter({"tags": ["a", "b"], "checked": "3 claims: 3 checked", "target": "04_Sources", "x": None})
        self.assertIn('checked: "3 claims: 3 checked"', fm)
        self.assertEqual(convert.split_frontmatter(fm + "Body\n"),
                         ({"tags": "[a, b]", "checked": "3 claims: 3 checked", "target": "04_Sources"}, "Body\n"))
        self.assertNotIn("target", convert.strip_keys(fm + "Body\n"))
        self.assertEqual(convert.strip_keys("---\ntarget: x\n---\nBody\n"), "Body\n")
        self.assertEqual(convert.strip_keys("no frontmatter\ntarget: stays\n"), "no frontmatter\ntarget: stays\n")

    def test_preview(self):
        md = "---\ntags: [a]\n---\nField $\\frac{q}{A}$[^c1]\n\n> $$\n> x = 1\n> $$\n\n[^c1]: ✅ Book.\n"
        self.assertEqual(convert.preview(md), "Field (q)/(A)[1]\n\n> **x = 1**\n\n- 1: ✅ Book.\n")
        self.assertEqual([convert.short_source(x) for x in ("https://a.org/x/y", "Purcell, p. 3", None)],
                         ["a.org", "Purcell, p. 3", "no source"])

    def test_settled(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "a.md"
            f.write_text("x", encoding="utf-8")
            self.assertFalse(convert.settled(f))
            os.utime(f, (time.time() - 60,) * 2)
            self.assertTrue(convert.settled(f))

    def test_report_puts_disputes_under_the_note(self):
        note = {"title": "N", "target": "04_Sources", "merge": False, "checked": "1 claim", "gaps": 0, "added": 0,
                "problems": [], "warnings": [], "disputed": [{"claim": "c", "note": "why", "source": "Morin p. 3"}]}
        text = convert.report([{"title": "J", "status": "ready", "notes": [note], "warnings": []},
                               {"title": "K", "status": "failed", "error": "read: x", "notes": [], "warnings": []}])
        self.assertIn("⚠️ c: why (Morin p. 3)", text)
        self.assertIn("K: **failed**", text)


if __name__ == "__main__":
    unittest.main()
