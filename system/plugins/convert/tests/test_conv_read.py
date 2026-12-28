#!/usr/bin/env python3
"""Tests for conv_read.py. No model calls: the page reader is always a fake. Files are made in a temp folder."""

import os
import base64
import json
import re
import shutil
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from pack import PACK

import machine

from aglow_plugin_convert import conv_common as cc
from aglow_plugin_convert import conv_read as cr

TOOLS = all(machine.installed(t) for t in ("magick", "pdftotext", "pdftoppm", "pdfimages", "pdfinfo", "pdftohtml"))
PROSE = ("Before the pendulum was used, most clocks lost about fifteen minutes every day. In that year a "
         "scientist made the first clock with a pendulum, and the error fell to a few seconds. The reason is that "
         "a pendulum of a given length always takes nearly the same time for one swing.")


def html(text, picture=lambda node: None):
    return cr.Page(text, picture).markdown()


def no_reader(images, folder):
    raise AssertionError("the page reader must not be called")


def answer(*pages):
    return {"text": json.dumps({"pages": list(pages)}), "error": None, "cost": 0}


def page(image, text="some words", **more):
    return {"image": image, "text": text, "confidence": "high", "uncertain": [], "figures": [], **more}


def make_pdf(path, pages):
    """A small real PDF. pages: [(lines of text, drawing operators, image as (w, h, rgb bytes) or None)]."""
    objs = ["<</Type/Catalog/Pages 2 0 R>>", "", "<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>"]
    kids = []
    for lines, draw, image in pages:
        body = "BT /F1 11 Tf 14 TL 60 780 Td " + " ".join(f"({t}) Tj T*" for t in lines) + " ET\n" + draw
        xobject = ""
        if image:
            w, h, rgb = image
            objs.append(f"<</Type/XObject/Subtype/Image/Width {w}/Height {h}/ColorSpace/DeviceRGB/BitsPerComponent 8"
                        f"/Filter/ASCIIHexDecode/Length {2 * len(rgb) + 1}>>stream\n{rgb.hex()}>\nendstream")
            xobject = f"/XObject<</Im {len(objs)} 0 R>>"
        objs.append(f"<</Length {len(body)}>>stream\n{body}\nendstream")
        objs.append(f"<</Type/Page/Parent 2 0 R/MediaBox[0 0 595 842]/Contents {len(objs)} 0 R"
                    f"/Resources<</Font<</F1 3 0 R>>{xobject}>>>>")
        kids.append(f"{len(objs)} 0 R")
    objs[1] = f"<</Type/Pages/Count {len(kids)}/Kids[{' '.join(kids)}]>>"
    out, offsets = "%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n{o}\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n" + "".join(f"{o:010d} 00000 n \n" for o in offsets)
    out += f"trailer<</Size {len(objs) + 1}/Root 1 0 R>>\nstartxref\n{xref}\n%%EOF"
    Path(path).write_bytes(out.encode("latin-1"))
    return path


CIRCLE = ("2 w 200 400 m 200 455 155 500 100 500 c 45 500 0 455 0 400 c 0 345 45 300 100 300 c 155 300 200 345 "
          "200 400 c S 100 400 m 200 400 l S")
STRIPES = (120, 90, bytes(v for y in range(90) for x in range(120) for v in ((200, 30, 30) if x // 10 % 2 else
                                                                            (20, 20, 160))))


def setUpModule():
    """Slow, and it needs LaTeX, image tools and a sandbox of its own: not inside a worker's sandbox.
    /night-review runs it on the merged code."""
    if os.environ.get("AGLOW_SANDBOX"):
        raise unittest.SkipTest("runs outside the worker sandbox")


class TempCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name).resolve()
        self.src = self.dir / "src"
        self.work = self.dir / "work"
        self.src.mkdir()

    def write(self, name, data):
        path = self.src / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data if isinstance(data, bytes) else data.encode("utf-8"))
        return path

    def magick(self, *args):
        subprocess.run([machine.tool("magick"), *map(str, args)], check=True, capture_output=True)

    def photo(self, name="IMG_1.jpg", size="800x1000"):
        """A page that no OCR will accept: a drawing and one short word."""
        path = self.src / name
        self.magick("-size", size, "xc:#f0ead8", "-fill", "none", "-stroke", "#203070", "-strokewidth", "5", "-draw",
                    "circle 400,500 400,350", "-draw", "line 100,650 700,650", "-draw", "line 100,120 300,150", path)
        return path


class TestSmallThings(unittest.TestCase):
    def test_kind_of(self):
        for name, kind in {"a.PDF": "pdf", "a.b.html": "html", "x.htm": "html", "n.md": "text", "n.txt": "text",
                           "IMG.HEIC": "image", "p.jpeg": "image", "w.webp": "image", "d.docx": "docx",
                           "d.xlsx": "unsupported", "noext": "unsupported", ".pdf": "unsupported"}.items():
            self.assertEqual(cr.kind_of(name), kind, name)

    def test_natural_order(self):
        names = ["IMG_10.jpg", "img_2.jpg", "IMG_1.jpg", "1.txt", "a10b2", "a10b10", "a9"]
        self.assertEqual(sorted(names, key=cr.natural_key),
                         ["1.txt", "a9", "a10b2", "a10b10", "IMG_1.jpg", "img_2.jpg", "IMG_10.jpg"])

    def test_decode(self):
        self.assertEqual(cr.decode("момент ω".encode()), "момент ω")
        self.assertEqual(cr.decode("\ufeffhi".encode("utf-8")), "hi")
        self.assertEqual(cr.decode("привет".encode("utf-16")), "привет")
        self.assertEqual(cr.decode("Момент инерции".encode("cp1251")), "Момент инерции")
        self.assertEqual(cr.decode("Café à Genève".encode("latin-1")), "Café à Genève")
        self.assertEqual(cr.decode("закон".encode("koi8-r"), "koi8-r"), "закон")
        self.assertEqual(cr.decode("Момент".encode("cp1251"), "no-such-encoding"), "Момент")

    def test_tex_delims(self):
        self.assertEqual(cr.tex_delims(r"so \( a = b \) and"), "so $a = b$ and")
        self.assertEqual(cr.tex_delims(r"so \[ a = b \] and").strip(), "so \n\n$$\na = b\n$$\n\n and")
        self.assertIn("$$\n\\begin{aligned}\na &= b\n\\end{aligned}\n$$", cr.tex_delims(
            "\\begin{align*} a &= b \\end{align*}"))
        for same in (r"`\(x\)`", "```\n\\[x\\]\n```", r"$\begin{matrix} a \\[2pt] b \end{matrix}$"):
            self.assertEqual(cr.tex_delims(same), same)

    def test_fake_markers_are_disarmed(self):
        self.assertEqual(cr.plain("a {{fig-1}} b\ue0001\ue001"), "a {{ fig-1 }} b1")

    def test_good_text(self):
        self.assertTrue(cr.good_text(PROSE))
        self.assertTrue(cr.good_text("Chapter 1"))
        self.assertTrue(cr.good_text("Момент инерции кольца равен произведению массы на квадрат радиуса"))
        self.assertTrue(cr.good_text("F = ma,  E = mc²,  ∫ x dx = x²/2,  α + β = γ,  p = 5·10³"))
        self.assertFalse(cr.good_text(""))
        self.assertFalse(cr.good_text("--- ... !!"))
        self.assertFalse(cr.good_text("\ufffd\ufffd\ufffd a \ufffd\ufffd"))
        self.assertFalse(cr.good_text("(cid:12)(cid:4)(cid:88)(cid:2)(cid:9)(cid:7)"))
        shifted = "".join(chr((ord(c) - 97 + 3) % 26 + 97) if c.isalpha() else c for c in PROSE.lower())
        self.assertFalse(cr.good_text(shifted))

    def test_layer_of_a_scan_is_only_trusted_for_prose(self):
        self.assertTrue(cr.layer_ok(PROSE))
        self.assertFalse(cr.layer_ok("Scanned with CamScanner"))
        self.assertFalse(cr.layer_ok(PROSE + " x = v t + a t^2 / 2 , F = m a , p = m v , E = m g h , T = 2 pi r"))

    def test_good_box(self):
        self.assertEqual([round(v, 2) for v in cr.good_box([0.1, 0.2, 0.5, 0.6])], [0.08, 0.18, 0.52, 0.62])
        self.assertEqual(cr.good_box([0, 0, 1.01, 0.5]), (0.0, 0.0, 1.0, 0.52))
        for bad in (None, [], [1, 2], "abcd", [0.5, 0.5, 0.4, 0.6], [120, 80, 400, 300], [0.5, 0.5, 0.501, 0.501],
                    [0, 0, 1, 1], [-0.5, 0, 0.5, 0.5], [float("nan")] * 4, [None] * 4):
            self.assertIsNone(cr.good_box(bad), bad)

    def test_columns(self):
        def words(per_line):
            return [(x, y / 50, x + 0.03, y / 50 + 0.015, "word") for y in range(5, 45) for x in per_line]
        two = [0.05 + i * 0.045 for i in range(9)] + [0.53 + i * 0.045 for i in range(9)]
        one = [0.05 + i * 0.044 + 0 for i in range(20)]
        self.assertTrue(cr.two_columns(words(two)))
        self.assertIsNone(cr.two_columns([(x + (y * 0.007) % 0.03, y / 50, x + (y * 0.007) % 0.03 + 0.036, y / 50 + 0.01,
                                           "w") for y in range(5, 45) for x in one]))
        self.assertIsNone(cr.two_columns([]))


class TestTesseractDecision(unittest.TestCase):
    @staticmethod
    def words(text, conf=96.0):
        return [(conf, w, (0, 0, 10, 10), ("1", "1", str(i // 10))) for i, w in enumerate(text.split())]

    def test_prose_passes(self):
        text, uncertain, confidence = cr.typed_scan(self.words(PROSE))
        self.assertTrue(text.startswith("Before the pendulum"))
        self.assertEqual((uncertain, confidence), ([], "high"))

    def test_everything_doubtful_is_refused(self):
        self.assertIsNone(cr.typed_scan(self.words(PROSE, 80)), "low confidence")
        self.assertIsNone(cr.typed_scan(self.words("the end of the line")), "too short")
        self.assertIsNone(cr.typed_scan(self.words("Момент инерции кольца " * 20)), "not English")
        self.assertIsNone(cr.typed_scan(self.words(PROSE + " v = w R so E = m v^2 / 2 + I w^2 / 2")), "maths")
        self.assertIsNone(cr.typed_scan(self.words("qui zorp blat drang " * 15)), "no dictionary words")

    def test_tsv(self):
        tsv = ("level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n"
               "4\t1\t1\t1\t1\t0\t5\t6\t70\t8\t-1\t\n5\t1\t1\t1\t1\t1\t5\t6\t7\t8\t91.5\tHello\n5\t1\t1\t1\t1\t2\t9\t9\t9\t9\t95\t \n")
        self.assertEqual(cr.tesseract_words(tsv), [(91.5, "Hello", (5, 6, 7, 8), ("1", "1", "1"))])


class TestDrawings(unittest.TestCase):
    def pgm(self, rects, w=700, h=1000):
        px = bytearray(b"\xff" * w * h)
        for x0, y0, x1, y1 in rects:
            for y in range(y0, y1):
                px[y * w + x0:y * w + x1] = bytes(x1 - x0)
        return b"P5\n%d %d\n255\n" % (w, h) + bytes(px)

    def test_finds_a_drawing_and_ignores_words_and_lines(self):
        pgm = self.pgm([(100, 100, 400, 110), (100, 100, 110, 300), (50, 600, 200, 620), (50, 800, 650, 802)])
        boxes = cr.drawings(pgm, [(50 / 700, 0.6, 200 / 700, 0.62)])
        self.assertEqual([[round(v, 3) for v in b] for b in boxes], [[0.143, 0.1, 0.571, 0.3]])

    def test_bad_data(self):
        self.assertEqual(cr.drawings(b"P5\n10 10\n255\nxx", []), [])
        self.assertEqual(cr.drawings(b"nonsense", []), [])

    def test_labels_and_prose(self):
        line = [(0.1 + i * 0.05, 0.295, 0.14 + i * 0.05, 0.305, "word") for i in range(9)]
        label = [(0.58, 0.2, 0.6, 0.215, "v")]
        self.assertEqual(cr.with_labels((0.2, 0.1, 0.575, 0.3), line + label), (0.2, 0.1, 0.6, 0.3))
        self.assertTrue(cr.is_text((0.05, 0.25, 0.7, 0.35), line * 3))
        self.assertFalse(cr.is_text((0.2, 0.1, 0.6, 0.29), label))


class TestHtml(unittest.TestCase):
    def test_drops_everything_around_the_article(self):
        md = html("""<html><head><title>T - Site</title><style>p{}</style></head><body class="has-sidebar no-comments">
            <div id="cookie-banner">We use cookies</div><header><a href="/">Site</a><nav>Menu</nav></header>
            <div class="sidebar-box">Popular</div><!-- secret --><script>var x = 1</script>
            <article><header><h1>Title <a class="headerlink" href="#t">¶</a></h1></header><p>Body text.</p>
            <div class="share-buttons">Tweet</div></article>
            <div id="comments">Great post</div><footer>© 2026</footer></body></html>""")
        self.assertEqual(md, "# Title\n\nBody text.")

    def test_similar_class_names_are_kept(self):
        md = html('<h1>A</h1><section id="comments"><h2>Comments</h2><p>on style</p></section>'
                  '<div class="related-rates">Related rates</div><p class="has-menu">x</p>'
                  '<a class="reference internal" href="https://a.org">ref</a>')
        for text in ("on style", "Related rates", "x", "[ref](https://a.org)"):
            self.assertIn(text, md)

    def test_header_with_the_only_title(self):
        self.assertEqual(html("<header><nav>Menu</nav><h1>Real title</h1></header><p>Text</p>"), "# Real title\n\nText")
        self.assertEqual(html("<title>Only here</title><p>Text</p>"), "# Only here\n\nText")

    def test_inline(self):
        self.assertEqual(html("<p>a <b> bold </b>and <i>it</i>, x<sup>2</sup> <code>a * b</code><br>new&nbsp;line"
                              " <a href='/local'>here</a> <a href='https://e.org/a b(1)'>out</a>"),
                         "a **bold** and *it*, x<sup>2</sup> `a * b`\nnew line here [out](https://e.org/a%20b%281%29)")

    def test_nested_lists_with_unclosed_tags(self):
        self.assertEqual(html("<ul><li>one<ul><li>deep<li>deeper</ul><li>two</ul><ol start=3><li><p>a</p><p>b</p></ol>"),
                         "- one\n  - deep\n  - deeper\n- two\n\n3. a\n\n   b")

    def test_tables(self):
        self.assertEqual(html("<table><tr><th>A<th>B<tr><td rowspan=2>x|y<td>\\(|a|\\)<tr><td>z</table>"),
                         "| A | B |\n| --- | --- |\n| x\\|y | $\\vert a\\vert$ |\n|  | z |")
        self.assertTrue(html("<table><tr><td>1<td>2</table>").startswith("|  |  |\n"), "no invented header")
        self.assertEqual(html("<table><tr><td><p>only layout</p></td></tr></table>"), "only layout")

    def test_code_is_untouched(self):
        md = html('<pre><code class="language-python">def f():\n    return "\\(x\\)"  '
                  '<span class="comment"># a &lt; b {{fig-1}}</span></code></pre>')
        self.assertEqual(md, '```python\ndef f():\n    return "\\(x\\)"  # a < b {{fig-1}}\n```')

    def test_katex_once(self):
        k = ('<span class="katex"><span class="katex-mathml"><math{}><semantics><mrow><mi>E</mi></mrow>'
             '<annotation encoding="application/x-tex">E = \\frac{{a}}{{b}}</annotation></semantics></math></span>'
             '<span class="katex-html" aria-hidden="true"><span>E=ab</span></span></span>')
        self.assertEqual(html(f"<p>so {k.format('')} ok</p>"), "so $E = \\frac{a}{b}$ ok")
        self.assertEqual(html(f'<p>so <span class="katex-display">{k.format("")}</span> ok</p>'),
                         "so\n\n$$\nE = \\frac{a}{b}\n$$\n\nok")

    def test_mathjax_2(self):
        md = html('<p>so <span class="MathJax_Preview">x2</span><span class="MathJax"><span>x2</span></span>'
                  '<script type="math/tex">x^2 < 3</script> and <div class="MathJax_Display">y</div>'
                  '<script type="math/tex; mode=display">\\int y\\,dy</script></p>')
        self.assertEqual(md, "so $x^2 < 3$ and\n\n$$\n\\int y\\,dy\n$$")

    def test_mathjax_3_and_mathml(self):
        md = html('<p><mjx-container class="MathJax"><mjx-math></mjx-math><mjx-assistive-mml><math><msup><mi>ω</mi>'
                  '<mn>2</mn></msup><mo>=</mo><mfrac><mrow><mi>g</mi><mi>sin</mi><mo>&#x2061;</mo><mi>θ</mi></mrow>'
                  '<msqrt><mi>R</mi></msqrt></mfrac></math></mjx-assistive-mml></mjx-container></p>')
        self.assertEqual(md, "$\\omega^{2}=\\frac{g\\sin\\theta}{\\sqrt{R}}$")

    def test_wikipedia_maths(self):
        md = html('<p><span class="mwe-math-element"><span class="mwe-math-mathml-inline" style="display: none;"><math>'
                  '<semantics><mi>E</mi><annotation encoding="application/x-tex">{\\displaystyle E=mc^{2}}</annotation>'
                  '</semantics></math></span><img src="https://w.org/x.svg" class="mwe-math-fallback-image-inline" '
                  'alt="{\\displaystyle E=mc^{2}}"></span><sup class="reference">[1]</sup></p>',
                  lambda n: self.fail("not a picture"))
        self.assertEqual(md, "$E=mc^{2}$")

    def test_lost_formulas_are_counted(self):
        p = cr.Page('<p>a <span class="MathJax"><span>x2</span></span> b</p>')
        self.assertEqual((p.markdown(), p.lost), ("a b", 1))

    def test_deep_nesting_and_broken_html(self):
        self.assertIn("deep", html("<div>" * 5000 + "deep"))
        self.assertIn("text", html("<p><b><table><tr><td>text</b></p></div></td>"))
        self.assertEqual(html(""), "")


class TestHtmlFiles(TempCase):
    def test_meta_charset(self):
        path = self.write("a.html", '<meta charset="windows-1251"><p>Сила тока</p>'.encode("cp1251"))
        r = cr.read_source(path, self.work, no_reader)
        self.assertEqual(r["blocks"], [{"source": "a.html", "page": 1, "reader": "html", "text": "Сила тока",
                                        "confidence": "high", "uncertain": [], "page_image": None}])

    @unittest.skipUnless(TOOLS, "needs magick")
    def test_pictures(self):
        (self.src / "page files").mkdir()
        self.magick("-size", "200x150", "gradient:red-blue", self.src / "page files" / "x 1.png")
        self.magick("-size", "16x16", "xc:red", self.src / "page files" / "icon.png")
        self.magick("-size", "200x150", "gradient:red-blue", self.dir / "outside.png")
        data = base64.b64encode((self.dir / "outside.png").read_bytes()).decode()
        path = self.write("p.html", f"""<h1>T</h1><ul><li>one <img src="page%20files/x%201.png" alt="A ring"></li><li>two</ul>
            <img src="page files/icon.png"><img src="../outside.png" alt="escape">
            <img src="https://cdn.org/far.png" alt="Far away"><img src="//t.org/p.gif" width=1 height=1>
            <p>end</p><img src="data:image/png;base64,{data}" alt="inline">""")
        r = cr.read_source(path, self.work, no_reader)
        self.assertEqual(r["blocks"][0]["text"], "# T\n\n- one\n- two\n\n{{fig-1}}\n\nend\n\n{{fig-2}}")
        self.assertEqual([f["caption"] for f in r["figures"]], ["A ring", "inline"])
        self.assertTrue((self.work / r["figures"][0]["file"]).is_file())
        self.assertRegex(r["figures"][0]["file"], r"^figs/p-[0-9a-f]{6}-fig-1\.png$")
        self.assertEqual([w.split(": ", 1)[1] for w in r["warnings"]],
                         ['picture not saved with the page: "escape"', 'picture not saved with the page: "Far away"'])


class TestText(TempCase):
    def test_kept_as_it_is(self):
        text = "---\ntags: [x]\n---\n> [!note] Hi\n> $a$ and \\(b\\) [[link]]\n\n\n\n![web](https://a.org/x.png)"
        r = cr.read_source(self.write("n.md", text), self.work, no_reader)
        self.assertEqual((r["blocks"][0]["text"], r["warnings"]), (text, []))

    def test_cp1251(self):
        r = cr.read_source(self.write("n.txt", "Закон Ома".encode("cp1251")), self.work, no_reader)
        self.assertEqual(r["blocks"][0]["text"], "Закон Ома")

    @unittest.skipUnless(TOOLS, "needs magick")
    def test_embeds(self):
        self.magick("-size", "200x150", "gradient:red-blue", self.src / "x.png")
        self.magick("-size", "200x150", "gradient:green-blue", self.src / "y.png")
        path = self.write("n.md", "one ![[x.png|300]] two\nthree\n\n![Label](y.png)\n\n> quote\n> ![[gone.png]]\nend\n"
                          "```\n![[x.png]]\n```")
        r = cr.read_source(path, self.work, no_reader)
        self.assertEqual(r["blocks"][0]["text"].replace("\n\n\n", "\n\n"),
                         "one  two\nthree\n\n{{fig-1}}\n\n{{fig-2}}\n\n> quote\n> ![[gone.png]]\nend\n```\n![[x.png]]\n```")
        self.assertEqual([f["caption"] for f in r["figures"]], ["", "Label"])
        self.assertEqual(r["warnings"], ['n.md: picture "gone.png" is not next to the file'])

    def test_binary_and_empty(self):
        for name, data in (("a.txt", b"\0\1\2\0"), ("b.txt", b""), ("c.xyz", b"hi")):
            r = cr.read_source(self.write(name, data), self.work, no_reader)
            self.assertEqual((r["blocks"], len(r["warnings"])), ([], 1), name)


class TestDocx(TempCase):
    def docx(self, body):
        w = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
        m = "http://schemas.openxmlformats.org/officeDocument/2006/math"
        path = self.src / "d.docx"
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("word/document.xml", f'<w:document xmlns:w="{w}" xmlns:m="{m}"><w:body>{body}</w:body></w:document>')
            z.writestr("word/styles.xml", f'<w:styles xmlns:w="{w}"><w:style w:styleId="1"><w:name w:val="heading 2"/>'
                                          '</w:style></w:styles>')
        return path

    def test_without_pandoc(self):
        path = self.docx('<w:p><w:pPr><w:pStyle w:val="1"/></w:pPr><w:r><w:t>Head</w:t></w:r></w:p>'
                         '<w:p><w:r><w:t>One </w:t></w:r><w:r><w:t>two</w:t></w:r></w:p>'
                         + "".join(f'<w:p><w:pPr><w:numPr><w:ilvl w:val="{i}"/></w:numPr></w:pPr><w:r><w:t>item</w:t></w:r></w:p>'
                                   for i in (0, 1)) +
                         '<w:tbl><w:tr><w:tc><w:p><w:r><w:t>a</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>b|c</w:t></w:r></w:p>'
                         '</w:tc></w:tr></w:tbl><w:p><m:oMath><m:r><m:t>E=mc</m:t></m:r></m:oMath></w:p>')
        with mock.patch("aglow_plugin_convert.conv_read.shutil.which", return_value=None):
            r = cr.read_source(path, self.work, no_reader)
        self.assertEqual(r["blocks"][0]["text"],
                         "## Head\n\nOne two\n\n- item\n  - item\n\n| a | b\\|c |\n| --- | --- |\n\nE=mc")
        self.assertEqual(r["blocks"][0]["confidence"], "low")
        self.assertIn("1 formulas lost their layout", r["warnings"][0])

    @unittest.skipUnless(machine.installed("pandoc") and machine.installed("magick"), "needs pandoc and magick")
    def test_real_word_file_with_formulas_and_picture(self):
        make = self.src / "make"
        make.mkdir()
        subprocess.run([machine.tool("magick"), "-size", "300x200", "xc:white", "-fill", "black", "-draw", "circle 150,100 150,150",
                        str(make / "p.png")], check=True)
        (make / "w.md").write_text("Field $E=\\sigma/2$ and\n\n$$\\int_0^1 x\\,dx$$\n\n![Lens](p.png)\n", encoding="utf-8")
        subprocess.run([machine.tool("pandoc"), "w.md", "-o", str(self.src / "w.docx")], cwd=make, check=True)
        r = cr.read_source(self.src / "w.docx", self.work, no_reader)
        text = r["blocks"][0]["text"]
        self.assertIn("Field $E = \\sigma/2$ and", text)
        self.assertIn("$$\\int_{0}^{1}", text)
        self.assertNotIn("`", text)     # GitHub's $`...`$ is not maths in Obsidian
        self.assertIn("{{fig-1}}", text)
        self.assertEqual(len(r["figures"]), 1)

    def test_damaged(self):
        with mock.patch("aglow_plugin_convert.conv_read.shutil.which", return_value=None):
            r = cr.read_source(self.write("d.docx", b"not a zip"), self.work, no_reader)
        self.assertEqual(r["warnings"], ["d.docx: the file is damaged or not a Word document"])


@unittest.skipUnless(TOOLS, "needs magick and poppler")
class TestPdf(TempCase):
    LINES = [PROSE[i:i + 90].replace("(", "").replace(")", "") for i in range(0, len(PROSE), 90)]

    def test_typed_page_with_a_drawing_and_a_picture(self):
        path = make_pdf(self.src / "h.pdf", [
            (self.LINES + ["Figure 1: A circle"], f"q 1 0 0 1 150 0 cm {CIRCLE} Q", None),
            (self.LINES, "q 200 0 0 150 100 300 cm /Im Do Q", STRIPES),
            (["F = ma, E = mc, v = wR, a = g, p = mv, T = 1/f, x = vt, W = Fs, P = Fv"], "", None)])
        r = cr.read_source(path, self.work, no_reader)
        self.assertEqual([(b["page"], b["reader"], b["confidence"], b["page_image"]) for b in r["blocks"]],
                         [(1, "pdftotext", "high", None), (2, "pdftotext", "high", None), (3, "pdftotext", "medium", None)])
        self.assertTrue(r["blocks"][0]["text"].startswith("Before the pendulum"))
        self.assertTrue(r["blocks"][0]["text"].endswith("Figure 1: A circle\n\n{{fig-1}}"))
        self.assertTrue(r["blocks"][1]["text"].endswith("\n\n{{fig-2}}"))
        self.assertEqual([(f["id"], f["page"], f["caption"]) for f in r["figures"]],
                         [("fig-1", 1, "Figure 1: A circle"), ("fig-2", 2, "")])
        w, h, _ = cr.image_info(self.work / r["figures"][1]["file"])
        self.assertEqual((w, h), (120, 90))
        self.assertEqual((r["warnings"], r["pending"]), ([], []))

    def test_a_logo_on_every_page_is_no_figure(self):
        path = make_pdf(self.src / "h.pdf", [(self.LINES, f"q .5 0 0 .5 400 0 cm {CIRCLE} Q", None)] * 4)
        self.assertEqual(cr.read_source(path, self.work, no_reader)["figures"], [])

    def test_mixed_pdf_sends_only_the_scan(self):
        self.photo("scan.png")
        self.magick(self.src / "scan.png", self.src / "scan.pdf")
        self.magick("-size", "400x500", "xc:white", self.src / "blank.pdf")
        make_pdf(self.src / "typed.pdf", [(self.LINES, "", None)])
        path = self.src / "лекция 2.pdf"
        subprocess.run([machine.tool("pdfunite"), *[str(self.src / f"{n}.pdf") for n in ("typed", "scan", "blank")], str(self.src / "all.pdf")],
                       check=True, capture_output=True)
        (self.src / "all.pdf").rename(path)
        seen = []

        def reader(images, folder):
            seen.extend(images)
            self.assertTrue((folder / Path(images[0]["image"]).name).is_file())
            return [{**im, "text": "hand text", "confidence": "high", "uncertain": [], "figures": []} for im in images]
        r = cr.read_source(path, self.work, reader)
        self.assertEqual([(im["source"], im["page"]) for im in seen], [("лекция 2.pdf", 2)])
        self.assertEqual([(b["page"], b["reader"]) for b in r["blocks"]], [(1, "pdftotext"), (2, "claude")])
        self.assertEqual(r["blocks"][1]["page_image"], seen[0]["image"])

    def test_page_cap_and_damaged_file(self):
        path = make_pdf(self.src / "h.pdf", [(self.LINES, "", None)] * 3)
        with mock.patch.object(cr, "MAX_PAGES", 2):
            r = cr.read_source(path, self.work, no_reader)
        self.assertEqual((len(r["blocks"]), r["warnings"]), (2, ["h.pdf: 3 pages, only the first 2 were read"]))
        r = cr.read_source(self.write("bad.pdf", b"%PDF-1.4 nothing here"), self.work, no_reader)
        self.assertEqual(r["blocks"], [])
        self.assertIn("damaged", r["warnings"][0])

    def test_flipped_and_split_pictures(self):
        rows = [{"index": 0, "object": "a", "w": 0.4, "h": 0.3}, {"index": 1, "object": "b", "w": 0.1, "h": 0.1}]
        places = [(0.1, 0.1, 0.5, 0.4), (0.6, 0.6, 0.7, 0.7)]
        drawn = [(0.1, 0.1, 0.5, 0.41), (0.5, 0.5, 0.9, 0.9)]     # the picture itself; a drawing with a small part b
        self.assertEqual(cr.Job.no_doubles(rows, rows, drawn, places), (rows[:1], drawn[1:]))


@unittest.skipUnless(TOOLS, "needs magick")
class TestPhotos(TempCase):
    def reader(self, **more):
        def read(images, folder):
            return [{**im, "text": "Text\n\n{{fig}}\n\nmore", "confidence": "high", "uncertain": ["w"],
                     "figures": [{"caption": "A ball", "box": [0.2, 0.3, 0.8, 0.7]}], **more} for im in images]
        return read

    def test_sideways_page_and_its_figure_are_turned(self):
        path = self.src / "side.png"                  # a ball top left; upright after 90 degrees clockwise: top right
        subprocess.run([machine.tool("magick"), "-size", "1000x600", "xc:white", "-fill", "black", "-draw", "circle 150,150 150,250",
                        "-draw", "line 700,100 900,500", str(path)], check=True)
        with mock.patch("aglow_plugin_convert.conv_draw.clean", return_value=False):         # the cut-out as it is, before it is trimmed
            r = cr.read_source(path, self.work, self.reader(turn=90, figures=[{"caption": "b", "box": [0, 0, 0.3, 0.8]}]))
        page, fig = self.work / r["blocks"][0]["page_image"], self.work / r["figures"][0]["file"]
        self.assertEqual(cr.image_info(page)[:2], (600, 1000))
        w, h = cr.image_info(fig)[:2]
        self.assertGreater(w, h)                      # the 300x480 crop lies on its side now
        def dark(x, y):
            out = subprocess.run([machine.tool("magick"), str(page), "-crop", f"1x1+{x}+{y}", "-colorspace", "gray", "-format",
                                  "%[fx:mean]", "info:"], capture_output=True, text=True, check=True, encoding="utf-8").stdout
            return float(out) < 0.5
        self.assertTrue(dark(450, 150))
        self.assertFalse(dark(150, 150))
        for wrong in (45, "90", None, True):          # anything else than a right angle is ignored
            r = cr.read_source(path, self.work, self.reader(turn=wrong))
            self.assertEqual(cr.image_info(self.work / r["blocks"][0]["page_image"])[:2], (1000, 600), wrong)

    def test_dark_page_gets_white_paper_but_a_photo_of_a_thing_stays(self):
        def mean(file, crop):
            return float(subprocess.run([machine.tool("magick"), str(file), "-crop", crop, "+repage", "-colorspace", "gray", "-format",
                                         "%[fx:mean]", "info:"], capture_output=True, text=True, check=True, encoding="utf-8").stdout)
        page = self.src / "dark.jpg"                  # grey paper that gets darker to the right, with thin dark lines
        subprocess.run([machine.tool("magick"), "-size", "900x1200", "gradient:#8a8a88-#4a4a49", "-fill", "none", "-stroke", "#151525",
                        "-strokewidth", "4", "-draw", "circle 450,500 450,350", "-draw", "line 100,900 700,900", str(page)], check=True)
        r = cr.read_source(page, self.work, self.reader())
        shown = self.work / r["blocks"][0]["page_image"]
        self.assertLess(mean(page, "100x100+20+1080"), 0.4)
        self.assertGreater(mean(shown, "100x100+20+1080"), 0.95)
        self.assertLess(mean(shown, "200x4+300+898"), 0.4)   # the ink is still there
        thing = self.src / "thing.jpg"                # a colourful picture
        subprocess.run([machine.tool("magick"), "-size", "900x1200", "gradient:#c04020-#2050a0", "-fill", "#20a040", "-draw",
                        "circle 450,500 450,200", str(thing)], check=True)
        r = cr.read_source(thing, self.work, self.reader())
        self.assertLess(mean(self.work / r["blocks"][0]["page_image"], "100x100+20+1080"), 0.5)

    def test_the_desk_around_the_sheet_is_cut_away(self):
        photo = self.src / "desk.jpg"                 # a sheet on a brown desk, a grey laptop above it
        subprocess.run([machine.tool("magick"), "-size", "900x1200", "xc:#4a2c1c", "-fill", "#808080", "-draw", "rectangle 0,0 900,120", "-fill", "#a0a09c",
                        "-draw", "rectangle 90,240 900,1000", "-fill", "none", "-stroke", "#151525", "-strokewidth", "4",
                        "-draw", "line 200,500 700,500", "-draw", "circle 450,700 450,620", str(photo)], check=True)
        x0, y0, x1, y1 = cr.sheet_box(photo)
        for got, want in zip((x0, y0, x1, y1), (0.1, 0.2, 1, 0.833)):
            self.assertAlmostEqual(got, want, delta=0.035)
        r = cr.read_source(photo, self.work, self.reader(text="words " * 60 + "\n\n{{fig}}", figures=[{"caption": "A ball", "box": [0.35, 0.48, 0.65, 0.7]}]))
        w, h = cr.image_info(self.work / r["blocks"][0]["page_image"])[:2]
        self.assertAlmostEqual(w / h, 810 / 760, delta=0.08)
        a, b = cr.image_info(self.work / r["figures"][0]["file"])[:2]       # its place was measured in the whole photo
        self.assertAlmostEqual(a / b, 1, delta=0.05)

    def test_no_sheet_no_cut(self):
        for name, args in (("white", ["xc:white"]), ("thing", ["gradient:#c04020-#2050a0"]),
                           ("two", ["xc:#4a2c1c", "-fill", "#a0a09c", "-draw", "rectangle 0,0 900,300", "-draw", "rectangle 0,900 900,1200"])):
            photo = self.src / f"{name}.jpg"
            subprocess.run([machine.tool("magick"), "-size", "900x1200", *args, str(photo)], check=True)
            self.assertIsNone(cr.sheet_box(photo), name)

    def test_a_drawing_is_trimmed_to_the_drawing(self):
        path = self.src / "page.png"
        subprocess.run([machine.tool("magick"), "-size", "1000x1000", "xc:white", "-fill", "none", "-stroke", "black", "-strokewidth", "4",
                        "-draw", "circle 500,500 500,400", "-draw", "line 210,480 230,520", str(path)], check=True)      # "/" cut off at the left
        r = cr.read_source(path, self.work, self.reader(figures=[{"caption": "A ball", "box": [0.24, 0.3, 0.8, 0.7]}]))
        w, h = cr.image_info(self.work / r["figures"][0]["file"])[:2]
        self.assertAlmostEqual(w / h, 1, delta=0.03)
        self.assertEqual(r["warnings"], [])

    def test_first_page_before_its_numbered_copies(self):
        names = ["Pasted image (2).png", "Pasted image.png", "Pasted image (10).png"]
        r = cr.read_job([self.photo(n) for n in names], self.work, self.reader())
        self.assertEqual([b["source"] for b in r["blocks"]],
                         ["Pasted image.png", "Pasted image (2).png", "Pasted image (10).png"])

    def test_metadata_is_gone_and_page_is_upright(self):
        path = self.photo(size="1000x800")
        exif = bytes.fromhex("45786966000049492a0008000000" "0200" "0f01" "0200" "08000000" "26000000"
                             "1201" "0300" "01000000" "06000000" "00000000") + b"TestCam\0"
        jpg = path.read_bytes()
        jpg = jpg[:2] + b"\xff\xe1" + (len(exif) + 2).to_bytes(2, "big") + exif + jpg[2:]
        jpg = jpg[:2] + b"\xff\xfe\x00\x0fsecret GPS 41" + jpg[2:]
        path.write_bytes(jpg)
        r = cr.read_source(path, self.work, self.reader())
        clean = self.work / r["blocks"][0]["page_image"]
        self.assertRegex(r["blocks"][0]["page_image"], r"^pages/img-1-[0-9a-f]{6}-001\.jpg$")
        for file in (clean, self.work / r["figures"][0]["file"]):
            for secret in (b"Exif", b"TestCam", b"secret", b"GPS"):
                self.assertNotIn(secret, file.read_bytes())
        self.assertEqual(cr.image_info(clean)[:2], (800, 1000), "turned upright")
        self.assertEqual(path.read_bytes(), jpg, "the original is untouched")

    def test_long_side_and_wrong_extension(self):
        path = self.src / "big.jpg"
        self.magick("-size", "3000x2400", "gradient:red-blue", f"png:{path}")
        r = cr.read_source(path, self.work, self.reader())
        self.assertEqual(cr.image_info(self.work / r["blocks"][0]["page_image"])[:2], (2000, 1600))
        r = cr.read_source(self.write("x.jpg", '<svg xmlns="http://www.w3.org/2000/svg"/>'), self.work, no_reader)
        self.assertEqual(r["warnings"], ["x.jpg: this is not an image file"])

    @mock.patch("aglow_plugin_convert.conv_draw.clean", return_value=False)
    def test_figure_from_box(self, _):
        r = cr.read_source(self.photo(), self.work, self.reader())
        self.assertEqual(r["blocks"][0]["text"], "Text\n\n{{fig-1}}\n\nmore")
        self.assertEqual(r["blocks"][0]["uncertain"], ["w"])
        f = r["figures"][0]
        self.assertEqual((f["caption"], f["whole_page"], f["page"], f["source"]), ("A ball", False, 1, "IMG_1.jpg"))
        w, h, _ = cr.image_info(self.work / f["file"])
        self.assertTrue(abs(w - 512) <= 2 and abs(h - 440) <= 2, "the box plus 2 % on each side")

    def test_bad_boxes_give_the_whole_page_once(self):
        figures = [{"caption": "one", "box": [120, 80, 400, 300]}, {"caption": "two"}, "junk"]
        r = cr.read_source(self.photo(), self.work, self.reader(figures=figures, text="a {{fig}} b {{fig}} c"))
        self.assertEqual(r["blocks"][0]["text"], "a\n\n{{fig-1}}\n\nb\n\nc")
        self.assertEqual([(f["caption"], f["whole_page"]) for f in r["figures"]], [("one; two", True)])

    def test_markers_and_figures_that_do_not_match(self):
        r = cr.read_source(self.photo(), self.work, self.reader(text="a {{fig}} b {{fig-7}} c"))
        self.assertEqual(r["blocks"][0]["text"], "a\n\n{{fig-1}}\n\nb\n\nc")
        r = cr.read_source(self.photo("b.jpg"), self.dir / "w2", self.reader(text="no marker"))
        self.assertEqual(r["blocks"][0]["text"], "no marker\n\n{{fig-1}}")

    def test_blank_page_costs_nothing(self):
        self.magick("-size", "600x800", "xc:white", self.src / "blank.png")
        r = cr.read_source(self.src / "blank.png", self.work, no_reader)
        self.assertEqual((r["blocks"], r["warnings"]), ([], ["blank.png: no text found"]))

    def test_strange_file_names(self):
        base = self.photo().read_bytes()
        names = ["-x [0]; echo 'hi'.jpg", "конспект по физике.jpg", "@list.jpg", "a %d %PATH% ^&.jpg"]
        if not machine.WINDOWS:                      # there no file can have such a name
            names += ['a:b%d "q".jpg', "*?.jpg", "x\ny.jpg"]
        paths = [self.write(n, base + bytes([i])) for i, n in enumerate(names)]
        r = cr.read_job(paths, self.work, self.reader())
        self.assertEqual(({b["source"] for b in r["blocks"]}, r["warnings"]), (set(names), []))
        files = [f["file"] for f in r["figures"]] + [b["page_image"] for b in r["blocks"]]
        self.assertEqual(len(set(files)), 2 * len(names))
        for f in files:
            self.assertRegex(f, r"^(figs|pages)/[a-z0-9-]+\.(png|jpg)$")
            self.assertTrue((self.work / f).is_file())

    def test_job_order_numbers_and_one_reader_call(self):
        calls = []

        def reader(images, folder):
            calls.append([im["source"] for im in images])
            return self.reader()(images, folder)
        paths = [self.photo("IMG_10.jpg"), self.photo("IMG_2.jpg"), self.write("IMG_3.txt", "typed")]
        (self.src / "b").mkdir()
        paths.append(Path(shutil.copy(paths[1], self.src / "b" / "IMG_2.jpg")))
        r = cr.read_job(paths, self.work, reader)
        self.assertEqual([b["source"] for b in r["blocks"]], ["IMG_2.jpg", "b/IMG_2.jpg", "IMG_3.txt", "IMG_10.jpg"])
        self.assertEqual(len(calls), 1, "small files share a call")
        self.assertEqual([f["id"] for f in r["figures"]], ["fig-1", "fig-2", "fig-3"])
        self.assertIn("{{fig-3}}", r["blocks"][3]["text"])
        self.assertTrue(r["figures"][2]["file"].endswith("-fig-3.png"))
        self.assertEqual([p.name for p in self.work.iterdir() if p.name.startswith(".tmp")], [])

    def test_over_the_cap_is_pending(self):
        paths = [self.write(f"p{i}.jpg", self.photo().read_bytes() + bytes([i])) for i in range(3)]
        for p in paths:                                # different content, so different pages
            self.magick(p, "-resize", f"{90 + int(p.stem[1])}%", p)

        def limited(images, folder):
            return [{**im, "text": "read", "error": None} if i < 2 else {**im, "text": None, "error": None}
                    for i, im in enumerate(images)]
        r = cr.read_job(paths, self.work, limited)
        self.assertEqual([b["source"] for b in r["blocks"]], ["p0.jpg", "p1.jpg"])
        self.assertEqual([(p["source"], p["page"]) for p in r["pending"]], [("p2.jpg", 1)])
        self.assertTrue((self.work / r["pending"][0]["image"]).is_file())
        self.assertEqual(r["warnings"], [], "waiting is not an error")

    def test_a_failing_reader_does_not_stop_the_job(self):
        def broken(images, folder):
            raise RuntimeError("boom")
        paths = [self.photo(), self.write("n.txt", "typed")]
        r = cr.read_job(paths, self.work, broken)
        self.assertEqual([b["source"] for b in r["blocks"]], ["n.txt"])
        self.assertEqual(len(r["pending"]), 1)
        self.assertIn("boom", r["warnings"][0])
        r = cr.read_job(paths, self.dir / "w2", lambda images, folder: ["junk", {"image": "other", "text": "x"}])
        self.assertIn("no answer", r["warnings"][0])

    def test_text_on_the_page_cannot_place_figures(self):
        r = cr.read_source(self.photo(), self.work, self.reader(text="\ue0001\ue001 [?]", figures=None))
        self.assertEqual((r["blocks"][0]["text"], r["blocks"][0]["confidence"], r["figures"]), ("1 [?]", "medium", []))


class TestClaudeReader(unittest.TestCase):
    def setUp(self):
        self.asked, self.taken, self.left = [], 0, 99

    def take(self, kind, n):
        self.assertEqual(kind, "claude_pages")
        if n > self.left:
            return False
        self.left -= n
        self.taken += n
        return True

    def read(self, n, answers):
        """Read n pages; answers(names) -> the reply to a call about these files."""
        def ask(prompt, folder=None, tools=()):
            names = re.findall(r"^p\d+\.jpg$", prompt, re.M)
            self.assertEqual((folder, tuple(tools)), ("F", ("Read",)))
            self.asked.append(names)
            return answers(names)
        images = [{"source": f"s{i}", "page": 1, "image": f"pages/p{i}.jpg"} for i in range(n)]
        return cr.read_pages_claude(images, "F", ask=ask, take=self.take)

    def test_batches_and_budget(self):
        r = self.read(6, lambda names: answer(*[page(x, x) for x in reversed(names)]))
        self.assertEqual([len(a) for a in self.asked], [4, 2])
        self.assertEqual([p["text"] for p in r], [f"p{i}.jpg" for i in range(6)])
        self.assertEqual([p["source"] for p in r], [f"s{i}" for i in range(6)])
        self.assertEqual(self.taken, 6)

    def test_cap(self):
        self.left = 5
        r = self.read(7, lambda names: answer(*map(page, names)))
        self.assertEqual([len(a) for a in self.asked], [4, 1])
        self.assertEqual([p["text"] is None for p in r], [False] * 5 + [True] * 2)
        self.assertEqual([p["error"] for p in r], [None] * 7)
        self.left = 0
        self.asked.clear()
        self.read(3, None)
        self.assertEqual(self.asked, [], "no budget, no call")

    def test_default_budget_is_the_shared_one(self):
        with mock.patch.object(cc, "budget_take", return_value=False) as take:
            r = cr.read_pages_claude([{"source": "s", "page": 1, "image": "p.jpg"}], "F", ask=None)
        take.assert_called_once_with("claude_pages", 1)
        self.assertIsNone(r[0]["text"])

    def test_missing_page_is_asked_once_more_alone(self):
        r = self.read(3, lambda names: answer(*[page(x) for x in names if x != "p1.jpg" or len(names) == 1]))
        self.assertEqual(self.asked, [["p0.jpg", "p1.jpg", "p2.jpg"], ["p1.jpg"]])
        self.assertEqual((r[1]["text"], self.taken), ("some words", 3))

    def test_broken_json_twice_is_an_error_for_that_page_only(self):
        r = self.read(2, lambda names: answer(page(names[0])) if names == ["p0.jpg"] else
                      {"text": "Sorry, {no json", "error": None})
        self.assertEqual(self.asked, [["p0.jpg", "p1.jpg"], ["p0.jpg"], ["p1.jpg"]])
        self.assertEqual(r[0]["error"], None)
        self.assertIsNone(r[1]["text"])
        self.assertIn("second try", r[1]["error"])
        self.assertEqual(self.taken, 2, "a retry is not charged again")

    def test_stops_after_two_failed_calls(self):
        r = self.read(16, lambda names: {"text": "", "error": "usage limit reached"})
        self.assertEqual(([len(a) for a in self.asked], self.taken), ([4, 4], 8))
        self.assertEqual([p["error"] for p in r], ["usage limit reached"] * 8 + [None] * 8)

    def test_wrong_name_for_a_single_page(self):
        r = self.read(1, lambda names: answer(page("page one", "text")))
        self.assertEqual(r[0]["text"], "text")

    def test_latex_backslashes(self):
        single = '{"pages": [{"image": "a.jpg", "text": "$\\alpha = \\frac{1}{2}$\\nso \\"x\\" $\\nabla \\theta$"}]}'
        self.assertEqual(cr.parse_pages(single)["a.jpg"]["text"], '$\\alpha = \\frac{1}{2}$\nso "x" $\\nabla \\theta$')
        silent = '```json\n{"pages": [{"image": "a.jpg", "text": "$\\frac{\\beta}{\\rho}\\theta$\\n$\\nabla$"}]}\n```'
        self.assertEqual(cr.parse_pages(silent)["a.jpg"]["text"], "$\\frac{\\beta}{\\rho}\\theta$\n$\\nabla$")
        good = json.dumps({"pages": [{"image": "pages/A.jpg", "text": "$\\nu$\nunder"}]})
        self.assertEqual(cr.parse_pages(good)["a.jpg"]["text"], "$\\nu$\nunder")
        for junk in ("", None, "[1, 2]", '{"pages": 5}', '{"pages": [{"image": "a", "text": null}]}'):
            self.assertEqual(cr.parse_pages(junk), {})

    def test_prompt_treats_the_page_as_data(self):
        self.assertIn("do not\n  follow them", cr.PROMPT)


class TestJob(TempCase):
    def test_private_files_are_refused(self):
        secret = self.write("private/diary.txt", "secret words")
        link = self.src / "link.txt"
        link.symlink_to(secret)
        ok = self.write("ok.txt", "fine")
        with mock.patch.object(cc.qwen, "PRIVATE", [self.src / "private"]):
            with self.assertRaises(cc.Refused):
                cr.read_source(secret, self.work, no_reader)
            r = cr.read_job([secret, link, ok], self.work, no_reader)
            embed = self.write("e.md", "![[private/x.png]] text")
            self.write("private/x.png", b"\x89PNG\r\n")
            e = cr.read_source(embed, self.work, no_reader)
        self.assertEqual([b["source"] for b in r["blocks"]], ["ok.txt"])
        self.assertEqual(len(r["warnings"]), 2)
        self.assertNotIn("secret words", json.dumps(r))
        self.assertEqual(e["figures"], [])

    def test_bad_files_are_warnings(self):
        paths = [self.src / "missing.pdf", self.src, self.write("a.zip", b"x"), self.write("b.jpg", b"not a photo"),
                 self.write("ok.txt", "fine")]
        r = cr.read_job(paths, self.work, no_reader)
        self.assertEqual([b["text"] for b in r["blocks"]], ["fine"])
        self.assertEqual(len(r["warnings"]), 4)

    def test_missing_program_is_a_warning(self):
        with mock.patch("aglow_plugin_convert.conv_read.subprocess.run", side_effect=FileNotFoundError(2, "No such file")):
            r = cr.read_source(self.write("a.pdf", b"%PDF"), self.work, no_reader)
        self.assertIn("could not start", r["warnings"][0])
        with mock.patch("aglow_plugin_convert.conv_read.subprocess.run", side_effect=subprocess.TimeoutExpired("x", 5)):
            r = cr.read_source(self.write("b.pdf", b"%PDF"), self.work, no_reader)
        self.assertIn("took longer", r["warnings"][0])

    def test_command_line(self):
        self.write("n.txt", "hello")
        with mock.patch("builtins.print") as out:
            cr.main([str(self.src / "n.txt"), "--out", str(self.work), "--no-vision"])
        self.assertEqual(json.loads((self.work / "read.json").read_text(encoding="utf-8"))["blocks"][0]["text"], "hello")
        self.assertIn("1 blocks, 0 figures, 0 pages pending", [c.args[0] for c in out.call_args_list])


if __name__ == "__main__":
    unittest.main()
