#!/usr/bin/env python3
"""Note converter: messy files -> clean, checked notes that wait for your OK.

    aglow convert                      convert everything new in vault/00_Inbox/convert/
    aglow convert <files or folder>    convert these (one note group); your files are only copied
    aglow convert status               jobs, tonight's Claude budget, what waits for you
    aglow convert approve <note> [--to FOLDER | --public "04 Lessons"]
    aglow convert approve-all <group>         file every note of a group that has nothing disputed
    aglow convert approve-book <group> [--to FOLDER]   file a notebook as ONE note + one PDF + .tex, not as single notes
    aglow convert publish-book <group>        copy a filed notebook to the public vault (again = renew); no commit, no push
    aglow convert sync                        filed notes that you changed: PDF, .tex and public vault copy again (also by itself)
    aglow convert make summary|cards|practice <note>   more from one note, in _study/ beside it (local Qwen)
    aglow convert bench [--fast] [names]      the test set: did a change make the converter better or worse?
    aglow phone                               send photos from the phone (QR code), start and watch a conversion there
    aglow convert facts                       check all open facts now with the local Qwen, also the steps of your solutions (slow)
    aglow convert reject <note> [reason]      write it again, following the reason
    aglow convert drop <note>                 throw the draft away (originals stay)
    aglow convert book                        make the one PDF of each notebook again (it also happens by itself)
    options: --no-web  --no-pdf  --no-limits (this run only)  --hint "topic"
             --type problems|lesson|lab|essay|code|meeting|general   (found by itself when you don't say it)

One loose file or one subfolder in the drop folder is one job. Stages: read, write, check, stage.
Each finished stage is saved in ~/.cache/aglow/convert/<job>/, so a stopped job goes on where it was.
Drafts wait in vault/00_Inbox/converted/<job>/. Nothing reaches a real folder without `approve`.
"""

import argparse
import fcntl
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
from pathlib import Path
from urllib.parse import unquote

sys.path.insert(0, str(Path(__file__).resolve().parent))
import conv_common as cc  # noqa: E402
import conv_layout        # noqa: E402
import conv_learn         # noqa: E402
import conv_live          # noqa: E402
import conv_types         # noqa: E402
import conv_write         # noqa: E402

STAGES = ["read", "write", "check", "stage"]
OPEN = ("queued", "running", "waiting", "failed")     # jobs that a run picks up
STAGING_KEYS = ("target", "job", "merge_into", "note")  # frontmatter only used while staged
ORIGINAL_PAGES = "> [!quote]- Original pages"
MAX_TRIES = 3
PUBLIC_BOOKS = "04 Lessons/Solved problems"      # where a notebook goes in the public vault
WEB_JOBS = 3        # notes looked up on the web at the same time
MANY_NOTES = 4      # from here on the web checks of a group come after all other checks
PICTURES = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg", ".bmp", ".heic"}


# ---------- jobs ----------

def job_dir(jid):
    if not re.fullmatch(r"[a-z0-9-]+", jid):
        raise cc.Refused(f"bad job name {jid!r}")
    return cc.STATE / "jobs" / jid


def load(jid):
    job = cc.read_json(job_dir(jid) / "job.json")
    if not job:
        raise cc.Refused(f"no job {jid}")
    return job


def save(job):
    job["updated"] = datetime.now().isoformat(timespec="seconds")
    cc.write_json(job_dir(job["id"]) / "job.json", job)


def jobs():
    found = [cc.read_json(p) for p in sorted((cc.STATE / "jobs").glob("*/job.json"))]
    return sorted((j for j in found if j), key=lambda j: j["created"])


def file_sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def source_files(entry):
    """The files of one job, in a stable order. Hidden files, links and web-page asset folders are left out."""
    entry = Path(entry)
    if entry.is_symlink():
        return []
    if entry.is_file():
        return [entry]
    out = []
    for d, dirs, names in os.walk(entry):
        dirs[:] = sorted(x for x in dirs if not x.startswith(".") and not x.endswith("_files")
                         and not (Path(d) / x).is_symlink())
        out += [Path(d) / n for n in sorted(names) if not n.startswith(".") and not (Path(d) / n).is_symlink()]
    return out


def embedded_pictures(files):
    """{picture: place in src/} for the pictures that the Markdown notes among `files` embed. Looked up next to
    the note, in the group, and in the attachment folders of both vaults (Obsidian finds them by name, too)."""
    out, by_name = {}, {f.name: f for f in files if f.suffix.lower() in PICTURES}
    for note in files:
        if note.suffix.lower() not in (".md", ".markdown"):
            continue
        text = note.read_text(encoding="utf-8", errors="replace")
        refs = re.findall(r"!\[\[([^\]|#]+)", text) + [unquote(r) for r in re.findall(r"!\[[^\]]*\]\(<?([^)>\s]+)", text)]
        for ref in refs:
            ref = ref.strip().rstrip("\\")
            name = Path(ref).name
            if Path(ref).suffix.lower() not in PICTURES or "://" in ref:
                continue
            near = [note.parent / ref, note.parent / "attachments" / name, by_name.get(name),
                    cc.ATTACH / name, cc.PUBLIC_VAULT / "attachments" / name]
            for f in near:
                try:
                    if f and f.is_file() and not f.is_symlink() and cc.guard(f):
                        safe = Path(ref) if not Path(ref).is_absolute() and ".." not in Path(ref).parts else Path(name)
                        out.setdefault(cc.guard(f), safe)
                        break
                except (cc.Refused, OSError):
                    continue
    return out


def notebook_called(title):
    """The job of the filed notebook with this name, or None."""
    return next((j for j in jobs() if j.get("filed_book") and not j.get("joins") and j["title"].lower() == title.lower()
                 and conv_live.find(j["filed_book"])), None)


def new_job(entries, title=None, dropped=None):
    """Create (or find) the job for some files. Same content = same job, so nothing is converted twice.
    A name like a filed notebook: only its new pages are converted, they become new chapters of it."""
    files = [cc.guard(f) for e in entries for f in source_files(e)]
    if not files:
        raise cc.Refused("no files to convert")
    book = notebook_called(title or (Path(entries[0]).stem if Path(entries[0]).is_file() else Path(entries[0]).name))
    if book:
        known = {x["sha"] for j in jobs() if j["id"] == book["id"] or j.get("joins") == book["id"] and j["status"] == "filed" for x in j["sources"]}
        files = [f for f in files if file_sha(f) not in known]
        if not files:
            raise cc.Refused(f"all these pages are in the notebook “{book['title']}” already")
    all_shas = sorted(file_sha(f) for f in files)
    pictures = embedded_pictures(files)
    files = [f for f in files if f not in pictures] or files     # a picture of a note is not a page to read
    shas = [file_sha(f) for f in files]
    title = title or (Path(entries[0]).stem if Path(entries[0]).is_file() else Path(entries[0]).name)
    jid = f"{cc.slug(title, 40)}-{hashlib.sha256(''.join(all_shas).encode()).hexdigest()[:8]}"
    if (job_dir(jid) / "job.json").exists():
        return load(jid), False
    src = job_dir(jid) / "src"
    src.mkdir(parents=True, exist_ok=True)
    sources, names = [], set()
    for f, sha in zip(files, shas):
        name = f.name
        while name.lower() in names:  # two files with the same name in different subfolders
            name = f"{f.parent.name}-{name}"
        names.add(name.lower())
        shutil.copy2(f, src / name)
        assets = f.with_name(f.stem + "_files")  # pictures of a saved web page
        if f.suffix.lower() in (".html", ".htm") and assets.is_dir() and not assets.is_symlink():
            shutil.copytree(assets, src / assets.name, dirs_exist_ok=True, symlinks=True)
        inside = dropped and Path(entries[0]).is_dir()
        sources.append({"name": name, "sha": sha,  # rel: where it will be inside originals/<job>/
                        "rel": f.relative_to(cc.guard(entries[0])).as_posix() if inside else name})
    for picture, place in pictures.items():
        to = src / place
        if picture not in files and not to.exists():
            to.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(picture, to)
    job = {"id": jid, "title": title, "created": datetime.now().isoformat(timespec="seconds"), "status": "queued",
           "sources": sources, "shas": all_shas, "dropped": dropped, "done": [], "notes": [], "warnings": [], "feedback": "", "tries": 0, "joins": book["id"] if book else None}
    save(job)
    return job, True


def replace_older(job):
    """A folder that got more files is a new job: its older draft is put away (kept in that job's folder)."""
    for old in jobs():
        if (job.get("dropped") and old.get("dropped") == job["dropped"] and old["created"] <= job["created"]
                and old["id"] != job["id"] and old["status"] in (*OPEN, "ready")
                and not any(n["status"] == "approved" for n in old["notes"])):
            left = cc.STAGING / old["id"]
            if left.exists():
                shutil.move(str(left), str(job_dir(old["id"]) / f"replaced-{datetime.now():%m%d-%H%M%S}"))
            old["status"] = "replaced"
            save(old)


def drop_entries():
    if not cc.DROP.is_dir():
        return []
    return [e for e in sorted(cc.DROP.iterdir()) if not e.name.startswith(".") and not e.is_symlink()
            and e.name != "README.md" and not e.name.endswith("_files") and source_files(e)]


def fresh_entries():
    """Names in the drop folder that no job has taken yet. A name whose job is decided may come again with new files."""
    out = []
    for e in drop_entries():
        mine = [j for j in jobs() if j.get("dropped") == e.name]
        if not mine or all(j["status"] in ("filed", "dropped") for j in mine) and \
                {file_sha(f) for f in source_files(e)} - {x for j in mine for x in j["shas"]}:
            out.append(e.name)
    return out


def settled(entry, quiet=5):
    """False while a file is still being copied or synced."""
    return time.time() - max(f.stat().st_mtime for f in source_files(entry)) > quiet


def intake():
    """New jobs for new things in the drop folder. Returns (new jobs, warnings)."""
    cc.DROP.mkdir(parents=True, exist_ok=True)
    new, warnings = [], []
    for e in drop_entries():
        try:
            if not settled(e):
                warnings.append(f"{e.name} is still being copied; it is taken next time")
                continue
            job, fresh = new_job([e], dropped=e.name)
            if fresh:
                new.append(job)
                for old in jobs():
                    if old.get("dropped") == e.name and old["id"] != job["id"] and old["status"] in OPEN \
                            and not alive(old.get("pid")):
                        old["status"] = "replaced"
                        save(old)
        except (cc.Refused, OSError) as err:
            warnings.append(f"{e.name}: {err}")
    return new, warnings


# ---------- stages ----------

def cached_reader(folder):
    """The vision reader with a memory: a page that was read once is never paid for again. A local reading that was
    only taken because the Claude pages were used up is not remembered."""
    import conv_readers
    cache = cc.STATE / "pages"

    def read_pages(images, where):
        out, todo = {}, []
        for im in images:
            hit = cc.read_json(cache / f"{file_sha(Path(where) / Path(im['image']).name)}.json")
            if hit:
                out[im["image"]] = {**hit, "source": im["source"], "page": im["page"], "image": im["image"]}
            else:
                todo.append(im)
        for r in conv_readers.choose()(todo, where) if todo else []:
            out[r["image"]] = r
            if r.get("text") is not None and not r.get("error") and not r.get("why"):
                cc.write_json(cache / f"{file_sha(Path(where) / Path(r['image']).name)}.json", r)
        return [out[im["image"]] for im in images if im["image"] in out]
    return read_pages


def stage_read(job, d, opts):
    import conv_read
    files = [d / "src" / s["name"] for s in job["sources"]]
    read = conv_read.read_job(files, d, read_pages=cached_reader(d))
    cc.write_json(d / "read.json", read)
    job["pending"] = len(read["pending"])
    job["warnings"] = [w for w in read["warnings"]]
    if not read["pending"]:
        return
    if cc.budget_left("claude_pages") <= 0:
        raise Waiting(f"{len(read['pending'])} page(s) wait for tomorrow's Claude budget")
    job["read_tries"] = job.get("read_tries", 0) + 1
    if job["read_tries"] < MAX_TRIES:
        raise Waiting(f"{len(read['pending'])} page(s) could not be read; tried again next run")
    for p in read["pending"]:  # one bad page must not block the rest: its picture goes into the note instead
        read["blocks"].append({"source": p["source"], "page": p["page"], "reader": "unread", "confidence": "low",
                               "text": f"(Page {p['page']} of {p['source']} could not be read.)", "uncertain": [],
                               "page_image": p["image"]})
        job["warnings"].append(f"NOT READ: page {p['page']} of {p['source']}; type it in from the picture")
    cc.write_json(d / "read.json", {**read, "pending": []})


def stage_write(job, d, opts):
    read = cc.read_json(d / "read.json")
    if job.get("redo"):                             # only the notes that you sent back
        result = cc.read_json(d / "notes.json")
        read["blocks"] = conv_write.with_units(read["blocks"])
        for k, reason in job["redo"].items():
            old = result["notes"][int(k) - 1]
            opts["log"](f"writing “{old['title']}” again")
            new = conv_write.write_note({x: old[x] for x in ("title", "folder", "tags", "blocks", "unit", "type") if x in old}, read,
                                        reason)
            result["notes"][int(k) - 1] = {**new, "body": format_fix(new["body"])}
            same_layout(result, int(k) - 1)
        cc.write_json(d / "notes.json", result)
        return
    hint, feedback, file = opts.get("hint") or job.get("hint") or job["title"], job.get("feedback", ""), d / "write-part.json"
    key = hashlib.sha256(json.dumps([read["blocks"], hint, feedback], sort_keys=True).encode()).hexdigest()
    part = cc.read_json(file, {}) or {}             # a run that was stopped goes on with the next note
    if part.get("key") != key:
        part = {"key": key}
    result = conv_write.write_job(read, hint=hint, feedback=feedback, log=opts["log"], part=part, kind=opts.get("type") or job.get("type"),
                                  joins=bool(job.get("joins")),
                                  save=lambda: cc.write_json(file, part))
    cc.write_json(d / "read.json", read)            # with corrected labels ("PR 4" that was a PR 7)
    for i, n in enumerate(result["notes"]):
        n["body"] = format_fix(n["body"])
        same_layout(result, i)
    cc.write_json(d / "notes.json", result)
    file.unlink(missing_ok=True)
    job["warnings"] += result["warnings"]


def same_layout(result, i):
    """The notes of a notebook all look the same: made by code, and only if nothing gets lost."""
    n = result["notes"][i]
    if result.get("notebook"):
        n["body"], lost = conv_layout.tidy(n["body"], lesson=not n.get("unit") or n.get("type", "problems") != "problems")
        if lost:
            n["warnings"].append("kept as it was written, because the tidy version would have lost something: " + "; ".join(lost[:3]))


def stage_check(job, d, opts):
    import conv_check
    data = cc.read_json(d / "notes.json")
    # a big group is looked up on the web at the end (`recheck`), several notes at a time while Qwen is not needed
    web = opts.get("web", True) and len(data["notes"]) < MANY_NOTES
    for i, n in enumerate(data["notes"], 1):
        if "claims" in n:                           # checked already, before the run was stopped
            continue
        opts["log"](f"checking “{n['title']}” ({i} of {len(data['notes'])})")
        try:
            kind = n.get("type") or "general"
            if kind in conv_types.NO_CLAIMS:
                r = {"md": n["body"], "claims": [], "summary": ""}
            else:
                r = conv_check.check_note(n["body"], d / f"check-{i}", web=web and conv_types.WEB.get(kind, True), log=opts["log"],
                                          solution=kind == "problems" and bool(n.get("unit")))
            n.update(body=format_fix(r["md"]), claims=r["claims"], checked="; ".join(x for x in (r["summary"], n.get("looked")) if x) or "nothing to check")
            n["warnings"] += r.get("warnings", [])
        except Exception as e:  # an unchecked note is still useful, but it must say so
            n.update(claims=[], checked="NOT CHECKED")
            n["warnings"].append(f"the check failed: {e}")
        cc.write_json(d / "notes.json", data)


def format_fix(md):
    import conv_format
    return conv_format.fix(md)


def vault_names():
    """Link targets in the vault. Never opens notes, skips the private folder, and leaves out the
    converter's own folders: a source file or an old draft is not an existing note."""
    import links
    own = [d.relative_to(cc.VAULT).as_posix() + "/" for d in (cc.DROP, cc.STAGING, cc.ORIGINALS)]
    names = set()
    for rel, path in links._walk(cc.VAULT):
        if not rel.startswith(tuple(own)):
            names |= {path.stem, rel[:-3]} if path.suffix.lower() == ".md" else {path.name}
    return names


def frontmatter(fields):
    def value(v):
        if isinstance(v, list):
            return "[" + ", ".join(json.dumps(str(x), ensure_ascii=False) if re.search(r"[^\w/. -]", str(x)) else str(x)
                                   for x in v) + "]"
        return json.dumps(v, ensure_ascii=False) if isinstance(v, str) and re.search(r"[:#\[\]{}\"'&*!|>%@`]", v) else str(v)
    return "---\n" + "".join(f"{k}: {value(v)}\n" for k, v in fields.items() if v not in (None, "", [])) + "---\n"


def split_frontmatter(md):
    """({key: raw text value}, body). Enough YAML for our own files: one `key: value` per line."""
    m = re.match(r"\A---\n(.*?)\n---\n", md, re.S)
    if not m:
        return {}, md
    fields = {}
    for line in m.group(1).splitlines():
        k, sep, v = line.partition(":")
        if sep and re.fullmatch(r"[\w-]+", k):
            v = v.strip()
            fields[k] = cc.read_json_text(v) if v.startswith('"') else v
    return fields, md[m.end():]


def overview(job, notes):
    """The first page of a notebook: where every numbered idea stands and what it says, and which problem uses what."""
    titles = [entry["title"] for entry in job["notes"]][:len(notes)]                # as they are in the staging folder
    where, _ = conv_layout.places([(t, n["body"]) for t, n in zip(titles, notes)])
    says = {}
    for n in notes:
        says = {**conv_layout.short_texts(n["body"]), **says}
    body = ""
    theory = [t for t, n in zip(titles, notes) if not n.get("unit")]
    if theory:
        body += "**Theory:** " + ", ".join(f"[[{t}]]" for t in theory) + "\n\n"
    for kind, plural in (("Idea", "Ideas"), ("Fact", "Facts"), ("Method", "Methods")):
        own = sorted((name for name in where if name.startswith(kind)), key=lambda x: int(x.split()[1]))
        if own:
            body += f"## {plural}\n\n" + "\n".join(
                f"- [[{where[x][0]}{where[x][1]}|{x}]]" + (f" – {says[x]}" if says.get(x) else "") for x in own) + "\n\n"
    rows = []
    for t, n in zip(titles, notes):
        if n.get("unit"):
            used = sorted({f"{kind.capitalize()} {int(k)}" for kind, k in re.findall(r"\b(fact|idea|method)\s*#?(\d{1,3})\b", n["body"], re.I)},
                          key=lambda x: (x.split()[0], int(x.split()[1])))
            rows.append(f"| [[{t}]] | {', '.join(used) or '–'} |")
    if rows:
        body += "## Problems\n\n| Problem | Facts and ideas in it |\n|:--|:--|\n" + "\n".join(rows) + "\n"
    return {"title": conv_write.note_title(f"{job['title']} – overview"), "folder": notes[0]["folder"], "tags": ["overview"], "body": body,
            "figures": [], "pages": [], "sources": sorted({s for n in notes for s in n["sources"]}), "readers": ["code"],
            "added": 0, "gaps": 0, "warnings": [], "checked": "a list made by code, nothing to check"}


def stage_stage(job, d, opts):
    """Write the drafts and their pictures into the staging folder."""
    import conv_format
    data = cc.read_json(d / "notes.json")
    out, redo = cc.STAGING / job["id"], job.get("redo")
    if redo:        # the other drafts stay as they are, with your edits and decisions
        kept = {n["n"]: n for n in job["notes"] if str(n["n"]) not in redo}
        keep = d / f"old-{datetime.now():%m%d-%H%M%S}"
        keep.mkdir()
        for n in job["notes"]:
            if str(n["n"]) in redo and (out / n["file"]).is_file():
                shutil.move(str(out / n["file"]), str(keep / n["file"]))
    elif out.exists():  # a second version replaces the first; keep the old one with the job
        keep = d / f"old-{datetime.now():%m%d-%H%M%S}"
        shutil.move(str(out), str(keep))
    (out / "files").mkdir(parents=True, exist_ok=True)
    names, job["notes"] = vault_names(), []
    stems = {x.lower() for x in names} | {n["title"].lower() for n in (kept.values() if redo else [])}
    if data.get("notebook"):                         # links between the notes need the final titles
        taken = set(stems)
        for i, n in enumerate(data["notes"], 1):
            if redo and i in kept:
                n["title"] = kept[i]["title"]
                continue
            while n["title"].lower() in taken:
                n["title"] += " (new)"
            taken.add(n["title"].lower())
        for n, (_, body) in zip(data["notes"], conv_layout.link([(n["title"], n["body"]) for n in data["notes"]])):
            n["body"] = body
    group = {n["title"] for n in data["notes"]}      # drafts link to the drafts beside them
    for i, n in enumerate(data["notes"] + ["overview"] * bool(data.get("notebook")), 1):
        if redo and i in kept:
            job["notes"].append(kept[i])
            continue
        n = overview(job, data["notes"]) if n == "overview" else n
        title, merged = n["title"], None
        if n.get("merge_into") and Path(n["merge_into"]).is_file():
            old_path = cc.guard(n["merge_into"])
            old = old_path.read_text(encoding="utf-8")
            merged = conv_write.merge(old, n["body"])
            if merged is None:
                job["warnings"].append(f"“{title}”: [[{old_path.stem}]] already covers everything; the draft is a separate note")
        if merged:
            title = f"{old_path.stem} (merge proposal)"
            target = old_path.relative_to(cc.VAULT).as_posix()
        else:
            while title.lower() in stems:
                title += " (new)"
            target = n["folder"]
        stems.add(title.lower())
        for f in n["figures"] + n["pages"]:
            shutil.copy2(d / f, out / "files" / Path(f).name)
        body = merged if merged else n["body"]
        if n["pages"]:
            body = body.rstrip("\n") + "\n\n" + ORIGINAL_PAGES + "\n" + "\n".join(
                f"> ![[{Path(p).name}]]" for p in n["pages"]) + "\n"
        rel = {s["name"]: s["rel"] for s in job["sources"]}
        meta = {"source": [f"originals/{job['id']}/{rel.get(s, s)}" for s in n["sources"]], "converted": date.today().isoformat(),
                "reader": ", ".join(n["readers"]), "checked": n.get("checked", "NOT CHECKED"),
                "target": target, "merge_into": "yes" if merged else None, "job": job["id"], "note": i}
        if merged:
            text = merge_frontmatter(body, meta)
        else:
            text = frontmatter({"tags": n["tags"] or ["converted"], "date": (n.get("date") or [None])[0], **meta}) + body
        path = out / f"{title}.md"
        path.write_text(text, encoding="utf-8")
        file_names = {Path(f).name for f in n["figures"] + n["pages"]}
        problems = [f"line {l}: {m}" for l, level, m in conv_format.lint(text, names | file_names | group) if level == "error"]
        entry = {"n": i, "title": title, "file": path.name, "target": target, "merge": bool(merged), "status": "ready",
                 "type": n.get("type", ""), "added": n["added"], "gaps": n["gaps"], "checked": n.get("checked", ""),
                 "disputed": [c for c in n.get("claims", []) if c["status"] == "disputed"],
                 "open": [c for c in n.get("claims", []) if c["status"] == "unverified" and not c.get("asked")],
                 "problems": problems, "warnings": n["warnings"]}
        if merged:
            entry["base_sha"] = hashlib.sha256(old.encode()).hexdigest()
        if opts.get("pdf", cc.OPTIONS["export_pdf"]):
            entry["pdf"] = export_draft(path, out, entry)
        entry["overview"] = i > len(data["notes"]) or None
        job["notes"].append(entry)
    if data.get("notebook"):
        job["notebook"] = True
        if opts.get("pdf", cc.OPTIONS["export_pdf"]):
            one_pdf(job, opts["log"])


def notebook_parts(job):
    """(text of the overview, [(title, text)] of the other notes, "107 facts checked, ...") as the notes are now."""
    overview_text, parts, counts = "", [], [0] * 3
    for n in job["notes"]:
        path = Path(n["filed"]) if n["status"] == "approved" and n.get("filed") else note_path(job, n)
        if n["status"] == "dropped" or not path.is_file():
            continue
        text = path.read_text(encoding="utf-8")
        if n.get("overview"):
            overview_text = text
            continue
        parts.append((n["title"], text))
        m = re.search(r"(\d+) checked, (\d+) disputed, (\d+) not settled", n.get("checked") or "")
        counts = [a + int(b) for a, b in zip(counts, m.groups())] if m else counts
    return overview_text, parts, f"{counts[0]} facts checked, {counts[1]} disputed, {counts[2]} open"


def one_pdf(job, log=lambda s: None):
    """All notes of a notebook in one PDF. Made again only when a note changed (also by your edits in Obsidian).
    It lies beside the drafts, and in _export/ beside the notes once every note is decided."""
    if not job.get("notebook"):
        return None
    import conv_book
    staging = cc.STAGING / job["id"]
    overview_text, parts, facts = notebook_parts(job)
    waiting = any(n["status"] in ("ready", "again") for n in job["notes"])
    filed = [Path(n["filed"]).parent for n in job["notes"] if n.get("filed")]
    if not parts or not waiting and not filed:
        return None
    out = staging if waiting else filed[0] / "_export"
    key = hashlib.sha256(json.dumps([conv_book.VERSION, str(out), overview_text, parts]).encode()).hexdigest()
    old = job.get("book") or {}
    if old.get("key") == key and Path(old["file"]).is_file():
        return old["file"]
    log("  one PDF of all notes")
    name = conv_write.note_title(job["title"])
    with tempfile.TemporaryDirectory(prefix="aglow-book-") as tmp:
        r = conv_book.make(name, parts, Path(tmp), (staging / "files", cc.ATTACH), overview_text, facts)
        if not (r["ok"] and r["pdf"]):
            job["warnings"] = [w for w in job["warnings"] if not w.startswith("one PDF:")] + [f"one PDF: {w}" for w in r["warnings"][:3]]
            return None
        out.mkdir(parents=True, exist_ok=True)
        dest = out / f"{name}.pdf"
        shutil.copyfile(r["pdf"], out / f".{name}.pdf.tmp")
        (out / f".{name}.pdf.tmp").replace(dest)
        for f in Path(tmp).iterdir():                  # the .tex and its pictures, so that it can be built again
            if f.is_dir():
                shutil.rmtree(out / f.name, ignore_errors=True)
                shutil.copytree(f, out / f.name)
            elif f.suffix == ".tex":
                shutil.copyfile(f, out / f.name)
    job["book"] = {"key": key, "file": str(dest)}
    return str(dest)


def refresh_books(log=None):
    """The one PDF of every notebook that waits, if a draft changed since."""
    made, log = [], log or say
    for j in jobs():
        if j["status"] == "ready" and j.get("notebook"):
            before = (j.get("book") or {}).get("key")
            try:
                one_pdf(j, log)
            except (OSError, cc.Refused) as e:
                log(f"  ! one PDF: {e}")
            if (j.get("book") or {}).get("key") != before:
                save(j)
                made.append(j["book"]["file"])
    return made


def merge_frontmatter(md, meta):
    """Add our keys to the frontmatter of an existing note without touching its other lines."""
    extra = frontmatter({k: v for k, v in meta.items() if k in STAGING_KEYS})[4:-4]
    return f"---\n{extra}" + md[4:] if md.startswith("---\n") else f"---\n{extra}---\n{md}"


def export_draft(path, out, entry):
    try:
        import conv_export
        r = conv_export.export(path, out / "pdf", assets=(out / "files", cc.ATTACH))
        entry["warnings"] += [f"PDF: {w}" for w in r["warnings"][:5]]
        return Path(r["pdf"]).name if r["ok"] and r["pdf"] else None
    except Exception as e:  # the note matters more than its PDF
        entry["warnings"].append(f"PDF: {e}")
        return None


class Waiting(Exception):
    """Not a failure: the rest continues another night."""


def say(text):
    print(text, flush=True)  # also visible at once when the output goes to a file


PART = {"read": (0, 15), "write": (15, 50), "check": (50, 90), "stage": (90, 99)}       # how much of the time a stage takes, about


def tell(job, what=""):
    """Where the converter is, for the dashboard and the phone."""
    a, b = PART.get(job.get("stage"), (0, 0))
    m = re.search(r"(\d+) of (\d+)", what)
    old = cc.read_json(cc.STATE / "progress.json", {}) or {}
    percent = round(a + (b - a) * (int(m[1]) - 1) / max(1, int(m[2]))) if m else a
    if old.get("job") == job["id"] and old.get("pid") == os.getpid():
        percent = max(percent, old.get("percent", 0))
    cc.write_json(cc.STATE / "progress.json", {"job": job["id"], "title": job["title"], "stage": job.get("stage"), "percent": percent,
                                               "what": readable(what)[:120] if what else {"read": "reading"}.get(job.get("stage"), "working"),
                                               "pid": os.getpid(), "when": datetime.now().isoformat(timespec="seconds")})


def progress():
    """The running conversion {"title", "percent", "what", ...}, or None."""
    p = cc.read_json(cc.STATE / "progress.json")
    return p if p and alive(p.get("pid")) else None


def notify(done):
    """A desktop notification when drafts are ready (a run that made nothing stays quiet)."""
    ready = [j for j in done if j["status"] == "ready"]
    if ready and shutil.which("notify-send"):
        n = sum(x["status"] == "ready" for j in ready for x in j["notes"])
        subprocess.run(["notify-send", "-a", "Aglow", f"{n} draft{'s' * (n != 1)} ready", ", ".join(j["title"] for j in ready)[:120] + "\nLook at them: aglow, then -"],
                       timeout=10, check=False)


def run_job(jid, log=say, **opts):
    """Run the stages that are still open. Returns the job; errors are stored in it, not raised."""
    job, d = load(jid), job_dir(jid)
    def inside(s):
        tell(job, s)
        log(f"  {s}")
    opts["log"] = inside
    job.update(status="running", error=None, pid=os.getpid())
    save(job)
    log(f"{job['title']}  [{jid}]")
    for name in STAGES:
        if name in job["done"]:
            continue
        job["stage"] = name
        save(job)
        tell(job)
        t0 = time.time()
        try:
            globals()[f"stage_{name}"](job, d, opts)
        except Waiting as e:
            job.update(status="waiting", error=str(e))
            break
        except Exception as e:
            job.update(status="failed", error=f"{name}: {e}"[:500], tries=job["tries"] + 1)
            break
        job["done"].append(name)
        log(f"  {name} done in {time.time() - t0:.0f}s")
        save(job)
    else:
        job.update(status="ready", stage=None, tries=0)
        job.pop("redo", None)
        replace_older(job)
    job["pid"] = None
    save(job)
    (cc.STATE / "progress.json").unlink(missing_ok=True)
    if job["error"]:
        log(f"  {job['status']}: {job['error']}")
    return job


def rechecks():
    """[(job, note entry)] of the drafts with facts that never got a web check (the night's budget was used up)."""
    filed = [(j, n) for j in jobs() if j["status"] == "filed" for n in j["notes"]
             if n["status"] in ("approved", "in book") and n.get("open") and not n.get("merge")]
    return [(j, n) for j, n in staged() + filed if n.get("open")]


def recheck(log=say, stop=lambda: False, steps=False):
    """Look up the open facts of drafts and filed notes. Your edits stay: marks are only inserted, and a fact whose
    sentence you changed gets none. The local Qwen has no limit; Claude (if you want him, see fact_checker) has one per night.
    steps: also work out the steps of your own solutions, which takes minutes each. Returns the jobs that changed."""
    who = cc.OPTIONS["fact_checker"]
    changed = {}
    for with_qwen in [True] * (who != "claude") + [False] * (who != "qwen"):
        changed.update({j["id"]: j for j in recheck_with(with_qwen, log, stop, steps)})
    return list(changed.values())


def recheck_with(with_qwen, log, stop, steps):
    import conv_check
    broken = []                                      # no login, limit reached: use the answers that came, then stop

    def look_up(entry):
        if with_qwen:
            return with_the_local_model(entry)
        ask = [c for c in entry[1]["open"] if conv_check.sendable(c["claim"]) and c.get("kind", "general") == "general"]
        return (*entry, ask, *(conv_check.web_check(ask, cc.ask_claude) if ask else ({}, [])))

    def with_the_local_model(entry):
        import conv_facts
        job, n = entry
        whole = {c["id"]: c for c in (cc.read_json(job_dir(job["id"]) / f"check-{n['n']}" / "check.json", {}) or {}).get("claims", [])}
        ask = [{**whole.get(c["id"], {}), **c} for c in n["open"]]
        path = cc.STAGING / job["id"] / n["file"]
        md = conv_live.read(job, n) if n["status"] != "ready" else path.read_text(encoding="utf-8") if path.is_file() else None
        if md is None:
            return job, n, ask, {}, []
        log(f"  facts of “{n['title']}” ({len(ask)} open)")
        return job, n, ask, conv_facts.settle_open(ask, conv_layout.unlink(md)[0], steps=steps, stop=stop, log=lambda s: log(f"    {s}"),
                                                      folders=(cc.ATTACH, path.parent / "files", path.parent)), []

    def answers():
        """Several notes at a time while there is budget for all of them, else one by one (the first note first)."""
        todo = rechecks()
        if with_qwen:
            for entry in todo:
                if stop():
                    return
                if any(steps or c.get("kind") != "step" for c in entry[1]["open"]):
                    yield look_up(entry)
            return
        while todo and not broken and not stop() and (left := cc.budget_left("web_checks")) > 0:
            k = WEB_JOBS if sum(len(n["open"]) for _, n in todo[:WEB_JOBS]) <= left else 1
            with ThreadPoolExecutor(k) as pool:
                yield from pool.map(look_up, todo[:k])
            todo = todo[k:]

    changed = []
    for old_job, old, ask, found, warnings in answers():
        failed = [w for w in warnings if w.startswith("web check failed")]
        asked = {c["id"] for c in ask if c.get("asked")}         # what an answer came back for
        maths = {c["id"]: c.get("maths") for c in (cc.read_json(
            job_dir(old_job["id"]) / f"check-{old['n']}" / "check.json", {}) or {}).get("claims", [])}
        against = {"ok": "wrong", "disputed": "ok"}              # web and maths say the opposite: it stays open
        found = {i: f for i, f in found.items() if maths.get(i) != against[f["status"]]}
        job = load(old_job["id"])                    # you may have decided about it in the meantime
        n = next((x for x in job["notes"] if x["n"] == old["n"] and x["file"] == old["file"]
                  and x["status"] in ("ready", "approved", "in book")), None)
        path = cc.STAGING / job["id"] / old["file"]
        filed = bool(n) and n["status"] != "ready"
        if not n or (conv_live.read(job, n) is None if filed else job["status"] != "ready" or not path.is_file()):
            continue
        news = [{**{k: v for k, v in c.items() if k not in ("trail", "context")}, "method": "web", **found[c["id"]]} for c in ask if c["id"] in found]
        kinds = {c["id"]: {k: c[k] for k in ("kind", "topic") if c.get(k)} for c in ask}
        n["open"] = [{**c, **kinds.get(c["id"], {})} for c in n["open"]]
        text = conv_live.read(job, n) if filed else path.read_text(encoding="utf-8")
        plain, links = conv_layout.unlink(text)      # the facts know the text without links
        md, skipped = conv_check.mark(plain, news)
        md = conv_layout.put_links(md, links)
        n["warnings"] = [w for w in n["warnings"] if "web budget is used up" not in w]
        if skipped:
            n["warnings"].append("checked, but the sentence is not in the draft any more: " + ", ".join(
                readable(c["claim"]) for c in news if c["id"] in skipped))
        last = who_is_last(with_qwen)                # with qwen+claude, a general fact that Qwen left open waits for Claude
        n["open"] = [c for c in n["open"] if not (c["id"] in found or c["id"] in asked and (last or c.get("kind") != "general"))
                     and (with_qwen or c.get("kind") == "step" or conv_check.sendable(c["claim"]))]
        n["disputed"] += [c for c in news if c["status"] == "disputed"]
        if news:
            n["checked"] = recount(n["checked"], news)
            md = re.sub(r"(?m)^checked: .*$", lambda m: frontmatter({"checked": n["checked"]})[4:-5], md, count=1)
            if filed:                                # sync() makes its PDF again
                conv_live.write(job, n, md, job_dir(job["id"]))
                if n["status"] == "in book":
                    book_facts(job)
            else:
                path.write_text(md, encoding="utf-8")
                if n.get("pdf"):
                    n["pdf"] = export_draft(path, path.parent, n)
            changed.append(job)
        save(job)
        log(f"  {n['title']}: {len(asked)} open facts looked up, {len(news)} settled")
        if failed:
            log(f"  ! {n['title']}: {failed[0]}")
            broken.append(failed[0])
    return changed


def who_is_last(with_qwen):
    return cc.OPTIONS["fact_checker"] != "qwen+claude" or not with_qwen


def book_facts(job):
    """The line `checked:` of a notebook filed as one note, counted again over all its jobs."""
    counts = [0] * 3
    for j in jobs():
        for n in (job if j["id"] == job["id"] else j)["notes"] if j.get("filed_book") == job["filed_book"] else []:
            if m := re.search(r"(\d+) checked, (\d+) disputed, (\d+) not settled", n.get("checked") or ""):
                counts = [a + int(b) for a, b in zip(counts, m.groups())]
    path = conv_live.find(job["filed_book"])
    line = frontmatter({"checked": f"{counts[0]} facts checked, {counts[1]} disputed, {counts[2]} open"})[4:-5]
    old = path.read_text(encoding="utf-8")
    new = re.sub(r"(?m)^checked: .*$", lambda m: line, old, count=1)
    if new != old:
        path.write_text(new, encoding="utf-8")


def sync(log=None, now=False):
    """PDF, .tex and the copy in the public vault follow the filed notes (see conv_live.py)."""
    log = log or say

    def learn(job, name, old, new):
        for word in conv_learn.learn(name, old, new):
            log(f"  you corrected this more than once: “{word}” (tick it in {conv_learn.NAME} to make it a rule)")

    def seen(jid, live):
        save({**load(jid), "live": live})
    cc.STATE.mkdir(parents=True, exist_ok=True)
    with open(cc.STATE / "sync.lock", "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return []                                # the night shift or the dashboard is doing it right now
        return conv_live.sync(jobs(), lambda j: job_dir(j["id"]), seen, log, now=now, learn=learn,
                              publish=lambda j: publish_book(j["id"], (j.get("public_folder") or PUBLIC_BOOKS)))


def learn_from_draft(job, note, text):
    """What he changed in a draft before he approved it."""
    data = (cc.read_json(job_dir(job["id"]) / "notes.json", {}) or {}).get("notes") or []
    if 0 < note["n"] <= len(data) and not note.get("merge") and data[note["n"] - 1].get("body"):
        conv_learn.learn(note["title"], data[note["n"] - 1]["body"], text)


def keep_filed(job, path):
    """What a note looked like when it was filed: later his corrections can be seen."""
    to = job_dir(job["id"]) / "filed"
    to.mkdir(exist_ok=True)
    shutil.copyfile(path, to / Path(path).name)


def second_look(log=say, stop=lambda: False):
    """Read the final answers, given values and problem numbers of notebooks a second time from the photos, with the
    pages that are left tonight. A difference becomes a box in the draft. Returns the jobs that changed."""
    import conv_check
    import conv_second
    changed = []
    for jid in [j["id"] for j in jobs() if j["status"] == "ready" and j.get("notebook")]:
        job, d = load(jid), job_dir(jid)
        data = cc.read_json(d / "notes.json")["notes"]
        notes = []
        for n in job["notes"]:
            path = cc.STAGING / jid / n["file"]
            if n["status"] == "ready" and "twice" not in n and not n.get("overview") and data[n["n"] - 1].get("unit") and path.is_file():
                qs = conv_second.questions(split_frontmatter(conv_layout.unlink(path.read_text(encoding="utf-8"))[0])[1], n["disputed"])
                notes.append({"key": n["n"], "pages": data[n["n"] - 1]["pages"], "questions": qs})
        if not notes or stop() or not cc.budget_left("claude_pages"):
            continue
        log(f"  reading the answers of {len(notes)} notes a second time")
        found, errors = conv_second.look(notes, d)
        for e in errors:
            log(f"  ! second reading: {e[:200]}")
        job = load(jid)                              # you may have decided about a note in the meantime
        for ask in notes:
            n = next((x for x in job["notes"] if x["n"] == ask["key"] and x["status"] == "ready"), None)
            path = cc.STAGING / jid / n["file"] if n else None
            if ask["key"] not in found or not n or not path.is_file():
                continue
            rows = conv_second.compare(ask["questions"], found[ask["key"]]["readings"])
            same, other = [r for r in rows if r["state"] == "same"], [r for r in rows if r["state"] == "other"]
            text, links = conv_layout.unlink(path.read_text(encoding="utf-8"))
            old, k = text, max((int(x) for x in re.findall(r"\[\^c(\d+)\]", text)), default=0) + 900      # numbers that no fact has
            for r in rows:                           # a formula that is in a box already: the box says what the page says
                if r["why"] == "disputed" and r["state"] != "unread":
                    c = next(c for c in n["disputed"] if c["id"] == r["claim"])
                    more = "Read twice: your notebook says it like this." if r["state"] == "same" else f"A second reading of your photo gives ${r['second']}$."
                    text = conv_check.add_to_box(text, c, more)
                    c["note"] += " " + more
            boxed = {conv_second.letters(r["tex"]) for r in rows if r["why"] == "disputed"}
            news = [{"id": f"c{k + i}", "quote": r["tex"], "claim": f"${r['tex']}$", "type": "formula", "status": "disputed", "method": "second",
                     "source": "Second reading", "note": f"Your photo was read twice. The second time it was ${r['second']}$. Which one is on your page?"}
                    for i, r in enumerate(other) if r["why"] != "disputed" and conv_second.letters(r["tex"]) not in boxed]
            text, skipped = conv_check.mark(text, news)
            n["warnings"] += [f"read twice, with a difference: {c['quote']} / {c['note']}" for c in news if c["id"] in skipped]
            n["disputed"] += news
            number = int(re.search(r"\d+", data[n["n"] - 1]["unit"])[0])
            if (seen := found[ask["key"]]["numbers"]) and number not in seen:
                n["warnings"].append(f"the second reading found the problem number {', '.join(map(str, seen))} on its photos, not {number}")
            n["twice"] = f"{len(same)} of {len(rows)} read the same"
            log(f"  {n['title']}: {n['twice']}" + "".join(f"\n      {r['tex']}  /  {r['second']}" for r in other))
            if text != old:
                path.write_text(conv_layout.put_links(text, links), encoding="utf-8")
                if n.get("pdf"):
                    n["pdf"] = export_draft(path, path.parent, n)
        save(job)
        changed += [job] if found else []
    return changed


def recount(summary, news):
    """"14 claims: 5 checked, 0 disputed, 9 not settled" after some open claims were settled."""
    ok = sum(c["status"] == "ok" for c in news)
    add = {"checked": ok, "disputed": len(news) - ok, "not settled": -len(news)}
    return re.sub(r"(\d+) (checked|disputed|not settled)", lambda m: f"{int(m[1]) + add[m[2]]} {m[2]}", summary)


def alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except (OSError, TypeError):
        return False


def queue():
    """Jobs to run now: open ones, except those another process is running or that failed too often."""
    out = []
    for j in jobs():
        if j["status"] == "running" and j.get("pid") != os.getpid() and alive(j.get("pid")):
            continue
        if j["status"] in OPEN and j["tries"] < MAX_TRIES:
            out.append(j)
    return out


def run_all(log=say, stop=lambda: False, steps=False, **opts):
    """Intake, then every open job. `stop` is asked between jobs (the night shift's end time)."""
    _, warnings = intake()
    for w in warnings:
        log(f"  ! {w}")
    done = []
    for j in queue():
        if stop():
            break
        done.append(run_job(j["id"], log, **opts))
    if opts.get("web", True):
        for j in recheck(log, stop, steps):
            done = [x for x in done if x["id"] != j["id"]] + [j]
    for j in second_look(log, stop):
        done = [x for x in done if x["id"] != j["id"]] + [j]
    if opts.get("pdf", cc.OPTIONS["export_pdf"]):
        refresh_books(log)
        sync(log)
    return done


# ---------- your decision ----------

def find_note(text):
    """(job, note entry) from a staged note's title, its number in `status`, or job id."""
    waiting = staged()
    if text.isdigit() and 1 <= int(text) <= len(waiting):
        return waiting[int(text) - 1]
    exact = [(j, n) for j, n in waiting if n["title"].lower() == text.lower()]
    hits = exact or [(j, n) for j, n in waiting if text.lower() in n["title"].lower() or j["id"] == text]
    if len(hits) != 1:
        raise cc.Refused(f"{'no' if not hits else len(hits)} waiting notes match “{text}” (see `aglow convert status`)")
    return hits[0]


def staged():
    """[(job, note entry)] waiting for your decision; the other notes of a group stay while one is written again."""
    return [(j, n) for j in jobs() if j["status"] == "ready" or (j.get("redo") and j["status"] != "running")
            for n in j["notes"] if n["status"] == "ready"]


def note_path(job, note):
    return cc.STAGING / job["id"] / note["file"]


def target_folder(folder):
    """An allowed folder inside the vault (03_Knowledge or 04_Sources), created if new."""
    p = cc.guard(cc.VAULT / folder)
    if not any(p == r or r in p.parents for r in ((cc.VAULT / "03_Knowledge").resolve(), (cc.VAULT / "04_Sources").resolve())):
        raise cc.Refused(f"notes are filed under 03_Knowledge or 04_Sources, not {folder}")
    return p


def embeds(md):
    return {Path(m.group(2).strip()).name for m in conv_write.LINK.finditer(md) if m.group(1)}


def approve(text, to=None, public=None):
    """File a staged note as it is now (your edits count). Returns a one-line result."""
    job, note = find_note(text)
    path = note_path(job, note)
    fields, body = split_frontmatter(path.read_text(encoding="utf-8"))
    files = path.parent / "files"
    if public is not None:
        return approve_public(job, note, body, fields, files, public)
    if note["merge"]:
        dest = cc.guard(cc.VAULT / note["target"])
        old = dest.read_text(encoding="utf-8")
        if hashlib.sha256(old.encode()).hexdigest() != note["base_sha"]:
            raise cc.Refused(f"[[{dest.stem}]] changed since the proposal was made; use `reject` to get a new one")
        cc.write_json(job_dir(job["id"]) / f"backup-{note['n']}.json", {"path": str(dest), "text": old})
        new = strip_keys(path.read_text(encoding="utf-8"))
    else:
        folder = target_folder(to or fields.get("target") or note["target"])
        dest = folder / path.name
        if dest.exists():
            raise cc.Refused(f"{dest.relative_to(cc.VAULT)} already exists; rename the draft first")
        folder.mkdir(parents=True, exist_ok=True)
        new = strip_keys(path.read_text(encoding="utf-8"))
    cc.ATTACH.mkdir(parents=True, exist_ok=True)
    for name in sorted(embeds(new)):
        if (files / name).is_file():
            shutil.copy2(files / name, cc.ATTACH / name)
    tmp = dest.with_name(dest.name + ".tmp")
    tmp.write_text(new, encoding="utf-8")
    tmp.replace(dest)
    export_final(path, dest)
    learn_from_draft(job, note, new)
    keep_filed(job, dest)
    job.setdefault("live", {})[str(dest)] = {"sha": conv_live.sha(new)}      # its PDF is up to date
    path.unlink()
    note.update(status="approved", filed=str(dest))
    finish(job)
    return f"filed: {dest.relative_to(cc.VAULT)}"


def approve_all(text):
    """File all notes of one job that need no decision: nothing disputed, no format problem, no merge."""
    hits = {j["id"]: j for j, _ in staged() if text.lower() in (j["title"].lower(), j["id"])}
    if len(hits) != 1:
        raise cc.Refused(f"no single group is called “{text}”; see `aglow convert status`")
    job, lines = next(iter(hits.values())), []
    for n in [n for n in job["notes"] if n["status"] == "ready"]:
        why = "disputed facts" if n["disputed"] else "format problems" if n["problems"] else "a merge proposal" if n["merge"] else ""
        try:
            lines.append(f"left for you ({why}): {n['title']}" if why else approve(str([x["title"] for _, x in staged()].index(n["title"]) + 1)))
        except cc.Refused as e:
            lines.append(f"left for you: {n['title']}: {e}")
    return "\n".join(lines)


def approve_book(text, to=None):
    """File a whole notebook as one note, with its one PDF and .tex in _export/. Disputed facts stay marked in it.
    The single drafts are not filed; they are kept in the job folder (staging-rest/)."""
    import conv_book
    hits = {j["id"]: j for j, _ in staged() if text.lower() in (j["title"].lower(), j["id"])}
    if len(hits) != 1:
        raise cc.Refused(f"no single group is called “{text}”; see `aglow convert status`")
    job = next(iter(hits.values()))
    if not job.get("notebook"):
        raise cc.Refused(f"“{job['title']}” is not a notebook with several notes; use `approve`")
    if any(n["status"] == "again" for n in job["notes"]):
        raise cc.Refused("a note is being written again; wait until it is ready")
    if any(n["merge"] for n in job["notes"] if n["status"] == "ready"):
        raise cc.Refused("a draft adds to an existing note; decide on that one first")
    if job.get("joins"):
        return join_book(job)
    name = conv_write.note_title(job["title"])
    overview_text, parts, facts = notebook_parts(job)
    folder = target_folder(to or next(n["target"] for n in job["notes"] if n["status"] == "ready"))
    if not to and folder.name == name:                  # one file needs no folder of its own
        folder = target_folder(folder.parent.relative_to(cc.VAULT.resolve()))
    dest, out = folder / f"{name}.md", folder / "_export"
    if dest.exists() or name in vault_names() or (out / f"{name}.pdf").exists():
        raise cc.Refused(f"there is a “{name}” in the vault already; rename it first")
    if cc.OPTIONS["export_pdf"] and not one_pdf(job):
        raise cc.Refused("the one PDF could not be made: " + "; ".join(job["warnings"][-3:]))
    metas = [split_frontmatter(t)[0] for _, t in parts]
    values = lambda key: sorted({v.strip().strip('"') for m in metas for v in m.get(key, "").strip("[]").split(",") if v.strip()})
    md = frontmatter({"tags": values("tags") or ["converted"], "source": values("source"), "converted": date.today().isoformat(),
                      "reader": ", ".join(values("reader")), "checked": facts}) + conv_book.one_note(parts, overview_text)
    staging = cc.STAGING / job["id"]
    missing = [x for x in embeds(md) if not (staging / "files" / x).is_file() and not (cc.ATTACH / x).is_file()]
    if missing:
        raise cc.Refused(f"pictures are missing: {', '.join(sorted(missing)[:3])}")
    folder.mkdir(parents=True, exist_ok=True)
    cc.ATTACH.mkdir(parents=True, exist_ok=True)
    for x in sorted(embeds(md)):
        if (staging / "files" / x).is_file():
            shutil.copy2(staging / "files" / x, cc.ATTACH / x)
    tmp = dest.with_name(dest.name + ".tmp")
    tmp.write_text(md, encoding="utf-8")
    tmp.replace(dest)
    if (job.get("book") or {}).get("file"):
        out.mkdir(exist_ok=True)
        pdf = Path(job["book"]["file"])
        for f in [pdf, pdf.with_suffix(".tex")] + [d for d in pdf.parent.glob("*_files") if d.is_dir()]:
            if f.is_dir():
                shutil.copytree(f, out / f.name, dirs_exist_ok=True)
            elif f.is_file():
                shutil.copy2(f, out / f.name)
        job["book"]["file"] = str(out / pdf.name)
    texts = dict(parts)
    for n in job["notes"]:
        if n["status"] == "ready":
            n["status"] = "in book"
            if n["title"] in texts:
                learn_from_draft(job, n, texts[n["title"]])
    job["filed_book"] = str(dest)
    keep_filed(job, dest)
    job.setdefault("live", {})[str(dest)] = {"sha": conv_live.sha(md)}
    finish(job)
    return f"filed: {dest.relative_to(cc.VAULT.resolve())} (one note of {len(parts)}, with PDF and .tex in _export/)"


def join_book(job):
    """New pages of a notebook that is filed already: they become new chapters. No old line is changed."""
    path = conv_live.find(load(job["joins"])["filed_book"])
    if not path:
        raise cc.Refused("the note of this notebook is not in the vault any more")
    old, staging = path.read_text(encoding="utf-8"), cc.STAGING / job["id"]
    overview_text, parts, _ = notebook_parts(job)
    theirs = conv_book_parts(old)
    where, _ = conv_layout.places(theirs + parts)   # "Idea 5" of a new page leads to the old chapter that has it
    link = {name: f"#{title}" if not spot else spot for name, (title, spot) in where.items()}
    bodies = [(t, conv_layout.put_links(conv_layout.unlink(split_frontmatter(x)[1])[0], link)) for t, x in parts]
    known = set(conv_layout.places(theirs)[0])
    lines = {}
    for t, x in parts:
        used = sorted({f"{k.capitalize()} {int(i)}" for k, i in re.findall(r"\b(fact|idea|method)\s*#?(\d{1,3})\b", x, re.I)}, key=lambda y: (y.split()[0], int(y.split()[1])))
        says = conv_layout.short_texts(split_frontmatter(x)[1])
        new = [(f"{y.split()[0]}s", f"- [[{link[y]}|{y}]]" + (f" – {says[y]}" if says.get(y) else "")) for y in conv_layout.places([(t, x)])[0] if y not in known]
        lines[t] = (f"| [[#{t}\\|{t}]] | {', '.join(used) or '–'} |", new)
    md, names = conv_live.add_chapters(old, bodies, lines)
    missing = [x for x in embeds(md) if not (staging / "files" / x).is_file() and not (cc.ATTACH / x).is_file()]
    if missing or not conv_write.keeps_old(old, md):
        raise cc.Refused(f"pictures are missing: {', '.join(missing[:3])}" if missing else "an old line would change")
    for x in sorted(embeds(md)):
        if (staging / "files" / x).is_file():
            shutil.copy2(staging / "files" / x, cc.ATTACH / x)
    conv_live.put(path, md, job_dir(job["id"]))
    for n in job["notes"]:
        if n["status"] == "ready":
            n["status"] = "in book"
            n["title"] = names.get(n["title"], (n["title"],))[0]
    job["filed_book"] = str(path)
    save(job)
    book_facts(job)
    finish(job)
    sync(lambda s: None, now=True)
    return f"{len(parts)} new chapter(s) in {path.name}: {', '.join(n for n, _ in names.values())}"


def conv_book_parts(md):
    import conv_book
    return conv_book.chapters(md)[1]


def strip_keys(md):
    """The note without the keys that only matter while it is staged."""
    m = re.match(r"\A---\n(.*?\n)---\n", md, re.S)
    if not m:
        return md
    keep = [l for l in m.group(1).splitlines(True) if l.split(":")[0] not in STAGING_KEYS]
    return ("---\n" + "".join(keep) + "---\n" if keep else "") + md[m.end():]


def export_final(staged_md, dest):
    """Move the PDF and .tex next to the filed note, into _export/."""
    src = staged_md.parent / "pdf"
    out = dest.parent / "_export"
    for f in src.glob("*") if src.is_dir() else []:
        if f.stem == staged_md.stem or f.name == f"{staged_md.stem}_files":
            out.mkdir(exist_ok=True)
            to = out / f.name
            if to.is_dir():
                shutil.rmtree(to)
            shutil.move(str(f), str(to))


def approve_public(job, note, body, fields, files, folder):
    """Copy a note to the public vault: no originals, no personal data, its checker must pass.
    Nothing is committed or pushed here."""
    pv = cc.PUBLIC_VAULT.resolve()
    dest_dir = cc.guard(pv / folder)  # resolved, so "04 Lessons/../private" is judged by where it really ends
    inside = dest_dir.relative_to(pv).parts if pv in dest_dir.parents else ()
    if not inside or not re.match(r"\d\d ", inside[0]) or not dest_dir.is_dir():
        raise cc.Refused("choose an existing numbered folder of the public vault, e.g. --public \"04 Lessons\"")
    n = len(re.findall(r"(?m)^(?:> ?)+\[!warning\] Disputed", body))
    if n:
        raise cc.Refused(f"{n} disputed fact(s) are still in the note: correct them and delete the callouts first")
    dest = dest_dir / note["file"].replace(" (merge proposal)", "")
    if dest.exists():
        raise cc.Refused(f"{dest.name} already exists in the public vault")
    body = re.sub(re.escape(ORIGINAL_PAGES) + r"\n(?:>.*\n?)*", "", body).rstrip("\n") + "\n"
    known = {p.stem for d in sorted(pv.iterdir()) if re.match(r"\d\d ", d.name) for p in d.rglob("*.md")}
    pictures = sorted(n for n in embeds(body) if (files / n).is_file())
    body = conv_write.clean_links(body, known, set(pictures))
    text = f"---\ntags: {fields.get('tags', '[physics]')}\n---\n{body}"
    hits = cc.personal_hits(text)
    if hits:
        raise cc.Refused("personal data must not go to the public vault: " + ", ".join(sorted(set(hits))[:5]))
    written = []
    try:
        for name in pictures:
            to = pv / "attachments" / name
            if to.exists():
                raise cc.Refused(f"attachments/{name} already exists in the public vault")
            written.append(to)
            subprocess.run(["magick", str(files / name), "-strip", str(to)], check=True, capture_output=True, timeout=60)
        written.append(dest)
        dest.write_text(text, encoding="utf-8")
        problems = vault_check(pv, dest.name)
        if problems:
            raise cc.Refused("the vault's checker found: " + "; ".join(problems[:5]))
    except BaseException:
        for p in written:
            p.unlink(missing_ok=True)
        raise
    note["public"] = str(dest)
    save(job)
    return (f"copied to the public vault: {dest.relative_to(pv)} (not committed). "
            "The draft still waits: approve it for your own vault, or drop it.")


def three_way(mine, base, theirs):
    """Both changes of a text together (bytes), or None when they touch the same lines."""
    with tempfile.TemporaryDirectory(prefix="aglow-merge-") as tmp:
        for name, b in (("mine", mine), ("base", base), ("theirs", theirs)):
            (Path(tmp) / name).write_bytes(b)
        r = subprocess.run(["git", "merge-file", "-p", "-q", "mine", "base", "theirs"], cwd=tmp, capture_output=True, timeout=30)
    return r.stdout if r.returncode == 0 else None


def publish_book(text, folder):
    """Copy a notebook that is filed as one note to the public vault exactly as it is: note, pictures, PDF, .tex.
    Refused: personal data, photos with GPS data, errors of that vault's checker. Run it again after corrections: it
    renews its own copy; what he edited in the copy stays (both changes are merged). No commit, no push."""
    hits = [j for j in jobs() if j.get("filed_book") and not j.get("joins") and text.lower() in (j["title"].lower(), j["id"])]
    if len(hits) != 1:
        raise cc.Refused(f"no notebook filed as one note is called “{text}” (first: aglow convert approve-book)")
    job, pv = hits[0], cc.PUBLIC_VAULT.resolve()
    src, dest_dir = conv_live.find(job["filed_book"]), cc.guard(pv / folder)
    if not src:
        raise cc.Refused(f"the note {Path(job['filed_book']).name} is not in the vault any more")
    inside = dest_dir.relative_to(pv).parts if pv in dest_dir.parents else ()
    if not inside or not re.match(r"\d\d ", inside[0]) or not dest_dir.is_dir():
        raise cc.Refused("choose an existing numbered folder of the public vault, e.g. \"04 Lessons/Solved problems\"")
    md = src.read_text(encoding="utf-8")
    dates = lambda m: re.sub(r"\d", "", m[0])          # photo_10_2026-12-25_23-26-43.jpg is not a phone number
    if found := cc.personal_hits(re.sub(r"[\w-]+\.(?:jpe?g|png|webp|gif|svg|heic)\b", dates, md, flags=re.I)):
        raise cc.Refused("personal data must not go to the public vault: " + ", ".join(sorted(set(found))[:5]))
    new = {dest_dir / src.name: src}
    new.update({pv / "attachments" / x: cc.ATTACH / x for x in sorted(embeds(md)) if (cc.ATTACH / x).is_file()})
    if (pdf := src.parent / "_export" / f"{src.stem}.pdf").is_file():
        new.update({dest_dir / "_export" / f.name: f for f in (pdf, pdf.with_suffix(".tex")) if f.is_file()})
        for f in (f for d in pdf.parent.glob(f"{cc.slug(pdf.stem)}*_files") for f in d.iterdir()):
            new[dest_dir / "_export" / f.parent.name / f.name] = f
    new = {to: f.read_bytes() for to, f in new.items()}
    if gps := [to.name for to, b in new.items() if to.suffix in PICTURES and b"GPS" in b[:65536]]:
        raise cc.Refused(f"photos with a GPS place in them: {', '.join(gps[:3])}")
    sha = lambda b: hashlib.sha256(b).hexdigest()
    mine = job.get("public") or {}
    old = {p: p.read_bytes() for p in new if p.exists()}
    copy, base = dest_dir / src.name, job_dir(job["id"]) / "public-base.md"      # base: the note as it was copied last time
    if not base.is_file() and mine.get(str(copy)) == sha(new[copy]):
        base.write_bytes(new[copy])
    edited = copy in old and old[copy] not in (new[copy], base.read_bytes() if base.is_file() else b"")
    fresh = new[copy]
    if edited and base.is_file():                    # he changed the copy, too: both changes are kept
        merged = three_way(old[copy], base.read_bytes(), new[copy])
        if merged is None:
            raise cc.Refused(f"{copy.relative_to(pv)} was edited there in the same place as your note: make the two alike by hand")
        new[copy] = merged
    for p, b in old.items():
        if p == copy and edited and base.is_file():
            continue
        if sha(b) not in (mine.get(str(p)), sha(new[p])):
            raise cc.Refused(f"{p.relative_to(pv)} is already in the public vault and is not my copy, or was edited there")
    try:
        for p, b in new.items():
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(b)
        if problems := vault_check(pv, src.name):
            raise cc.Refused("the vault's checker found: " + "; ".join(problems[:5]))
    except BaseException:
        for p in new:
            p.write_bytes(old[p]) if p in old else p.unlink(missing_ok=True)
        raise
    base.write_bytes(fresh)
    job["public"], job["public_folder"] = {**mine, **{str(p): sha(b) for p, b in new.items()}}, folder
    save(job)
    return f"copied to the public vault: {(dest_dir / src.name).relative_to(pv)}, {len(new)} files (not committed)"


def vault_check(pv, name):
    """Errors of the vault's own checker that are about this note (other lines are never shown)."""
    script = pv / ".github" / "scripts" / "check_vault.py"
    if not script.exists():
        return []
    r = subprocess.run([sys.executable, str(script)], cwd=pv, capture_output=True, text=True, timeout=120)
    lines = (r.stdout + r.stderr).splitlines()
    cut = next((i for i, l in enumerate(lines) if re.match(r"\W*\d* ?warnings?\b", l, re.I)), len(lines))
    return [l.strip() for l in lines[:cut] if name in l]


def reject(text, reason=""):
    """Write a note again; the next version follows the reason. The old draft stays in the job folder.
    In a group only this note is written again; a single note may also be split differently."""
    job, note = find_note(text)
    conv_learn.sent_back(note["title"], reason)
    if len(job["notes"]) > 1:
        if note["n"] > len(cc.read_json(job_dir(job["id"]) / "notes.json")["notes"]):
            raise cc.Refused("the overview is a list made by code; edit it by hand or drop it")
        note["status"] = "again"
        job.setdefault("redo", {})[str(note["n"])] = reason
    else:
        job["feedback"] = f"{note['title']}: {reason}" if reason else job.get("feedback", "")
    job.update(status="queued", done=[s for s in job["done"] if s == "read"], tries=0)
    save(job)
    return f"“{note['title']}” will be written again" + (f" ({reason})" if reason else "")


def drop(text):
    job, note = find_note(text)
    path = note_path(job, note)
    keep = job_dir(job["id"]) / "dropped"
    keep.mkdir(exist_ok=True)
    if path.exists():
        shutil.move(str(path), str(keep / path.name))
    note["status"] = "dropped"
    finish(job)
    return f"dropped “{note['title']}” (kept in the job folder, originals untouched)"


def file_originals(job):
    """Move the drop-folder entry to originals/<job>/ as a whole (also files that were not converted).
    If it changed since, or came from somewhere else, file our copies and leave yours where they are."""
    dest = cc.ORIGINALS / job["id"]
    if dest.exists():
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    entry = cc.DROP / job["dropped"] if job.get("dropped") else None
    if entry and entry.exists() and sorted(map(file_sha, source_files(entry))) == job["shas"]:
        if entry.is_dir():
            shutil.move(str(entry), str(dest))
        else:
            dest.mkdir()
            assets = entry.with_name(entry.stem + "_files")
            for f in (entry, assets) if entry.suffix.lower() in (".html", ".htm") else (entry,):
                if f.exists():
                    shutil.move(str(f), str(dest / f.name))
    else:
        shutil.copytree(job_dir(job["id"]) / "src", dest, symlinks=True)


def finish(job):
    """When every note is decided: file the originals and clear the staging folder."""
    if any(n["status"] in ("ready", "again") for n in job["notes"]):
        save(job)
        return
    approved = bool(job.get("filed_book")) or any(n["status"] == "approved" for n in job["notes"])
    if approved:
        file_originals(job)
        if cc.OPTIONS["export_pdf"] and not job.get("filed_book"):
            try:
                one_pdf(job)
            except (OSError, cc.Refused) as e:
                job["warnings"].append(f"one PDF: {e}")
    left = cc.STAGING / job["id"]
    if left.exists():
        old = job_dir(job["id"]) / "staging-rest"
        shutil.rmtree(old, ignore_errors=True)
        shutil.move(str(left), str(old))
    job["status"] = "filed" if approved else "dropped"
    save(job)


# ---------- reports ----------

def readable(tex):
    """LaTeX -> plain text, for the terminal."""
    tex = re.sub(r"\s*\(topic: [^()]*(?:\([^()]*\)[^()]*)*\)", "", str(tex))     # context that the checker adds for itself
    import conv_check
    return conv_check.plain(tex)


def preview(md):
    """A draft for the dashboard: no frontmatter, formulas as plain text, short footnote marks."""
    _, body = split_frontmatter(md)
    body = re.sub(r"(?m)^((?:> ?)*)\$\$\n(.*?)\n(?:> ?)*\$\$$", lambda m: f"{m[1]}**{readable(m[2].replace('> ', ' '))}**",
                  body, flags=re.S)
    body = re.sub(r"\$([^$\n]+)\$", lambda m: readable(m[1]), body)
    body = re.sub(r"(?m)^\[\^c(\d+)\]:", r"- \1:", body)
    return re.sub(r"\[\^c(\d+)\]", r"[\1]", body)


def short_source(source):
    """The site of a link; a book or a maths check stays as it is."""
    m = re.match(r"https?://([^/]+)", source or "")
    return m[1] if m else source or "no source"


def note_line(note):
    bits = [f"→ {note['target']}" + (" (adds to this note)" if note["merge"] else ""), note["checked"] or "NOT CHECKED"]
    if note["gaps"]:
        bits.append(f"{note['gaps']} gap question(s)")
    if note["added"]:
        bits.append(f"{note['added']} added by AI")
    if note["problems"]:
        bits.append(f"{len(note['problems'])} format problem(s)")
    return " · ".join(bits)


def facts_line():
    """Who checks facts, and what still waits."""
    who = cc.OPTIONS["fact_checker"]
    opened = [c for _, n in rechecks() for c in n["open"]]
    steps = sum(c.get("kind") == "step" for c in opened)
    return (f", {cc.budget_left('web_checks')} of {cc.OPTIONS['web_checks']} web checks left" if who != "qwen" else "") + (
        f" · {len(opened)} open facts wait for " + ("Claude" if who == "claude" else "Qwen (no limit)") + (f", {steps} of them steps for the night" if steps else "") if opened else "")


def status():
    import conv_readers
    lines = [f"Claude tonight: {cc.budget_left('claude_pages')} of {cc.OPTIONS['claude_pages']} pages"
             + facts_line(),
             f"Pages are read by: {conv_readers.active()}"]
    waiting = staged()
    lines.append(f"\nWaiting for your OK: {len(waiting)}")
    for i, (j, n) in enumerate(waiting, 1):
        lines.append(f"  {i}. {n['title']}  {note_line(n)}")
        lines += [f"     ⚠️ {readable(c['claim'])}: {readable(c.get('note', ''))}" for c in n["disputed"]]
    lines += [f"\nAll of “{j['title']}” in one PDF: {j['book']['file']}" for j in jobs() if j["status"] == "ready" and j.get("book")]
    if p := progress():
        lines.insert(0, f"Running: {p['percent']} % · {p['title']} · {p['what']}")
    busy = [j for j in jobs() if j["status"] in OPEN]
    fresh = fresh_entries()
    if busy or fresh:
        lines.append("\nTo do:")
        lines += [f"  {j['title']}: {j['status']}" + (f" ({j['stage']})" if j["status"] == "running" and j.get("stage") else "")
                  + (f": {j['error']}" if j.get("error") else "") for j in busy]
        lines += [f"  {x}: new in the drop folder" for x in fresh]
    return "\n".join(lines)


def report(done):
    """Markdown for the night report: disputes first."""
    lines = []
    for j in done:
        for n in j["notes"] if j["status"] == "ready" else []:
            lines.append(f"- **[[{n['title']}]]** {note_line(n)}")
            lines += [f"  - ⚠️ {c['claim']}: {c.get('note', '')} ({c.get('source') or 'no source'})" for c in n["disputed"]]
            lines += [f"  - {w}" for w in n["warnings"][:6]]
        if j["status"] != "ready":
            lines.append(f"- {j['title']}: **{j['status']}** ({j.get('error')})")
        lines += [f"  - {w}" for w in j["warnings"][:6]]
    if any(j["status"] == "ready" for j in done):
        lines += ["", "Review them in Obsidian (`00_Inbox/converted/`) or in the dashboard (view `-`)."]
    return "\n".join(lines)


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] and argv[0] in ("-h", "--help", "help"):
        print(__doc__)
        return 0
    if argv[:1] == ["bench"]:                       # has options of its own
        import conv_bench
        return conv_bench.main(argv[1:])
    p = argparse.ArgumentParser(prog="aglow convert", add_help=False)
    p.add_argument("words", nargs="*")
    p.add_argument("--to")
    p.add_argument("--public")
    p.add_argument("--hint")
    p.add_argument("--type", choices=conv_types.NAMES)
    p.add_argument("--no-web", action="store_true")
    p.add_argument("--no-pdf", action="store_true")
    p.add_argument("--no-limits", action="store_true")      # this run only
    a = p.parse_args(argv)
    opts = {"web": not a.no_web, "hint": a.hint, "type": a.type}
    if a.no_pdf:
        opts["pdf"] = False
    if a.no_limits:
        cc.OPTIONS.update(claude_pages=10**6, web_checks=10**6)
    cmd, rest = (a.words[0] if a.words else ""), " ".join(a.words[1:])
    try:
        if cmd == "status":
            print(status())
        elif cmd == "approve":
            print(approve(rest, a.to, a.public))
        elif cmd == "approve-all":
            print(approve_all(rest))
        elif cmd == "approve-book":
            print(approve_book(rest, a.to))
            if a.public:
                print(publish_book(rest, a.public))
        elif cmd == "make":
            import conv_output
            print(conv_output.make(a.words[1] if len(a.words) > 1 else "", " ".join(a.words[2:])))
        elif cmd == "sync":
            print("\n".join(f"renewed: {x}" for x in sync(now=True)) or "all filed notes are up to date")
        elif cmd == "publish-book":
            print(publish_book(rest, a.public or a.to or PUBLIC_BOOKS))
        elif cmd == "reject":
            name, _, reason = rest.partition(" -- ") if " -- " in rest else (a.words[1] if len(a.words) > 1 else "", "", " ".join(a.words[2:]))
            print(reject(name, reason))
        elif cmd == "drop":
            print(drop(rest))
        elif cmd == "facts":
            changed = recheck(steps=True)
            if changed:
                sync(now=True)
            print("\n" + status())
        elif cmd == "book":
            refresh_books()
            print("\n".join(j["book"]["file"] for j in jobs() if j["status"] == "ready" and j.get("book")) or "no notebook is waiting")
        elif cmd:
            missing = [w for w in a.words if not Path(w).expanduser().exists()]
            if missing:
                raise cc.Refused(f"not a command and not a file: {missing[0]}")
            job, fresh = new_job([Path(w).expanduser() for w in a.words], a.hint)
            if not fresh and job["status"] not in OPEN:
                print(f"already converted: {job['title']} is {job['status']}")
                return 0
            run_job(job["id"], **opts)
            if opts["web"]:
                recheck()
            second_look()
            refresh_books()
            notify([load(job["id"])])
            print("\n" + status())
        else:
            done = run_all(**opts)
            notify(done)
            print(("\n" + status()) if done else f"nothing new in {cc.DROP}\n\n" + status())
    except cc.Refused as e:
        print(f"refused: {e}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
