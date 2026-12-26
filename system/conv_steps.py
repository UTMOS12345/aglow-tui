#!/usr/bin/env python3
"""Note converter: does every line of a solution follow from the lines before it?  No AI, no internet.

    conv_steps.py NOTE.md        show what the check says about each formula

Four tests, all with numbers:
  sum    a calculation without letters (3 · 4 = 15) is done again, also inside boxes; rounding and units are allowed for
  step   random numbers are put into the earlier lines (as equations); does the next line hold for them too?
  slip   if it does not: is there ONE factor, sign or power that would make it hold? Only then it is called a slip.
  units  the terms of a sum and both sides of an equation must have the same units.

A line that brings something new (a law, a condition, a new letter) can't follow from the lines before. That is
normal and gives no mark: "new" is not "wrong". A wrong warning costs trust, so a slip needs proof (see `judge`).
"""

import functools
import math
import random
import re
import sys
from fractions import Fraction
from pathlib import Path

GREEK = set("alpha beta gamma delta epsilon zeta eta theta iota kappa lambda mu nu xi rho sigma tau upsilon phi chi psi omega "
            "Gamma Delta Theta Lambda Xi Pi Sigma Upsilon Phi Psi Omega ell hbar".split())
UNICODE = dict(zip("αβγδεζηθικλμνξρστυφχψωΓΔΘΛΞΠΣΦΨΩϕϑ", (
    "alpha beta gamma delta epsilon zeta eta theta iota kappa lambda mu nu xi rho sigma tau upsilon phi chi psi omega "
    "Gamma Delta Theta Lambda Xi Pi Sigma Phi Psi Omega phi theta").split()))
FUNCS = {"sin": math.sin, "cos": math.cos, "tan": math.tan, "cot": lambda x: 1 / math.tan(x), "ln": math.log,
         "log": math.log10, "exp": math.exp, "arctan": math.atan, "arcsin": math.asin, "arccos": math.acos,
         "sinh": math.sinh, "cosh": math.cosh, "tanh": math.tanh, "abs": abs}
ANGLES = {"alpha", "beta", "gamma", "theta", "phi", "varphi", "psi"}
RELATIONS = {"=": "=", r"\approx": "≈", r"\simeq": "≈", r"\cong": "≈", r"\equiv": "=", "<": "<", ">": ">", r"\lt": "<", r"\gt": ">",
             r"\le": "<", r"\leq": "<", r"\leqslant": "<", r"\ge": ">", r"\geq": ">", r"\geqslant": ">", "≤": "<", "≥": ">", "≈": "≈"}
ARROWS = {r"\Rightarrow", r"\implies", r"\Longrightarrow", r"\iff", r"\Leftrightarrow", r"\to", r"\rightarrow", "⇒", "→", r"\quad",
          r"\qquad", ";"}
DECOR = {r"\vec", r"\hat", r"\bar", r"\overline", r"\tilde", r"\mathbf", r"\boldsymbol", r"\mathit", r"\mathrm", r"\mathsf"}
OPAQUE = {r"\sum", r"\int", r"\iint", r"\iiint", r"\oint", r"\lim", r"\prod", r"\max", r"\min"}
IGNORE = re.compile(r"\\(?:left|right|displaystyle|textstyle|limits|nolimits|[bB]igg?[lrm]?)(?![A-Za-z])|\\[,;:! ]|~|&")
TOKEN = re.compile(r"\\[A-Za-z]+|\\[^A-Za-z]|\d+(?:\.\d+)?|\S")


class NoParse(Exception):
    """A formula this reader does not understand. It is left alone, never guessed."""


# ---------- reading formulas ----------
# A formula is a tree: ("num", x), ("sym", name), ("add", [..]), ("mul", [..]), ("pow", a, b), ("fn", name, a)

ONE, ZERO = ("num", 1.0), ("num", 0.0)


def tokens(tex):
    r"""\tfrac 12 is one half; \left, spaces and so on say nothing."""
    return TOKEN.findall(IGNORE.sub(" ", re.sub(r"(\\[dt]?frac)\s*(\d)\s*(\d)", r"\1{\2}{\3}", tex)))


class Reader:
    def __init__(self, tex, distances=False):
        self.toks, self.i = tokens(tex), 0
        self.distances = distances          # "d" is a length here, not a differential
        self.vectors = False

    def peek(self, k=0):
        return self.toks[self.i + k] if self.i + k < len(self.toks) else ""

    def next(self):
        self.i += 1
        return self.toks[self.i - 1] if self.i <= len(self.toks) else ""

    def group(self):
        """The tokens of {...} (or one token), without the braces."""
        if self.peek() != "{":
            return [self.next()]
        self.next()
        out, depth = [], 1
        while True:
            t = self.next()
            if not t:
                raise NoParse("braces")
            depth += (t == "{") - (t == "}")
            if not depth:
                return out
            out.append(t)

    def inside(self, toks):
        """Read a list of tokens as a formula of its own."""
        r = Reader("", self.distances)
        r.toks = toks
        tree = r.sum()
        if r.peek():
            raise NoParse(r.peek())
        self.vectors |= r.vectors
        return tree

    def whole(self):
        tree = self.sum()
        if self.peek():
            raise NoParse(self.peek())
        return tree

    def sum(self):
        terms, sign = [], 1
        if self.peek() in ("+", "-", "−"):
            sign = 1 if self.next() == "+" else -1
        while True:
            t = self.product()
            terms.append(t if sign > 0 else negative(t))
            if self.peek() not in ("+", "-", "−"):
                break
            sign = 1 if self.next() == "+" else -1
        return terms[0] if len(terms) == 1 else ("add", terms)

    def product(self):
        out, under = [self.power()], False
        while True:
            t = self.peek()
            if t in (r"\cdot", r"\times", "*", "·", "×"):
                self.next()
                out.append(self.power())
            elif t == "/":
                if under:
                    raise NoParse("a/b/c")
                self.next()
                out.append(("pow", self.power(), ("num", -1.0)))
                under = True
            elif t and (re.fullmatch(r"[^\W_]|[(\[{|∠]|\d.*", t) or t.startswith("\\") and t not in (r"\}", r"\|", r"\rangle", r"\rfloor")):
                if t == "|" and self.bars_open:
                    return self.close(out)
                if under:
                    raise NoParse("a/bc can be read in two ways")
                out.append(self.power())
            else:
                return self.close(out)

    bars_open = 0

    @staticmethod
    def close(out):
        return out[0] if len(out) == 1 else ("mul", out)

    def power(self):
        base = self.atom()
        while self.peek() == "^":
            self.next()
            exp = self.group()
            if exp in ([r"\circ"], ["°"]):
                base = ("mul", [base, ("num", math.pi / 180)])
            elif exp and all(t in (r"\prime", "'", "*") for t in exp):
                base = ("sym", self.name(base) + "'")
            else:
                base = ("pow", base, self.inside(exp))
        if self.peek() in ("°",):
            self.next()
            base = ("mul", [base, ("num", math.pi / 180)])
        return base

    @staticmethod
    def name(tree):
        if tree[0] != "sym":
            raise NoParse("a mark on something that is not a letter")
        return tree[1]

    def symbol(self, name):
        if self.peek() == "_":
            self.next()
            sub = "".join(t.strip("\\") for t in self.group() if t not in (r"\text", r"\mathrm", r"\rm", "{", "}", r"\vec"))
            name += "_" + re.sub(r"[^\w∞+-]", "", sub.replace("infty", "∞"))
        while self.peek() == "'":
            name += self.next()
        if self.peek() == "(":                           # f(x), y(-t), P(r, φ): a function, not f times x
            inner = self.toks[self.i + 1:self.toks.index(")", self.i)] if ")" in self.toks[self.i:] else []
            if "," in inner or re.fullmatch(r"-?(?:[A-Za-z]|\\[a-z]+)", "".join(inner)):
                raise NoParse("a function")
        return ("sym", name)

    def atom(self):
        t = self.next()
        if not t:
            raise NoParse("end")
        if re.fullmatch(r"\d.*", t):
            return ("num", float(t))
        if t in ("(", "[", "{"):
            out = self.sum()
            if self.next() != {"(": ")", "[": "]", "{": "}"}[t]:
                raise NoParse("brackets")
            return out
        if t in ("|", r"\lvert"):
            self.bars_open += 1
            before, self.vectors = self.vectors, False
            out = self.sum()
            self.bars_open -= 1
            if self.next() not in ("|", r"\rvert"):
                raise NoParse("bars")
            if out[0] == "sym":                          # |V| is the size of V
                self.vectors = before
                return out
            self.vectors |= before
            return ("fn", "abs", out)
        t = "\\" + UNICODE[t] if t in UNICODE else t
        if t in (r"\frac", r"\dfrac", r"\tfrac"):
            top, bottom = self.group(), self.group()
            if top[:1] in (["d"], [r"\partial"]) and bottom[:1] in (["d"], [r"\partial"]):
                return ("sym", "".join(["D:", *top, "/", *bottom]))
            return ("mul", [self.inside(top), ("pow", self.inside(bottom), ("num", -1.0))])
        if t == r"\sqrt":
            n = 2.0
            if self.peek() == "[":
                self.next()
                n = float(self.next())
                if self.next() != "]":
                    raise NoParse("root")
            return ("pow", self.inside(self.group()), ("num", 1 / n))
        if t in (r"\boxed", r"\fbox", r"\mathbin"):
            return self.inside(self.group())
        if t in (r"\underbrace", r"\overbrace"):
            out = self.inside(self.group())
            if self.peek() in ("_", "^"):
                self.next()
                self.group()
            return out
        if t[1:] in FUNCS and t[0] == "\\":
            return self.function(t[1:])
        if t == r"\pi" and self.peek() != "_":
            return ("num", math.pi)
        if t in (r"\angle", "∠"):
            letters = []
            while re.fullmatch("[A-Z]", self.peek()):
                letters.append(self.next())
            if len(letters) != 3:
                raise NoParse("angle")
            a, b, c = letters
            return ("sym", "∠" + min(a, c) + b + max(a, c))
        if t in DECOR:
            inner = self.group()
            self.vectors |= t in (r"\vec", r"\mathbf")
            if len(inner) != 1 or not re.fullmatch(r"[A-Za-z]|\\[A-Za-z]+", inner[0]):
                raise NoParse(t)
            return self.symbol(inner[0].strip("\\"))
        if t in OPAQUE:                                  # a sum or an integral: one thing with a name
            name = [t]
            depth = 0
            while self.peek() and not (depth == 0 and self.peek() in ("+", "-", ")", "]", "}")):
                depth += (self.peek() in "{([") - (self.peek() in "})]")
                name.append(self.next())
            return ("sym", "".join(name))
        if t in (r"\Delta", r"\delta", "d") and (re.fullmatch(r"[A-Za-z]", self.peek()) or self.peek()[1:] in GREEK
                                                 or self.peek() == r"\vec") and not (t == "d" and self.distances):
            if self.peek() == r"\vec":
                self.next()
                self.vectors = True
                inner = self.group()[0]
            else:
                inner = self.next()
            return self.symbol(t.strip("\\") + inner.strip("\\"))
        if re.fullmatch(r"[^\W\d_]", t):
            if t == "e" and self.peek() == "^":
                return ("num", math.e)
            return self.symbol(t)
        if t[0] == "\\" and (t[1:] in GREEK or t[1:4] == "var" and t[4:] in GREEK):
            return self.symbol(t[4:] if t[1:4] == "var" else t[1:])
        raise NoParse(t)

    def function(self, name):
        power = None
        if self.peek() == "^":
            self.next()
            power = self.inside(self.group())
        if self.peek() in ("(", "[", "{", "|"):
            arg = self.atom()
        else:                                            # sin 2α, sin ωt, sin φ₁ ω² (only φ₁ belongs to the sine)
            parts = []
            while re.fullmatch(r"\d.*", self.peek()):
                degrees = self.peek(1) in ("^", "°")
                parts.append(self.power() if degrees else ("num", float(self.next())))
                if degrees:
                    return self.powered(name, self.close(parts), power)
            if not parts or self.peek() and (re.fullmatch(r"[^\W\d_]", self.peek()) or self.peek()[1:] in GREEK
                                             or self.peek()[1:4] == "var" or self.peek() in (r"\frac", r"\dfrac", r"\pi")):
                parts.append(self.power())
                if parts[-1] in (("sym", "omega"), ("sym", "k"), ("sym", "n")) and self.peek() in ("t", "x"):
                    parts.append(self.power())
            arg = self.close(parts)
        return self.powered(name, arg, power)

    @staticmethod
    def powered(name, arg, power):
        out = ("fn", name, arg)
        if power == ("num", -1.0) and "arc" + name in FUNCS:
            return ("fn", "arc" + name, arg)
        return ("pow", out, power) if power else out


def negative(t):
    return ("num", -t[1]) if t[0] == "num" else ("mul", [("num", -1.0), *(t[1] if t[0] == "mul" else [t])])


def symbols(t):
    if t[0] == "sym":
        return {t[1]}
    if t[0] in ("add", "mul"):
        return set().union(*(symbols(x) for x in t[1]))
    return symbols(t[1]) | symbols(t[2]) if t[0] == "pow" else symbols(t[2]) if t[0] == "fn" else set()


def value(t, z):
    k = t[0]
    if k == "num":
        return t[1]
    if k == "sym":
        return z[t[1]]
    if k == "add":
        return sum(value(x, z) for x in t[1])
    if k == "mul":
        out = 1.0
        for x in t[1]:
            out *= value(x, z)
        return out
    if k == "fn":
        return FUNCS[t[1]](value(t[2], z))
    out = value(t[1], z) ** value(t[2], z)
    if isinstance(out, complex):
        raise ValueError("root of a negative number")
    return out


def size(t, z):
    """How big the terms are that are added up: the measure for "equal"."""
    if t[0] == "add":
        return sum(size(x, z) for x in t[1])
    if t[0] == "mul":
        out = 1.0
        for x in t[1]:
            out *= size(x, z)
        return out
    return abs(value(t, z))


def rename(t, names):
    if t[0] == "sym":
        return ("sym", names.get(t[1], t[1]))
    if t[0] in ("add", "mul"):
        return (t[0], [rename(x, names) for x in t[1]])
    return ("pow", rename(t[1], names), rename(t[2], names)) if t[0] == "pow" else \
        ("fn", t[1], rename(t[2], names)) if t[0] == "fn" else t


# ---------- statements: the relations of a note, in order ----------

class Statement:
    """left (=, ≈, <, >) right, and where it stands."""

    def __init__(self, left, rel, right, line, tex, vectors):
        self.left, self.rel, self.right, self.line, self.tex, self.vectors = left, rel, right, line, tex, vectors
        self.names = symbols(left) | symbols(right)
        self.fresh = True           # words stand before it (False: it comes right after another formula)
        self.in_units, self.head = False, left      # head: the first side of a chain a = b = c
        self.rough = rel == "≈"                     # an approximation
        self.words = ""

    @functools.cached_property
    def empty(self):
        """Always true (2a = a + a): nothing can follow from it."""
        return self.rel == "=" and bool(holds(self, points([], self.names)))

    def gap(self, z):
        """0 if the two sides are equal, measured by the size of the terms."""
        return self.off(z) / self.scale(z)

    def off(self, z):
        return value(self.left, z) - value(self.right, z)

    def scale(self, z):
        return max(size(self.left, z) + size(self.right, z), 1e-12)

    def renamed(self, names):
        s = Statement(rename(self.left, names), self.rel, rename(self.right, names), self.line, self.tex, self.vectors)
        s.fresh, s.words, s.in_units, s.head = self.fresh, self.words, self.in_units, rename(self.head, names)
        return s


NUMBERING = re.compile(r"\\q?quad\s*(?:\(\s*\d+\s*\)|\[\s*\?\s*\])\s*$|\\tag\*?\{[^}]*\}|\[\?\]")


def split_top(toks, at):
    """Cut a token list at the tokens in `at` that stand outside of all brackets: [(token before, piece)]."""
    out, cur, depth, mark = [], [], 0, None
    for t in toks:
        depth += (t in ("{", "(", "[")) - (t in ("}", ")", "]"))
        if depth <= 0 and t in at:
            out.append((mark, cur))
            cur, mark = [], t
        else:
            cur.append(t)
    return out + [(mark, cur)]


def relations(tex, line, distances=False):
    """All statements in one formula block. What can't be read is left out."""
    tex = NUMBERING.sub(" ", tex)
    tex = re.sub(r"\\(?:begin|end)\{(?:aligned|gathered|cases|align\*?|split)\}", " ", tex)
    tex = re.sub(r"\\(?:text|mathrm|textbf|mbox)\{[^{}]*[ ,][^{}]*\}", r" \\quad ", tex)          # words between formulas
    out, last = [], None
    for row in re.split(r"\\\\(?:\[[^\]]*\])?", tex):
        while (m := re.search(r"\\(?:boxed|fbox)\s*\{", row)):           # a frame says nothing
            depth, k = 1, m.end()
            while k < len(row) and depth:
                depth += (row[k] == "{") - (row[k] == "}")
                k += 1
            row = row[:m.start()] + " " + row[m.end():k - 1] + " " + row[k:]
        for _, piece in split_top(tokens(row), ARROWS):
            parts = split_top(piece, set(RELATIONS))
            if len(parts) < 2 and not (last and parts[0][0]):
                last = None if piece else last
                continue
            left, head = parts[0][1] or last, None
            for rel, right in parts[1:]:
                while right and right[-1] in (",", "."):
                    right = right[:-1]
                try:
                    if not left or not right:
                        raise NoParse("no side")
                    a, b = Reader("", distances), Reader("", distances)
                    a.toks, b.toks = left, trim_unit(right)
                    out.append(Statement(a.whole(), RELATIONS[rel], b.whole(), line, " ".join([*left, rel, *right]), a.vectors or b.vectors))
                    out[-1].in_units = b.toks != right     # "= 7.169 m": the number stands for a length
                    out[-1].head = head = head if head is not None and RELATIONS[rel] == "=" else out[-1].left
                except (NoParse, ValueError, RecursionError):
                    pass
                left = right
            last = parts[-1][1]
    return out


def trim_unit(toks):
    r"""7.169\,\mathrm{m} -> 7.169 (a number with its unit)"""
    if len(toks) > 1 and re.fullmatch(r"[-−]|\d.*", toks[0]):
        k = 1 if re.match(r"\d", toks[0]) else 2
        if toks[k:k + 1] and toks[k] in (r"\mathrm", r"\text", r"\rm"):
            return toks[:k]
    return toks


BLOCK = re.compile(r"\$\$(.+?)\$\$", re.S)
INLINE = re.compile(r"(?<![\\$])\$([^$\n]+)\$(?!\$)")
LINKING = re.compile(r"^(?:so|hence|thus|then|therefore|or|and|i\.?e\.?|that is|which gives|this gives|we get|gives|solving(?: for)?|"
                     r"simplif\w+|rearrang\w+|rewritten|using|from|it follows|finally|→|⇒|[-–:,.()\s]|\(\d+\)|)+$", re.I)


def statements(md, boxes=False):
    """The statements of a note in order. Callouts (gaps, notes of the AI) are not part of a solution, numbered ideas are.
    boxes: only the formulas in the other callouts (worked examples)."""
    blank = lambda m: re.sub(r"[^\n]", " ", m[0])       # the same length, so positions stay valid
    text = re.sub(r"\A---\n.*?\n---\n", blank, md, flags=re.S)
    def open_box(m):                                    # "> [!tip] Idea 20 – Taylor series": its formulas count
        first, *rest = m[0].split("\n")
        if bool(re.match(r"> ?\[!tip\] (?:Idea|Fact|Method) \d", first)) == boxes or re.match(r"> ?\[!warning\][+-]? Disputed", first):
            return blank(m)
        return "\n".join([" " * len(first)] + [" " * len(l) if re.match(r"> ?>", l) else " " + l[1:] for l in rest])
    if boxes:
        text = re.sub(r"(?m)^(?!>).+$", blank, text)
    text = re.sub(r"(?m)^>.*(?:\n>.*)*", open_box, text)
    text = re.sub(r"(?m)^[ \t]*>.*$|^\[\^[^\]]+\]:.*$", blank, text)
    distances = bool(re.search(r"\bdistance\b[^.\n]{0,40}\$d\$|\$d\$[^.\n]{0,40}\bdistance\b|(?<![\\A-Za-z])d\s*[=/}^+)-]", text))
    found, end = [], 0
    spans = [(m.start(), m.end(), m[1], True) for m in BLOCK.finditer(text)]
    covered = lambda k: any(a <= k < b for a, b, *_ in spans)
    spans += [(m.start(), m.end(), m[1], False) for m in INLINE.finditer(text) if not covered(m.start())]
    before = ""
    for a, b, tex, block in sorted(spans):
        between = re.sub(r"\[\^[^\]]*\]|!\[\[[^\]]*\]\]|(?m:^\*[^*\n]+\*$)|[*_]", " ", text[end:a])
        before += " " + between
        got = relations(tex, text.count("\n", 0, a) + 1, distances)
        for k, s in enumerate(got):
            s.block, s.span = block, (a, b)
            s.words = " ".join(before.split()) if k == 0 else ""
            s.fresh = k == 0 and not LINKING.match(s.words)
            s.heading = k == 0 and "\n#" in "\n" + before
        if got:
            before = ""
        found += got
        end = b
    return found


# ---------- numbers that fulfil the earlier lines ----------

def start(names, rng):
    return {n: rng.uniform(0.25, 1.1) if n.partition("_")[0] in ANGLES or n[0] == "∠" else rng.uniform(0.5, 1.9) for n in names}


tries_left = 10 ** 9


def solve(eqs, names, rng, fixed=None, rounds=40, flip=None, least=0.02):
    """Random numbers for `names` that fulfil all equations (Newton steps, the shortest ones), or None.
    fixed: {name: its value}; flip: a letter that starts with a negative value."""
    global tries_left
    tries_left -= 1
    if tries_left < 0:
        return None
    fixed = fixed or {}
    z, free = {**start(names, rng), **fixed}, [n for n in names if n not in fixed]
    if flip in z:
        z[flip] *= -1
    try:
        for _ in range(rounds):
            c = [e.gap(z) for e in eqs]
            if max(map(abs, c), default=0) < 1e-12:
                break
            jac = []
            for e in eqs:
                row, scale = [], e.scale(z)            # fixed while the derivative is taken, or it is 0 across a change of sign
                for n in free:
                    if n not in e.names:
                        row.append(0.0)
                        continue
                    h = 1e-6 * max(abs(z[n]), 1e-2)
                    row.append((e.off({**z, n: z[n] + h}) - e.off({**z, n: z[n] - h})) / (2 * h * scale))
                jac.append(row)
            k = len(eqs)
            a = [[sum(x * y for x, y in zip(jac[i], jac[j])) + (1e-14 if i == j else 0) for j in range(k)] + [-c[i]] for i in range(k)]
            lam = gauss(a)
            if lam is None:
                return None
            step = [sum(lam[i] * jac[i][j] for i in range(k)) for j in range(len(free))]
            most = max((abs(s) for s in step), default=0)
            damp = min(1.0, 0.4 / most) if most else 1.0
            for n, s in zip(free, step):
                z[n] += damp * s
        if max((abs(e.gap(z)) for e in eqs), default=0) > 1e-10:
            return None
    except (ArithmeticError, ValueError, KeyError):
        return None
    return None if any(abs(z[n]) < least or abs(z[n]) > 50 for n in free) else z    # a letter that became 0 proves nothing


def gauss(a):
    n = len(a)
    for i in range(n):
        p = max(range(i, n), key=lambda r: abs(a[r][i]))
        if abs(a[p][i]) < 1e-13:
            return None
        a[i], a[p] = a[p], a[i]
        for r in range(n):
            if r != i:
                f = a[r][i] / a[i][i]
                a[r] = [x - f * y for x, y in zip(a[r], a[i])]
    return [a[i][n] / a[i][i] for i in range(n)]


def condition(e):
    """("alpha", 0.0) for a line like α = 0 or L = 50 m."""
    return (e.left[1], value(e.right, {})) if e.rel == "=" and e.left[0] == "sym" and not symbols(e.right) else None


def points(eqs, more=(), want=4, tries=26, seed="s", flips=False, small=()):
    """Several solutions of the equations. flips: letters may be negative, too; small: letters that are nearly 0."""
    names = sorted(set().union(*(e.names for e in eqs), more)) if eqs else sorted(more)
    given = dict(filter(None, map(condition, eqs)))
    eqs = [e for e in eqs if not condition(e)]
    rng, out = random.Random(seed + "".join(names)), []
    for k in range(tries):
        tiny = {n: 2e-3 * v for n, v in start([n for n in names if n in small and n not in given], rng).items()}
        z = solve(eqs, names, rng, {**given, **tiny}, flip=names[k % len(names)] if flips else None, least=1e-9 if tiny else 0.02)
        if z:
            out.append(z)
            if len(out) == want:
                break
        if k == 9 and not out and not flips:
            break
    return out


def holds(s, pts, tol=1e-7):
    """Is the statement (as an equation) true in all points?  None: it can't be computed there."""
    good = 0
    for z in pts:
        try:
            if abs(s.gap(z)) > tol:
                return False
            good += 1
        except (ArithmeticError, ValueError):
            pass
    return True if good >= 3 else None


def small_parts(words, seen):
    """Letters that the text calls small: "ωR ≫ v" -> v; "small angles", "sin φ ≈ φ" -> the angles."""
    out = set()
    for m in re.finditer(r"([A-Za-z\\_{}0-9 ]+?)\s*(\\gg|\\ll|≫|≪)\s*([A-Za-z\\_{}0-9 ]+)", words):
        side = m[3] if m[2] in (r"\gg", "≫") else m[1]
        try:
            names = symbols(Reader(side.split("$")[-1]).whole())
        except NoParse:
            continue
        if len(names) == 1:
            out |= names
    if re.search(r"\\(?:sin|tan)\s*\\?(\w+)\s*(?:=|\\approx)\s*(?:\\tan\s*\\?\w+\s*\\approx\s*)?\\?\w+\s*\$|\\cos\s*\\?\w+\s*\\approx\s*1|small|approximat", words, re.I):
        out |= {n for n in seen if n.partition("_")[0] in ANGLES or n.startswith("Delta")}
    return out


def smallest(t, z):
    """The smallest term of any sum inside a formula, as a share of that sum (products are multiplied out)."""
    k = t[0]
    if k in ("num", "sym"):
        return 1.0
    if k == "fn":
        return smallest(t[2], z)
    if k == "pow":
        return min(smallest(t[1], z), smallest(t[2], z))
    if k == "mul":
        return min((smallest(x, z) for x in t[1]), default=1.0) if not any(is_zero(x) for x in t[1]) else 1.0
    parts = [abs(value(x, z)) for x in t[1]]
    big = max(parts)
    return min([p / big for p in parts if p and big] + [smallest(x, z) for x in t[1]])


def nearly(s, pts):
    """For approximations, in points with small letters: true up to terms that are much smaller than the smallest
    term written down."""
    good = 0
    for z in pts:
        try:
            a, b = value(s.left, z), value(s.right, z)
            least = smallest(s.right, z) if s.rel == "≈" else min(smallest(s.left, z), smallest(s.right, z))
            if abs(a - b) > 0.04 * least * max(abs(a), abs(b)):
                return False
            good += 1
        except (ArithmeticError, ValueError):
            pass
    return good >= 3


# ---------- the judgement ----------

def connected(target, earlier, limit=7):
    """The earlier statements that have to do with this one, the nearest first."""
    names, out = set(target.names), []
    for _ in range(3):
        for s in reversed(earlier):
            if s not in out and s.names & names and len(s.names) < 14:
                out.append(s)
        names |= set().union(*(s.names for s in out), set())
    return out[:limit]


def usable(s):
    """An equation between numbers. A sum with vectors is not one."""
    return not (s.vectors and (s.left[0] == "add" or s.right[0] == "add")) and s.names


def sets_for(s, earlier):
    """Which earlier lines to try, small sets first."""
    near = connected(s, [e for e in earlier if e.rel not in "<>" or s.rel in "<>"])
    out = []
    for k in range(1, len(near) + 1):
        out.append(near[:k])
    for i in range(1, len(near)):                      # also pairs that do not stand next to each other
        out.append([near[0], near[i]])
        out += [[near[i], near[j]] for j in range(i + 1, len(near))]
    seen, uniq = set(), []
    for group in out:
        key = frozenset(map(id, group))
        unequal = sum(e.rel in "<>" for e in group)
        # with α = 0 every mistake in a term with sin α would go unseen, so a line with α can't use it
        hides = any((c := condition(e)) and c[1] == 0 and c[0] in s.names for e in group)
        if key not in seen and not hides and unequal == (s.rel in "<>") and s.names <= set().union(*(e.names for e in group)):
            seen.add(key)
            uniq.append(group)
    return sorted(uniq, key=len)


def follows(s, group, small=frozenset()):
    """"yes" if s holds wherever the group holds; also if s is one solution of the last line (x² = 4 -> x = 2)."""
    if not s.names <= set().union(*(e.names for e in group)):
        return "unclear"                               # a letter that the earlier lines don't have
    first = pts = points(group) if not any(e.rough for e in group) else []     # rough lines do not fit exactly
    if len(pts) >= 3:
        if holds(s, pts):
            return "yes"
    if small & s.names | small & set().union(*(e.names for e in group)) and nearly(s, points(group, small=small)):
        s.rough = True
        return "yes"
    for p in group[:2] if first else ():
        rest = [e for e in group if e is not p]
        if p.rel == "=" == s.rel and p.names <= s.names | set().union(*(e.names for e in rest), set()):
            pts = points([s, *rest])
            positive = [n for n in (first[0] if first else ()) if all(z[n] > 0 for z in first)]
            pts = [z for z in pts if all(z.get(n, 1) > 0 for n in positive)]     # ω² = 9 gives ω = 3, not -3
            # p must say something that the rest does not say, or it would "confirm" any line
            if len(pts) >= 3 and holds(p, pts) and holds(p, points(rest, p.names)) is False:
                return "yes"
    return "no" if len(first) >= 3 else "unclear"


def implied(s, group):
    """For inequalities: s is true in every tried case in which the earlier one is true, and not always true anyway."""
    p = next((e for e in group if e.rel in "<>"), None)
    if s.rel not in "<>" or p is None or ZERO not in (s.left, s.right) or ZERO not in (p.left, p.right):
        return False                                   # only for "N > 0, so g + a tan α > 0"
    others, names = [e for e in group if e is not p], sorted(set().union(*(e.names for e in group), s.names))
    given = dict(filter(None, map(condition, others)))
    others, rng = [e for e in others if not condition(e)], random.Random("implied")
    defined = {e.left[1] for e in others if e.left[0] == "sym"}      # N in "N = mg cos α + ma sin α": computed, not chosen
    yes = no = 0
    for flip in (None, *(n for n in names if n not in defined)):      # all letters positive, then one of them negative
        for _ in range(16):
            chosen = {**start([n for n in names if n not in defined], rng), **({flip: -rng.uniform(0.5, 5)} if flip else {})}
            z = solve(others, names, rng, {**chosen, **given})
            try:
                if z is None:
                    continue
                first, then = truth(p, z), truth(s, z)
            except (ArithmeticError, ValueError):
                continue
            if flip is None and first != then:
                return False
            yes += first and then
            no += not first and not then
            if first != then:
                yes = no = 0
                break
        if yes >= 4 and no >= 4:
            edge = p.renamed({})                       # and it changes from true to false at the same place
            edge.rel = "="
            return bool(holds(s, points([edge, *others, *(e for e in group if condition(e))], names, flips=True)))
    return False


def truth(s, z):
    d = value(s.left, z) - value(s.right, z)
    return d < 0 if s.rel == "<" else d > 0


def direction(s, group):
    """For inequalities: False if s says the opposite of the line it comes from."""
    p = next((e for e in group if e.rel in "<>"), None)
    if s.rel not in "<>" or p is None:
        return True
    names = sorted(set().union(*(e.names for e in group), s.names))
    rng, same, total = random.Random("d"), 0, 0
    others = [e for e in group if e is not p]
    for _ in range(40):
        z = solve(others, names, rng) if others else start(names, rng)
        try:
            if z:
                same += truth(p, z) == truth(s, z)
                total += 1
        except (ArithmeticError, ValueError):
            pass
    return total < 8 or same > 0.15 * total


def terms_of(s):
    """The pieces of a statement in which one factor could be wrong: [(side, path, tree)]."""
    out = []
    for side in ("right", "left"):
        t = getattr(s, side)
        if t == ZERO:
            continue
        out.append((side, (), t))
        if t[0] == "add":
            out += [(side, (k,), x) for k, x in enumerate(t[1])]
        elif t[0] == "mul":
            for j, f in enumerate(t[1]):
                if f[0] == "add":
                    out += [(side, (j, k), x) for k, x in enumerate(f[1])]
    return out


def scaled(t, path, k):
    if not path:
        return ("mul", [("num", k), t])
    parts = list(t[1])
    parts[path[0]] = scaled(parts[path[0]], path[1:], k)
    return (t[0], parts)


NICE = [-1.0, *(s * x for s in (1, -1) for x in (2, 3, 4, 6, 8, 1 / 2, 1 / 3, 1 / 4, 1 / 6, 1 / 8, 2 / 3, 3 / 2, 3 / 4, 4 / 3,
                                                math.pi, 1 / math.pi, 2 * math.pi, 0.5 / math.pi, 4 * math.pi))]


def factor_needed(s, pts, piece):
    """The number k that this piece must be multiplied by so that the statement holds, in each point."""
    side, path, _ = piece
    out = []
    for z in pts:
        def off(k):
            a, b = s.left, s.right
            if side == "left":
                a = scaled(a, path, k)
            else:
                b = scaled(b, path, k)
            return value(a, z) - value(b, z)
        d0, d1 = off(0.0), off(1.0)                    # the statement is linear in k
        if abs(d1 - d0) < 1e-12:
            return None
        out.append(d0 / (d0 - d1))
    return out


def slip(s, group):
    """("sign" | "number" | "letter", what, the piece) if ONE factor would make s follow from the group, else None."""
    pts = points(group, want=5)
    if len(pts) < 4:
        return None
    best = None
    for piece in terms_of(s):
        try:
            ks = factor_needed(s, pts, piece)
        except (ArithmeticError, ValueError):
            continue
        if not ks or any(abs(k) < 1e-9 for k in ks):
            continue
        if all(abs(k - ks[0]) < 1e-6 * abs(ks[0]) for k in ks):
            if any(abs(ks[0] - n) < 1e-6 for n in NICE):
                found = ("sign" if abs(ks[0] + 1) < 1e-6 else "number", ks[0], piece)
                rank = 0 if found[0] == "sign" else 1
                if best is None or rank < best[0]:
                    best = (rank, found)
            continue
        for n in sorted(symbols(s.left) | symbols(s.right)):
            for p in (1, -1, 2, -2):
                try:
                    c = [k / z[n] ** p for k, z in zip(ks, pts)]
                except ArithmeticError:
                    continue
                if all(abs(x - 1) < 1e-6 for x in c) and (best is None or best[0] > 2):
                    best = (2, ("letter", n, piece))
    return best and best[1]


# ---------- units ----------

MASS, LENGTH, SECOND = (1, 0, 0), (0, 1, 0), (0, 0, 1)
NONE = (0, 0, 0)
UNITS = {"m": MASS, "M": MASS, "g": (0, 1, -2), "G": (-1, 3, -2), "rho": (1, -3, 0), "omega": (0, 0, -1), "l": LENGTH, "L": LENGTH,
         "r": LENGTH, "R": LENGTH, "h": LENGTH, "H": LENGTH, "v": (0, 1, -1), "mu": NONE,
         **{a: NONE for a in ANGLES}}
OTHER_FIELDS = re.compile(r"\b(?:voltage|current|resist\w+|capacit\w+|induct\w+|charge|electr\w+|magnet\w+|temperature|gas|photon\w*|"
                          r"wavelength|entropy|heat)\b", re.I)


def is_zero(t):
    return t[0] == "num" and t[1] == 0 or t[0] == "mul" and any(is_zero(x) for x in t[1])


class Mismatch(Exception):
    pass


def unit_of(t, known):
    """The unit (kg, m, s powers) of a formula; None if a letter in it is unknown. Mismatch if terms don't fit."""
    k = t[0]
    if k == "num":
        return NONE
    if k == "sym":
        return known.get(t[1])
    if k == "add":
        units = [(unit_of(x, known), x) for x in t[1]]
        units = [(u, x) for u, x in units if not is_zero(x)]
        known_units = [u for u, _ in units if u is not None]
        if any(u != known_units[0] for u in known_units):
            raise Mismatch(t)
        return known_units[0] if units and len(known_units) == len(units) else None
    if k == "mul":
        out = NONE
        for x in t[1]:
            u = unit_of(x, known)
            out = None if u is None or out is None else tuple(a + b for a, b in zip(out, u))
        return out
    if k == "pow":
        u, e = unit_of(t[1], known), t[2]
        if e[0] != "num":
            if u not in (None, NONE):
                raise Mismatch(t)
            return u
        return None if u is None else tuple(a * Fraction(e[1]).limit_denominator(12) for a in u)
    u = unit_of(t[2], known)
    if t[1] == "abs":
        return u
    if u not in (None, NONE):
        raise Mismatch(t)
    return NONE


def fits(s, known):
    """True, False or None (a letter with an unknown unit is in the way)."""
    try:
        a, b = unit_of(s.left, known), unit_of(s.right, known)
    except Mismatch:
        return False
    zero = is_zero(s.left) or is_zero(s.right)
    return None if a is None or b is None else True if zero else a == b


def base_name(n):
    return re.sub(r"^(?:Delta|delta|d(?=\w))", "", n.partition("_")[0].rstrip("'"))


def unit_errors(all_statements, text):
    """Statements whose units can't fit. A letter may mean something else than usual, so a line only counts as wrong
    if it stays wrong whatever unit ANY ONE of its letters has, as long as the other lines still fit."""
    if OTHER_FIELDS.search(text):
        return []
    use = [s for s in all_statements if not s.vectors and not s.in_units and (is_zero(s.left) or is_zero(s.right) or (
        symbols(s.left) and symbols(s.right)))]        # "r = 2" may be 2 of any unit
    if any(s.rel == "=" and s.left[0] == "sym" and not symbols(s.right) and not s.in_units and not is_zero(s.right)
           and UNITS.get(base_name(s.left[1]), NONE) != NONE for s in all_statements):
        return []                                      # lengths and masses without units: T = a^(3/2) can be right then
    names = set().union(*(s.names for s in use), set())
    known = {n: UNITS[base_name(n)] for n in names if base_name(n) in UNITS}
    for n in list(known):                              # "omega" as a small box etc.: numbers given in the text decide
        if re.match(r"D:|\\", n):
            known.pop(n)
    for _ in range(4):                                 # T_y = λgl/2 tells the unit of T_y if λ is known, and so on
        for s in use:
            for a, b in ((s.left, s.right), (s.right, s.left)):
                if a[0] == "sym" and a[1] not in known:
                    try:
                        u = unit_of(b, known)
                    except Mismatch:
                        continue
                    if u is not None and b != ZERO:
                        known[a[1]] = u
    bad = [s for s in use if fits(s, known) is False]
    good = [s for s in use if fits(s, known)]
    out = []
    for s in bad:
        def saved_by(n):
            """Could n have another unit, so that this line and the good lines with n all fit?"""
            for u in possible_units(s, n, known):
                other = {**known, n: u}
                if fits(s, other) is not False and all(fits(g, other) is not False for g in good if n in g.names):
                    return True
            return False
        if good and not any(saved_by(n) for n in s.names):
            out.append(s)
    return out if len(good) >= len(out) else []


def possible_units(s, n, known):
    r = [Fraction(x, 2) for x in range(-8, 9)]
    base = known.get(n, NONE)
    for i in range(3):
        for x in r:
            yield tuple(x if k == i else base[k] for k in range(3))
    for a in range(-3, 4):
        for b in range(-3, 4):
            for c in range(-3, 4):
                yield (a, b, c)


# ---------- approximations that stand on their own ----------

def wrong_sum(s):
    """3 · 4 = 15: only numbers, and the two sides differ by more than rounding. Careful, because a wrong warning costs trust:
    a unit can hide a conversion (2 · 500 = 1 kg), binary numbers look like others, 1 200 000 is read as three numbers."""
    if s.rel != "=" or s.names or s.vectors or re.match(r"[-−]? ?\S+ =", s.tex):
        return False
    numbers = re.findall(r"\d+(?:\.\d+)?", s.tex)
    if re.search(r"\d \d|\d , \d|%|\\circ|\\(?:sin|cos|tan|cot|arc\w+|log|ln|exp|bmod|pmod)\b", s.tex) or \
            all(set(n) <= {"0", "1"} for n in numbers) and any(len(n) > 1 for n in numbers):
        return False
    try:
        a, b = value(s.left, {}), value(s.right, {})
    except (ArithmeticError, ValueError, KeyError, TypeError):
        return False
    if isinstance(a, complex) or isinstance(b, complex) or not a or not b:
        return False
    last = re.search(r"= (?:[-−] )?\d+(?:\.(\d+))?(?: |$)(?!.*=)", s.tex)
    step = 10.0 ** -len(last[1] or "") if last and s.right[0] == "num" else 0.0
    whole = all("." not in n for n in numbers) and "frac" not in s.tex and "/" not in s.tex and "sqrt" not in s.tex and "^" not in s.tex
    if abs(a - b) <= (1e-9 * abs(a) if whole and max(abs(a), abs(b)) < 1000 else max(0.03 * abs(a), step if step < 1 else 0.51 * step)):
        return False
    return not s.in_units or 0.5 < abs(a / b) < 2 and abs(abs(a / b) - 1.609) > 0.01


def series(s):
    """sin x ≈ x, (1+x)^a ≈ 1 + ax: True if one small letter makes both sides agree, False if none does, None: no idea."""
    if s.rel != "≈" or not symbols(s.right) or symbols(s.left) != symbols(s.right):
        return None
    return any(nearly(s, points([], s.names, small=some)) for some in [{n} for n in sorted(s.names)] + [s.names])


# ---------- one note ----------

def other_case(s, p):
    """R in this line, r in the line before (or the other way round): probably the same length."""
    names = {n: n.swapcase() for n in s.names if len(n) == 1 and n not in p.names and n.swapcase() in p.names and n.swapcase() not in s.names}
    return s.renamed(names) if names else None


def judge(s, earlier, small, solution=True):
    """{"status": "ok" | "slip" | "new", ...}. solution: the note solves one problem, so a letter means the same thing
    everywhere. In a lesson E = σ/ε₀ and E = σ/2ε₀ are two cases, not a slip."""
    if not s.names or not usable(s):
        return {"status": "new"}
    if (own := series(s)) is not None:
        return {"status": "ok", "why": "approximation"} if own else {"status": "slip", "kind": "series", "group": []}
    if s.rel == "=" and holds(s, points([], s.names)):
        return {"status": "ok", "why": "always true", "group": []}
    earlier = [e for e in earlier if usable(e) and not e.empty]
    if any(e.left == s.left and e.right == s.right and e.rel == s.rel for e in earlier):
        return {"status": "new", "why": "repeated"}    # a wrong line that is written twice does not prove itself
    groups = sets_for(s, earlier)
    for group in groups[:24]:
        if implied(s, group):
            return {"status": "ok", "why": "step", "group": group}
        if follows(s, group, small) == "yes":
            if not s.fresh and s.block and group == [earlier[-1]] and not direction(s, group):
                return {"status": "slip", "kind": "direction", "group": group}
            return {"status": "ok", "why": "step", "group": group}
    prev = earlier[-1] if earlier else None
    if prev is None or s.rel == "≈" or not s.block or len(s.names) < 2 and len(prev.names) < 2 or any(":" in n for n in s.names):
        return {"status": "new"}
    if not s.fresh:                                    # it stands right below another formula: a rewriting of it?
        chain = [e for e in earlier if e.line == prev.line and e.head == prev.head and e.rel == prev.rel]     # V = a + b = c
        names, twin = set().union(*(e.names for e in chain)), other_case(s, prev)
        for t in filter(None, (s, twin)):
            if t is twin and follows(t, [prev], small) == "yes":
                return {"status": "ok", "why": "step", "group": [prev]}
            if t.names <= names and len(t.names) > 1 and ZERO not in (t.left, t.right):
                found = slip(t, chain)
                if found:
                    return {"status": "slip", "kind": found[0], "what": found[1], "piece": found[2], "group": [prev]}
                if t.left in (prev.left, prev.head) and t.left[0] == "sym" and t.rel == prev.rel == "=" \
                        and symbols(t.right) == symbols(prev.right):
                    return {"status": "slip", "kind": "different", "group": [prev]}
    for group in [g for g in groups if 2 <= len(g) <= 3][:12] if solution and len(s.names) > 1 else ():
        if all(e.rel == "=" and e.block for e in group) and s.rel == "=" and same_section(s, group):
            found = slip(s, group)
            if found and found[0] in ("sign", "number"):
                return {"status": "slip", "kind": found[0], "what": found[1], "piece": found[2], "group": group}
    return {"status": "new"}


def same_section(s, group):
    return all(e.section == s.section for e in group)


def inner_slip(s):
    """-(R/12)/(3/4) = R/9: both sides have the same letters and differ by a sign or a simple number."""
    if s.rel != "=" or s.left[0] == "sym" or s.right[0] == "sym" or not s.names or symbols(s.left) != symbols(s.right):
        return None
    pts = points([], s.names, want=5)
    if holds(s, pts) is not False:
        return None
    try:
        ks = [value(s.left, z) / value(s.right, z) for z in pts]
    except (ArithmeticError, ValueError):
        return None
    if all(abs(k - ks[0]) < 1e-9 * abs(ks[0]) for k in ks) and any(abs(ks[0] - n) < 1e-9 for n in NICE):
        return {"status": "slip", "kind": "sign" if abs(ks[0] + 1) < 1e-9 else "number", "what": ks[0], "piece": ("right", (), s.right), "group": []}
    return None


HINTS = {
    "sum": "Calculate this once more: the numbers do not give this result.",
    "sign": "A sign does not fit.",
    "number": "A number (a factor such as 2 or π) does not fit.",
    "direction": "The sign < or > points the other way than before.",
    "different": "The same quantity is given in two different ways.",
    "series": "The two sides do not come close to each other when the variable is small: one term is not complete.",
    "units": "The units do not fit: the terms that are added (or the two sides) are different kinds of quantities.",
}


def hint(r):
    """One sentence for him: where to look, not what the right line is."""
    if r["kind"] == "letter":
        return f"This line does not follow from the one before. Look at where ${pretty(r['what'])}$ went."
    where = "" if not r.get("group") or r["kind"] in ("units", "series", "sum") else \
        " Compare it with the line before." if len(r["group"]) == 1 else " Compare it with the lines above."
    return HINTS[r["kind"]] + where


def pretty(name):
    head, _, sub = name.partition("_")
    head = "\\" + head if head in GREEK else head
    return f"{head}_{{{sub}}}" if sub else head


MOST = 60_000          # tries per note: a long lesson with hundreds of formulas must not take minutes


def check(md, solution=True):
    """[{"line", "tex", "status": ok | slip | new, "hint", "block"}] for the statements of a note."""
    global tries_left
    tries_left = MOST
    found, out, small, section = statements(md), [], set(), 0
    for s in found:
        section += s.heading
        s.section = section
    wrong_units = set(map(id, unit_errors(found, md)))
    for k, s in enumerate(found):
        lines = "\n".join(md.split("\n")[:s.line])
        small = small_parts(lines, s.names)
        r = {"status": "slip", "kind": "sum", "group": []} if wrong_sum(s) else \
            {"status": "slip", "kind": "units", "group": []} if id(s) in wrong_units else inner_slip(s) or judge(s, [
            e for e, o in zip(found[:k], out) if o["status"] != "slip"], small, solution)
        out.append({"line": s.line, "tex": s.tex, "block": s.block, "span": s.span, **r, "hint": hint(r) if r["status"] == "slip" else ""})
    return out + [{"line": s.line, "tex": s.tex, "block": s.block, "span": s.span, "status": "slip", "kind": "sum", "group": [], "hint": HINTS["sum"]}
                  for s in statements(md, boxes=True) if wrong_sum(s)]


def main():
    for name in [a for a in sys.argv[1:] if a != "--lesson"]:
        md = Path(name).read_text(encoding="utf-8")
        rows = check(md, solution="--lesson" not in sys.argv)
        print(f"{Path(name).stem}: " + ", ".join(f"{sum(r['status'] == k for r in rows)} {k}" for k in ("ok", "new", "slip")))
        for r in rows:
            print(f"  {r['line']:4} {({'ok': '✓', 'new': '·', 'slip': '⚠'})[r['status']]} {r['tex'][:100]}" + (f"\n         {r['kind']}: {r['hint']}" if r["hint"] else ""))


if __name__ == "__main__":
    main()
