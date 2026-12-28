"""For the time of the port only: how LaTeX and ImageMagick behave in the closed box of a real Windows."""
import os, subprocess, sys, tempfile, time
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "system"), str(ROOT / "system/plugins/convert/tests")]
import pack, machine, winbox
from aglow_plugin_convert import conv_export
TEX = r"\documentclass{article}\begin{document}Hello $x^2$\end{document}"
xe = machine.program("xelatex")
print("xelatex:", xe, os.path.realpath(xe))
bin = Path(os.path.realpath(xe)).parent
def show(name, code, text, n=1400):
    print(f"\n#### {name}: {code} {(code or 0) & 0xFFFFFFFF:#x}\n{text.strip()[-n:]}")
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
    (Path(tmp) / "a.tex").write_text(TEX)
    r = subprocess.run([xe, "-interaction=nonstopmode", "a.tex"], cwd=tmp, capture_output=True, text=True, encoding="utf-8", errors="replace")
    show("outside", r.returncode, r.stdout + r.stderr, 500)
for name, cmd, env in (("version", ["xelatex", "--version"], {}), ("kpsewhich fmt", ["kpsewhich", "-engine=xetex", "xelatex.fmt"], {}),
                       ("kpsewhich root", ["kpsewhich", "-var-value=TEXMFROOT"], {}), ("kpsewhich sysvar", ["kpsewhich", "-var-value=TEXMFSYSVAR"], {}),
                       ("kpsewhich cls", ["kpsewhich", "article.cls"], {}), ("as it is", ["xelatex", "-interaction=nonstopmode", "a.tex"], {}),
                       ("no pdf", ["xelatex", "-no-pdf", "-interaction=nonstopmode", "a.tex"], {}),
                       ("pdflatex", ["pdflatex", "-interaction=nonstopmode", "a.tex"], {}),
                       ("without TEXMFVAR", ["xelatex", "-interaction=nonstopmode", "a.tex"], {"TEXMFVAR": None}),
                       ("nothing set", ["xelatex", "-interaction=nonstopmode", "a.tex"], {"TEXMFVAR": None, "openin_any": None, "openout_any": None, "OSFONTDIR": None}),
                       ("one process less strict", ["xelatex", "-interaction=nonstopmode", "a.tex"], {"processes": 30})):
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp, tempfile.TemporaryFile() as said:
        (Path(tmp) / "a.tex").write_text(TEX)
        e = {"openin_any": "p", "openout_any": "p", "shell_escape": "f", "max_print_line": "2000", "TEXMFVAR": "texmf-var", "OSFONTDIR": r"C:\Windows\Fonts"}
        n = env.pop("processes", 8)
        e = {k: v for k, v in {**e, **env}.items() if v}
        t = time.time()
        try:
            code = winbox.run([winbox.allow_program(str(bin / (cmd[0] + ".exe"))), *cmd[1:]], tmp, stdout=said, stderr=said, seconds=60, memory=4096, disk=400_000_000, processes=n, env=e)
        except Exception as x:
            code = -1; said.write(repr(x).encode())
        said.seek(0)
        show(f"{name} ({time.time() - t:.1f} s) {sorted(p.name for p in Path(tmp).iterdir())}", code, said.read().decode("utf-8", "replace"))
        log = Path(tmp) / "a.log"
        if log.is_file() and code: print("LOG", log.read_text("utf-8", "replace")[-800:])
m = machine.program("magick")
print("\nmagick:", m)
def im(*a, env=None):
    r = subprocess.run([m, *a], capture_output=True, text=True, env={**os.environ, **(env or {})})
    return (r.stdout + r.stderr).strip()
for way in ("Divide_Src", "Divide_Dst", "DivideSrc", "DivideDst"):
    print(way, im("xc:gray(25%)", "xc:gray(50%)", "-compose", way, "-composite", "-format", "%[fx:mean]", "info:"),
          im("-size", "50x50", "xc:gray(25%)", "xc:gray(50%)", "-compose", way, "-composite", "-format", "%[fx:mean]", "info:", env={"MAGICK_OCL_DEVICE": "OFF"}),
          im("-size", "50x50", "xc:gray(25%)", "(", "xc:gray(50%)", ")", "-compose", way, "-composite", "-format", "%[fx:mean]", "info:"))
