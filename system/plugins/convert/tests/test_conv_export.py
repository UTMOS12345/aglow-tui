#!/usr/bin/env python3
"""Tests for conv_export.py. Everything runs in a temp folder; parts that need pandoc/xelatex are skipped without them."""

import base64
import contextlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from pack import PACK

import machine

from aglow_plugin_convert import conv_export as ce

HAVE = ce.available()
BOX = machine.WINDOWS or machine.installed("bwrap")


def png(width=40, height=20):
    """A small valid grey PNG."""
    def chunk(kind, data):
        return len(data).to_bytes(4, "big") + kind + data + zlib.crc32(kind + data).to_bytes(4, "big")
    rows = b"".join(b"\0" + b"\x80" * width for _ in range(height))
    head = width.to_bytes(4, "big") + height.to_bytes(4, "big") + b"\x08\0\0\0\0"
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", head) + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b"")


def prep(text, image=None):
    p = ce.Prep(image)
    return p, p.run(text)


def kinds(p):
    return [t["k"] for t in p.store.values()]


def setUpModule():
    """Slow, and it needs LaTeX, image tools and a sandbox of its own: not inside a worker's sandbox.
    /night-review runs it on the merged code."""
    if os.environ.get("AGLOW_SANDBOX"):
        raise unittest.SkipTest("runs outside the worker sandbox")


class CleanMath(unittest.TestCase):
    def ok(self, tex, want, display=False, **kw):
        self.assertEqual(ce.clean_math(tex, display, **kw), want)

    def test_plain_formula_is_untouched(self):
        for tex in (r"C=\frac qU\ [\mathrm F],\qquad W=\tfrac12CU^2", r"\boxed{88.5\,\mathrm{pF}}", r"x_\text{max}",
                    r"\begin{cases}1 & x>0\\0 & x<0\end{cases}", r"\left(\frac ab\right)^2", r"\ce{H2O}", r"\{a\}"):
            self.ok(tex, tex, True)

    def test_blank_lines_and_labels(self):
        self.ok("a=b\n\n  \n+c\n", "a=b\n+c", True)
        self.ok(r"a=b\label{eq:1}", "a=b", True)

    def test_environments_inside_dollars(self):
        self.ok("\\begin{align*}\na&=b\\\\\nc&=d\n\\end{align*}", "\\begin{aligned}\na&=b\\\\\nc&=d\n\\end{aligned}", True)
        self.ok(r"\begin{equation}a\end{equation}", "a", True)

    def test_line_breaks_get_an_environment(self):
        self.assertIn(r"\begin{gathered}", ce.clean_math(r"a=b\\c=d", True))
        self.assertIn(r"\begin{aligned}", ce.clean_math(r"a&=b\\c&=d", True))
        self.ok(r"a=b\\", "a=b", True)
        self.assertNotIn(r"\\", ce.clean_math(r"a\\b", False))

    def test_unicode(self):
        self.ok("E = σ/(2ε₀)", r"E = \sigma/(2\varepsilon_{0})")
        self.ok("10⁻⁷·x²", r"10^{-7}\cdot x^{2}")
        self.ok("αx ≤ β → ∞", r"\alpha x \le \beta \to \infty")
        self.ok("√2+√(a+b)", r"\sqrt{2}+\sqrt{(a+b)}")
        self.ok("45°", r"45^{\circ}")
        self.ok("v\u20d7", r"\vec{v}")

    def test_cyrillic_becomes_text(self):
        self.ok("F_{тр}", r"F_{{\text{тр}}}")
        self.ok("v_{ср пут}", r"v_{{\text{ср пут}}}")

    def test_mathjax_macros(self):
        self.ok(r"x\in\R", r"x\in\mathbb{R}")
        self.ok(r"\bm{v}", r"\symbfit{v}")
        self.ok(r"C_{\rm plates}=1", r"C_{\mathrm{plates}}=1")
        self.ok(r"45^\degree", r"45^\circ")

    def test_percent_and_text_specials(self):
        self.ok("50% #1", r"50\% \#1")
        self.ok(r"\text{a_b 5%}", r"\text{a\_b 5\%}")
        self.ok(r"\text{5 \mu m}", r"\text{5 \ensuremath{\mu} m}")

    def test_final_backslash_space_survives(self):
        self.ok(r"a\ ", r"a\ ")

    def test_table_pipe(self):
        self.ok(r"\|x\|", "|x|", table=True)

    def test_dangerous_commands_are_refused(self):
        for bad in (r"\input{/etc/passwd}", r"\include{x}", r"\write18{ls}", r"\immediate\write18{ls}", r"\openin5=x",
                    r"\openout5=x", r"\read5 to\x", r"\catcode`\$=12", r"\def\x{1}", r"\newcommand{\x}{1}", r"\let\a\b",
                    r"\csname input\endcsname", r"\begin{input}x\end{input}", r"\begin{filecontents}{a}\end{filecontents}",
                    r"^^5cinput{x}", r"\text{\input{x}}", r"\includegraphics{x}", r"\directlua{1}", r"\special{x}",
                    r"\begin {document}", r"\begin{array}{>{\input x}c}a\end{array}", r"\usepackage{x}",
                    r"\expandafter\x", r"\begin{\input}x\end{\input}"):
            with self.subTest(bad), self.assertRaises(ce.BadFormula):
                ce.clean_math(bad, True)

    def test_unbalanced(self):
        for bad in ("{a", "a}", r"\left(a", r"a\right)", r"\begin{aligned}a", r"a\end{aligned}", "a $ b", r"\frac{a}{b"):
            with self.subTest(bad), self.assertRaises(ce.BadFormula):
                ce.clean_math(bad, True)

    def test_closing_the_display_early_is_not_possible(self):
        # "\]" would leave maths mode; what follows would be running LaTeX text
        for tex in (r"a\] \section{x}", r"a\) b"):
            with self.subTest(tex):
                try:
                    out = ce.clean_math(tex, True)
                except ce.BadFormula:
                    continue
                self.assertNotRegex(out, r"\\[\])]")

    def test_narrower(self):
        out = ce.narrower(r"aaaaaaaa=1,\qquad bbbbbbbb=2,\qquad cccccccc=3", 0.8)
        self.assertTrue(out.startswith(r"\begin{gathered}"))
        self.assertEqual(out.count(r"\\"), 1)
        self.assertEqual(ce.narrower("a=b", 0.9), r"\fitmath{a=b}")

    def test_latex_code_block_or_formula(self):
        self.assertTrue(ce.looks_like_formula("F = \\frac{q^2}{2\\varepsilon_0 S}\n"))
        self.assertFalse(ce.looks_like_formula("\\documentclass{article}\n"))
        self.assertFalse(ce.looks_like_formula("\\begin{itemize}\\item a\\end{itemize}"))
        self.assertFalse(ce.looks_like_formula("Write $x$ like this"))
        self.assertTrue(ce.looks_like_formula("\\Phi = EA + EA = 2EA\n", unlabelled=True))
        for code in ("a = 1\n", "C:\\new\\text.txt", 'printf("\\text");', "├── \\frac"):
            self.assertFalse(ce.looks_like_formula(code, unlabelled=True), code)


class Prepare(unittest.TestCase):
    def test_inline_maths_and_dollars(self):
        p, md = prep(r"Let $x=1$ and \$5, then $5 and $10, and `$code$`.")
        self.assertEqual(kinds(p), ["m"])
        self.assertIn("`$code$`", md)
        self.assertIn(r"\$5 and \$10", md)

    def test_display_in_callout(self):
        p, md = prep("> [!info] Idea\n> text\n> $$\n> a=b\n>\n> +c\n> $$\n> more")
        tok = [t for t in p.store.values() if t["k"] == "m"][0]
        self.assertEqual(tok["t"], "a=b\n+c")
        self.assertTrue(all(ln.startswith(">") for ln in md.split("\n")))
        self.assertEqual(p.warnings, [])

    def test_unclosed_display_warns(self):
        p, md = prep("text\n\n> $$\n> a\n\nafter $$ b")
        self.assertIn("line 3", p.warnings[0])
        self.assertIn("after", md)

    def test_links(self):
        p, md = prep(r"[[Note]] [[Dir/Note.md|a *b*]] [[Note#Part]] [[#Here]] [[N#^abc]]" "\n\n| a |\n|--|\n| [[N\\|t]] |")
        text = re.sub(f"{ce.T0}\\d+{ce.T1}", "", md)
        self.assertIn(r"Note a *b* Note § Part Here N", text)
        self.assertIn("| t |", text)
        self.assertNotIn("[[", md)

    def test_images(self):
        seen = []
        p, md = prep("![[a.png]] ![[b.png|400]] ![[c.png|My caption|300]] ![alt $x$](d/e%20f.png) ![[Other note]] "
                     "![x.png|389x343, 50%](g h.png)",
                     lambda n: seen.append(n) or {"file": "f.png", "px": 10})
        self.assertEqual(seen, ["a.png", "b.png", "c.png", "d/e f.png", "g h.png"])
        pics = [t for t in p.store.values() if t["k"] == "i"]
        self.assertEqual([t["w"] for t in pics], [0, 400, 300, 0, 389])
        self.assertIn("My caption", md)
        self.assertIn("e", kinds(p))

    def test_missing_image_warns(self):
        p, _ = prep("one\n\n![[gone.png]]")
        self.assertEqual(p.warnings, ["line 3: picture not found or not readable: gone.png"])

    def test_comments_ids_tags_marks(self):
        p, md = prep("a %%hidden $x$%% b ^my-id\n\n#physics/em and C# and #12\n\n==very **big** mark== and a == b\n\n%%\nlong\n%%")
        self.assertNotIn("hidden", md)
        self.assertNotIn("my-id", md)
        self.assertNotIn("long", md)
        self.assertEqual([t["t"] for t in p.store.values() if t["k"] == "t"], ["#physics/em"])
        self.assertEqual([(t["k"], t["n"]) for t in p.store.values() if t["k"] in "oc"], [("o", "mark"), ("c", "mark")])
        self.assertIn("a == b", md)
        self.assertIn("#12", md)

    def test_code_is_left_alone(self):
        code = "```python\nx = '$a$ [[b]] ==c== %%d%% <b>'  # tag\n\n> not a quote\n```\n"
        p, md = prep("before\n" + code + "after `a == b $x$`")
        self.assertIn(code, md)
        self.assertEqual(p.store, {})

    def test_code_in_callout_ends_with_the_callout(self):
        p, md = prep("> [!note] T\n> ```python\n> a = 1\n\nout $x$")
        self.assertEqual(kinds(p), ["co", "m"])

    def test_latex_block_is_maths(self):
        p, _ = prep("```latex\nF = \\frac{q}{2}\n```\n\n```latex\n\\section{x}\n```")
        self.assertEqual(kinds(p), ["m"])

    def test_html(self):
        p, md = prep("a<br>b <b>c</b> <script>alert(1)</script> x < y <your-name> <!-- no --> <span style='x'>s</span> "
                     "<https://a.b/c>")
        self.assertEqual(kinds(p), ["br", "o", "c"])
        self.assertNotIn("alert", md)
        self.assertNotIn(" no ", md)
        self.assertIn(r"x \< y \<your-name>", md)
        self.assertIn("<https://a.b/c>", md)

    def test_details(self):
        p, md = prep("<details>\n<summary><b>Answers</b></summary>\n\n1. $T$\n\n</details>")
        self.assertEqual(kinds(p)[-2:], ["m", "dc"])
        self.assertIn("do", kinds(p))
        self.assertNotIn("<", md)

    def test_urls_are_left_alone(self):
        url = "https://a.b/c?x==1&y=$2$#part_%%3"
        p, md = prep(f"see [t]({url}) and {url}")
        self.assertEqual(md.count(url), 2)
        self.assertEqual(p.store, {})

    def test_callout_title_is_its_own_paragraph(self):
        _, md = prep("> [!warning]- Traps\n> - a\n>> [!tip]\n>> b")
        self.assertRegex(md.split("\n")[1], r"^>\s*$")

    def test_table_after_text_gets_a_blank_line(self):
        _, md = prep("text\n| a | b |\n|---|---|\n| 1 | 2 |")
        self.assertIn("text\n\n| a | b |", md)

    def test_hard_wrapped_paragraphs_are_joined(self):
        text = ("This paragraph was wrapped by an editor at a fixed width of columns, so the\n"
                "newlines inside it mean nothing and the PDF should flow the text freely over\nthe page.")
        self.assertEqual(prep(text)[1].count("\n"), 0)
        self.assertEqual(prep("S = 1 m\nq = 2 C\nF = 3 N")[1].count("\n"), 2)

    def test_frontmatter(self):
        meta, body, n = ce.frontmatter("---\ntags: [a, b]\nsource:\n  - x.pdf\n  - \"[[y]]\"\ndate: 2026-12-26\n---\ntext")
        self.assertEqual(meta, {"tags": ["a", "b"], "source": ["x.pdf", "y"], "date": "2026-12-26"})
        self.assertEqual((body, n), ("text", 7))
        self.assertEqual(ce.frontmatter("---\nno yaml here\n---\nx")[0], {})

    def test_fields(self):
        f = ce.note_fields({"tags": "a, #b", "checked": "3 claims", "converted": "2026-12-26"}, "T", "x")
        self.assertEqual((f["tags"], f["about"], f["date"]), (["a", "b"], [["Checked", "3 claims"]], "2026-12-26"))

    def test_normalise(self):
        self.assertEqual(ce.normalise("⚠️ 1️⃣ a\x07\ue000b\r\n🇺🇿 👍🏽"), "⚠ ① ab\nUZ 👍")

    def test_line_numbers_in_warnings(self):
        p = ce.Prep(first_line=5)
        p.run("a\n\nb $\\input{x}$")
        self.assertTrue(p.warnings[0].startswith("line 7: "), p.warnings)


class Files(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.vault, self.out = self.root / "vault", self.root / "out"
        self.vault.mkdir()

    def note(self, text, name="Test note.md"):
        path = self.vault / name
        path.write_text(text, encoding="utf-8")
        return path

    def test_missing_tools(self):
        with mock.patch.object(ce, "available", return_value={"pandoc": False, "xelatex": False}):
            r = ce.export(self.note("hi"), self.out)
        self.assertEqual((r["ok"], r["tex"], r["pdf"]), (False, None, None))
        self.assertIn("pandoc", r["warnings"][0])

    def test_private_and_missing_notes(self):
        self.assertFalse(ce.export(self.vault / "none.md", self.out)["ok"])
        with mock.patch.object(ce.cc.qwen, "PRIVATE", [self.vault]):
            r = ce.export(self.note("secret"), self.out)
        self.assertIn("private", r["warnings"][0])
        self.assertFalse(self.out.exists())

    def test_picture_lookup(self):
        (self.vault / ".obsidian").mkdir()
        (self.vault / "attachments").mkdir()
        (self.vault / "attachments" / "a.png").write_bytes(png())
        sub = self.root / "assets" / "deep"
        sub.mkdir(parents=True)
        (sub / "b.png").write_bytes(png())
        (self.root / "outside.png").write_bytes(png())
        pics = ce.Pictures(self.vault / "n.md", [self.root / "assets"], self.root, "x_files")
        self.assertEqual(pics.find("a.png"), self.vault / "attachments" / "a.png")
        self.assertEqual(pics.find("some/where/b.png"), sub / "b.png")
        self.assertIsNone(pics.find(str(self.root / "outside.png")))
        self.assertIsNone(pics.find("https://a.b/c.png"))
        self.assertIsNone(pics.find("n.md"))
        with mock.patch.object(ce.cc.qwen, "PRIVATE", [self.vault / "attachments"]):
            self.assertIsNone(pics.find("a.png"))

    def test_not_an_image(self):
        self.assertFalse(ce.is_image(b"hello"))
        self.assertTrue(ce.is_image(png()))
        self.assertTrue(ce.is_image(b'<svg xmlns="http://www.w3.org/2000/svg"/>'))

    def test_tex_error(self):
        log = "stuff\n./build.tex:12: Undefined control sequence.\nl.12 a \\foo\n      b\n"
        self.assertEqual(ce.tex_error(log), (12, r"unknown command \foo"))

    def test_hand_edited_tex_is_kept(self):
        warnings = []
        work = self.root / "work"
        work.mkdir()
        ce.save(work, self.out, "n", "n_files", "one", None, warnings)
        ce.save(work, self.out, "n", "n_files", "two", None, warnings)
        self.assertEqual(warnings, [])
        tex = self.out / "n.tex"
        tex.write_text(tex.read_text(encoding="utf-8").replace("two", "mine"), encoding="utf-8")
        ce.save(work, self.out, "n", "n_files", "three", None, warnings)
        self.assertIn("mine", (self.out / "n (edited).tex").read_text(encoding="utf-8"))
        self.assertIn("three", tex.read_text(encoding="utf-8"))
        self.assertEqual(len(warnings), 1)


@unittest.skipUnless(HAVE["pandoc"] and BOX, "needs pandoc and a sandbox")
class ToTex(Files):
    def tex(self, text, **kw):
        with mock.patch.object(ce, "available", return_value={"pandoc": True, "xelatex": False}):
            r = ce.export(self.note(text), self.out, **kw)
        self.assertTrue(r["tex"], r["warnings"])
        return Path(r["tex"]).read_text(encoding="utf-8").partition(r"\begin{document}")[2]

    def test_callouts(self):
        tex = self.tex("> [!warning]- Traps $x$\n> - one\n>\n> > [!tip] Inner\n> > text\n\n> [!note] Added by AI\n> x\n\n"
                       "> [!question] Gap: why?\n\n> [!strange]\n> y\n\n> plain quote")
        for want in (r"\begin{callout}{warning}{Traps \(x\)}", r"\begin{callout}{tip}{Inner}", r"\begin{callout}{ai}",
                     r"\begin{callout}{gap}{Gap: why?}", r"\begin{callout}{other}{Strange}", r"\begin{notequote}"):
            self.assertIn(want, tex)
        self.assertEqual(tex.count(r"\begin{callout}"), tex.count(r"\end{callout}"))

    def test_text_is_never_a_command(self):
        tex = self.tex("\\input{/etc/passwd} \\write18{ls} `x`{=latex} <b onclick='\\input{y}'>b</b>\n\n"
                       "```{=latex}\n\\input{z}\n```\n\n\\begin{input}x\\end{input}\n\n---\ntitle: \\input{t}\n---\n")
        self.assertNotRegex(tex, r"\\(input|write18|begin\{input)")

    def test_code_cannot_leave_its_block(self):
        tex = self.tex("```\n\\end{verbatim}\\input{x}\n```\n\n```python\n\\end{Highlighting}\\input{x}\n```\n\n"
                       "$\\input{x} \\end{verbatim}$ https://a.b/^^5cinput{x} [[\\input{x}]] ![\\input{x}](x.png)")
        self.assertNotRegex(tex, r"\\input|\^\^5c")
        self.assertEqual(len(re.findall(r"\\end\{verbatim\}", tex)), len(re.findall(r"\\begin\{verbatim\}", tex)))

    def test_code_in_a_list_without_indent(self):
        tex = self.tex("<details><summary>Answers</summary>\n\n1. ```sql\nSELECT 1;\n```\n\n2. ```sql\nSELECT 2;\n```\n</details>\n\nafter")
        self.assertEqual(tex.count(r"\begin{enumerate}"), 1)
        self.assertEqual(tex.count(r"\item"), 2)
        self.assertLess(tex.index(r"\end{enumerate}"), tex.index(r"\end{callout}"))
        self.assertLess(tex.index(r"\end{callout}"), tex.index("after"))

    def test_empty_table_rows_are_dropped(self):
        tex = self.tex("| a | b |\n|---|---|\n| 1 | 2 |\n|  |  |\n|  |  |")
        self.assertEqual(tex.count(r"\\"), 2)

    def test_headings_title_and_notes(self):
        tex = self.tex("# My title\n\n## One\n\ntext[^1] and again[^1]\n\n### Two\n\n[^1]: ✅ Book, p. 5.")
        self.assertIn(r"\section{One}", tex)
        self.assertIn(r"\subsection{Two}", tex)
        self.assertIn("My title", tex)
        self.assertEqual(tex.count(r"\noteitem{1}"), 1)
        self.assertEqual(tex.count(r"\notetick{1}"), 2)            # a checked fact has a green tick

    def test_neighbouring_notes_do_not_look_like_one_number(self):
        tex = self.tex("a[^1][^2][^1][^1] b\n\n[^1]: one\n\n[^2]: two")
        self.assertIn(r"a\notemark{1}\textsuperscript{,}\notemark{2}\textsuperscript{,}\notemark{1} b", tex)

    def test_tables(self):
        top = self.tex("| a | b |\n|---|--:|\n| $x\\vert$ | [[N\\|t]] |")
        self.assertIn(r"\begin{tabular}{@{}lr@{}}", top)
        self.assertIn(r"\begin{longtable}{@{}ll@{}}", self.tex("| a | b |\n|---|---|\n" + "| 1 | 2 |\n" * 20))
        self.assertIn(r"\emph{t}", top)
        inside = self.tex("> [!info] T\n> | a | b |\n> |---|---|\n> | 1<br>2 | " + "long words " * 40 + "|")
        self.assertNotIn("longtable", inside)
        self.assertIn(r"p{", inside)

    def test_local_links_hide_the_path(self):
        tex = self.tex("[lesson](file:///home/someone/x.md) and [web](https://example.com/a)")
        self.assertNotIn("someone", tex)
        self.assertIn(r"\href{https://example.com/a}{web}", tex)

    def test_note_is_not_changed(self):
        path = self.note("# x\n\n$a$")
        before = path.read_bytes()
        ce.export(path, self.out)
        self.assertEqual(path.read_bytes(), before)


@unittest.skipUnless(HAVE["pandoc"] and HAVE["xelatex"] and BOX and machine.installed("pdftotext"), "needs xelatex")
class WindowsSandbox(unittest.TestCase):
    """What is started in the closed box of Windows. The box itself has its own tests (test_winbox.py)."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tree = Path(tmp.name).resolve()

    def start(self, *path):
        """(the command, its environment, the folders that got a short name) of a program that stands at this place in self.tree."""
        import winbox
        got, names = [], []

        @contextlib.contextmanager
        def short_name(folder):
            names.append(folder)
            yield r"\\.\Aglow-1"
        program = self.tree.joinpath(*path)
        with mock.patch.object(winbox, "run", lambda cmd, work, **more: got.append((cmd, more["env"])) or 0), mock.patch.object(winbox, "short_name", short_name), \
                mock.patch.object(winbox, "allow_program", lambda p: Path(p)), mock.patch.object(machine, "program", return_value=str(program)):
            self.assertEqual(ce.windows_sandbox([program.stem, "a.tex"], self.tree, 9), (0, ""))
        return (*got[0], names)

    def test_latex_starts_under_a_short_name(self):
        (self.tree / "texmf-dist/web2c").mkdir(parents=True)
        (self.tree / "texmf-dist/web2c/texmf.cnf").touch()
        cmd, env, names = self.start("bin", "windows", "xelatex.exe")
        root = self.tree.as_posix()
        self.assertEqual((cmd, names), ([r"\\.\Aglow-1\bin\windows\xelatex.exe", "a.tex"], [self.tree]))
        self.assertEqual((env["TEXMFROOT"], env["TEXMFCNF"], env["shell_escape"]), (root, f"{root};{root}/texmf-dist/web2c", "f"))

    def test_other_programs_start_as_they_are(self):
        cmd, env, names = self.start("Pandoc", "pandoc.exe")
        self.assertEqual((cmd, names), ([self.tree / "Pandoc/pandoc.exe", "a.tex"], []))
        self.assertNotIn("TEXMFROOT", env)


class ToPdf(Files):
    def pdf(self, text, **kw):
        r = ce.export(self.note(text), self.out, **kw)
        self.assertTrue(r["ok"], r["warnings"])
        out = subprocess.run([machine.tool("pdftotext"), "-layout", r["pdf"], "-"], capture_output=True, text=True, encoding="utf-8").stdout
        return r, out

    def test_everything_at_once(self):
        (self.vault / "fig.png").write_bytes(png())
        data = base64.b64encode(png()).decode()
        r, text = self.pdf(
            "---\ntags: [physics]\nchecked: 2 claims (1 ✅)\n---\nText ✅ ⚠️ ➕ ★ → oʻzbek ғўҳқ Привет ε₀ 📖[^c1] κ ½ 25 °C[^c2][^c3]\n\n"
            "$$\n\\begin{align}a&=b\\\\\n\n c&=σ\\end{align}\n$$\n\n![[fig.png|100]]\n\n![](data:image/png;base64," + data + ")\n\n"
            "![[missing.png]]\n\n> [!example]- Folded\n> inside ==marked $x$ text==\n> ```python\n> print('hi')  # └── ok\n> ```\n\n"
            "- [ ] open\n- [x] done\n\n| a | b |\n|---|---|\n| $\\vert x\\vert$ | y |\n\n[^c1]: ✅ Irodov, p. 3. https://example.com/x_y\n[^c2]: ⚠️ Disputed.\n[^c3]: ➕ Added κ → ½.\n")
        for want in ("Folded", "inside", "Привет", "ғўҳқ", "zbek", "open", "Irodov", "κ ½ 25 °C", "+ Added κ → ½", "missing.png", "Checked: 2 claims"):
            self.assertIn(want, text)
        self.assertEqual([w for w in r["warnings"] if "missing.png" not in w], [])
        folder = self.out / "test-note_files"
        self.assertTrue((folder / "fig.png").is_file())
        again = subprocess.run([machine.tool("xelatex"), "-no-shell-escape", "-interaction=batchmode", "Test note.tex"], cwd=self.out,
                               capture_output=True, timeout=120)
        self.assertEqual(again.returncode, 0, "the .tex must compile on its own in the output folder")

    def blue(self, r):
        """How many dots of the finished page are blue, with 72 of them for an inch."""
        subprocess.run([machine.tool("pdftoppm"), "-r", "72", "-singlefile", r["pdf"], str(self.out / "page")], check=True)
        page = (self.out / "page.ppm").read_bytes()
        dots = page[len(page) % 3:]
        return sum(dots[i + 2] > 150 and dots[i] < 90 for i in range(0, len(dots), 3))

    @unittest.skipUnless(machine.installed("magick") and machine.installed("pdftoppm"), "needs ImageMagick and pdftoppm")
    def test_a_drawing_has_its_own_size(self):
        """An SVG of 300 x 120 px is 225 x 90 points on the page, on Windows too, where it becomes a PNG."""
        (self.vault / "plan.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg" width="300" height="120"><rect width="300" height="120" fill="#2060c0"/></svg>', encoding="utf-8")
        r, _ = self.pdf("x\n\n![[plan.svg]]")
        self.assertEqual(r["warnings"], [])
        self.assertAlmostEqual(self.blue(r) / (225 * 90), 1, delta=0.04)

    @unittest.skipUnless(machine.installed("magick") and machine.installed("pdftoppm"), "needs ImageMagick and pdftoppm")
    def test_a_transparent_picture_with_16_bits_has_no_holes(self):
        """The finished page is looked at: LaTeX says nothing when it breaks a picture. (A ball with soft edges: from a simple one ImageMagick
        makes a small file by itself.)"""
        subprocess.run([machine.tool("magick"), "-size", "600x300", "gradient:#2060c0-#4080ff", "(", "-size", "600x300", "xc:black", "-fill", "white",
                        "-draw", "circle 300,150 300,40", "-blur", "0x3", ")", "-alpha", "off", "-compose", "CopyOpacity", "-composite",
                        "-depth", "16", f"png64:{self.vault / 'deep.png'}"], check=True)
        self.assertEqual((self.vault / "deep.png").read_bytes()[24:26], b"\x10\x06")
        r, _ = self.pdf("x\n\n![[deep.png|300]]")
        self.assertEqual(r["warnings"], [])
        self.assertAlmostEqual(self.blue(r) / (3.1416 * (110 * 300 / 600 * 0.75) ** 2), 1, delta=0.15)      # the ball: 110 of 600 points, shown 300 px wide

    def test_bad_formulas_become_code(self):
        r, text = self.pdf("ok $a$\n\nbad $\\nosuchcommand{x}$ here\n\n$$\n\\frac{a}{\\alsobad}\n$$\n\nend $\\input{x}$")
        self.assertEqual(len([w for w in r["warnings"] if "shown as code" in w]), 3, r["warnings"])
        self.assertIn("nosuchcommand", text)
        self.assertIn("end", text)

    def test_wide_formula_fits(self):
        r, _ = self.pdf("$$\n" + ",\\qquad ".join(f"F_{i}=\\frac{{q_1q_2}}{{4\\pi\\varepsilon_0r^2}}" for i in range(9)) + "\n$$")
        self.assertIn("gathered", Path(r["tex"]).read_text(encoding="utf-8"))

    def test_formula_taller_than_a_page(self):
        rows = "\\\\\n".join(f"> a_{{{i}}} &= b" for i in range(60))
        r, text = self.pdf("> [!note] Box\n> $$\n> \\begin{aligned}\n" + rows + "\n> \\end{aligned}\n> $$\n\nthe end")
        self.assertIn("the end", text)
        self.assertEqual(len([w for w in r["warnings"] if "taller than a page" in w]), 1, r["warnings"])
        self.assertIn(r"\begin{callout}", Path(r["tex"]).read_text(encoding="utf-8"), "boxes stay when leaving them out does not help")

    def test_long_callout_in_a_callout(self):
        r, text = self.pdf("> [!note] Outer\n" + "".join(f"> > [!tip] Inner {k}\n" + "".join(
            f"> > line {k}-{i}.\n> >\n" for i in range(n)) + ">\n> between\n>\n" for k, n in enumerate((3, 70))) + "> end")
        for want in ("line 0-2.", "line 1-0.", "line 1-69.", "end"):
            self.assertIn(want, text)
        self.assertEqual(r["warnings"], [])
        tex = Path(r["tex"]).read_text(encoding="utf-8")
        self.assertEqual((tex.count(r"\begin{callout}"), tex.count(r"\begin{opencallout}")), (2, 1))

    def test_failed_build_keeps_the_tex(self):
        with mock.patch.object(ce.Build, "draft", return_value=(False, "./build.tex:3: Something broke\n")):
            r = ce.export(self.note("x"), self.out)
        self.assertEqual((r["ok"], r["pdf"]), (False, None))
        self.assertTrue(Path(r["tex"]).is_file())
        self.assertIn("Something broke", r["warnings"][-1])


if __name__ == "__main__":
    unittest.main()
