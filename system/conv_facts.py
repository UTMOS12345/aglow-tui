#!/usr/bin/env python3
"""Note converter: the facts that maths and books left open, settled by the local Qwen. No limit per night, no Claude.

First they are sorted, because most open facts are not facts for the web:
    general   true for everybody (a law, a definition, a constant)   -> looked up on Wikipedia
    step      true only in this problem (T_m = T_n)                  -> worked out again, with the drawing, without seeing his result
    given     a name, a choice, something read from the drawing      -> nothing to check, it does not wait any more

Qwen alone is not trusted (it once called 3 · 4 = 15 right). Code decides:
    general   the words that Qwen cites must stand on the page and contain the number or formula (conv_check.book_check)
    step      two results (three if the quick first opinion was "wrong") must all be his, compared by code (compare_formulas);
              a different result never disputes his step, it stays open
Only a few search words leave the laptop ("small-angle approximation"), never the fact itself or a part of the note.
"""

import hashlib
import json
import math
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import conv_check as ck   # noqa: E402
import conv_common as cc  # noqa: E402
import qwen               # noqa: E402
import search             # noqa: E402

WIKI = "https://en.wikipedia.org/w/api.php"
AGENT = "note-fact-checker/1.0"     # a general name: nothing about him goes out
PIECE = 1800                        # characters of an article that are read at once
GAP = 3.0                           # seconds between two requests: Wikipedia is free, and it says so when somebody is too fast
WAIT = 180                          # the longest pause that we take when it asks for one; after that the fact waits for the next time

SORT = """Sort statements from a student's note. {rule}

Kinds:
- "general": true for everybody, whatever the problem is: a law, a definition, a property, a constant, an approximation, a formula for a standard situation. An encyclopedia or a textbook could state it.
- "step": holds only in this one problem and follows from its data by calculation or geometry: a balance of its forces or torques, a length, an angle, an intermediate or final result.
- "given": nothing to check: a name for something ("the angle ABC is called alpha"), an assumption, a choice, data of the problem, or something that can only be seen in its drawing.

{claims}

Answer with only a JSON list, one entry per statement:
[{{"id": "c1", "kind": "general|step|given", "topic": "..."}}]
- topic: only for "general": the title of the encyclopedia article that would state it, 1 to 5 English words, no formula, no numbers ("Small-angle approximation", "Hooke's law"). Else ""."""

DERIVE = """Work out one quantity of a student's problem yourself.

{rule}

The student's note up to the place in question. His lines may contain mistakes, so check what you use:
{before}

Work out: {asks}
{form}
Use only what the note states, and basic physics and maths. If something is missing (for example it is only visible in a drawing that you don't have), the result is NOT ENOUGH.
Think it through, then end with exactly one line:
RESULT: the result, or NOT ENOUGH"""


# ---------- Wikipedia ----------

_lock, _last = threading.Lock(), [0.0]


def fetch(params):
    """One request to Wikipedia, slowly, remembered on disk."""
    query = urllib.parse.urlencode({**params, "format": "json", "formatversion": 2})
    kept = cc.STATE / "wiki" / f"{hashlib.sha256(query.encode()).hexdigest()[:20]}.json"
    if (old := cc.read_json(kept)) is not None:
        return old
    with _lock:
        for again in (True, False):
            time.sleep(max(0.0, _last[0] + GAP - time.time()))
            _last[0] = time.time()
            try:
                with urllib.request.urlopen(urllib.request.Request(f"{WIKI}?{query}", headers={"User-Agent": AGENT}), timeout=20) as r:
                    data = json.loads(r.read(8_000_000))
                break
            except urllib.error.HTTPError as e:
                pause = str(e.headers.get("Retry-After") or "60")
                if not again or e.code not in (429, 503) or not pause.isdigit() or int(pause) > WAIT:
                    raise
                _last[0] = time.time() + int(pause)
    if data.get("error"):                           # never remembered: "too fast" is not an answer
        raise OSError(f"Wikipedia: {str((data['error'] or {}).get('info') or data['error'])[:120]}")
    kept.parent.mkdir(parents=True, exist_ok=True)
    cc.write_json(kept, data)
    return data


SHOWN = {r"\approx": "≈", r"\leq": "≤", r"\geq": "≥", r"\propto": "∝", r"\ll": "≪", r"\gg": "≫", r"\infty": "∞", r"\sum": "∑", r"\int": "∫", r"\to": "→", r"\pm": "±"}
SIGNS = {**{sign: name + " " for name, sign in SHOWN.items()}, "−": "-", "×": r"\times ", "⋅": r"\cdot ", "·": r"\cdot ", "≃": r"\approx ", "′": "'", "%": r"\%", "\u2061": "", "\u2062": "", "\u2063": ""}
ROW = "\ue000"


def tex_of(node):
    """MathML, as Wikipedia writes it, -> LaTeX. A node is (tag, attributes, children); a child is a node or a text."""
    tag, attrs, kids = node
    if tag in ("mi", "mn", "mo", "mtext", "ms"):
        text = "".join(k for k in kids if isinstance(k, str)).strip()
        if tag == "mn" or not text:
            return text
        if text in ck.LETTERS:
            return f"\\{ck.LETTERS[text]} "
        if tag == "mo" or len(text) == 1:
            return SIGNS.get(text, text)
        return f"\\{text} " if tag == "mi" and text in ck.FUNCS else rf"\mathrm{{{text}}}"
    if tag == "mspace":
        return r"\quad "
    parts = [tex_of(k) for k in kids if not isinstance(k, str)]
    x = parts + [""] * 3
    if tag == "mfrac":
        return rf"\frac{{{x[0]}}}{{{x[1]}}}"
    if tag == "msup":
        return f"{x[0]}^{{{x[1]}}}"
    if tag == "msub":
        return f"{x[0]}_{{{x[1]}}}"
    if tag == "msubsup":
        return f"{x[0]}_{{{x[1]}}}^{{{x[2]}}}"
    if tag == "msqrt":
        return rf"\sqrt{{{''.join(parts)}}}"
    if tag == "mroot":
        return rf"\sqrt[{x[1]}]{{{x[0]}}}"
    if tag == "mover":
        return {"→": r"\vec{%s}", "^": r"\hat{%s}", "¯": r"\bar{%s}", "˙": r"\dot{%s}", "~": r"\tilde{%s}"}.get(SHOWN.get(x[1].strip(), x[1].strip()), "%s") % x[0]
    if tag in ("munder", "munderover"):
        return f"{x[0]}_{{{x[1]}}}" + (f"^{{{x[2]}}}" if tag == "munderover" else "")
    if tag == "mtable":
        return ROW.join(parts)
    if tag in ("annotation", "annotation-xml"):
        return ""
    return "".join(parts)


class Article(HTMLParser):
    """The text of an article: formulas as LaTeX between $ signs, headings, no tables of links, notes or pictures."""
    SKIP = ("reference", "mw-editsection", "navbox", "reflist", "infobox", "sidebar", "hatnote", "noprint", "metadata", "toc", "mw-empty-elt")
    VOID = {"br", "img", "hr", "input", "link", "meta", "wbr", "area", "base", "col", "embed", "source", "track"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts, self.stack, self.off, self.maths = [], [], 0, []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if self.maths or tag == "math" and not self.off:
            node = (tag, a, [])
            if self.maths:
                self.maths[-1][2].append(node)
            self.maths.append(node)
            return
        if tag in self.VOID:
            self.parts.append("\n" if tag == "br" and not self.off else "")
            return
        hide = tag in ("style", "script", "math", "figure", "figcaption") or any(s in (a.get("class") or "").split() for s in self.SKIP)
        self.stack.append((tag, hide))
        self.off += hide
        if not self.off:
            self.parts.append({"sup": "^", "sub": "_", "h2": "\n\n## ", "h3": "\n\n## ", "h4": "\n\n## ", "p": "\n", "li": "\n- ", "dd": "\n", "tr": "\n",
                               "td": " | ", "th": " | ", "div": "\n"}.get(tag, ""))

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if self.maths:
            self.maths.pop()

    def handle_endtag(self, tag):
        if self.maths:
            if tag not in [n[0] for n in self.maths]:
                return
            while (node := self.maths.pop())[0] != tag:     # a tag that was never closed ends here, too
                pass
            if not self.maths:
                self.parts += [f" ${' '.join(row.split())}$ " for row in tex_of(node).split(ROW) if row.strip()]
            return
        while self.stack:
            t, hide = self.stack.pop()
            self.off -= hide
            if t == tag:
                break
        if tag in ("h2", "h3", "h4", "p") and not self.off:
            self.parts.append("\n")

    def handle_data(self, data):
        if self.maths:
            self.maths[-1][2].append(data)
        elif not self.off:
            self.parts.append(data)


def article(title):
    """[(section, text)] of one article."""
    page = (fetch({"action": "parse", "page": title, "prop": "text", "redirects": 1, "disablelimitreport": 1}).get("parse") or {})
    p = Article()
    p.feed(page.get("text") or "")
    text = re.sub(r"\n\s*\n+", "\n\n", re.sub(r"[ \t\u00a0]+", " ", "".join(p.parts)))
    out = []
    for n, part in enumerate(re.split(r"\n## ", "\n" + text)):
        head, _, body = part.partition("\n") if n else ("", "", part)
        if head.strip().lower() in ("references", "see also", "external links", "notes", "further reading", "bibliography", "citations", "sources", "footnotes"):
            break
        if body.strip():
            out.append((head.strip(), body.strip()))
    return page.get("title") or title, out


def pieces(sections):
    """[(section, piece of at most PIECE characters, cut between paragraphs)]"""
    out = []
    for head, body in sections:
        now = ""
        for para in body.split("\n"):
            if now and len(now) + len(para) > PIECE:
                out.append((head, now))
                now = ""
            now += para[:PIECE] + "\n"
        if now.strip():
            out.append((head, now))
    return out


def lookup(topic, c, k=4, articles=2):
    """The best pieces of the best articles about a topic, in the form that conv_check.book_check reads."""
    topic = clean_topic(topic)
    if not topic:
        return []
    hits = fetch({"action": "query", "list": "search", "srsearch": topic, "srlimit": articles, "srprop": ""})
    found = []
    for h in (hits.get("query") or {}).get("search") or []:
        title, sections = article(h["title"])
        url = "https://en.wikipedia.org/wiki/" + urllib.parse.quote(title.replace(" ", "_"), safe="_,()'-")
        found += [{"book": f"Wikipedia: {title}", "page": head or "introduction", "tex": p, "text": spoken(p), "url": url} for head, p in pieces(sections)]
    words = set(search.tokenize(ck.plain(f"{c['claim']} {c.get('search', '')}")))
    seen = [set(search.tokenize(p["text"] + " " + p["page"])) for p in found]
    rare = {w: math.log(1 + len(found) / (1 + sum(w in s for s in seen))) for w in words}
    note = ck.sides(c["quote"]) if c["type"] == "formula" else []
    for p, s in zip(found, seen):
        p["score"] = sum(rare[w] for w in words & s) + (20 if note and ck.compare_formulas(note, formulas(p["tex"])) == "same" else 0)
    return sorted(found, key=lambda p: -p["score"])[:k]


def formulas(tex):
    out = []
    for m in re.findall(r"\$([^$]+)\$", tex):
        for part in re.split(r"\\quad|,(?![^{]*\})", m):         # "T = ..., for small angles": the condition is no part of it
            try:
                out += ck.sides(f"${part.strip(' .;')}$")
            except Exception:                       # a formula that code cannot read proves nothing
                continue
    return out


def spoken(text):
    """LaTeX in an article -> (a)/(b) and Greek letters, as the page reader expects it."""
    def say(m):
        tex = m[1].replace(r"\quad", " , ")
        for name, sign in SHOWN.items():
            tex = re.sub(re.escape(name) + r"(?![A-Za-z])", sign, tex)
        return ck.plain(tex)
    return re.sub(r"\$([^$]+)\$", say, text)


def clean_topic(topic):
    """Only a few plain words may leave the laptop."""
    topic = " ".join(re.sub(r"[^\w\s'’-]|\d|_", " ", str(topic or "")).split())
    return topic if 2 < len(topic) <= 60 and len(topic.split()) <= 6 and ck.sendable(topic) else ""


def on_wikipedia(c, topic, chat, find=lookup):
    """A dict for settle(), or None: Wikipedia does not say it, or it is not certain."""
    pages = find(topic, c)
    b = ck.book_check(c, chat, lambda q, k=3: pages, tries=2)
    if b["verdict"] == "none":
        return None
    page = next((p for p in pages if f"{p['book']}, {p['page']}" == b["source"]), None)
    opinion = ((c.get("trail") or {}).get("opinion") or {}).get("verdict")
    maths = c.get("maths") or ""
    if not page:
        return None
    if b["verdict"] == "supports" and maths != "wrong" and opinion != "wrong":
        return {"status": "ok", "method": "web", "source": page["url"], "note": f"“{b['quote'][:300]}”"}
    if b["verdict"] == "contradicts" and maths != "ok" and opinion != "right" and \
            ck.second_opinion(c, f"{b['source']} says: {b['quote']}", chat) == "wrong":
        return {"status": "disputed", "method": "web", "source": page["url"], "note": f"“{b['quote'][:300]}”"}
    return None


# ---------- his own steps ----------

STEP_JOBS = 3        # steps worked out at the same time (the server has four places; one stays free for him)
STEP_TOKENS = 10000  # a place holds 16384: the note, a drawing and the thinking must fit


def spaced(tex):
    r"""His small space ends the angle: \sin\alpha\, Mg is sin(α)·Mg. Without brackets code would have to guess."""
    return re.sub(r"\\(sin|cos|tan|cot)\s*(\\[A-Za-z]+|[A-Za-z])\s*(?=\\[,;:]|\()", r"\\\1(\2)", tex)


def drawings(text, folders):
    """The last drawing before the step, as a picture for the model: directions often stand only there."""
    for name in reversed(re.findall(r"!\[\[([^\]|]+\.(?:png|jpe?g))", text)):
        for folder in folders:
            if (path := Path(folder) / Path(name).name).is_file():
                try:
                    import conv_readers
                    return [conv_readers.small(path, 896)]
                except (OSError, ValueError, subprocess.SubprocessError):
                    return []
    return []


def form_of(c):
    """How the result must look so that code can compare it, without giving it away. '' if code can't."""
    if c["type"] == "formula" and ck.understood(c["quote"]):
        eqs = ck.equations(c["quote"])
        names = sorted({n for e in eqs for r in e["right"] for n in r["names"]})
        left = [e["left"]["pretty"] for e in eqs if e["left"]]
        if names and left:
            return f"Write the RESULT as an equation in LaTeX between $ signs, for {', '.join(left)}, with these symbols: {', '.join(names)}."
    if ck.results_of(c):
        return "Write the RESULT as a number with its unit, in the unit that the note uses."
    return ""


def same_result(c, answer):
    """'same', 'other' or 'unknown': his result against the last line of an answer, by code."""
    m = re.findall(r"RESULT:\**[ \t]*([^\n]+)", answer)
    if not m or "NOT ENOUGH" in m[-1].upper():
        return "unknown", ""
    said = m[-1].strip(" *")
    if c["type"] == "formula":
        if not ck.understood(c["quote"]):           # a side that code can't read would be left out silently
            return "unknown", said
        got = ck.sides(said) + ck.plain_sides(said) or ck.sides(f"${said.strip(' $')}$")
        return ck.compare_formulas(ck.sides(c["quote"]), got), said
    results, got = ck.results_of(c), [v for v, _ in ck.numbers_in(said)]
    if not results or not got:
        return "unknown", said
    return ("same" if all(any(math.isclose(a, b, rel_tol=0.015) for b in got) for a in results) else "other"), said


def work_out(c, md, chat, folders=()):
    """His step, worked out twice without his result; a third time if the first quick opinion was "wrong".
    All results must be his. A dict for settle(), or None."""
    quote, c = c["quote"], {**c, "quote": spaced(c["quote"])}
    opinion = ((c.get("trail") or {}).get("opinion") or {}).get("verdict")
    if c.get("maths") == "wrong":
        return None
    form, asks = form_of(c), c.get("asks") or ""
    span = ck.find_quote(md, quote)            # looked for again: marks or his edits have moved it
    if not form or not asks or not span:
        return None
    start = md.rfind("\n\n", 0, span[0])
    before = md[max(0, start - 6000):max(start, 0)]
    prompt = DERIVE.format(rule=ck.DATA_RULE, before=ck.as_data(before or "(nothing)"), asks=asks, form=form)
    seen = drawings(md[max(0, start - 6000):span[0]], folders)
    if seen:
        prompt = prompt.replace("(for example it is only visible in a drawing that you don't have)", "(the picture is the drawing of this problem)")
    heats = (0.3, 0.7, 0.5) if opinion == "wrong" else (0.3, 0.7)
    for heat in heats:
        ask = (lambda p, **k: chat(p, pictures=seen, **k)) if seen else chat
        if same_result(c, ck.ask_qwen(ask, prompt, max_tokens=STEP_TOKENS, temperature=heat, think=True))[0] != "same":
            return None
    return {"status": "ok", "method": "derived", "source": "Worked out again",
            "note": f"{'three times' if len(heats) == 3 else 'twice'} by the local Qwen, without seeing this line"}


# ---------- all open facts of a note ----------

def sort_claims(claims, chat):
    """{id: (kind, topic)}"""
    out = {}
    for i in range(0, len(claims), 8):
        batch = claims[i:i + 8]
        listing = "\n".join(f"{c['id']}: {c['claim']}" for c in batch)
        for d in ck.as_list(ck.answer_json(ck.ask_qwen(chat, SORT.format(rule=ck.DATA_RULE, claims=ck.as_data(listing)), max_tokens=1500))):
            if d.get("id") in {c["id"] for c in batch} and d.get("kind") in ("general", "step", "given"):
                out[d["id"]] = (d["kind"], str(d.get("topic") or ""))
    return out


def settle_open(claims, md, chat=None, steps=False, stop=lambda: False, log=lambda s: None, find=lookup, folders=()):
    """{id: {"status", "method", "source", "note"}} for the facts that could be settled. Each claim gets "kind", and
    "asked" when nothing more can be done for it. steps: also work out his own steps (minutes per step, so at night)."""
    chat, out = chat or qwen.chat, {}
    todo = [c for c in claims if not c.get("kind")]
    kinds = sort_claims(todo, chat) if todo else {}
    for c in todo:
        c["kind"], c["topic"] = kinds.get(c["id"], ("", ""))

    def one(c):
        if stop() or c["kind"] == "step" and not steps:
            return
        found = None
        try:
            if c["kind"] == "general":
                found = on_wikipedia(c, c.get("topic") or c.get("search"), chat, find)
            elif c["kind"] == "step":
                found = work_out(c, md, chat, folders)
        except (OSError, ValueError, KeyError) as e:         # no internet: it waits for the next time
            log(f"{c['id']}: {type(e).__name__}: {e}")
            return
        if c["kind"]:
            c["asked"] = True
        if found:
            out[c["id"]] = found
        log(f"{c['id']} {c['kind'] or '?':8} {found['status'] if found else 'open':9} {ck.plain(c['claim'])[:80]}")

    for c in claims:
        if c["kind"] != "step":
            one(c)
    with ThreadPoolExecutor(STEP_JOBS) as pool:
        list(pool.map(one, [c for c in claims if c["kind"] == "step"]))
    return out
