"""For the time of the port only: can LaTeX start in the closed box under a short device name?"""
import ctypes, os, re, sys, tempfile, time
from pathlib import Path
from unittest import mock
ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "system"), str(ROOT / "system/plugins/convert/tests")]
import pack, machine, winbox
TEX = r"\documentclass{article}\usepackage{fontspec}\setmainfont{pala}[Extension=.ttf]\begin{document}Hello $x^2$\end{document}"
xe = Path(os.path.realpath(machine.program("xelatex")))
tree = xe.parents[2]
winbox.allow_program(xe)
winbox.prove()
begin = winbox._start
k = ctypes.WinDLL("kernel32", use_last_error=True)
def define(name):
    ok = k.DefineDosDeviceW(ctypes.c_uint32(1 | 8), name, "\\??\\" + str(tree))
    print("define", name, ok, ctypes.get_last_error() if not ok else "")
define("AglowTeX"), define("Q:")
def run(name, cmd, called=None, processes=8, env=None, files={}):
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp, tempfile.TemporaryFile() as said:
        (Path(tmp) / "a.tex").write_text(TEX)
        for f, t in files.items():
            (Path(tmp) / f).write_text(t)
        real, t = winbox.subprocess.list2cmdline, time.time()
        try:
            def start(c, *more, **kw):                     # only this one start gets another first word
                with mock.patch.object(winbox.subprocess, "list2cmdline", lambda w: real([called or c[0], *map(str, c[1:])])):
                    return begin(c, *more, **kw)
            with mock.patch.object(winbox, "_start", start):
                code = winbox.run(cmd, tmp, stdout=said, stderr=said, seconds=60, memory=4096, disk=400_000_000, processes=processes, env=env)
        except Exception as x:
            code = -1; said.write(repr(x).encode())
        said.seek(0)
        print(f"\n#### {name} ({time.time() - t:.1f} s) {code} {code & 0xFFFFFFFF:#x} {sorted(p.name for p in Path(tmp).iterdir())}\n{said.read().decode('utf-8', 'replace').strip()[-900:]}")
python, _ = winbox.allow_python()
run("what the box sees", [python, "-I", "-S", "-B", "-X", "utf8", "see.py"], processes=1, files={"see.py": r'''
import os
for p in (r"\\.\AglowTeX" + "\\", r"\\.\AglowTeX\bin", r"\\.\AglowTeX\bin\windows\xelatex.exe", "Q:\\", r"Q:\bin", "C:\\", r"C:\Users"):
    for what in (os.listdir, os.stat):
        try:
            r = what(p); print("ok  ", what.__name__, p, len(r))
        except OSError as e:
            print("no  ", what.__name__, p, e.winerror)
'''})
base = {"openin_any": "p", "openout_any": "p", "shell_escape": "f", "max_print_line": "2000", "TEXMFVAR": "texmf-var", "OSFONTDIR": r"C:\Windows\Fonts"}
sys32 = r"C:\Windows\System32;C:\Windows"
slash = str(tree).replace("\\", "/")
words = ["-interaction=nonstopmode", "a.tex"]
for label, top in (("device", r"\\.\AglowTeX"), ("drive", "Q:")):
    exe = top + r"\bin\windows\xelatex.exe"
    path = {**base, "PATH": top + r"\bin\windows;" + sys32}
    real = {**path, "TEXMFROOT": slash, "TEXMFCNF": slash + "/texmf-dist/web2c"}
    run(f"{label}: kpsewhich", [str(xe.parent / "kpsewhich.exe"), "-engine=xetex", "xelatex.fmt", "article.cls"], called=top + r"\bin\windows\kpsewhich.exe", env=path)
    run(f"{label}: named so only", [str(xe), *words], called=exe, env=path)
    run(f"{label}: named so, tree by its real path", [str(xe), *words], called=exe, env=real)
    run(f"{label}: started so", [exe, *words], env=path)
    run(f"{label}: started so, tree by its real path", [exe, *words], env=real)
for name in ("AglowTeX", "Q:"):
    print("remove", name, k.DefineDosDeviceW(ctypes.c_uint32(1 | 2 | 4 | 8), name, "\\??\\" + str(tree)))
