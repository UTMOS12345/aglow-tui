#!/usr/bin/env python3
"""Note converter: safe repairs and checks for the format of an Obsidian note. Pure text, no files.

    fix(md)            repairs that can't change the meaning; fix(fix(x)) == fix(x)
    lint(md, names)    [(line, "error" | "warning", message)]; names = known notes and files

    python3 -I conv_format.py NOTE.md          show the problems (changes nothing)

Code, the frontmatter and maths are never changed, except the delimiters of the maths ($, $$, \\( \\[).
"""

import re
import sys

FENCE = re.compile(r" {0,3}(`{3,}|~{3,})(.*)$")
PREFIX = re.compile(r"(?:\s*>)+ ?")
HEADING = re.compile(r"(#{1,6})(?!#)(.*)$")
CALLOUT = re.compile(r"\s*\[!([^\]\s]+)\][+-]?")
TABLE_RULE = re.compile(r"[\s|:-]+$")
LIST_ITEM = re.compile(r"\s*(?:[-*+]|\d+[.)])\s")
CODE = re.compile(r"(`+[^`]*`+)")
DISPLAY = re.compile(r"(?<!\\)\$\$")
CALLOUTS = set("note abstract summary tldr info todo tip hint important success check done question help faq warning caution "
               "attention failure fail missing danger error bug example quote cite".split())
HTML = set("a abbr article aside b big blockquote br button center cite code dd del details div dl dt em figcaption figure "
           "font footer form h1 h2 h3 h4 h5 h6 header hr i iframe img input kbd li mark nav ol p pre q s script section small "
           "span strike strong style sub summary sup svg table tbody td tfoot th thead tr tt u ul video".split())
TAG = re.compile(r"</?([A-Za-z][A-Za-z0-9]*)(?:\s[^<>]*)?/?>")
LINK = re.compile(r"!?\[\[([^\]]*)\]\]")
MONEY = re.compile(r"\d[\d.,]*(?:k|m|bn|K|M)?(?=[\s.,;:!?)/–-]|$)")


class Line:
    """One line: its quote prefix, the rest (core) and what it is:
    front, fence, code, math (touches a $$ block), heading, table, text or blank."""
    __slots__ = ("prefix", "core", "kind", "callout")

    def __init__(self, prefix, core, kind, callout=False):
        self.prefix, self.core, self.kind, self.callout = prefix, core, kind, callout

    @property
    def text(self):
        return self.prefix + self.core


def no_code(text):
    """The text with inline code blanked out (same length)."""
    return CODE.sub(lambda m: "\x00" * len(m[0]), text)


def scan(md):
    """(lines, state): state is None, or what was still open at the end: "fence", "math" or "front"."""
    out, fence, fence_quote, math, front, callout = [], None, "", False, False, False
    for i, line in enumerate(md.split("\n")):
        if front or (i == 0 and line.strip() == "---"):
            out.append(Line("", line, "front"))
            front = i == 0 or line.strip() != "---"
            continue
        m = PREFIX.match(line)
        prefix = m[0] if m else ""
        if fence and not fence_quote and prefix:       # ">" inside a normal code block is code
            prefix = ""
        core = line[len(prefix):]
        f = FENCE.match(core)
        if fence and fence_quote and not prefix:       # the quote ended, and its code block with it
            fence = None
        if fence:
            out.append(Line(prefix, core, "code"))
            if f and f[1][0] == fence[0] and len(f[1]) >= len(fence) and not f[2].strip():
                fence, out[-1].kind = None, "fence"
            continue
        if f and not math and not (f[1][0] == "`" and "`" in f[2]):
            fence, fence_quote = f[1], prefix
            out.append(Line(prefix, core, "fence"))
            continue
        n = len(DISPLAY.findall(core if math else no_code(core)))
        if not prefix:
            callout = False
        elif CALLOUT.match(core):
            callout = True
        if math or n:
            kind = "math"
            math ^= n % 2 == 1
        elif not core.strip():
            kind = "blank"
        elif is_heading(core):
            kind = "heading"
        elif core.lstrip().startswith("|"):
            kind = "table"
        else:
            kind = "text"
        out.append(Line(prefix, core, kind, callout))
    return out, "front" if front else "fence" if fence else "math" if math else None


def is_heading(core):
    m = HEADING.match(core)
    return bool(m) and (m[2][:1] in ("", " ", "\t") and bool(m[2].strip())
                        or len(m[1]) > 1 and m[2][:1].isalnum())    # "##Title", but "#physics" is a tag


# ---------- inline maths ----------

def inline_maths(text):
    """(pairs, lost) for one line: pairs = [(start, end)] of $...$ including the dollars; lost = positions
    of a $ without a partner. Code, \\$ and amounts of money ("$5 and $10", "10$") are neither."""
    t = no_code(text)
    at = [m.start() for m in re.finditer(r"(?<!\\)(?:\\\\)*\$", t)]
    at = [t.index("$", p) for p in at]
    pairs, lost, i = [], [], 0
    while i < len(at):
        a = at[i]
        b = at[i + 1] if i + 1 < len(at) else None
        inner = t[a + 1:b] if b is not None else ""
        closes = b is not None and not t[b + 1:b + 2].isdigit()
        if t[a - 1:a] == "(" and t[a + 1:a + 2] == ")":             # "price ($)"
            i += 1
        elif closes and inner.strip() and inner == inner.strip():
            pairs.append((a, b + 1))
            i += 2
        elif MONEY.match(t, a + 1) or (t[a - 1:a].isdigit() and not t[a + 1:a + 2].strip(" .,;:!?)")):
            i += 1
        elif closes and re.search(r"[A-Za-z0-9\\]", inner) and not is_prose(inner):
            pairs.append((a, b + 1))
            i += 2
        else:
            lost.append(a)
            i += 1
    return pairs, lost


def is_prose(inner):
    inner = re.sub(r"\\(?:text|mathrm|operatorname)\s*\{[^}]*\}|\\[A-Za-z]+", " ", inner)
    return len(re.findall(r"[^\W\d_]{4,}", inner)) >= 2


def outside(text, func):
    """Apply func to the parts of a line that are neither inline code nor inline maths."""
    spans = sorted([m.span() for m in CODE.finditer(text)] + inline_maths(text)[0])
    out, pos = [], 0
    for a, b in spans:
        if a >= pos:
            out += [func(text[pos:a]), text[a:b]]
            pos = b
    return "".join(out) + func(text[pos:])


# ---------- the repairs, in order ----------

def unwrap(md):
    """Remove a ```markdown fence around the whole note (a bare ``` only when it is the only code block)."""
    lines = md.strip("\n").split("\n")
    first, last = FENCE.match(lines[0]), FENCE.match(lines[-1])
    if len(lines) < 2 or not first or not last or last[2].strip() or first[1][0] != "`" or last[1][0] != "`":
        return md
    info, inside = first[2].strip().lower(), [m for m in map(FENCE.match, lines[1:-1]) if m]
    looks_like_note = re.search(r"(?m)^(?:##+ |> \[!|\$\$)", md)
    if info in ("markdown", "md") and len(inside) % 2 == 0 or info == "" and not inside and looks_like_note:
        return "\n".join(lines[1:-1])
    return md


def bracket_maths(lines):
    r"""\[ ... \] -> $$ ... $$, also over several lines. An opening without a closing one stays."""
    text = [(l, no_code(l.core)) for l in lines]
    opened = None
    marks = []                                         # (line index, position) of the brackets to replace
    for i, (l, t) in enumerate(text):
        if l.kind in ("front", "fence", "code", "math", "blank"):
            opened = None if l.kind != "blank" else opened
            continue
        for m in re.finditer(r"(?<!\\)\\([\[\]])", t):
            if m[1] == "[":
                opened = (i, m.start())
            elif opened:
                marks += [opened, (i, m.start())]
                opened = None
    for i, pos in sorted(marks, reverse=True):
        c = lines[i].core
        lines[i].core = c[:pos] + "$$" + c[pos + 2:]
    return lines


def display_maths(lines):
    """Every $$ alone on its line, the same prefix and at least the same indent (a block can belong to a list
    item) for the whole block, no blank line inside.
    In a table row or a list item "$$x$$" becomes "$x$", because a block would break the table."""
    out, math, prefix, indent = [], False, "", ""
    for l in lines:
        if l.kind != "math":
            out.append(l.text)
            continue
        core = l.core
        if not math and (core.lstrip().startswith("|") or LIST_ITEM.match(core)):
            core = re.sub(r"(?<!\\)\$\$\s*(.+?)\s*(?<!\\)\$\$", r"$\1$", core)
            if not DISPLAY.search(core):
                out.append(l.prefix + core)
                continue
        if not math:
            prefix, indent = l.prefix, re.match(r"\s*", core)[0]
        hidden, pos = core if math else no_code(core), 0
        cuts = [m.start() for m in DISPLAY.finditer(hidden)]
        for cut in [*cuts, None]:
            piece = core[pos:cut]
            if piece.strip():
                own = (math or pos == 0) and piece.startswith(indent)
                out.append(prefix + (piece.rstrip() if own else indent + piece.strip()))
            if cut is not None:
                out.append(prefix + indent + "$$")
                math = not math
                pos = cut + 2
    return "\n".join(out)


def inline_line(core):
    r"""\( x \) and "$ x $" -> "$x$"."""
    parts = CODE.split(core)
    parts[::2] = [re.sub(r"(?<!\\)\\\(\s*(.+?)\s*\\\)", r"$\1$", p) for p in parts[::2]]
    core = "".join(parts)
    for a, b in reversed(inline_maths(core)[0]):
        core = core[:a] + "$" + core[a + 1:b - 1].strip() + "$" + core[b:]
    return core


SIGN_NUMBER = re.compile(r"(?<![\\$])\$(\\(?:pm|mp|approx|sim|leq?|geq?|times)|[<>≈±≤≥~])\s*\$(\d+(?:[.,]\d+)?)")


def sign_and_number(core):
    r"""$\pm$1 mm -> $\pm 1$ mm: with a digit right behind the closing $, Obsidian shows no formula."""
    parts = CODE.split(core)
    parts[::2] = [SIGN_NUMBER.sub(r"$\1 \2$", p) for p in parts[::2]]
    return "".join(parts)


def headings(lines):
    """No H1 (the file name is the title), a space after the #s, one blank line around headings."""
    out, title = [], False
    for l in lines:
        if l.kind != "heading":
            out.append(l.text)
            continue
        m = HEADING.match(l.core)
        level, words = len(m[1]), m[2].strip()
        if l.prefix:
            out.append(f"{l.prefix}{m[1]} {words}")
            continue
        if level == 1 and not title:
            title = True
            continue
        out += ["", f"{'#' * max(level, 2)} {words}", ""]
    return "\n".join(out)


def callouts(lines):
    """A line right under a callout line belongs to the callout, so it gets the prefix too."""
    out, prefix = [], None
    for l in lines:
        if prefix and not l.prefix and l.kind in ("text", "table", "math") and l.core.strip():
            out.append(prefix + l.core)
            continue
        prefix = (l.prefix.rstrip() + " ") if l.callout and l.kind not in ("fence", "code") else None
        out.append(l.text)
    return "\n".join(out)


def fix(md):
    """The note with all safe repairs. If a $$ or a code block is never closed, maths is left alone (see lint)."""
    for _ in range(6):                                 # one repair can make another possible (\\[ next to $$)
        before, md = md, fix_once(md)
        if md == before:
            break
    return md


def fix_once(md):
    md = md.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    lines, _ = scan(unwrap(md))
    md = "\n".join(l.text if l.kind == "code" else l.text.rstrip() for l in lines)
    lines, _ = scan(md)
    md = "\n".join(l.text for l in bracket_maths(lines))
    lines, still_open = scan(md)
    if not still_open:
        md = callouts(scan(display_maths(lines))[0])
        lines, _ = scan(md)
        for l in lines:
            if l.kind in ("text", "table", "heading"):
                l.core = inline_line(sign_and_number(l.core))
    lines, _ = scan(headings(lines))
    out, blanks = [], 0
    for l in lines:
        if l.kind in ("text", "heading") or l.kind == "table" and not TABLE_RULE.match(l.core):
            l.core = outside(l.core, lambda t: re.sub(r"(?<=\s)--(?=\s)", "–", t))
        blanks = blanks + 1 if l.kind == "blank" and not l.prefix else 0
        if blanks < 3:
            out.append(l.text.rstrip() if l.kind != "code" else l.text)
        elif blanks == 3:
            del out[-1:]
    text = "\n".join(out).strip("\n")
    return one_blank_around_headings(text) + "\n" if text else "\n"


def one_blank_around_headings(md):
    lines, _ = scan(md)
    out = []
    for l in lines:
        blank = l.kind == "blank" and not l.prefix
        if blank and out and out[-1].kind == "heading" and not out[-1].prefix:
            out.append(l)
            continue
        if blank and len(out) > 1 and out[-1].kind == "blank" and out[-2].kind == "heading" and not out[-2].prefix:
            continue                                   # a second blank line after a heading
        if l.kind == "heading" and not l.prefix:
            while len(out) > 1 and out[-1].kind == out[-2].kind == "blank":
                out.pop()                              # more than one blank line before it
        out.append(l)
    return "\n".join(l.text for l in out)


# ---------- the checks ----------

def link_target(inner):
    return re.split(r"[|#^]", inner, maxsplit=1)[0].rstrip("\\").strip()


def lint(md, names=None):
    """Problems in the note: [(line, "error" | "warning", message)], sorted by line."""
    found = []
    lines, still_open = scan(md)
    known = None
    if names is not None:
        known = {n.lower().removesuffix(".md") for n in names}
        known |= {n.rsplit("/", 1)[-1] for n in known}

    def add(i, level, text):
        found.append((i + 1, level, text))
    if not lines or lines[0].kind != "front":
        add(0, "warning", "no frontmatter")
    if still_open:
        kind = {"fence": "fence", "math": "math", "front": "front"}[still_open]
        start = max((i for i, l in enumerate(lines) if l.kind == kind and (kind != "math" or DISPLAY.search(l.core))), default=0)
        add(start, "error", {"fence": "code block is never closed", "math": "$$ without a partner",
                             "front": "frontmatter is never closed"}[still_open])
    block, start, math = [], 0, False
    for i, l in enumerate(lines):
        if l.kind in ("front", "fence", "code", "blank"):
            continue
        plain = no_code(l.core)
        if l.kind == "math":                           # collect the block, check it when it closes
            parts = DISPLAY.split(l.core if math else plain)
            for k, part in enumerate(parts):
                if k:
                    if math:
                        check_block("\n".join(block), start, add)
                    math, block, start = not math, [], i
                if math:
                    block.append(part)
            plain = "" if len(parts) % 2 == 0 or math else plain
        else:
            pairs, lost = inline_maths(l.core)
            for a in lost:
                add(i, "error", f"$ without a partner: {l.core[a:a + 30].strip()}")
            for a, b in pairs:
                inner = l.core[a + 1:b - 1]
                if l.kind == "table" and "|" in inner:
                    add(i, "error", f"| inside maths breaks the table, write \\vert: ${inner}$")
                if re.search(r"\\(newcommand|renewcommand|def)\b", inner):
                    add(i, "error", "\\newcommand or \\def in maths")
            for a, b in reversed(pairs):
                plain = plain[:a] + " " * (b - a) + plain[b:]
        for m in LINK.finditer(plain):
            target = link_target(m[1])
            if known is not None and target and target.lower().removesuffix(".md") not in known:
                add(i, "error", f"link to something that does not exist: {target}")
        for m in re.finditer(r"\{\{fig-?\d*\}\}", plain):
            add(i, "error", f"figure marker left over: {m[0]}")
        if l.kind == "heading" and re.match(r"#\s", l.core) and not l.prefix:
            add(i, "warning", "H1 heading (the file name is the title)")
        for m in TAG.finditer(plain):
            if m[1].lower() in HTML:
                add(i, "warning", f"HTML tag {m[0][:30]}")
        if re.search(r"(?<=\s)--(?=\s)", plain) and not (l.kind == "table" and TABLE_RULE.match(l.core)):
            add(i, "warning", "-- used as a dash")
        c = CALLOUT.match(l.core) if l.prefix else None
        if c and c[1].lower() not in CALLOUTS:
            add(i, "warning", f"unknown callout type [!{c[1]}]")
        m = re.search(r"\b(TODO|TBD)\b|lorem ipsum|\[insert\b", plain, re.I if "lorem" in plain.lower() else 0)
        if m:
            add(i, "warning", f"placeholder: {m[0]}")
    return sorted(found, key=lambda f: f[0])


def check_block(tex, start, add):
    if re.search(r"\\\\(?![A-Za-z])", tex) and "\\begin{" not in tex:
        add(start, "error", "\\\\ in $$ needs \\begin{aligned} or \\begin{gathered}")
    if re.search(r"\\(newcommand|renewcommand|def)\b", tex):
        add(start, "error", "\\newcommand or \\def in maths")


if __name__ == "__main__":
    for path in sys.argv[1:]:
        with open(path, encoding="utf-8") as f:
            for line, level, message in lint(f.read()):
                print(f"{path}:{line}: {level}: {message}")
