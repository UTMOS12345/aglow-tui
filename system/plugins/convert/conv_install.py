"""aglow convert install [--yes]: which programs the converter still needs. On Windows it installs them after your yes.

Windows: winget (its own installer) for pandoc, ImageMagick, Poppler and Tesseract, and TinyTeX for LaTeX, from its own page:
a small LaTeX in one folder, without administrator rights (https://yihui.org/tinytex). Everything can be removed again in
the settings of Windows; TinyTeX is only the folder %APPDATA%\\TinyTeX.
"""

import subprocess
import sys

import machine
import plugins

# LaTeX packages that a note needs and a small LaTeX does not have, each with a file that shows whether it is there
LATEX = {**{x: f"{x}.sty" for x in ("adjustbox", "booktabs", "braket", "cancel", "chemgreek", "collectbox", "enumitem", "environ", "etoolbox", "fancyhdr", "fancyvrb",
                                    "fontspec", "fvextra", "ifoddpage", "lastpage", "lineno", "mathtools", "mhchem", "needspace", "newunicodechar", "parskip", "pdfcol",
                                    "pgf", "tcolorbox", "titlesec", "trimspaces", "unicode-math", "upquote", "varwidth", "xurl")},
         "tikzfill": "tikzfill.image.sty", "dejavu": "DejaVuSansMono.ttf", "tex-gyre": "texgyrepagella-regular.otf", "tex-gyre-math": "texgyrepagella-math.otf"}
TINYTEX = "https://tinytex.yihui.org/install-bin-windows.ps1"
WINGET = {"pandoc": "pandoc", "magick": "ImageMagick", "pdftoppm": "Poppler", "tesseract": "Tesseract"}


def latex_missing():
    """The names of the LaTeX packages that are not there."""
    try:
        r = subprocess.run([machine.tool("kpsewhich"), *LATEX.values()], capture_output=True, text=True, timeout=120, encoding="utf-8")
    except (OSError, subprocess.TimeoutExpired):
        return sorted(LATEX)
    found = {line.replace("\\", "/").rsplit("/", 1)[-1] for line in r.stdout.split("\n")}
    return sorted(name for name, file in LATEX.items() if file not in found)


def steps():
    """[(what it is, how to start it)] for Windows. A function: tlmgr is only there after the step before."""
    out = [(title, lambda name=name: [machine.tool("winget"), "install", "--id", machine.WINGET[name], "--exact", "--source", "winget"])
           for name, title in WINGET.items() if not machine.installed(name)]
    fresh = not machine.installed("xelatex")
    if fresh:
        get = f'$ErrorActionPreference = "Stop"; $file = "$env:TEMP\\aglow-tinytex.ps1"; Invoke-RestMethod {TINYTEX} -OutFile $file; & $file; Remove-Item $file'
        out.append(("TinyTeX (LaTeX)", lambda: [machine.tool("powershell"), "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", get]))
    if fresh or latex_missing():
        out.append(("LaTeX packages for the notes", lambda: [machine.tool("tlmgr"), "install", *latex_missing()]))
    return out


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    lacks = plugins.current().installed["convert"].missing()
    if not machine.WINDOWS:
        print("\n".join(lacks) + "\nInstall the programs with the package manager of your system." if lacks else "everything is there")
        return bool(lacks)
    todo = steps()
    if not todo:
        print("\n".join(lacks) or "everything is there")
        return bool(lacks)
    print("The converter needs these programs:\n" + "\n".join(f"  {what}" for what, _ in todo) + "\nThey come from the internet, about 250 MB in all.")
    if "--yes" not in argv and input("Install them now? [y/N] ").strip().lower() not in ("y", "yes"):
        print("nothing was installed")
        return 1
    bad = []
    for what, command in todo:
        print(f"\n== {what}", flush=True)
        try:
            code = subprocess.run(command()).returncode
        except OSError as e:
            code = e
        if code:
            bad.append(f"{what} ({code})")
    lacks = plugins.current().installed["convert"].missing() + ([f"LaTeX packages that are not there: {', '.join(gone)}"] if (gone := latex_missing()) else [])
    print("\n" + ("\n".join([f"did not work: {', '.join(bad)}"] * bool(bad) + lacks) if lacks or bad else "everything is there"))
    return bool(lacks)
