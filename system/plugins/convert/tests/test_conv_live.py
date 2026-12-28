"""Tests for conv_live.py and what convert.py does with filed notes. No model calls."""

import fcntl
import os
import re
import time
import unittest
from pathlib import Path
from unittest import mock

from pack import PACK

from aglow_plugin_convert import conv_book
from aglow_plugin_convert import conv_common as cc
from aglow_plugin_convert import conv_live
from aglow_plugin_convert import conv_write
from aglow_plugin_convert import convert
import test_convert
from test_convert import Base, conv_check_real

BOOK = """---
tags: [mechanics]
checked: 3 facts checked, 0 disputed, 1 open
---
# Overview

## Ideas

- [[#^idea-1|Idea 1]] – Choose axes

## Problems

| Problem | Facts and ideas in it |
|:--|:--|
| [[#PR 1 – Rod\\|PR 1 – Rod]] | Idea 1 |
| [[#PR 3 – Ball\\|PR 3 – Ball]] | – |

# PR 1 – Rod

> [!tip] Idea 1 – Choose axes

^idea-1

$F = 2$[^n1-c1]

[^n1-c1]: ✅ Morin, p. 3.

# PR 3 – Ball

He wrote this himself.
"""


class TextTests(unittest.TestCase):
    def test_pieces_are_exact(self):
        self.assertEqual("".join(x for _, x in conv_live.pieces(BOOK)), BOOK)
        self.assertEqual([t for t, _ in conv_live.pieces(BOOK)], [None, "Overview", "PR 1 – Rod", "PR 3 – Ball"])

    def test_there_and_back(self):
        overview, parts = conv_book.chapters(BOOK)
        self.assertEqual([t for t, _ in parts], ["PR 1 – Rod", "PR 3 – Ball"])
        self.assertIn("[[PR 1 – Rod\\|PR 1 – Rod]]", overview)                      # links between chapters are links to notes again
        again = conv_book.one_note(parts, overview)
        self.assertEqual(re.sub(r"\[\^n1-n1-", "[^n1-", again), conv_book.FRONT.sub("", BOOK))

    def test_a_link_in_a_table(self):
        md = conv_book.one_note([("PR 1 – Rod", "x")], "| [[PR 1 – Rod]] | – |\n\n[[PR 1 – Rod]]")
        self.assertIn("| [[#PR 1 – Rod\\|PR 1 – Rod]] | – |\n\n[[#PR 1 – Rod|PR 1 – Rod]]", md)

    def test_new_chapters_stand_in_order_and_change_no_line(self):
        md, names = conv_live.add_chapters(BOOK, [("PR 2 – Wire", "$x$[^c1]\n\n[^c1]: ✅ ok."), ("PR 3 – Ball", "second page"), ("Waves", "theory")],
                                           {"PR 2 – Wire": ("| [[#PR 2 – Wire\\|PR 2 – Wire]] | Idea 9 |", [("Ideas", "- [[#^idea-9|Idea 9]] – New")]),
                                            "PR 3 – Ball": ("| [[#PR 3 – Ball\\|PR 3 – Ball]] | – |", [])})
        self.assertEqual([t for t, _ in conv_live.pieces(md)],
                         [None, "Overview", "PR 1 – Rod", "PR 2 – Wire", "PR 3 – Ball", "PR 3 – Ball (more)", "Waves"])
        self.assertTrue(conv_write.keeps_old(BOOK, md))
        self.assertEqual(names["PR 2 – Wire"], ("PR 2 – Wire", "n4"))
        self.assertIn("$x$[^n4-c1]\n\n[^n4-c1]: ✅ ok.", md)
        self.assertIn("| – |\n| [[#PR 2 – Wire\\|PR 2 – Wire]] | Idea 9 |\n| [[#PR 3 – Ball (more)\\|PR 3 – Ball (more)]] | – |\n", md)
        self.assertIn("Choose axes\n- [[#^idea-9|Idea 9]] – New\n", md)


class LiveBase(Base):
    def setUp(self):
        super().setUp()
        self.made = []

        def make(title, notes, out, assets, overview="", facts=""):
            self.made.append([t for t, _ in notes])
            for end in ("pdf", "tex"):
                (Path(out) / f"{title}.{end}").write_text(f"{end} {len(self.made)}", encoding="utf-8")
            return {"ok": True, "pdf": str(Path(out) / f"{title}.pdf"), "tex": None, "warnings": []}
        p = mock.patch("aglow_plugin_convert.conv_book.make", make)
        p.start()
        self.addCleanup(p.stop)
        self.physics = self.vault / "03_Knowledge/Physics"
        self.quiet = {"log": lambda s: None}

    @staticmethod
    def later(path):
        """As if he had stopped writing ten minutes ago."""
        os.utime(path, (time.time() - 600,) * 2)

    notebook = test_convert.JobTests.notebook


class SyncTests(LiveBase):
    def test_a_changed_note_gets_a_new_pdf_and_a_new_copy(self):
        self.notebook()
        convert.approve_book("rough", to="03_Knowledge/Physics")
        convert.publish_book("rough", "04 Lessons")
        note, pdf = self.physics / "rough.md", self.physics / "_export/rough.pdf"
        n = len(self.made)
        self.assertEqual((convert.sync(**self.quiet), len(self.made)), ([], n))      # nothing changed
        note.write_text(note.read_text(encoding="utf-8") + "corrected\n", encoding="utf-8")
        self.assertEqual(convert.sync(**self.quiet), [])                             # he is still writing
        self.later(note)
        self.assertEqual(convert.sync(**self.quiet), ["rough"])
        self.assertEqual(pdf.read_text(encoding="utf-8"), f"pdf {n + 1}")
        self.assertIn("corrected", (self.pv / "04 Lessons/rough.md").read_text(encoding="utf-8"))
        self.assertEqual((self.pv / "04 Lessons/_export/rough.pdf").read_text(encoding="utf-8"), f"pdf {n + 1}")
        self.assertEqual(convert.sync(**self.quiet), [])
        note.write_text(note.read_text(encoding="utf-8") + "and again\n", encoding="utf-8")                         # what was copied is remembered
        said = []
        self.assertEqual((convert.sync(log=said.append, now=True), [s for s in said if "!" in s]), (["rough"], []))
        self.assertEqual((self.pv / "04 Lessons/_export/rough.pdf").read_text(encoding="utf-8"), f"pdf {n + 2}")

    def test_only_one_sync_at_a_time(self):
        self.run_drop()
        convert.approve("Plates")
        (self.physics / "Plates.md").write_text("changed", encoding="utf-8")
        with open(cc.STATE / "sync.lock", "w", encoding="utf-8") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.assertEqual(convert.sync(now=True, **self.quiet), [])
        self.assertEqual(convert.sync(now=True, **self.quiet), ["Plates"])

    def test_a_moved_note_is_found_and_a_copy_edited_there_is_left(self):
        self.notebook()
        convert.approve_book("rough", to="03_Knowledge/Physics")
        convert.publish_book("rough", "04 Lessons")
        (self.vault / "03_Knowledge/Mechanics").mkdir()
        moved = (self.physics / "rough.md").rename(self.vault / "03_Knowledge/Mechanics/rough.md")
        moved.write_text(moved.read_text(encoding="utf-8") + "new line\n", encoding="utf-8")
        (self.pv / "04 Lessons/rough.md").write_text("edited there", encoding="utf-8")
        said = []
        self.assertEqual(convert.sync(log=said.append, now=True), ["rough"])
        self.assertTrue((moved.parent / "_export/rough.pdf").is_file())
        self.assertEqual((self.pv / "04 Lessons/rough.md").read_text(encoding="utf-8"), "edited there")
        self.assertTrue(any("edited there" in s for s in said))

    def test_a_single_note(self):
        self.run_drop()
        convert.approve("Plates")
        note = self.physics / "Plates.md"
        self.assertEqual(convert.sync(now=True, **self.quiet), [])
        note.write_text(note.read_text(encoding="utf-8") + "more\n", encoding="utf-8")
        self.assertEqual(convert.sync(now=True, **self.quiet), ["Plates"])


class OpenFactsTests(LiveBase):
    def test_filed_notes_go_on_getting_web_checks(self):
        job = self.notebook()
        real = conv_check_real()
        law = cc.STAGING / job["id"] / "Laws.md"
        fact = {"id": "c7", "quote": "Inertial systems exist.", "claim": "Inertial systems exist.", "type": "fact", "status": "unverified",
                "method": "none", "source": "", "note": "", "asked": False}
        job["notes"][0].update(open=[fact], checked="3 claims: 2 checked, 0 disputed, 1 not settled")
        convert.save(job)
        self.assertIn("Inertial", law.read_text(encoding="utf-8"))
        convert.approve_book("rough", to="03_Knowledge/Physics")
        note = self.physics / "rough.md"
        before = note.read_text(encoding="utf-8")
        self.assertEqual([n["title"] for _, n in convert.rechecks()], ["Laws"])

        def web(claims, ask):
            for c in claims:
                c["asked"] = True
            return {"c7": {"status": "ok", "note": "", "source": "https://example.org/x"}}, []
        with mock.patch.object(PACK, "conv_check", real), mock.patch.object(real, "web_check", web):
            convert.recheck(log=lambda s: None)
        md = note.read_text(encoding="utf-8")
        self.assertIn("Inertial systems exist.[^n1-c7]", md)
        self.assertIn("[^n1-c7]: ✅", md)
        self.assertIn("3 facts checked, 0 disputed, 0 open", md)
        self.assertEqual(re.sub(r"\[\^n1-c7\](: .*\n?)?", "", md).split(), re.sub("checked: .*", "checked: 3 facts checked, 0 disputed, 0 open", before).split())
        self.assertTrue(list((convert.job_dir(job["id"]) / "history").iterdir()))
        self.assertEqual(convert.rechecks(), [])


class JoinTests(LiveBase):
    def test_new_pages_become_new_chapters(self):
        first = self.notebook()                                                      # from the file rough.md
        convert.approve_book("rough", to="03_Knowledge/Physics")
        note = self.physics / "rough.md"
        note.write_text(note.read_text(encoding="utf-8") + "\nmy own line\n", encoding="utf-8")
        with self.assertRaisesRegex(cc.Refused, "already"):
            convert.new_job([cc.ORIGINALS / first["id"] / "rough.md"])               # the same page again
        base = test_convert.fake_job({"blocks": [{"source": "rough.md", "reader": "text"}]})["notes"][0]
        new = [{**base, "title": "PR 3 – Wire", "unit": "PR 3", "folder": "03_Knowledge/Physics", "figures": [], "body": "Uses idea 3 and Fact 1."}]
        with mock.patch.object(conv_write, "write_job", lambda *a, **k: {"notes": new if k["joins"] else 1 / 0, "warnings": [], "notebook": True}):
            job = self.run_drop(text="page of PR 3")[0]
        self.assertEqual((job["joins"], job["status"]), (first["id"], "ready"))
        self.assertNotIn("PR 3", note.read_text(encoding="utf-8"))                                   # nothing without his OK
        self.assertIn("1 new chapter(s) in rough.md: PR 3 – Wire", convert.approve_book("rough"))
        md = note.read_text(encoding="utf-8")
        self.assertIn("my own line", md)
        self.assertIn("| [[#PR 3 – Wire\\|PR 3 – Wire]] | Fact 1, Idea 3 |", md)
        self.assertIn("[[#Fact 1|Fact 1]]", md.split("# PR 3 – Wire")[-1])
        self.assertEqual(self.made[-1], ["Laws", "PR 1 – Rod", "PR 2 – Ball", "PR 3 – Wire"])
        self.assertEqual(convert.staged(), [])

    def test_a_name_may_come_back_with_new_files(self):
        self.run_drop(text="one")
        self.assertEqual(convert.fresh_entries(), [])
        convert.approve("Plates")
        self.assertEqual(convert.fresh_entries(), [])
        (self.drop / "rough.md").write_text("two", encoding="utf-8")
        self.assertEqual(convert.fresh_entries(), ["rough.md"])


if __name__ == "__main__":
    unittest.main()
