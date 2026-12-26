#!/usr/bin/env python3
"""Note converter: all notes of a notebook in ONE compact PDF (two columns, contents, clickable ideas, photos at the end).

    conv_book.py FOLDER            (the staging folder of a notebook)

The notes stay the master copies: the PDF is made again whenever one of them changes. Made by code, no AI.
"""

import re
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import conv_common as cc    # noqa: E402
import conv_export          # noqa: E402
import conv_layout as cl    # noqa: E402

LINE = 50               # an idea takes one line in the list on the first page
VERSION = 4             # a new number makes every waiting PDF again
FRONT = re.compile(r"\A---\n.*?\n---\n", re.S)
PAGES = re.compile(r"(?m)^> ?\[!quote\]- Original pages\n(?:>.*\n?)*")


def escape(text):
    return re.sub(r"([#$%&_{}])", r"\\\1", text.replace("\\", "").replace("^", "").replace("~", " "))


def assemble(notes, index=""):
    """[(title, text)] -> (one Markdown text, what the template needs). Footnotes and links get names of their own."""
    photos, of, parts = [], {}, []
    where, _ = cl.places(notes)
    chapter = {title.lower(): i for i, (title, _) in enumerate(notes, 2 if index else 1)}

    def jump(m):
        bang, inner = m[1], m[2]
        target, _, alias = inner.replace("\\|", "|").partition("|")
        note, _, spot = target.partition("#")
        if bang:
            return m[0]
        name = cl.LABEL.match(alias)
        if name and f"{name['kind'].capitalize()} {name['n']}" in where:
            return f"[[#@{name['kind'].lower()}-{name['n']}|{alias}]]"
        if note.strip().lower() in chapter:
            return f"[[#@note-{chapter[note.strip().lower()]}|{alias or note}]]"
        return m[0]
    link = lambda md: re.sub(r"(!?)\[\[([^\]\n]+)\]\]", jump, md)
    if index:
        parts.append("# Ideas, facts and methods\n\n" + link(index))
    photos_of = [""] if index else []
    for i, (title, text) in enumerate(notes, 1):
        body = FRONT.sub("", text)
        mine = []
        for block in PAGES.findall(body):
            for name in re.findall(r"!\[\[([^\]|]+)", block):
                if name not in of:
                    of[name] = []
                    photos.append(name)
                if title not in of[name]:
                    of[name].append(title)
                mine.append(photos.index(name) + 1)
        body = re.sub(r"(?m)^\^[\w-]+\n?", "", PAGES.sub("", body))
        body = re.sub(r"\[\^([^\]]+)\]", rf"[^n{i}-\1]", body)
        photos_of.append(numbers(sorted(set(mine))))
        parts.append(f"# {title}\n\n" + link(body).strip())
    short = lambda t: re.split(r" [–-] ", t)[0]
    book = {"index": bool(index), "photos_of": photos_of, "photos": [{"name": n, "n": i, "of": escape(", ".join(short(t) for t in of[n]))} for i, n in enumerate(photos, 1)]}
    return "\n\n".join(parts) + "\n", book


def one_note(notes, overview=""):
    """[(title, text)] -> one Obsidian note without frontmatter: the overview, then a chapter per note.
    Links between the notes become jumps inside the file, footnotes get names of their own, nothing is left out."""
    chapters = {title.strip().lower(): title for title, _ in notes}

    def jump(m):
        target, bar, alias = re.fullmatch(r"(.*?)(?:(\\?\|)(.*))?", m[2], re.S).groups()
        note, _, spot = target.partition("#")
        if m[1] or note.strip().lower() not in chapters:
            return m[0]
        title = chapters[note.strip().lower()]
        return f"[[#{spot or title}{bar or '|'}{alias or title}]]"
    parts = [("Overview", overview)] if overview else []
    out = []
    for i, (title, text) in enumerate(parts + list(notes)):
        body = re.sub(r"\[\^([^\]]+)\]", rf"[^n{i}-\1]", FRONT.sub("", text))
        body = re.sub(r"(!?)\[\[([^\]\n]+)\]\]", jump, body)
        body = re.sub(r"(?m)^\|.*$", lambda m: re.sub(r"(\[\[[^\]|\\]+)\|", r"\1\\|", m[0]), body)      # in a table: \|
        out.append(f"# {title}\n\n" + body.strip())
    return "\n\n".join(out) + "\n"


def chapters(md):
    """The way back: a note made by one_note() -> (overview, [(title, text)]) for `make`."""
    pieces = re.split(r"(?m)^# (.+)$", FRONT.sub("", md))[1:]
    notes = [(t.strip(), text.strip() + "\n") for t, text in zip(pieces[::2], pieces[1::2])]
    titles = {t for t, _ in notes}
    back = lambda text: re.sub(r"(?<!!)\[\[#([^\]|\\]+)", lambda m: f"[[{m[1]}" if m[1] in titles else m[0], text)
    notes = [(t, back(text)) for t, text in notes]
    return next((text for t, text in notes if t == "Overview"), ""), [(t, text) for t, text in notes if t != "Overview"]


def numbers(found):
    """[1, 2, 3, 7] -> "photos 1–3, 7", each a link."""
    runs = []
    for n in found:
        if runs and n == runs[-1][-1] + 1:
            runs[-1].append(n)
        else:
            runs.append([n])
    go = lambda n: rf"\hyperlink{{photo-{n}}}{{{n}}}"
    text = ", ".join(go(r[0]) if len(r) == 1 else go(r[0]) + (", " if len(r) == 2 else "–") + go(r[-1]) for r in runs)
    return f"photo{'s' * (len(found) > 1)} {text}" if found else ""


def index_of(overview):
    """The lists of ideas, facts and methods from the first page; the list of problems is the table of contents."""
    body = re.sub(r"(?m)^\^[\w-]+\n?", "", FRONT.sub("", overview))
    lists = re.split(r"(?m)^## Problems$", body)[0].split("\n\n", 1)[-1].strip() if "## " in body else ""
    return re.sub(r"(?m)^(- \[\[[^\]]*\]\] – )(.*)$", lambda m: m[1] + cl.cut(m[2], LINE), lists)


def make(title, notes, out, assets, overview="", facts=""):
    """One PDF from [(title, text)] in this order. Returns the result of conv_export.export."""
    text, book = assemble(notes, index_of(overview) if overview else "")
    book["subtitle"] = (escape(facts) + r"\enspace·\enspace " if facts else "") + (
        r"\okmark{} follows from the lines before it\enspace·\enspace \okmark\textsuperscript{3} checked, source 3 at the end\enspace·\enspace "
        r"\warnmark{} disputed\enspace·\enspace \textbf{?} open question")
    with tempfile.TemporaryDirectory(prefix="aglow-book-") as tmp:
        md = Path(tmp) / f"{title}.md"
        md.write_text(text, encoding="utf-8")
        return conv_export.export(md, out, assets, book=book)


def natural(name):
    return [int(x) if x.isdigit() else x.lower() for x in re.split(r"(\d+)", name)]


if __name__ == "__main__":
    folder = cc.guard(sys.argv[1])
    files = sorted(folder.glob("*.md"), key=lambda p: natural(p.stem))
    first = next((p for p in files if p.stem.endswith("overview")), None)
    theory = [p for p in files if p != first and not re.match(r"\D{0,12}\d", p.stem)]
    files = theory + [p for p in files if p != first and p not in theory]
    r = make(first.stem.removesuffix(" – overview") if first else folder.name, [(p.stem, p.read_text(encoding="utf-8")) for p in files],
             Path(sys.argv[2]) if len(sys.argv) > 2 else folder / "pdf", (folder / "files", cc.ATTACH), first.read_text(encoding="utf-8") if first else "")
    for w in r["warnings"]:
        print("warning:", w)
    print(r["pdf"] or "no PDF")
