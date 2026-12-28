"""Tests for conv_readers.py: both models are fakes."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from pack import PACK

from aglow_plugin_convert import conv_common as cc
from aglow_plugin_convert import conv_read
from aglow_plugin_convert import conv_readers as r
import qwen

CLEAR = "The block slides down the plane with friction.\n\n$$N = mg\\cos\\alpha$$\n"


def page(text=CLEAR, **kw):
    return {"image": "a.jpg", "turn": 0, "text": text, "confidence": "high", "uncertain": [], "figures": [], **kw}


class ReaderTests(unittest.TestCase):
    IMAGES = [{"source": "a.jpg", "page": 1, "image": "pages/a.jpg"}, {"source": "b.jpg", "page": 1, "image": "pages/b.jpg"}]

    def setUp(self):
        for p in (mock.patch.object(r, "small", lambda path, side=0: "abc"), mock.patch.object(r.conv_learn, "prompt", lambda: "")):
            p.start()
            self.addCleanup(p.stop)

    def local(self, *answers):
        left = list(answers)
        def see(prompt, pictures, **kw):
            self.assertIn("The picture you see is the file a.jpg", prompt)
            self.assertNotIn("%s", prompt)
            a = left.pop(0)
            if isinstance(a, Exception):
                raise a
            return json.dumps({"pages": [a]}), ""
        return r.read_local(self.IMAGES[:1], "x", see)[0]

    def test_two_equal_readings_are_trusted(self):
        got = self.local(page(), page(CLEAR.replace("mg\\cos", "mg \\, \\cos").replace("The block", "**The** block")))
        self.assertEqual((got["why"], got["reader"], got["text"]), ([], "qwen", CLEAR))

    def test_what_is_not_trusted(self):
        for a, b, word in ((page(), page("Something else is written here, about a rope."), "differ"),
                           (page("A long line about a rope over a pulley and two different blocks. $x = 1$ $y = 2$ $z = 3$"),
                            page("A long line about a rope over a pulley and two different blocks. $x = 7$ $y = 9$ $z = 3$"), "formulas"),
                           (page(confidence="medium"), page(), "not sure"), (page(CLEAR + "[?]"), page(CLEAR + "[?]"), "could not read"),
                           (page("the same words again " * 9), page("the same words again " * 9), "repeats"), (page(""), page(""), "no text")):
            self.assertIn(word, " ".join(self.local(a, b)["why"]))

    def test_a_broken_answer_is_no_reading(self):
        self.assertIsNone(self.local(OSError("down"))["text"])
        self.assertEqual(self.local(page(), OSError("down"))["why"], ["read only once"])

    def test_what_is_handwriting(self):
        say = lambda text: lambda prompt, pictures, **kw: (text, "")
        self.assertEqual([r.by_hand("a.jpg", say(t)) for t in ("PRINTED", "printed.", "HANDWRITTEN", "", "PRINTED and HANDWRITTEN")], [False, False, True, True, True])
        def down(*a, **k):
            raise OSError("down")
        self.assertTrue(r.by_hand("a.jpg", down))

    def test_handwriting_and_hard_pages_go_to_claude(self):
        local_saw = []
        mine = lambda images, folder: local_saw.extend(im["source"] for im in images) or [
            {**im, "text": "one", "why": [] if im["source"] == "a.jpg" else ["differ"]} for im in images]
        printed, written = lambda p: False, lambda p: True
        asked = []
        def claude(images, folder):
            asked.extend(im["source"] for im in images)
            return [{**im, "text": "two", "reader": "claude"} for im in images]
        self.assertEqual([p["text"] for p in r.read_auto(self.IMAGES, "x", mine, claude, printed)], ["one", "two"])
        self.assertEqual((asked, local_saw), (["b.jpg"], ["a.jpg", "b.jpg"]))
        self.assertEqual([p["text"] for p in r.read_auto(self.IMAGES, "x", mine, claude, written)], ["two", "two"])
        self.assertEqual(local_saw, ["a.jpg", "b.jpg"])                   # handwriting is not even tried
        none = lambda images, folder: [{**im, "text": None, "error": None} for im in images]       # tonight's pages are used up
        self.assertEqual([p["text"] for p in r.read_auto(self.IMAGES, "x", mine, none, printed)], ["one", None])      # it waits

    def test_without_the_image_file_claude_reads(self):
        with mock.patch.object(qwen, "vision_file", return_value=None):
            self.assertIs(r.choose("auto"), conv_read.read_pages_claude)
            self.assertIn("image file is missing", r.bench("local"))
            self.assertNotIn("--mmproj", qwen.server_command())
        with mock.patch.object(qwen, "vision_file", return_value=Path("/m/mmproj-F16.gguf")):
            self.assertIs(r.choose("auto"), r.read_auto)
            self.assertIs(r.choose("claude"), conv_read.read_pages_claude)
            self.assertIn(str(Path("/m/mmproj-F16.gguf")), qwen.server_command())

    def test_score_of_a_reader(self):
        read = lambda images, folder: [{**images[0], "text": CLEAR if "a" in images[0]["source"] else "nothing", "why": []}]
        said = r.bench("local", read=read, pages=[(Path("/x/a.jpg"), CLEAR), (Path("/x/b.jpg"), "$F = ma$ and more")])
        self.assertIn("formulas 50 %", said)
        self.assertIn("2 of 2 pages taken", said)


if __name__ == "__main__":
    unittest.main()
