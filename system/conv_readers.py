#!/usr/bin/env python3
"""Note converter: who reads a photographed page? (typed scans are read by tesseract before this, see conv_read.py)

reader in [convert] of config.toml:
    auto     printed pages: the local model, twice; what it is not sure of goes to Claude. Handwriting: always Claude
    claude   Claude reads every page (15 per night)
    local    only the local model, nothing leaves the laptop
Without the local model's image file (mmproj-*.gguf beside the model, see qwen.vision_file) "auto" is the same as "claude".

Measured on 6 pages of his notebook (Dec 26): the local model gets 35 % of handwritten formulas right, and it can be wrong in the same
way twice (the potential energy Π became the tension T), so two equal readings prove nothing for handwriting.

A new reader = one function (images, folder) -> pages like conv_read.read_pages_claude, plus one line in READERS.
bench() measures a reader on pages whose text is known.
"""

import base64
import difflib
import random
import re
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import conv_common as cc  # noqa: E402
import conv_learn         # noqa: E402
import qwen               # noqa: E402

LONG_SIDE = 1600        # pixels of the picture for the local model
AGREE = 0.90            # two readings must be this much alike
HAND = """Look at this picture of a page. Is any of its text or formulas written by hand (pen, pencil, stylus, chalk)?
Answer with one word: HANDWRITTEN or PRINTED (typed, a book page, a slide, a screenshot)."""


# ---------- how sure is a reading ----------

def even(text):
    """A reading without what does not matter: spaces, ways to write a dollar sign, bold, headings, places of figures."""
    text = re.sub(r"\{\{\s*fig(?:-\d+)?\s*\}\}|\\[,;:! ]|\\(?:left|right|mathrm|text|displaystyle)\b", "", text or "")
    return re.sub(r"[\s$*#{}>]+", "", text.replace("\\dfrac", "\\frac").replace("\\tfrac", "\\frac")).lower()


def alike(a, b):
    a, b = even(a), even(b)
    return difflib.SequenceMatcher(None, a, b, autojunk=False).ratio() if a and b else 0.0


def formulas(text):
    found = re.findall(r"\$\$(.+?)\$\$|\$([^$\n]+)\$", text or "", re.S)
    return {e for a, b in found if len(e := even(a or b)) >= 3}


def doubts(page):
    """Reasons not to trust this reading, [] if it looks fine."""
    text, why = page.get("text") or "", []
    if len(even(text)) < 20:
        why.append("almost no text")
    if page.get("confidence") != "high":
        why.append("the reader is not sure")
    if text.count("[?]") or page.get("uncertain"):
        why.append("words it could not read")
    if text.replace("\\$", "").replace("$$", "").count("$") % 2:
        why.append("a formula without an end")
    if re.search(r"(.{12,60}?)\1{3,}", text, re.S):
        why.append("it repeats itself")
    return why


def pick(first, second):
    """(the page to use, reasons against it): two readings of one page by the same model must say the same."""
    why = doubts(first)
    if second is None:
        return first, why or ["read only once"]
    if (r := alike(first.get("text"), second.get("text"))) < AGREE:
        why.append(f"two readings differ ({100 * r:.0f} % alike)")
    elif formulas(first.get("text")) != formulas(second.get("text")):
        both = formulas(first["text"]) | formulas(second["text"])
        if len(formulas(first["text"]) ^ formulas(second["text"])) > max(1, len(both) // 10):
            why.append("two readings have different formulas")
    return first, why


# ---------- the local model ----------

def by_hand(path, see=None):
    """Is this page handwritten? In doubt yes: then Claude reads it."""
    try:
        text, _ = (see or qwen.see)(HAND, [small(path, 896)], max_tokens=12, temperature=0.0)
    except Exception:
        return True
    return "PRINTED" not in text.upper() or "HANDWRITTEN" in text.upper()


def small(path, side=LONG_SIDE):
    """The picture as base64 JPEG, upright by its camera data. A small one is enlarged: the model reads small writing badly."""
    r = subprocess.run(["magick", f"{path}[0]", "-auto-orient", "-filter", "Lanczos", "-resize", f"{side}x{side}", "-quality", "90", "jpg:-"],
                       capture_output=True, timeout=60, check=True)
    return base64.b64encode(r.stdout).decode()


def read_local(images, folder, see=None):
    """Every page alone, twice. The result has "why": reasons not to trust it."""
    import conv_read
    see = see or qwen.see
    out = []
    for im in images:
        name = Path(im["image"]).name
        prompt = conv_read.PROMPT.replace("Open each of these image files with the Read tool (they are in the current folder) and read nothing else:\n%s",
                                          f"The picture you see is the file {name}.") + "\n\n" + conv_learn.prompt()
        readings, error = [], None
        for heat in (0.1, 0.5):
            try:
                text, _ = see(prompt, [small(Path(folder) / name)], max_tokens=6000, temperature=heat)
                found = conv_read.parse_pages(text)
                page = found.get(name.lower()) or (next(iter(found.values())) if len(found) == 1 else None)
                if page:
                    readings.append(page)
            except Exception as e:                  # one page never stops the others
                error = f"{type(e).__name__}: {e}"
            if not readings or doubts(readings[0]):
                break                               # no second reading for a page that goes to Claude anyway
        if not readings:
            out.append({**im, "text": None, "error": error or "the local model gave no usable answer", "why": ["not read"]})
            continue
        page, why = pick(readings[0], readings[1] if len(readings) > 1 else None)
        out.append({**im, "error": None, "reader": "qwen", "why": why,
                    **{k: page.get(k) for k in ("text", "confidence", "uncertain", "figures", "turn")}})
    return out


def read_auto(images, folder, local=None, claude=None, hand=None):
    """Clear printed pages from the local model, handwriting and everything else from Claude. A page that Claude cannot read
    tonight (15 pages per night) waits for the next night: a doubtful reading is never used instead."""
    import conv_read
    printed = [im for im in images if not (hand or by_hand)(Path(folder) / Path(im["image"]).name)]
    mine = {p["image"]: p for p in (local or read_local)(printed, folder) if not p.get("why") and p.get("text") is not None}
    rest = [im for im in images if im["image"] not in mine]
    better = {p["image"]: p for p in (claude or conv_read.read_pages_claude)(rest, folder)} if rest else {}
    return [mine.get(im["image"]) or better.get(im["image"]) or {**im, "text": None, "error": "not read"} for im in images]


READERS = {"local": read_local, "auto": read_auto}


def choose(name=None):
    """The reader function for tonight."""
    import conv_read
    name = name or cc.OPTIONS.get("reader", "auto")
    return READERS[name] if name in READERS and qwen.vision_file() else conv_read.read_pages_claude


def active():
    name = cc.OPTIONS.get("reader", "auto")
    if name == "claude" or qwen.vision_file():
        return {"auto": "Claude (handwriting), local model (printed pages)", "local": "only the local model"}.get(name, "Claude")
    return "Claude (the local model has no image file yet)"


# ---------- how good is a reader ----------

def known_pages():
    """[(picture, its text)]: pages that Claude read. Not perfect, but his notebook was checked line by line after it."""
    out = []
    for f in sorted((cc.STATE / "pages").glob("*.json")):
        page = cc.read_json(f) or {}
        name = Path(page.get("image") or "-").name
        hits = sorted((cc.STATE / "jobs").glob(f"*/pages/{name}"))
        if page.get("reader") == "claude" and page.get("text") and hits:
            out.append((hits[0], page["text"]))
    return out


def score(text, truth):
    a, b = formulas(text), formulas(truth)
    return {"text": alike(text, truth), "formulas": len(a & b) / len(b) if b else None}


def bench(name="local", many=6, read=None, pages=None):
    if read is None and name != "claude" and not qwen.vision_file():
        return ("The local model cannot see pictures yet: its image file is missing.\n"
                f"Needed: {qwen.VISION_NAME} beside the model in {qwen.MODEL.parent}")
    pages = known_pages() if pages is None else pages
    random.Random(7).shuffle(pages)                 # the same pages every time
    read, rows, t0 = read or READERS.get(name, choose(name)), [], time.time()
    for picture, truth in pages[:many]:
        got = read([{"source": picture.name, "page": 1, "image": f"pages/{picture.name}"}], picture.parent)[0]
        rows.append({"page": picture.name, **score(got.get("text") or "", truth), "why": got.get("why") or []})
    if not rows:
        return "no page with a known text"
    mean = lambda k: sum(r[k] for r in rows if r[k] is not None) / max(1, sum(r[k] is not None for r in rows))
    lines = [f"{'Page':44} {'Text':>5} {'Formulas':>9}  Sent to Claude because"]
    lines += [f"{r['page'][:44]:44} {100 * r['text']:4.0f}% " + (f"{100 * r['formulas']:8.0f}%" if r["formulas"] is not None else f"{'–':>9}")
              + f"  {'; '.join(r['why']) or 'taken'}" for r in rows]
    taken = [r for r in rows if not r["why"]]
    lines.append(f"\n{name}: text {100 * mean('text'):.0f} %, formulas {100 * mean('formulas'):.0f} %, {(time.time() - t0) / len(rows):.0f} s per page, "
                 f"{len(taken)} of {len(rows)} pages taken without Claude"
                 + (f" (their text: {100 * sum(r['text'] for r in taken) / len(taken):.0f} %)" if taken else ""))
    return "\n".join(lines)
