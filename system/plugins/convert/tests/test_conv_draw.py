"""Tests for the drawing clean-up."""
import subprocess
import tempfile
import unittest
from pathlib import Path

from pack import PACK

import machine

from aglow_plugin_convert import conv_draw


class DrawTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def draw(self, *shapes, size="400x300", back="white"):
        args = [x for s in shapes for x in ("-draw", s)]
        subprocess.run([machine.tool("magick"), "-size", size, f"xc:{back}", "-fill", "none", "-stroke", "black", "-strokewidth", "3", *args,
                        str(self.dir / "in.png")], check=True)
        ok = conv_draw.clean(self.dir / "in.png", self.dir / "out.png")
        return conv_draw.image_info(self.dir / "out.png")[:2] if ok else None

    def boxes(self, *shapes):
        """What is thrown away, as boxes in the picture that is examined (here: the same size)."""
        self.draw(*shapes)
        w, h, _ = conv_draw.image_info(self.dir / "in.png")
        raw = conv_draw.magick("in.png", "-colorspace", "gray", "-depth", "8", "gray:-", cwd=self.dir)
        found = conv_draw.components(bytearray(v < conv_draw.INK for v in raw), w, h)
        return sorted(c["box"][0] for c in conv_draw.scraps(found, w, h))

    CIRCLE = "circle 200,150 200,60"

    def test_a_cut_off_word_goes_as_a_whole(self):
        word = ["line 370,20 370,40", "line 380,20 380,40", "line 390,20 390,40", "line 399,20 399,40"]
        self.assertEqual(len(self.boxes(self.CIRCLE, *word)), 4)

    def test_a_whole_label_stays(self):
        label = ["line 340,20 340,40", "line 350,20 350,40", "line 360,20 360,40"]
        self.assertEqual(self.boxes(self.CIRCLE, *label), [])

    def test_a_line_of_the_drawing_may_touch_the_edge(self):
        self.assertEqual(self.boxes(self.CIRCLE, "line 0,240 399,240"), [])

    def test_trimmed_and_larger(self):
        w, h = self.draw(self.CIRCLE)
        self.assertAlmostEqual(w / h, 1, delta=0.03)
        self.assertGreater(w, 550)
        self.assertFalse(list(self.dir.glob("*.pgm")))

    def test_the_original_is_not_touched(self):
        self.draw(self.CIRCLE)
        before = (self.dir / "in.png").read_bytes()
        conv_draw.clean(self.dir / "in.png", self.dir / "out.png")
        self.assertEqual((self.dir / "in.png").read_bytes(), before)

    def test_a_letter_beside_the_drawing_stays_when_the_word_next_to_it_goes(self):
        word = [f"line {x},140 {x},156" for x in (298, 312, 326, 340, 354, 368, 382, 399)]
        gone = self.boxes(self.CIRCLE, *word)
        self.assertEqual(len(gone), 7)
        self.assertGreater(gone[0], 305)

    def darkness(self, *shapes, at):
        """0 = black, 1 = white at one spot of the cleaned picture, given in the coordinates of the drawing."""
        w, h = self.draw(*shapes)
        x, y = round(w * at[0]), round(h * at[1])
        return float(conv_draw.magick("out.png", "-crop", f"24x24{x - 12:+d}{y - 12:+d}", "-format", "%[fx:minima]", "info:", cwd=self.dir))

    def test_a_pale_pencil_line_stays(self):
        pale = ["stroke gray73 circle 200,150 200,60", "stroke black line 200,150 260,150"]
        self.assertLess(self.darkness(*pale, at=(0.055, 0.5)), 0.5)
        w, h = self.draw(*pale, "stroke gray94 line 0,100 399,100")
        self.assertAlmostEqual(w / h, 1, delta=0.03)                       # the squares of the paper don't count as ink

    def test_the_red_margin_goes_but_a_red_pen_stays(self):
        w, h = self.draw(self.CIRCLE, "stroke #f0b8b8 line 50,0 50,299")
        self.assertAlmostEqual(w / h, 1, delta=0.03)
        self.assertIsNotNone(self.draw("stroke #d02020 circle 200,150 200,60"))

    def test_a_photo_is_left_alone(self):
        self.assertIsNone(self.draw(self.CIRCLE, back="gray40"))
        self.assertIsNone(self.draw(size="200x200"))


if __name__ == "__main__":
    unittest.main()
