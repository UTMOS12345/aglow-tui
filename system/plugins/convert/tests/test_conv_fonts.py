import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from pack import PACK

import machine
from aglow_plugin_convert import conv_export as ce
from aglow_plugin_convert import conv_fonts as cf
from aglow_plugin_convert import conv_install

HAVE = all(map(machine.installed, ("xelatex", "kpsewhich", "pandoc", "pdftotext"))) and (machine.WINDOWS or machine.installed("bwrap"))


def fresh(test, by_file):
    """The fonts of one system, and nothing remembered from the other one."""
    for f in (cf.font, cf.other):
        f.cache_clear()
        test.addCleanup(f.cache_clear)
    test.enterContext(mock.patch.object(cf, "BY_FILE", by_file))


class CharacterTest(unittest.TestCase):
    @unittest.skipUnless(shutil.which("fc-match") and not machine.WINDOWS, "needs fontconfig")
    def test_the_same_as_fontconfig(self):
        """Our reader of font files and the program of Linux must see the same characters."""
        fresh(self, False)
        seen = 0
        for family in ("DejaVu Sans", "DejaVu Sans Mono", "TeX Gyre Pagella", "P052", "Noto Sans CJK SC", "Liberation Serif"):
            if found := cf.font(family):
                file, have = found
                seen += 1
                mine = cf.in_file(file)
                self.assertGreater(len(mine), 200, family)
                self.assertLessEqual(len(mine ^ have), 3, (family, sorted(mine ^ have)[:20]))      # fontconfig leaves out some empty control characters
        if not seen:
            self.skipTest("none of these fonts is installed")

    def test_a_broken_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            for i, data in enumerate((b"", b"\0\1\0\0" + b"\xff" * 40, b"ttcf" + b"\0" * 8, b"not a font at all, only text")):
                (Path(tmp) / f"{i}.ttf").write_bytes(data)
                self.assertEqual(cf.in_file(f"{tmp}/{i}.ttf"), frozenset())
            self.assertEqual(cf.in_file(f"{tmp}/none.ttf"), frozenset())

    def test_fonts_of_windows(self):
        fresh(self, True)
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"SystemRoot": tmp}):
            (Path(tmp) / "Fonts").mkdir()
            for name in ("zeta.ttf", "SEGUIEMJ.TTF", "seguisym.ttf", "abc.otf", "old.fon", "two words.ttf"):
                (Path(tmp) / "Fonts" / name).touch()
            self.assertEqual([f.name for f in cf.windows_fonts()], ["seguisym.ttf", "abc.otf", "zeta.ttf", "SEGUIEMJ.TTF"])
            with mock.patch.object(cf, "in_file", lambda f: {0x1F600} if f.name in ("zeta.ttf", "SEGUIEMJ.TTF") else set()):
                self.assertEqual((cf.other("😀"), cf.other("x")), ("zeta.ttf", None))

    def test_a_family_needs_all_its_files(self):
        fresh(self, True)
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"SystemRoot": tmp}), \
                mock.patch.object(cf, "in_file", lambda f: frozenset({1, 2, 3} if f.endswith("pala.ttf") else {2, 3, 4})), \
                mock.patch.object(cf.subprocess, "run", return_value=mock.Mock(stdout="only one\n")):
            (Path(tmp) / "Fonts").mkdir()
            for name in ("pala.ttf", "palab.ttf", "palai.ttf"):
                (Path(tmp) / "Fonts" / name).touch()
            self.assertIsNone(cf.font("Palatino Linotype"))
            cf.font.cache_clear()
            (Path(tmp) / "Fonts/palabi.ttf").touch()
            self.assertEqual(cf.font("Palatino Linotype"), (str(Path(tmp) / "Fonts/pala.ttf"), {2, 3}))
            self.assertEqual(cf.pick(cf.MAIN), "Palatino Linotype")
            self.assertEqual(cf.for_latex("main", "Palatino Linotype")[3], "mainoptions=Extension=.ttf,UprightFont=*,BoldFont=*b,ItalicFont=*i,BoldItalicFont=*bi")

    def test_words_for_latex(self):
        fresh(self, False)
        self.assertEqual(cf.for_latex("main", "P052"), ["-V", "mainfont=P052"])
        fresh(self, True)
        self.assertEqual(cf.for_latex("mono", "DejaVu Sans Mono")[1], "monofont=DejaVuSansMono")
        self.assertIn("BoldFont=*-Bold", cf.for_latex("mono", "DejaVu Sans Mono")[3])
        self.assertIsNone(cf.font("P052"))


@unittest.skipUnless(HAVE, "needs LaTeX, pandoc and a sandbox")
class ByFileTest(unittest.TestCase):
    def setUp(self):
        if os.environ.get("AGLOW_SANDBOX"):
            self.skipTest("runs outside the worker sandbox")
        fresh(self, True)
        if not all(cf.font(f) for f in cf.FILES if f != "Palatino Linotype"):
            self.skipTest("LaTeX does not have these fonts here")

    def test_a_note_with_the_fonts_of_windows(self):
        """The way that Windows goes, also on Linux: fonts by file name, bold and italic too."""
        with tempfile.TemporaryDirectory() as tmp:
            note = Path(tmp) / "Fonts.md"
            note.write_text("# Head\n\nplain **bold** *italic* ***both*** `code → x` ✅ ☐ gʻisht Привет\n\n$$E=mc^2$$\n\n```python\nprint('ok')  # ✓ yes\n```\n", encoding="utf-8")
            r = ce.export(note, Path(tmp) / "out")
            self.assertTrue(r["ok"] and r["pdf"], r["warnings"])
            tex = Path(r["tex"]).read_text(encoding="utf-8")
            main = r"\setmainfont{pala}[Extension=.ttf" if cf.font("Palatino Linotype") else r"\setmainfont{texgyrepagella}[Extension=.otf"
            self.assertIn(main, tex)
            self.assertIn(r"\setmonofont{DejaVuSansMono}[Scale=0.82,Extension=.ttf", tex)
            text = subprocess.run([machine.tool("pdftotext"), "-layout", r["pdf"], "-"], capture_output=True, text=True, encoding="utf-8").stdout
            for word in ("plain", "bold", "italic", "both", "code → x", "g‘isht", "Привет", "print('ok')"):
                self.assertIn(word, text)
            self.assertEqual([w for w in r["warnings"] if "no font" in w], [])

    def test_the_list_of_latex_packages(self):
        """Every package that the template loads is there when this list is installed. Here LaTeX is complete, so nothing may be missing."""
        self.assertEqual(conv_install.latex_missing(), [])


class InstallTest(unittest.TestCase):
    def go(self, there, argv, answer="", code=0, latex=()):
        ran = []

        def run(cmd, **kw):
            ran.append(cmd)
            return mock.Mock(returncode=code, stdout="")
        with mock.patch.object(machine, "WINDOWS", True), mock.patch.object(machine, "program", lambda x: f"C:/{x}.exe" if x in there else None), \
                mock.patch.object(conv_install.subprocess, "run", run), mock.patch("builtins.input", return_value=answer), mock.patch("builtins.print") as said, \
                mock.patch.object(conv_install, "latex_missing", return_value=list(latex)), \
                mock.patch.object(conv_install.plugins, "current", return_value=mock.Mock(installed={"convert": mock.Mock(missing=lambda: [] if there else ["programs"])})):
            result = conv_install.main(argv)
        return result, ran, " ".join(str(c.args[0]) if c.args else "" for c in said.call_args_list)

    def test_only_after_a_yes(self):
        for answer in ("", "n", "what"):
            result, ran, said = self.go((), [], answer)
            self.assertEqual((result, ran), (1, []), answer)
            self.assertIn("nothing was installed", said)

    def test_what_is_missing_is_installed(self):
        result, ran, said = self.go(("pandoc", "magick"), [], "y", latex=["mhchem"])
        self.assertEqual([c[:4] for c in ran[:2]], [["winget", "install", "--id", "oschwartz10612.Poppler"], ["winget", "install", "--id", "tesseract-ocr.tesseract"]])
        self.assertIn("tinytex.yihui.org", ran[2][-1])
        self.assertEqual(ran[3][1:], ["install", "mhchem"])
        self.assertNotIn("--accept", " ".join(map(" ".join, ran)))            # he reads and accepts the terms himself

    def test_nothing_to_do(self):
        every = ("pandoc", "magick", "pdftotext", "tesseract", "xelatex")
        self.assertEqual(self.go(every, ["--yes"])[:2], (False, []))
        self.assertIn("did not work", self.go(every, ["--yes"], code=1, latex=["pgf"])[2])


if __name__ == "__main__":
    unittest.main()
