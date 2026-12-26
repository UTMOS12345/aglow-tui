#!/usr/bin/env python3
"""Note converter: filed notes stay alive.

    aglow convert sync                 look at all filed notes now (also: every night, and when the dashboard's view `-` opens)

- He edited a filed note      -> its PDF and .tex are made again, a copy in the Physics Vault is renewed (never committed)
- a fact is still open        -> it goes on getting the web checks that are left over (convert.recheck uses `read` / `write`)
- he renamed or moved a note  -> it is found again by its name
- a folder with the name of a filed notebook is dropped -> its new pages become new chapters of that note (convert.approve_book)

His text is never changed here. Before a mark is written into a filed note the old text goes to the job folder (history/).
"""

import hashlib
import re
import shutil
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import conv_book          # noqa: E402
import conv_common as cc  # noqa: E402

QUIET = 300             # seconds: a note he is writing in right now is left alone
KEEP = 20               # old versions per job
CHAPTER = re.compile(r"(?m)^# (.+)$")


def sha(text):
    return hashlib.sha256(text.encode()).hexdigest()


def find(path):
    """The filed note, also after he moved it inside the vault. None when it is gone or its name is not unique."""
    path = Path(path)
    if path.is_file():
        return path
    hits = [p for root in ("03_Knowledge", "04_Sources", "02_Areas") if (cc.VAULT / root).is_dir()
            for p in (cc.VAULT / root).rglob(path.name) if "_export" not in p.parts and p.is_file()]
    return cc.guard(hits[0]) if len(hits) == 1 else None


# ---------- one chapter of a notebook that is filed as one note ----------

def pieces(md):
    """[(title or None, exact text)]: joined again they are the note, byte for byte."""
    at = [m.start() for m in CHAPTER.finditer(md)]
    out = [(None, md[:at[0]] if at else md)]
    return out + [(CHAPTER.match(md, a)[1].strip(), md[a:b]) for a, b in zip(at, at[1:] + [len(md)])]


def prefix_of(chapter, title, all_titles):
    m = re.search(r"\[\^(n\d+)-", chapter)
    return m[1] if m else f"n{all_titles.index(title)}"


def read(job, n):
    """The text of one filed note (or of its chapter) with its own footnote names. None if it is not there."""
    path = find(job["filed_book"] if n["status"] == "in book" else n.get("filed") or "-")
    if not path:
        return None
    md = path.read_text(encoding="utf-8")
    if n["status"] != "in book":
        return md
    parts = pieces(md)
    titles = [t for t, _ in parts[1:]]
    text = next((x for t, x in parts if t == n["title"]), None)
    return text and text.replace(f"[^{prefix_of(text, n['title'], titles)}-", "[^")


def busy(job, n):
    path = find(job["filed_book"] if n["status"] == "in book" else n.get("filed") or "-")
    return not path or time.time() - path.stat().st_mtime < QUIET


def write(job, n, text, folder):
    """Put the text back (marks were added). The version before is kept in folder/history/."""
    path = find(job["filed_book"] if n["status"] == "in book" else n["filed"])
    old = new = path.read_text(encoding="utf-8")
    if n["status"] == "in book":
        parts = pieces(old)
        titles = [t for t, _ in parts[1:]]
        i = next(i for i, (t, _) in enumerate(parts) if t == n["title"])
        name = prefix_of(parts[i][1], n["title"], titles)
        parts[i] = (n["title"], re.sub(r"\[\^(?!n\d+-)", f"[^{name}-", text).rstrip("\n") + "\n" * (2 if i + 1 < len(parts) else 1))
        new = "".join(x for _, x in parts)
    else:
        new = text
    if new != old:
        put(path, new, folder)


def put(path, text, folder):
    """Write a filed note safely: the version before is kept in folder/history/."""
    history = Path(folder) / "history"
    history.mkdir(parents=True, exist_ok=True)
    shutil.copy2(path, history / f"{datetime.now():%Y%m%d-%H%M%S-%f} {path.name}")
    for p in sorted(history.iterdir())[:-KEEP]:
        p.unlink()
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


# ---------- new pages for a filed notebook ----------

def add_chapters(md, notes, line_of=None):
    """New chapters [(title, body)] in the filed note, in the order of their numbers; no old line is changed.
    line_of: {title: (row for the table of problems, [(list heading, line)])}. Returns (note, {title: footnote prefix})."""
    parts, prefixes = pieces(md), {}
    last = max([int(x) for x in re.findall(r"\[\^n(\d+)-", md)] + [len(parts) - 1], default=0)
    number = lambda t: (m[1].lower(), int(m[2])) if t and (m := re.match(r"([^\W\d]+)\.? ?(\d+)\b", t)) else None
    for title, body in notes:
        have = {t for t, _ in parts}
        name = title
        while name in have:
            name += " (more)"
        last += 1
        prefixes[title] = (name, f"n{last}")
        text = f"# {name}\n\n" + re.sub(r"\[\^([^\]]+)\]", rf"[^n{last}-\1]", body).strip() + "\n\n"
        key, at = number(name), len(parts)
        if key:
            lower = [i for i, (t, _) in enumerate(parts) if number(t) and number(t)[0] == key[0] and number(t)[1] <= key[1]]
            at = max(lower) + 1 if lower else at
        if at == len(parts) and parts[-1][0]:
            parts[-1] = (parts[-1][0], parts[-1][1].rstrip("\n") + "\n\n")
        parts.insert(at, (name, text))
    out = "".join(x for _, x in parts).rstrip("\n") + "\n"
    for title, (row, lines) in (line_of or {}).items():
        name = prefixes[title][0]
        fix = lambda s: s.replace(f"[[#{title}", f"[[#{name}").replace(f"|{title}]]", f"|{name}]]")
        out = into_overview(out, fix(row), [(h, fix(l)) for h, l in lines])
    return out, prefixes


def into_overview(md, row, lines):
    """One more row under the table of problems and one line per new idea; everything else stays."""
    parts = pieces(md)
    i = next((i for i, (t, _) in enumerate(parts) if t == "Overview"), None)
    if i is None:
        return md
    text = parts[i][1]
    rows = list(re.finditer(r"(?m)^\|.*\|[ \t]*$", text))
    if row and rows:
        text = text[:rows[-1].end()] + "\n" + row + text[rows[-1].end():]
    for head, line in lines:
        section = re.search(rf"(?ms)^## {head}\n+(.*?)(?=^## |\Z)", text)
        items = list(re.finditer(r"(?m)^- .*$", section[1])) if section else []
        if items:
            at = section.start(1) + items[-1].end()
            text = text[:at] + "\n" + line + text[at:]
    parts[i] = ("Overview", text)
    return "".join(x for _, x in parts)


# ---------- the sync ----------

def pieces_of(job):
    """[(kind, path as recorded)] of what a job has filed."""
    if job.get("filed_book") and not job.get("joins"):
        yield "book", job["filed_book"]
    for n in job["notes"]:
        if n["status"] == "approved" and n.get("filed") and not n.get("merge"):
            yield "note", n["filed"]


def rebuild(kind, path):
    """PDF and .tex next to the note, in _export/. Returns a warning or None."""
    import conv_export
    out = path.parent / "_export"
    with tempfile.TemporaryDirectory(prefix="aglow-live-") as tmp:
        if kind == "book":
            md = path.read_text(encoding="utf-8")
            overview, parts = conv_book.chapters(md)
            m = re.search(r"(?m)^checked: \"?(.*?)\"?$", md)
            r = conv_book.make(path.stem, parts, Path(tmp), (cc.ATTACH,), overview, m[1] if m else "")
        else:
            r = conv_export.export(path, Path(tmp), assets=(cc.ATTACH,))
        if not (r["ok"] and r["pdf"]):
            return "; ".join(r["warnings"][:2]) or "the PDF could not be made"
        out.mkdir(exist_ok=True)
        for f in Path(tmp).iterdir():
            if f.is_dir():
                shutil.rmtree(out / f.name, ignore_errors=True)
                shutil.copytree(f, out / f.name)
            else:
                shutil.copyfile(f, out / f".{f.name}.tmp")
                (out / f".{f.name}.tmp").replace(out / f.name)
    return None


def sync(jobs, folder_of, save, log=lambda s: None, publish=None, learn=None, now=False):
    """Renew what belongs to filed notes that changed. jobs: all jobs. save(job id, live) stores what was seen. publish(job) renews the copy in the Physics Vault.
    learn(job, name, old text, new text) sees his corrections. Returns [what was renewed]."""
    done = []
    for job in jobs:
        live, changed = job.setdefault("live", {}), False
        for kind, recorded in list(pieces_of(job)):
            path = find(recorded)
            if not path:
                continue
            text = path.read_text(encoding="utf-8")
            entry, pdf = live.get(recorded), path.parent / "_export" / f"{path.stem}.pdf"
            if entry is None:                       # filed before this existed: its PDF tells if it is up to date
                fresh = not pdf.is_file() or pdf.stat().st_mtime >= path.stat().st_mtime - 5
                entry = {"sha": sha(text) if fresh else ""}
                live[recorded], changed = entry, True
            if entry["sha"] == sha(text) or not now and time.time() - path.stat().st_mtime < QUIET:
                continue
            if cc.OPTIONS["export_pdf"]:
                log(f"  {path.stem}: changed, making its PDF again")
                if why := rebuild(kind, path):
                    log(f"  ! {path.stem}: {why}")
                    entry["error"] = why
                else:
                    entry.pop("error", None)
            snapshot = folder_of(job) / "filed" / path.name
            if learn and snapshot.is_file():
                learn(job, path.stem, snapshot.read_text(encoding="utf-8"), text)
            entry["sha"], changed = sha(text), True
            save(job["id"], live)
            if job.get("public") and publish:
                try:
                    log(f"  {publish(job)}")
                except cc.Refused as e:
                    log(f"  ! Physics Vault: {e}")
            done.append(path.stem)
        if changed:
            save(job["id"], live)                   # only this part: publish() has saved the job in the meantime
    return done
