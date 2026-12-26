#!/usr/bin/env python3
"""Note converter: every note gets the same layout. No AI: only code, and nothing may get lost.

    conv_layout.py [--lesson] NOTE.md        (prints the tidy note)

A problem:  Problem (the question, then its drawing) -> Solution -> boxed answer -> open gaps.
Ideas, facts and methods: `> [!tip] Idea 14 – title` in a problem, `### Fact 7 – title` in a theory note.
`link` makes every "Idea 14" in the text a link to the place where it stands.
"""

import re
import sys
from collections import Counter
from pathlib import Path

KIND = r"(?P<kind>Idea|Fact|Method)"
LABEL = re.compile(rf"\**{KIND}\s*#?(?P<n>\d{{1,3}})\**(?!\d)\s*(?P<dash>[:.–-]?)\**\s*(?P<title>.*)$", re.I)
HEAD = re.compile(r"(#{1,6}) +(.*?) *#*$")
CALLOUT = re.compile(r"> ?\[!([\w-]+)\]([+-]?) *(.*)$")
PART = re.compile(r"\**\(?([a-h]|[ivx]{1,3})\)\**(?= |$)")
MATHS = re.compile(r"(\$\$.*?\$\$|(?<![\\$])\$(?!\s)(?:\\.|[^$\\])+\$|`[^`]+`)", re.S)
DROP_HEADS = {"setup", "problem", "question", "problem statement", "statement", "ideas", "idea", "facts", "figures", "drawing", "drawings", "task"}
QUESTION = re.compile(r"\?|\b(find|show|prove|determine|calculate|what|how|which|when)\b", re.I)
LONG = 70                # a longer callout title is a sentence and belongs into the body
ADDED = {"problem": 1, "solution": 1, "gap": 1}


# ---------- blocks ----------

def split(md):
    """[(kind, text)] of a note without frontmatter; a block has no blank line outside code."""
    blocks, block, fence = [], [], None
    for line in md.splitlines() + [""]:
        m = re.match(r" {0,3}(`{3,}|~{3,})", line)
        if m and not fence:
            fence = m[1]
        elif m and line.strip().startswith(fence) and set(line.strip()) == {fence[0]}:
            fence = None
        if line.strip() or fence:
            alone = re.match(r"#{1,6} ", line) and not fence
            if alone and block:
                blocks.append("\n".join(block))
                block = []
            block.append(line)
            if not alone:
                continue
        if block:
            blocks.append("\n".join(block))
            block = []
    return [(kind(b), b) for b in blocks]


def kind(b):
    for name, pattern in (("head", r"#{1,6} "), ("fig", r"!\[\["), ("maths", r"\$\$"), ("callout", ">"), ("code", r" {0,3}(```|~~~)"),
                          ("table", r"\|"), ("list", r"\s*([-*+]|\d+[.)]) "), ("note", r"\[\^[^\]]+\]:"), ("id", r"\^[\w-]+$")):
        if re.match(pattern, b):
            return name
    return "text"


def join(blocks):
    return "\n\n".join(b for _, b in blocks) + "\n"


def quote(text):
    return "\n".join(("> " + l).rstrip() for l in text.splitlines())


def unquote(b):
    return "\n".join(re.sub(r"^> ?", "", l) for l in b.splitlines())


# ---------- ideas, facts, methods ----------

def sentence(title):
    return len(title) > LONG or bool(re.search(r"[.:;](\[\^[^\]]+\])*$", title)) and " " in title


def label(text):
    """("Idea 14", title, rest of the sentence) of a heading, a callout title or the start of a paragraph."""
    m = LABEL.match(text.strip())
    if not m:
        return None
    name, title = f"{m['kind'].capitalize()} {m['n']}", m["title"].strip().removeprefix(":").strip()
    if re.fullmatch(r"\((.+)\)", title):
        title = title[1:-1]
    return (name, "", title) if sentence(title) else (name, title, "")


def callout(name, title, body):
    again = re.match(rf"\*\*{name}\*\* *(?:\(([^()]+)\))? *: *(?=\S)", body)       # "Method 3" once more in its own box
    if again:
        title, body = title or again[1] or "", body[again.end():]
    head = f"> [!tip] {name}" + (f" – {title}" if title else "")
    return "callout", head + ("\n" + quote(body) if body.strip() else "")


def leads_on(blocks, i):
    """A sentence of the solution, not of the idea before it: "Using Idea 5 ..." or words that go on in a formula."""
    k, b = blocks[i]
    after = blocks[i + 1][0] if i + 1 < len(blocks) else ""
    if re.match(r"\**(For instance|For example|Example|where|with|e\.g\.)", b):
        return False
    return k == "text" and (bool(re.match(r"\**(Using|By|Let us|Now|So|Here|Use|Then|We)\b", b)) or after == "maths" and not re.search(r"[.!?]\**$", b))


def ideas(blocks, lesson):
    """One look for all numbered ideas, facts and methods."""
    out, i, deep = [], 0, "##"                            # deep: the level of a numbered heading here
    while i < len(blocks):
        k, b = blocks[i]
        i += 1
        if k == "head":
            hashes, text = HEAD.match(b).groups()
            deep = hashes if label(text) else hashes + "#"
        if k == "callout":
            first, *rest = b.splitlines()
            m = CALLOUT.match(first)
            if not m or m[2]:
                out.append((k, b))
                continue
            found = label(m[3]) if m[1].lower() in ("tip", "info", "note", "important", "abstract") else None
            body = unquote("\n".join(rest))
            if found:
                name, title, more = found
                parts = split(body)
                cut = next((j for j in range(1, len(parts)) if parts[j][0] == "text" and re.match(r"\**(Using|Let us)\b", parts[j][1])), len(parts))
                after = [] if lesson else parts[cut:]
                if after:
                    body = join(parts[:cut])
                body = "\n\n".join(x for x in (more, body) if x.strip())
                if out and out[-1][0] == "head" and (label(HEAD.match(out[-1][1])[2]) or ("",))[0] == name:
                    title = title or label(HEAD.match(out.pop()[1])[2])[1]             # "## Idea 26" above its own box
                if lesson:
                    out += [("head", f"{deep} {name}" + (f" – {title}" if title else "")), *split(body)]
                else:
                    out += [callout(name, title, body), *after]
            elif m[1].lower() != "question" and sentence(m[3]) or m[1].lower() == "question" and re.match(r"(Gap|My doubt|Check \(AI\)): *\S", m[3]):
                q = re.match(r"(Gap|My doubt|Check \(AI\)): *(.*)", m[3])
                head, text = (f" {q[1]}", q[2]) if q else ("", m[3])
                out.append((k, f"> [!{m[1]}]{head}\n" + quote(text) + ("\n" + "\n".join(rest) if rest else "")))
            else:
                out.append((k, b))
        elif k == "head":
            hashes, text = HEAD.match(b).groups()
            found = label(text)
            if not found:
                out.append((k, b))
                continue
            name, title, more = found
            if lesson:
                out.append((k, f"{hashes} {name}" + (f" – {title}" if title else "")))
                if more:
                    out.append(("text", more))
                continue
            body = [more] if more else []                 # in a problem the box shows where the idea ends:
            kinds = ("text", "list", "table") + (("maths",) if i < len(blocks) and blocks[i][0] == "maths" and not more else ())
            while i < len(blocks) and blocks[i][0] in kinds and not PART.match(blocks[i][1]) and not (body and leads_on(blocks, i)):
                body.append(blocks[i][1])
                i += 1
            out.append(callout(name, title, "\n\n".join(body)) if body or i >= len(blocks) or blocks[i][0] != "callout" else (k, b))
        elif k == "text" and not lesson and (m := re.match(rf"\*\*({KIND} \d+)\*\* *(?:\(([^()]+)\))? *: *(?=\S)", b)):
            out.append(callout(m[1], m[3] or "", b[m.end():]))
        else:
            out.append((k, b))
    return out


# ---------- a problem ----------

NO_QUESTION = "> [!question] Gap\n> What is the question of this problem? The page does not say it."


def solution(rest):
    """The word "Solution." in front of the first step, if no heading stands there."""
    at = next((i for i, (k, b) in enumerate(rest) if k not in ("callout", "fig", "id")), None)
    if at is None or rest[at][0] == "head" or re.match(r"\*\*Solution", rest[at][1]):
        return rest
    k, b = rest[at]
    new = [(k, f"**Solution.** {b}")] if k == "text" and not PART.match(b) else [("text", "**Solution.**"), (k, b)]
    return rest[:at] + new + rest[at + 1:]


def dropped(title):
    """"The question", "Drawing": the layout shows this without a heading."""
    return title.strip(" :").lower().removeprefix("the ") in DROP_HEADS


def problem(blocks):
    """The question first, then its drawing, then the solution; the open gaps last."""
    while blocks and blocks[0][0] == "head" and dropped(HEAD.match(blocks[0][1])[2]):
        blocks = blocks[1:]
    n = 0
    while n < len(blocks) and blocks[n][0] in ("fig", "text", "list") and not blocks[n][1].startswith("**Solution") or n < len(blocks) and blocks[n][0] == "head" and \
            dropped(HEAD.match(blocks[n][1])[2]):
        n += 1
    top, rest = [b for b in blocks[:n] if b[0] != "head"], blocks[n:]
    if not any(k != "fig" for k, _ in top):                # the writer worked the question out from the drawing or the context
        at = next((i for i, (k, b) in enumerate(rest[:4]) if re.match(r"> ?\[!note\] Added by AI\n(?s:.*)\b(find|show|prove|determine)\b", b)), None)
        if at is not None:
            return [rest[at], *top, *solution(rest[:at] + rest[at + 1:])]
    words = [i for i, (k, _) in enumerate(top) if k != "fig"]
    after = next((k for k, b in rest if not re.fullmatch(r"\*\*Solution[.:]?\*\*[.:]?", b)), "")
    if len(words) == 1 and after == "maths" and top[words[0]][0] == "text" and top[words[0]][1].endswith(":") and not QUESTION.search(top[words[0]][1]):
        rest = [("text", re.sub(r"^\*\*Problem\.?\*\*\.? *", "", top.pop(words[0])[1]))] + [b for b in rest if not re.fullmatch(r"\*\*Solution[.:]?\*\*[.:]?", b[1])]
        words = []                                         # "From the equilibrium condition:" belongs to the formula after it
    asks = [i for i in words if QUESTION.search(MATHS.sub(" ", top[i][1])) and not re.match(r"(To|By|Using|I will|Use) ", top[i][1])]
    end = max(asks) + 1 if asks else words[0] + 1 if words else 0
    while end < len(top) and (top[end][0] in ("fig", "list") or re.match(r"\*\*(Setup|Given|Conditions?|Key condition|Question)\b", top[end][1])):
        end += 1
    if rest and rest[0][0] in ("callout", "head"):
        end = len(top)                                     # "a)" and "b)" with their drawings, before anything is worked out
    asked, after = top[:end], top[end:]
    figs = [b for b in asked if b[0] == "fig"]
    texts = [b for b in asked if b[0] != "fig"]
    if texts:
        if figs and top[0][0] == "fig":
            lead = 0                                      # the drawings that stood above the question
            while asked[lead][0] == "fig":
                lead += 1
            asked = asked[lead:] + asked[:lead]
        k, first = next(b for b in asked if b[0] != "fig")
        at = asked.index((k, first))
        plain = re.sub(r"^\*\*(Problem|Question|Task)[:.]?\*\*[:.]? *", "", first)
        asked[at:at + 1] = [(k, f"**Problem.** {plain}")] if k == "text" else [("text", "**Problem.**"), (k, plain)]
    else:
        while after and after[0][0] == "fig":
            asked, after = asked + after[:1], after[1:]
    rest = after + rest
    while rest and texts and rest[0][0] == "fig":           # a drawing between the question and the first step
        asked, rest = asked + rest[:1], rest[1:]
    out = asked + solution(rest)
    if not texts and any(k == "maths" for k, _ in out) and ("callout", NO_QUESTION) not in out:
        out.append(("callout", NO_QUESTION))
    gaps = [b for b in out if b[0] == "callout" and re.match(r"> ?\[!question\] *Gap\b", b[1])]
    return [b for b in out if b not in gaps] + gaps


def small_heads(blocks):
    """Headings start at ##, "Ideas" above boxes goes, an empty one becomes bold text."""
    out = []
    for i, (k, b) in enumerate(blocks):
        if k == "head":
            hashes, text = HEAD.match(b).groups()
            text = re.sub(r"^(\d) *[–-] *Solution\b", r"Solution \1", text)
            after = blocks[i + 1] if i + 1 < len(blocks) else None
            if dropped(text) and (not after or after[0] in ("callout", "head")):
                continue
            if after is None or after[0] == "head" and len(HEAD.match(after[1])[1]) <= len(hashes):
                out.append(("text", f"**{text}**" if "**" not in text else text))
                continue
            b = f"{hashes} {text}"
        out.append((k, b))
    levels = sorted({len(HEAD.match(b)[1]) for k, b in out if k == "head"})
    new = {old: min(i + 2, 6) for i, old in enumerate(levels)}
    return [(k, "#" * new[len(HEAD.match(b)[1])] + " " + HEAD.match(b)[2]) if k == "head" else (k, b) for k, b in out]


ANSWER = re.compile(r"^\s*\$\$\n(?P<tex>[^\n]+)\n\$\$(?P<foot>(?:\s*\[\^[^\]]+\])*)\s*$")
SYMBOL = r"(?:\\(?:vec|hat|bar|dot|sin|cos|tan) *)?\{?\\?[A-Za-z]+\}?(?:[_^](?:\{[^{}]*\}|\\?[A-Za-z]+|\d))*\s*"
ONE_THING = re.compile(rf"(?:{SYMBOL}){{1,3}}(?:=|<|>|\\leq?\b|\\geq?\b|\\approx)(?!.*(?:\\int|\?|\\boxed|\\Rightarrow|\\quad|&))")


def boxed(blocks):
    """The last formula of each part is its answer: x = ... in a box, unless something is boxed already."""
    parts, now = [], []
    for i, (k, b) in enumerate(blocks):
        if k == "head" and re.match(r"(\**\(?[a-h]\)|result|case|solution \d)", HEAD.match(b)[2], re.I) and now:
            parts.append(now)
            now = []
        now.append(i)
    out = list(blocks)
    for part in parts + [now]:
        if any(r"\boxed" in blocks[i][1] for i in part if blocks[i][0] != "callout"):
            continue
        last = next((i for i in reversed(part) if blocks[i][0] == "maths"), None)
        if last is None or any(blocks[i][0] == "maths" for i in part if i > last):
            continue
        m = ANSWER.match(blocks[last][1])
        if m and len(m["tex"]) < 130 and ONE_THING.match(m["tex"].strip()):
            out[last] = ("maths", f"$$\n\\boxed{{{m['tex'].strip()}}}\n$$" + m["foot"])
    return out


# ---------- small things in the text ----------

def arrows(line):
    """"$f$ ← friction force" -> "$f$ – friction force". Only arrows beside a formula or a bold word, or at an end of the line."""
    lead = re.match(r"((?:> ?)*(?:[-*+] |\d+[.)] )?)", line)[1]
    pieces = MATHS.split(line[len(lead):])
    for i in range(1, len(pieces), 2):                      # formulas out of the way
        pieces[i] = f"\ue010{i}\ue011"
    text, arrow = "".join(pieces), "[←→↑↓↔↗↘↙↖]"
    beside = re.search(rf"[\ue011*)] *{arrow}+ +(?!\ue010)|(?<!\ue011) {arrow}+ *\ue010", text)
    m = re.match(rf"(?:{arrow} *)+(.+)$", text)
    if m:
        rest = m[1].strip()
        text = rest if rest[0].isupper() else "(" + re.sub(r"\.$", "", rest) + ")"
    elif re.search(rf" *{arrow}$", text) and not re.search(r"\d *\S$", text):
        text = re.sub(rf"(?: *{arrow})+$", ":", text)
    if beside:
        text = re.sub(rf" *{arrow}(?: *{arrow})* +is the\b", " is the", text)
        text = re.sub(rf" *{arrow}(?: *{arrow})* +", " – ", text)
    return lead + re.sub("\ue010(\\d+)\ue011", lambda m: MATHS.split(line[len(lead):])[int(m[1])], text)


def text_lines(blocks):
    out = []
    for k, b in blocks:
        if k in ("text", "list", "callout"):
            b = "\n".join(arrows(l) if "$$" not in l and not CALLOUT.match(l) else l for l in b.splitlines())
        if k == "text":
            m = PART.match(b)
            if m and not b.startswith("**"):
                b = f"**{m[0]}**" + b[m.end():]
        out.append((k, b))
    return out


def content(md):
    """What must not get lost: words, formulas, pictures, footnotes."""
    md = re.sub(r"(?m)^\^[\w-]+$", "", re.sub(r"(?m)^(?:> ?)+", "", md))
    embeds = Counter(re.findall(r"!\[\[[^\]]+\]\]|\[\^[^\]]+\]", md))
    text = re.sub(r"!\[\[[^\]]+\]\]|\[\^[^\]]+\]", " ", md)
    text = re.sub(r"\[\[[^\]|]*\|([^\]]*)\]\]", r"\1", text)
    formulas = Counter(re.sub(r"\s+|\$|\\boxed", "", m).replace("{", "").replace("}", "") for m in MATHS.findall(text))
    words = Counter(w.lower() for w in re.findall(r"[^\W_]+", re.sub(r"\[![\w-]+\]", " ", MATHS.sub(" ", text))))
    return embeds, formulas, words


def lost(before, after):
    """What is missing (or new) after the tidying: [] if everything is still there."""
    out = []
    before, after = (re.sub(r"(?m)^#{1,6} +(.+)$", lambda m: "" if dropped(m[1]) else m[0], md) for md in (before, after))
    for i, (a, b) in enumerate(zip(content(before), content(after))):
        for x, n in (a - b).items():
            if not (i == 2 and x in DROP_HEADS - {"drawing", "drawings", "task"} | {"statement"}) and not (i == 2 and x in ("idea", "fact", "method") or i == 2 and x.isdigit()):
                out.append(f"lost: {x[:60]}")
        for x, n in (b - a).items():
            if i < 2 or n > ADDED.get(x, 0) and x not in "what is the question of this problem page does not say it".split():
                out.append(f"new: {x[:60]}")
    return out


def tidy(md, lesson=False):
    """(tidy note, problems). The note comes back unchanged if anything would be lost."""
    front = re.match(r"\A---\n.*?\n---\n", md, re.S)
    front = front[0] if front else ""
    blocks = split(md[len(front):])
    tail = []
    while blocks and (blocks[-1][0] in ("note", "id") or re.match(r"> ?\[!quote\]- ", blocks[-1][1])):
        tail.insert(0, blocks.pop())
    new = ideas(blocks, lesson)
    if not lesson:
        new = problem(new)
    new = small_heads(new)
    if not lesson:
        new = boxed(new)
    new = front + join(text_lines(new) + tail)
    bad = lost(md, new)
    return (md, bad) if bad else (new, [])


# ---------- links ----------

def places(notes):
    """{"Idea 14": (note title, where in it)} for notes [(title, body)]; a problem's box gets the mark ^idea-14."""
    found, out = {}, []
    for title, md in notes:
        front = re.match(r"\A---\n.*?\n---\n", md, re.S)
        front = front[0] if front else ""
        blocks = []
        old = split(md[len(front):])
        for i, (k, b) in enumerate(old):
            blocks.append((k, b))
            name = None
            if k == "callout" and (m := CALLOUT.match(b.splitlines()[0])):
                name = label(m[3])
            elif k == "head":
                name = label(HEAD.match(b)[2])
            if not name or name[0] in found:
                continue
            mark = name[0].lower().replace(" ", "-")
            if k == "head":
                text = HEAD.match(b)[2]
                found[name[0]] = (title, "" if re.search(r"[$\[\]|^#\\*]", text) else f"#{text}")
            else:
                found[name[0]] = (title, f"#^{mark}")
                if i + 1 >= len(old) or old[i + 1] != ("id", f"^{mark}"):
                    blocks.append(("id", f"^{mark}"))
        out.append((title, front + join(blocks)))
    return found, out


def cut(text, most):
    """The first words, at most so many characters: whole words and whole formulas only."""
    if len(text) <= most:
        return text
    short = ""
    for piece in re.split(r"(\$[^$]+\$|\s+)", text):
        if len(short) + len(piece) > most:
            break
        short += piece
    return short.rstrip(" ,.;:–") + " …"


def short_texts(md, most=95):
    """{"Idea 14": its title or its first words}: for the list on the first page."""
    out, blocks = {}, split(re.sub(r"\A---\n.*?\n---\n", "", md, flags=re.S))
    for i, (k, b) in enumerate(blocks):
        if k == "callout" and (m := CALLOUT.match(b.splitlines()[0])):
            name, body = label(m[3]), unquote("\n".join(b.splitlines()[1:]))
        elif k == "head":
            name, body = label(HEAD.match(b)[2]), blocks[i + 1][1] if i + 1 < len(blocks) and blocks[i + 1][0] == "text" else ""
        else:
            continue
        if not name or name[0] in out:
            continue
        text = name[1] or re.sub(r"\[\^[^\]]+\]|\*\*", "", re.split(r"\n\n|\$\$", body)[0]).replace("\n", " ").strip()
        text = LINKED.sub(r"\2", text).replace("|", r"\vert ")
        out[name[0]] = cut(text, most)
    return out


MENTION = re.compile(r"(\[\[[^\]]*\]\]|\[[^\]]*\]\([^)]*\)|https?://\S+)|\b([Ii]dea|[Ff]act|[Mm]ethod) (\d{1,3})\b")


def put_links(md, targets):
    """Every "Idea 14" in the text -> [[targets["Idea 14"]|Idea 14]]; not in headings, formulas, tables and its own box."""
    def change(m):
        name = f"{m[2].capitalize()} {m[3]}" if m[2] else ""
        return f"[[{targets[name]}|{m[0]}]]" if targets.get(name) and name != own else m[0]
    lines, maths, own = [], False, ""
    front = re.match(r"\A---\n.*?\n---\n", md, re.S)
    front = front[0] if front else ""
    for line in md[len(front):].split("\n"):
        if not line.startswith(">"):
            own = ""
        elif CALLOUT.match(line):
            own = (label(CALLOUT.match(line)[3]) or ("",))[0]
        skip = maths or re.match(r"#{1,6} |(?:> ?)+\[!|\[\^[^\]]+\]:|\|", line)
        maths ^= line.count("$$") % 2 == 1
        if not skip and "$$" not in line:
            pieces = MATHS.split(line)
            pieces[::2] = [MENTION.sub(change, p) for p in pieces[::2]]
            line = "".join(pieces)
        lines.append(line)
    return front + "\n".join(lines)


def link(notes):
    """[(title, body)] -> the same with every mention of an idea, a fact or a method as a link. Safe to run again."""
    where, notes = places(notes)
    return [(title, put_links(md, {name: ("" if note == title else note) + spot for name, (note, spot) in where.items() if spot or note != title}))
            for title, md in notes]


LINKED = re.compile(r"\[\[([^\]|]*)\|((?:[Ii]dea|[Ff]act|[Mm]ethod) \d{1,3})\]\]")


def unlink(md):
    """(the note with plain "Idea 14", {"Idea 14": its link}); `put_links` puts them back."""
    return LINKED.sub(r"\2", md), {name.capitalize(): target for target, name in LINKED.findall(md)}


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if a != "--lesson"]
    text, bad = tidy(Path(args[0]).read_text(encoding="utf-8"), "--lesson" in sys.argv)
    print(text, end="")
    for b in bad:
        print(b, file=sys.stderr)
    sys.exit(1 if bad else 0)
