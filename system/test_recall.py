#!/usr/bin/env python3
"""Search over the whole second brain: passages, scopes, dates, names, links, privacy."""

import json
import os
import time
import unittest
from datetime import timedelta
from unittest import mock

import embed
import recall
from world import TODAY, World


class RecallTests(unittest.TestCase):
    def setUp(self):
        self.w = World(self)
        self.b = self.w.brain

    def names(self, *a, **k):
        return [h["path"].name for h in self.b.search(*a, **k)]

    def test_gives_the_passage_with_its_heading(self):
        h = self.b.search("slope steeper than the friction angle")[0]
        self.assertEqual(h["path"].name, "Friction.md")
        self.assertIn("steeper than the friction angle", h["text"])
        self.assertIn("Wedge", h["head"])
        self.assertIn("steeper", "\n".join(h["path"].read_text(encoding="utf-8").splitlines()[h["line"] - 1:]))
        shown = recall.show([h])
        self.assertIn("Friction", shown)
        self.assertIn("steeper", shown)

    def test_scopes_and_dates(self):
        self.w.write("01_Daily/2026-01-05.md", "# Mon\n\n## Log\n- 10:00 friction experiment with tape\n")
        self.assertIn("2026-01-05.md", self.names("friction experiment tape", where="daily"))
        self.assertNotIn("Friction.md", self.names("friction experiment tape", where="daily"))
        self.assertNotIn("2026-01-05.md", self.names("friction experiment tape", since=TODAY - timedelta(days=3)))
        self.assertIn("Timeline.md", self.names("space camp form", where="plans"))
        self.assertIn("Timeline.md", self.names("space camp form", where=str(self.w.hub)))
        self.assertEqual(self.names("space camp form", where="physics"), [])

    def test_new_text_is_found_at_once(self):
        self.assertNotIn("New.md", self.names("quokka telescope"))
        self.w.write("03_Knowledge/New.md", "# New\nThe quokka looks through a telescope.\n")
        self.assertIn("New.md", self.names("quokka telescope"))

    def test_searching_never_waits_for_the_embeddings(self):
        def slow(*a, **k):
            time.sleep(3)
            return {"files": {}}
        with mock.patch.object(embed, "available", return_value=True), mock.patch.object(embed, "update", side_effect=slow):
            self.w.write("03_Knowledge/New.md", "# New\nThe quokka looks through a telescope.\n")
            t = time.time()
            self.assertIn("New.md", self.names("quokka telescope"))
            self.assertLess(time.time() - t, 1.5)

    def test_find_by_name(self):
        self.assertEqual(self.b.find("friction").name, "Friction.md")
        self.assertEqual(self.b.find("[[Friction#Idea 6|x]]").name, "Friction.md")
        self.assertEqual(self.b.find("Ladder.md").name, "Ladder.md")
        for name in ("no such note at all", "diary", ""):
            with self.assertRaises(recall.NotFound, msg=name):
                self.b.find(name)

    def test_links_both_ways(self):
        out = self.b.links(self.b.find("Ladder"))
        self.assertIn("Friction", str(out))

    def test_private_is_never_seen(self):
        self.assertEqual([h for h in self.b.search("secret flamingo diary") if "06_Private" in str(h["path"])], [])
        self.assertFalse([n for n in self.b.notes() if "06_Private" in n.parts])

    def test_old_chats(self):
        chats = self.w.root / "chats"
        chats.mkdir()
        (chats / "20261220-101010.json").write_text(json.dumps({"id": "20261220-101010", "title": "Bench supply", "saved": "2026-12-20T10:10:10", "messages": [
            {"role": "user", "content": "should I buy the bench supply first?"}, {"role": "assistant", "content": "The bench supply is on the A list, buy it before the scope."},
            {"role": "tool", "content": "raw output zebra"}]}), encoding="utf-8")
        hits = self.b.search("bench supply before the scope", where="chats")
        self.assertIn("A list", hits[0]["text"])
        self.assertNotIn("zebra", " ".join(h["text"] for h in self.b.search("zebra", where="chats")))

    def test_code_comments_are_no_headings(self):
        text = "# Title\n\n```python\n# not a heading\nx = 1\n```\n\n## Real\nbody\n"
        self.assertEqual([t for _, _, t in recall.outline(text)], ["Title", "Real"])
        self.assertIsNone(recall.section(text, "not a heading"))
        self.assertIsNotNone(recall.section(text, "real"))

    def test_the_date_of_a_note(self):
        self.w.write("01_Daily/2026-01-05.md", "# Mon\n")
        self.assertEqual(str(recall.day_of(self.w.vault / "01_Daily/2026-01-05.md")), "2026-01-05")

    def test_deleted_notes_disappear(self):
        self.assertIn("Ladder.md", self.names("pivot unknown forces"))
        os.unlink(self.w.vault / "03_Knowledge/Physics/Ladder.md")
        self.assertNotIn("Ladder.md", self.names("pivot unknown forces"))


if __name__ == "__main__":
    unittest.main()
