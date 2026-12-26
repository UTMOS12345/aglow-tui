#!/usr/bin/env python3
"""Note converter: learns from his corrections, but only uses what he ticked.

The file is his: vault/99_System/Converter rules.md
    ## Rules              every line here is given to the page reader and to the writer
    ## Suggestions        found by code: words and symbols he corrected at least twice, and his reasons for sending a note back.
                          A ticked suggestion counts as a rule. A deleted one does not come back.

compare(old, new) finds small replacements; nothing leaves the laptop and no AI is involved.
"""

import difflib
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import conv_common as cc  # noqa: E402

NAME = "99_System/Converter rules.md"
START = """---
tags: [aglow, converter]
---
Rules for the note converter. Write your own lines under **Rules**, or tick a suggestion. Delete what you don't want.

## Rules


## Suggestions

"""
TOKEN = re.compile(r"\\[A-Za-z]+|[^\W\d_]+(?:['’ʻʼ-][^\W\d_]+)*|\d+(?:[.,]\d+)*|\S")
MOST = 25               # rules in a prompt
OFTEN = 2               # a correction made this often is suggested


def path():
    return cc.VAULT / NAME


def seen_file():
    return cc.STATE / "learned.json"


def bullets(text, head):
    m = re.search(rf"(?ms)^## {head}[ \t]*$(.*?)(?=^## |\Z)", text)
    return re.findall(r"(?m)^[-*] +(.+?)[ \t]*$", m[1]) if m else []


def rules():
    """What he wants, as short lines: his rules and the ticked suggestions."""
    try:
        text = path().read_text(encoding="utf-8")
    except OSError:
        return []
    ticked = [m[1] for b in bullets(text, "Suggestions") if (m := re.match(r"\[[xX]\] *(.+)", b))]
    own = [re.sub(r"^\[[ xX]\] *", "", b) for b in bullets(text, "Rules")]
    return [" ".join(re.sub(r"\s*%%.*?%%", "", r).split())[:200] for r in own + ticked][:MOST]


def prompt():
    lines = rules()
    return "HIS OWN RULES (written or confirmed by the student, they win over the style rules):\n" + "\n".join(f"- {r}" for r in lines) + "\n\n" if lines else ""


def clean(md):
    """Only his text: no frontmatter, marks, boxes of the checker, links and pictures."""
    import conv_layout
    md = re.sub(r"\A---\n.*?\n---\n", "", md, flags=re.S)
    md = conv_layout.unlink(md)[0]
    md = re.sub(r"(?m)^\[\^[^\]]+\]:.*$|\[\^[^\]]+\]|^!\[\[.*$", "", md)
    return re.sub(r"(?m)^> ?\[!(?:warning\] Disputed|quote\]- Original).*(?:\n>.*)*", "", md)


def compare(old, new):
    """[(before, after)]: small replacements of words or symbols, not of numbers and not of whole sentences."""
    a, b, out = clean(old).splitlines(), clean(new).splitlines(), []
    for op, i, j, k, l in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if op != "replace" or j - i != l - k:
            continue
        for x, y in zip(a[i:j], b[k:l]):
            p, q = TOKEN.findall(x), TOKEN.findall(y)
            s = difflib.SequenceMatcher(None, p, q, autojunk=False)
            if s.ratio() < 0.5:                     # a new sentence, not a correction
                continue
            for o, c, d, e, f in s.get_opcodes():
                if o == "replace" and d - c <= 4 and f - e <= 4:
                    before, after = " ".join(p[c:d]), " ".join(q[e:f])
                    if re.search(r"[^\W\d_]", before + after) and len(before + after) > 1:
                        out.append((before, after))
    return out


def suggest(line, key):
    """One new line under Suggestions. What was suggested once is never suggested again."""
    data = cc.read_json(seen_file(), {}) or {}
    told = data.setdefault("told", [])
    if key in told:
        return False
    told.append(key)
    cc.write_json(seen_file(), data)
    file = path()
    text = file.read_text(encoding="utf-8") if file.is_file() else START
    if not re.search(r"(?m)^## Suggestions[ \t]*$", text):
        text = text.rstrip("\n") + "\n\n## Suggestions\n\n"
    at = re.search(r"(?ms)^## Suggestions[ \t]*$.*?(?=^## |\Z)", text).end()
    text = text[:at].rstrip("\n") + ("\n\n" if text[:at].rstrip().endswith("## Suggestions") else "\n") + f"- [ ] {line}\n" + ("\n" if text[at:] else "") + text[at:]
    file.parent.mkdir(parents=True, exist_ok=True)
    tmp = file.with_name(file.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(file)
    return True


def learn(where, old, new):
    """Count his corrections in one note; the ones made often become suggestions. Returns the new suggestions."""
    data = cc.read_json(seen_file(), {}) or {}
    counts, made = data.setdefault("fixes", {}), []
    for before, after in compare(old, new):
        key = f"{before} -> {after}"
        c = counts.setdefault(key, {"n": 0, "in": []})
        c["n"] += 1
        c["in"] = list(dict.fromkeys(c["in"] + [where]))[-4:]
        made.append((key, before, after))
    if not made:
        return []
    cc.write_json(seen_file(), data)
    out = []
    for key, before, after in dict.fromkeys(made):
        c = counts[key]
        if c["n"] >= OFTEN and suggest(f"write “{after}”, not “{before}” %%{c['n']} times, {', '.join(c['in'])}%%", key):
            out.append(after)
    return out


def sent_back(title, reason):
    """His reason for sending a note back may be a rule for all notes."""
    reason = " ".join((reason or "").split())
    return bool(reason) and suggest(f"{reason[:180]} %%you asked for this in “{title}”%%", f"reason: {reason.lower()}")
