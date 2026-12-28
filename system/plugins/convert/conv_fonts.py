"""The fonts of the PDF: which characters they have, and how LaTeX finds them.

Linux: fontconfig knows every installed font (fc-match, fc-list). Windows has no such program. There the fonts come by file: ours
from LaTeX itself (the packages tex-gyre and dejavu) or from Windows (Palatino), all others from the Fonts folder of Windows.
"""

import functools
import os
import re
import struct
import subprocess
from pathlib import Path

import machine

MAIN = ["P052", "Palatino Linotype", "TeX Gyre Pagella", "Nimbus Roman", "Liberation Serif", "DejaVu Serif"]
MONO = ["DejaVu Sans Mono", "Adwaita Mono", "Liberation Mono"]
SYMBOL = ["DejaVu Sans", "Adwaita Mono", "Adwaita Sans"]
EMOJI = ["Twemoji", "Noto Color Emoji"]

BY_FILE = machine.WINDOWS
FILES = {       # family: (the name for LaTeX, the end of its files, what comes after the name for regular, bold, italic, both)
    "Palatino Linotype": ("pala", ".ttf", ("", "b", "i", "bi")),                # comes with Windows; has Greek and Cyrillic too
    "TeX Gyre Pagella": ("texgyrepagella", ".otf", ("-regular", "-bold", "-italic", "-bolditalic")),
    "DejaVu Sans Mono": ("DejaVuSansMono", ".ttf", ("", "-Bold", "-Oblique", "-BoldOblique")),
    "DejaVu Sans": ("DejaVuSans", ".ttf", ("", "-Bold", "-Oblique", "-BoldOblique"))}
FIRST = ["seguisym.ttf", "segoeui.ttf", "msyh.ttc", "YuGothR.ttc", "msgothic.ttc", "malgun.ttf", "simsun.ttc", "arial.ttf", "cambria.ttc"]
LAST = "seguiemj.ttf"                # Windows' emojis: LaTeX prints them in one colour


# ---------- the characters of a font file ----------

def characters(data):
    """The characters (numbers) of a .ttf, .otf or .ttc, from its table "cmap". Of a collection the first font."""
    start = struct.unpack(">I", data[12:16])[0] if data[:4] == b"ttcf" else 0
    tables = {data[o:o + 4]: struct.unpack(">I", data[o + 8:o + 12])[0] for o in range(start + 12, start + 12 + 16 * struct.unpack(">H", data[start + 4:start + 6])[0], 16)}
    cmap = tables[b"cmap"]
    found = {}
    for o in range(cmap + 4, cmap + 4 + 8 * struct.unpack(">H", data[cmap + 2:cmap + 4])[0], 8):
        platform, encoding, at = struct.unpack(">HHI", data[o:o + 8])
        kind = struct.unpack(">H", data[cmap + at:cmap + at + 2])[0]
        if (platform == 3 and encoding in (1, 10) or platform == 0) and kind in (4, 12):
            found[kind] = cmap + at
    out = set()
    if 12 in found:
        o = found[12]
        for a, b, glyph in struct.iter_unpack(">III", data[o + 16:o + 16 + 12 * struct.unpack(">I", data[o + 12:o + 16])[0]]):
            out.update(range(a + (glyph == 0), b + 1))
    elif 4 in found:
        o = found[4]
        n = struct.unpack(">H", data[o + 6:o + 8])[0] // 2
        ends, starts, deltas, offsets = (struct.unpack(f">{n}H", data[p:p + 2 * n]) for p in (o + 14, *(o + 16 + 2 * n * k for k in (1, 2, 3))))
        for i, (a, b, delta, offset) in enumerate(zip(starts, ends, deltas, offsets)):
            for c in range(a, min(b, 0xFFFE) + 1):
                if offset:
                    p = o + 16 + 6 * n + 2 * i + offset + 2 * (c - a)
                    glyph = struct.unpack(">H", data[p:p + 2])[0] if p + 2 <= len(data) else 0
                else:
                    glyph = c + delta & 0xFFFF
                if glyph:
                    out.add(c)
    return frozenset(out)


@functools.lru_cache(maxsize=None)
def in_file(path):
    try:
        return characters(Path(path).read_bytes())
    except (OSError, KeyError, struct.error):
        return frozenset()


# ---------- fonts by name ----------

@functools.lru_cache(maxsize=None)
def font(family):
    """(file, characters) of an installed font, or None."""
    if BY_FILE:
        files = by_file(family)
        return (files[0], frozenset.intersection(*map(in_file, files))) if files else None      # bold and italic must have the character too
    try:
        r = subprocess.run(["fc-match", "-f", "%{family}|%{file}|%{charset}", f"{family}:style=Regular"],
                           capture_output=True, text=True, timeout=20, encoding="utf-8")
        names, file, chars = r.stdout.split("|", 2)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None
    if family not in names.split(",") or not file.startswith("/usr/"):
        return None
    have = set()
    for part in chars.split():
        a, _, b = part.partition("-")
        have.update(range(int(a, 16), int(b or a, 16) + 1))
    return file, frozenset(have)


def fonts_folder():
    return Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Fonts"


def by_file(family):
    """The four files of a family (regular, bold, italic, both), or [] when one is not there."""
    if family not in FILES:
        return []
    base, end, styles = FILES[family]
    names = [base + x + end for x in styles]
    if all((fonts_folder() / n).is_file() for n in names):
        return [str(fonts_folder() / n) for n in names]
    try:
        r = subprocess.run([machine.tool("kpsewhich"), *names], capture_output=True, text=True, timeout=60, encoding="utf-8")
    except (OSError, subprocess.TimeoutExpired):
        return []
    found = r.stdout.split("\n")[:-1]
    return found if len(found) == len(names) else []


def pick(families):
    return next((f for f in families if font(f)), families[-1])


def for_latex(name, family):
    """The words for pandoc that put this font into the template as `name`."""
    if not BY_FILE:
        return ["-V", f"{name}font={family}"]
    base, end, styles = FILES.get(family) or FILES["TeX Gyre Pagella"]
    more = [f"{x}Font=*{style}" for x, style in zip(("Upright", "Bold", "Italic", "BoldItalic"), styles)]
    return ["-V", f"{name}font={base}", "-V", f"{name}options=" + ",".join([f"Extension={end}", *more])]


def windows_fonts():
    """The font files of Windows, good ones first. (A user's own fonts lie in a folder that the sandbox can't read.)"""
    folder = fonts_folder()
    have = {f.name.lower(): f for f in (folder.iterdir() if folder.is_dir() else ()) if re.fullmatch(r"[\w-]+\.(ttf|otf|ttc)", f.name, re.I)}
    good = [x.lower() for x in FIRST if x.lower() in have]
    return [have[x] for x in (*good, *sorted(set(have) - set(good) - {LAST}), *([LAST] if LAST in have else []))]


@functools.lru_cache(maxsize=None)
def other(ch):
    """The name for LaTeX of some other installed one-colour font that has the character, or None."""
    if BY_FILE:
        return next((f.name for f in windows_fonts() if ord(ch) in in_file(f)), None)
    try:
        r = subprocess.run(["fc-list", f":charset={ord(ch):x}:color=false", "family", "file"],
                           capture_output=True, text=True, timeout=20, encoding="utf-8")
    except (OSError, subprocess.TimeoutExpired):
        return None
    fams = sorted({ln.split(": ", 1)[1].split(",")[0].strip() for ln in r.stdout.splitlines()
                   if ln.startswith("/usr/") and ": " in ln})
    return min(fams, key=lambda f: (not f.startswith("Noto Sans CJK SC"), not f.startswith("Noto Sans"), len(f)), default=None)
