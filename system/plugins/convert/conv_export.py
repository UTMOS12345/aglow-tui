"""Note converter, stage 6: an Obsidian note (.md) -> a clean .tex and a .pdf.

    conv_export.py note.md [--out dir] [--assets dir ...]

How it works
  1. prepare()    Obsidian-only syntax (maths, [[links]], ![[images]], ==marks==, %%comments%%, #tags, HTML)
                  becomes numbered tokens, so pandoc never sees LaTeX or HTML from the note
  2. clean_math() fixes what MathJax accepts and LaTeX does not, and refuses commands that touch files
  3. pandoc + conv_filter.lua + conv_template.tex -> .tex
  4. xelatex -> .pdf; a formula that breaks the build is shown as code instead
Both programs run in a sandbox (bubblewrap, on Windows winbox.py): no network, no home folder, only one temporary folder is writable.
The .md is only read. export() never raises: problems end up in "warnings".
"""

import argparse
import base64
import binascii
import contextlib
import functools
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata
import urllib.parse
import zlib
from pathlib import Path

import machine

from . import conv_common as cc
from . import conv_fonts
from .conv_fonts import font

HERE = Path(__file__).resolve().parent
FILTER, TEMPLATE = HERE / "conv_filter.lua", HERE / "conv_template.tex"
READER = ("commonmark+pipe_tables+footnotes+task_lists+strikeout+smart+autolink_bare_uris"
          "-raw_html")   # no raw_tex, no raw_attribute: text of the note can never become a command
T0, T1 = "\ue000", "\ue001"   # a token is T0 + id + T1; these characters are removed from the note first
IMAGES = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".svg", ".avif", ".tif", ".tiff", ".heic"}
ATTACH_DIRS = ("attachments", "Attachments", "assets", "99_System/Attachments")
MAX_IMAGE = 60_000_000        # bytes
TIMEOUT = 90                  # seconds for one program run


def available():
    return {x: machine.installed(x) for x in ("pandoc", "xelatex")}


# ---------- maths ----------

# Commands that read or write files, run programs or redefine TeX. A formula with one is shown as code.
FORBIDDEN = set("""input include includeonly InputIfFileExists IfFileExists openin openout closein closeout read
readline write immediate catcode lccode uccode mathcode sfcode delcode def edef gdef xdef let futurelet long outer
global protected csname endcsname expandafter noexpand unexpanded newcommand renewcommand providecommand
DeclareMathOperator DeclareRobustCommand NewDocumentCommand RenewDocumentCommand newenvironment renewenvironment
newif newcount newdimen newtoks newread newwrite newbox special directlua latelua luaexec shipout output everypar
everymath everydisplay everyhbox everyvbox everycr everyjob everyeof afterassignment aftergroup scantokens detokenize
string meaning jobname lowercase uppercase loop repeat usepackage RequirePackage documentclass makeatletter
makeatother AtBeginDocument AtEndDocument includegraphics includepdf verbatiminput lstinputlisting VerbatimInput
inputminted hypersetup pdfliteral pdfobj XeTeXpicfile XeTeXpdffile font fontspec setmainfont setmathfont newfont
newfontfamily ExplSyntaxOn ExplSyntaxOff primitive batchmode nonstopmode scrollmode errorstopmode dump
bye stop typeout message errmessage showthe show vsize hsize textwidth linewidth setlength addtolength advance
multiply divide newpage clearpage pagebreak eject section subsection chapter footnote label ref pageref cite
bibliography verb item pagestyle thispagestyle the number romannumeral count dimen skip toks box setbox copy unhbox
unvbox insert vadjust mark ShellEscape bgroup egroup begingroup endgroup chardef mathchardef countdef dimendef skipdef
muskipdef toksdef noalign omit span""".split())
DROP = {"nonumber", "notag", "par", "allowbreak", "displaylimits"}
ENVS = set("""aligned alignedat gathered cases dcases rcases drcases array matrix pmatrix bmatrix Bmatrix vmatrix
Vmatrix smallmatrix subarray multlined""".split())
ENV_MAP = {"align": "aligned", "eqalign": "aligned", "flalign": "aligned", "split": "aligned", "gather": "gathered",
           "multline": "multlined", "alignat": "alignedat", "equation": "", "displaymath": "", "math": "",
           "eqnarray": "array"}
TEXT_CMDS = set("text textbf textit textrm textsf texttt textnormal textup textsl textmd mbox hbox fbox emph tag".split())
OLD_FONTS = {"rm": "mathrm", "bf": "mathbf", "it": "mathit", "cal": "mathcal", "sf": "mathsf", "tt": "mathtt"}
RENAME = {"R": r"\mathbb{R}", "N": r"\mathbb{N}", "Z": r"\mathbb{Z}", "Q": r"\mathbb{Q}", "C": r"\mathbb{C}",
          "Reals": r"\mathbb{R}", "reals": r"\mathbb{R}", "natnums": r"\mathbb{N}", "Complex": r"\mathbb{C}",
          "cnums": r"\mathbb{C}", "bm": r"\symbfit", "boldsymbol": r"\symbfit", "lt": "<", "gt": ">", "cr": r"\\",
          "newline": r"\\", "degree": "^{\\circ}", "ang": r"\angle", "infin": r"\infty", "empty": r"\emptyset",
          "sdot": r"\cdot", "Alpha": r"\mathrm{A}", "Beta": r"\mathrm{B}", "thetasym": r"\vartheta", "pu": r"\mathrm",
          "dv": None, "larr": r"\leftarrow", "rarr": r"\rightarrow", "lang": r"\langle", "rang": r"\rangle"}
RENAME = {k: v for k, v in RENAME.items() if v}
GREEK = dict(zip("αβγδεζηθικλμνξπρςστυφχψωϑϕϖϱϵΓΔΘΛΞΠΣΥΦΨΩ", (
    "alpha beta gamma delta varepsilon zeta eta theta iota kappa lambda mu nu xi pi rho varsigma sigma tau upsilon "
    "varphi chi psi omega vartheta phi varpi varrho epsilon Gamma Delta Theta Lambda Xi Pi Sigma Upsilon Phi Psi "
    "Omega").split()))
GREEK_NAMES = set(GREEK.values())
GREEK.update(zip("ΑΒΕΖΗΙΚΜΝΟΡΤΧο", [f"mathrm{{{c}}}" for c in "ABEZHIKMNOPTX"] + ["mathit{o}"]))
UNIMATH = {c: "\\" + n for c, n in GREEK.items()} | {
    "·": r"\cdot", "⋅": r"\cdot", "∙": r"\cdot", "•": r"\bullet", "×": r"\times", "÷": r"\div", "±": r"\pm",
    "∓": r"\mp", "−": "-", "–": "-", "—": "-", "‐": "-", "≈": r"\approx", "≃": r"\simeq", "≅": r"\cong",
    "≡": r"\equiv", "≠": r"\neq", "≤": r"\le", "≥": r"\ge", "⩽": r"\le", "⩾": r"\ge", "≪": r"\ll", "≫": r"\gg",
    "≲": r"\lesssim", "≳": r"\gtrsim", "∼": r"\sim", "∝": r"\propto", "∞": r"\infty", "∂": r"\partial",
    "∇": r"\nabla", "∫": r"\int", "∬": r"\iint", "∭": r"\iiint", "∮": r"\oint", "∑": r"\sum", "∏": r"\prod",
    "→": r"\to", "⟶": r"\longrightarrow", "←": r"\leftarrow", "↔": r"\leftrightarrow", "⇒": r"\Rightarrow",
    "⟹": r"\Longrightarrow", "⇐": r"\Leftarrow", "⇔": r"\Leftrightarrow", "↑": r"\uparrow", "↓": r"\downarrow",
    "↦": r"\mapsto", "∈": r"\in", "∉": r"\notin", "∋": r"\ni", "⊂": r"\subset", "⊃": r"\supset",
    "⊆": r"\subseteq", "⊇": r"\supseteq", "∪": r"\cup", "∩": r"\cap", "∅": r"\varnothing", "∀": r"\forall",
    "∃": r"\exists", "¬": r"\neg", "∧": r"\wedge", "∨": r"\vee", "⊥": r"\perp", "∥": r"\parallel",
    "∠": r"\angle", "…": r"\dots", "⋯": r"\cdots", "∘": r"\circ", "⊗": r"\otimes", "⊕": r"\oplus", "⊙": r"\odot",
    "⟨": r"\langle", "⟩": r"\rangle", "〈": r"\langle", "〉": r"\rangle", "⌊": r"\lfloor", "⌋": r"\rfloor",
    "⌈": r"\lceil", "⌉": r"\rceil", "‖": r"\Vert", "ℏ": r"\hbar", "ħ": r"\hbar", "ℓ": r"\ell", "ℝ": r"\mathbb{R}",
    "ℕ": r"\mathbb{N}", "ℤ": r"\mathbb{Z}", "ℚ": r"\mathbb{Q}", "ℂ": r"\mathbb{C}", "½": r"\tfrac{1}{2}",
    "¼": r"\tfrac{1}{4}", "¾": r"\tfrac{3}{4}", "⅓": r"\tfrac{1}{3}", "⅔": r"\tfrac{2}{3}", "⁄": "/", "∕": "/",
    "∴": r"\therefore", "∵": r"\because", "µ": r"\mu", "Ω": r"\Omega", "✓": r"\checkmark", "✔": r"\checkmark",
    "∗": "*", "△": r"\triangle", "′": "'", "″": "''", "’": "'", "‘": "'", "⊖": r"\ominus", "∣": r"\mid",
    "\u2009": r"\,", "\u202f": r"\,", "\u2006": r"\,", "\u2003": r"\quad", "\xa0": "~", "\u2002": r"\ ",
    "☉": r"\odot", "≔": ":=", "≜": r"\triangleq", "⋆": r"\star", "²": "^{2}"}
SUPER = dict(zip("⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾ⁿⁱ", "0123456789+-=()ni"))
SUB = dict(zip("₀₁₂₃₄₅₆₇₈₉₊₋₌₍₎ₙᵢₐₑₒₓₖₘₜ", "0123456789+-=()niaeoxkmt"))
ACCENTS = {"\u20d7": r"\vec", "\u0302": r"\hat", "\u0304": r"\bar", "\u0305": r"\bar", "\u0307": r"\dot",
           "\u0308": r"\ddot", "\u0303": r"\tilde"}
LETTER_FONTS = {"mathrm", "mathbf", "mathsf", "mathit", "mathtt", "operatorname"}   # text fonts: no italic Greek in them
MATH_TOKEN = re.compile(r"\\(?:operatorname|tag|hspace|begin|end)\*|\\[A-Za-z]+|\\[^A-Za-z]|[\s\S]")
SYMBOL_IN_TEXT = set(GREEK.values()) | {"epsilon", "phi", "times", "cdot", "circ", "pm", "to", "approx", "infty",
                                        "rightarrow", "le", "ge", "neq", "partial", "nabla", "hbar", "ell"}


class BadFormula(ValueError):
    """The formula can't be typeset; the text says why."""


def _braces(tokens, i):
    """tokens[i] is '{' (spaces before it are fine): (text inside, index after the closing brace)."""
    while i < len(tokens) and tokens[i].isspace():
        i += 1
    if i >= len(tokens) or tokens[i] != "{":
        return None, i
    depth, start = 0, i + 1
    while i < len(tokens):
        depth += {"{": 1, "}": -1}.get(tokens[i], 0)
        i += 1
        if depth == 0:
            return "".join(tokens[start:i - 1]), i
    raise BadFormula("a { is never closed")


def _environments(tex):
    """Only known maths environments: \\begin{x} would run any command named x (even \\input)."""
    open_envs = []

    def swap(m):
        kind, name = m.group(1), m.group(2).strip()
        base = name.rstrip("*")
        if kind == "begin":
            open_envs.append(name)
        elif not open_envs or open_envs.pop() != name:
            raise BadFormula(f"\\end{{{name}}} without its \\begin")
        if name in ENVS or base in ("matrix", "pmatrix", "bmatrix", "vmatrix"):
            return m.group(0)
        if base not in ENV_MAP:
            raise BadFormula(f"the environment {name[:20]!r} is not allowed in maths")
        new = ENV_MAP[base]
        return f"\\{kind}{{{new}}}" + ("{rcl}" if base == "eqnarray" and kind == "begin" else "") if new else ""

    tex = re.sub(r"\\(begin|end)\s*\{([^{}]*)\}", swap, tex)
    if open_envs:
        raise BadFormula(f"\\begin{{{open_envs[-1]}}} is never closed")
    if re.search(r"\\(begin|end)(?![A-Za-z])(?!\s*\{)", tex):
        raise BadFormula("\\begin or \\end without a name")
    return tex


def clean_math(tex, display=False, table=False):
    """LaTeX that compiles, from what Obsidian's MathJax accepts. Raises BadFormula with the reason."""
    if len(tex) > 20_000:
        raise BadFormula("the formula is far too long")
    if table:
        tex = tex.replace(r"\|", "|")            # in a table \| is Obsidian's way to write |
    if "^^" in tex:
        raise BadFormula("^^ is not allowed")
    tex = re.sub(r"\\(?:label|require)\s*\{[^{}]*\}", "", tex)
    for m in re.finditer(r"\\([A-Za-z]+)", tex):
        if m.group(1) in FORBIDDEN:
            raise BadFormula(f"\\{m.group(1)} is not allowed in a formula")
    tex = re.sub(r"\n[ \t]*(?=\n)", "", tex.strip("\n"))        # a blank line ends the formula in LaTeX
    tokens = MATH_TOKEN.findall(_environments(tex))

    out = []
    stack = [{"mode": "m", "close": 0, "font": False}]          # one entry per open group: maths or text, extra braces to close
    env = 0                                      # depth of \begin...\end
    lefts, top_break, top_amp, tags = 0, False, False, 0
    i, text_next, font_next = 0, False, False

    def put(s):
        prev = out[-1] if out else ""
        if s[:1].isalpha() and re.search(r"\\[A-Za-z]+$", prev):
            out.append(" ")
        if out and s[:1] == "\\" and len(s) > 1 and (("{" in s) or s[1:].isalpha()) and glyph:
            tail = "".join(out[-3:]).rstrip()
            if tail.endswith(("_", "^")) and "{" in s:
                s = "{" + s + "}"                # x_½ needs braces
        out.append(s)

    while i < len(tokens):
        t = tokens[i]
        i += 1
        top, glyph = stack[-1], False
        mode = top["mode"]
        if t == "{":
            stack.append({"mode": "t" if text_next else mode, "close": 0, "font": font_next or top["font"] and mode == "m"})
            text_next = font_next = False
            out.append(t)
            continue
        if not t.isspace():
            text_next = font_next = False
        if t == "}":
            if len(stack) == 1 or top["mode"] == "$":
                raise BadFormula("there is a } too many")
            stack.pop()
            out.append("}" * (top["close"] + 1))
            continue
        if t == "$":
            if mode == "t":
                stack.append({"mode": "$", "close": 0, "font": False})
            elif mode == "$":
                out.append("}" * stack.pop()["close"])
            else:
                raise BadFormula("there is a $ inside the formula")
            out.append("$")
            continue
        if re.match(r"\\[A-Za-z]", t):
            name = t[1:].rstrip("*")
            if name in ("begin", "end"):
                arg, j = _braces(tokens, i)
                env += 1 if name == "begin" else -1
                out.append(f"\\{name}{{{arg}}}")
                i = j
                if name == "begin" and arg in ("array", "subarray", "alignedat"):
                    while i < len(tokens) and tokens[i].isspace():
                        i += 1
                    if i < len(tokens) and tokens[i] == "[":
                        out.append("".join(tokens[i:i + 3]))
                        i += 3
                    spec, j = _braces(tokens, i)
                    if spec is not None:
                        if not re.fullmatch(r"[lcr|:\d\s@{}.\\,;!>-]*", spec):
                            raise BadFormula("unusual column settings in an array")
                        out.append("{" + spec.replace(":", "|") + "}")
                        i = j
                continue
            if name in DROP:
                continue
            if mode == "t":
                if name in SYMBOL_IN_TEXT:
                    out.append(f"\\ensuremath{{{t}}}")
                    continue
                text_next = name in TEXT_CMDS
                out.append(t)
                continue
            if name in OLD_FONTS:                # {\rm abc} -> {\mathrm{abc}}
                out.append(f"\\{OLD_FONTS[name]}{{")
                top["close"] += 1
                top["font"] = True
                while i < len(tokens) and tokens[i].isspace():
                    i += 1
                continue
            if name in ("left", "right"):
                lefts += 1 if name == "left" else -1
                if lefts < 0:
                    raise BadFormula("\\right without \\left")
            if name == "tag":
                arg, j = _braces(tokens, i)
                if arg is None:
                    raise BadFormula("\\tag without a number")
                tags += 1
                out.append(f"\\tag{{{arg}}}" if display and env == 0 and len(stack) == 1 else f"\\qquad\\text{{({arg})}}")
                i = j
                continue
            if name in RENAME:
                t = RENAME[name]
                if t == r"\\":
                    i -= 1
                    tokens[i] = t
                    continue
                if t.startswith("^"):            # 45^\degree and 45\degree
                    t = r"\circ" if "".join(out).rstrip().endswith("^") else t
            if top["font"] and name in GREEK_NAMES:
                t = "\\up" + name                # \mathrm{\mu F}: the upright µ
            text_next, font_next = name in TEXT_CMDS, name in LETTER_FONTS
            put(t)
            continue
        if t in (r"\(", r"\)", r"\[", r"\]"):
            raise BadFormula(f"{t} inside the formula")
        if t == r"\\" or t == "&":
            if len(stack) == 1 and env == 0:
                if t == "&":
                    top_amp = True
                else:
                    top_break = True
            if mode == "t":
                out.append(r"\&" if t == "&" else " ")
                continue
            if top["close"]:                     # \rm does not reach over a column or a line
                out.append("}" * top["close"])
                top["close"] = 0
            out.append(t)
            continue
        if t in "%#":
            out.append("\\" + t)
            continue
        if mode == "t":
            if t in "_&":
                t = "\\" + t
            elif t == "^":
                t = r"\^{}"
            elif t in SUPER or t in SUB:
                t = rf"\textsuperscript{{{SUPER[t]}}}" if t in SUPER else rf"\textsubscript{{{SUB[t]}}}"
            out.append(t)
            continue
        if ord(t[0]) < 128 or len(t) == 2:
            put(t)
            continue
        glyph = True                             # one non-ASCII character in maths
        for table_, mark in ((SUPER, "^"), (SUB, "_")):
            if t in table_:
                run = table_[t]
                while i < len(tokens) and tokens[i] in table_:
                    run += table_[tokens[i]]
                    i += 1
                after = "".join(out).rstrip()
                out.append(run if after.endswith(mark) else f"{mark}{{{run}}}")
                break
        else:
            if t in ACCENTS:
                if out and re.fullmatch(r"[A-Za-z]|\\[A-Za-z]+", out[-1]):
                    out[-1] = f"{ACCENTS[t]}{{{out[-1]}}}"
            elif t == "°":
                out.append(r"\circ" if "".join(out).rstrip().endswith("^") else r"^{\circ}")
            elif t == "√":
                m = re.match(r"\s*(\d[\d.]*|[A-Za-z]|\([^()]*\))", "".join(tokens[i:]))
                if m:
                    used, n = 0, i
                    while used < len(m.group(0)):
                        used += len(tokens[n])
                        n += 1
                    put(f"\\sqrt{{{m.group(1)}}}")
                    i = n
                else:
                    put(r"\surd")
            elif t in UNIMATH:
                put("\\up" + UNIMATH[t][1:] if top["font"] and UNIMATH[t][1:] in GREEK_NAMES else UNIMATH[t])
            elif unicodedata.category(t) in ("Cf", "Mn", "Cc"):
                pass                             # invisible characters
            else:                                # letters of other scripts: words, not symbols
                run = t
                while i < len(tokens) and (_foreign(tokens[i]) or (
                        tokens[i] in " -" and i + 1 < len(tokens) and _foreign(tokens[i + 1]))):
                    run += tokens[i]
                    i += 1
                out.append(f"{{\\text{{{run}}}}}")
    if len(stack) > 1:
        raise BadFormula("a { is never closed")
    if lefts:
        raise BadFormula("\\left without \\right")
    out.append("}" * stack[0]["close"])
    tex = "".join(out).strip()
    tex = re.sub(r"(?:\\\\(?:\[[^\]]*\])?\s*)+$", "", tex) if re.search(r"(?<!\\)(?:\\\\)+$", tex) else tex
    if top_amp or top_break:
        if display:
            kind = "aligned" if top_amp else "gathered"
            if tags:
                tex = re.sub(r"\\tag\{([^{}]*)\}", r"\\qquad\\text{(\1)}", tex)
            if re.search(r"(?<!\\)(?:\\\\)*\\\\|&", tex):
                tex = f"\\begin{{{kind}}}\n{tex}\n\\end{{{kind}}}"
        else:
            tex = re.sub(r"\\\\(?:\[[^\]]*\])?", r"\\quad ", tex).replace("&", "")
    if len(re.search(r"\\*$", tex).group(0)) % 2:
        tex += " "                               # "\ " at the end: the space belongs to the command
    return tex


def _foreign(ch):
    return len(ch) == 1 and ord(ch) > 127 and ch not in UNIMATH and ch not in SUPER and ch not in SUB \
        and ch not in ACCENTS and ch not in "°√" and unicodedata.category(ch)[0] == "L"


MATHY = re.compile(r"\\(?:frac|dfrac|tfrac|sqrt|cdot|times|text|quad|qquad|vec|int|sum|Rightarrow|"
                   + "|".join(sorted(GREEK_NAMES)) + r")(?![A-Za-z])")


def looks_like_formula(code, unlabelled=False):
    """A ```latex block that is only a formula (not a lesson about LaTeX, not a whole document).
    A block without a language must also be short and have a typical maths command."""
    if unlabelled and (not MATHY.search(code) or "=" not in code or code.strip().count("\n") > 5 or re.search(r"[;`\"\u2500-\u257f]", code)):
        return False
    return bool(code.strip()) and len(code) < 3000 and "$" not in code and not re.search(
        r"(?m)\\(documentclass|usepackage|section|subsection|chapter|item|maketitle|newcommand|def|input|include"
        r"|caption|begin\{(document|itemize|enumerate|table|tabular|figure|center|tikzpicture))|^\s*%", code)


def pieces(tex):
    """A display formula cut at its top-level \\quad / \\qquad gaps."""
    parts, cur, depth, env = [], "", 0, 0
    for t in MATH_TOKEN.findall(tex):
        depth += {"{": 1, "}": -1, r"\left": 1, r"\right": -1}.get(t, 0)
        env += {r"\begin": 1, r"\end": -1}.get(t, 0)
        if t in (r"\quad", r"\qquad") and depth == 0 and env == 0:
            parts.append(cur)
            cur = ""
        else:
            cur += t
    return [p for p in (p.strip() for p in parts + [cur]) if p]


def narrower(tex, share):
    """A too wide display formula: several lines where it has gaps, else shrunk to the line width.
    share = line width / natural width."""
    parts = pieces(tex)
    if len(parts) > 1 and r"\tag" not in tex and r"\begin{gathered}" not in tex[:20]:
        size = [len(re.sub(r"\\[A-Za-z]+|[{}_^\\\s]", lambda m: "x" if len(m.group(0)) > 2 else "", p)) + 3 for p in parts]
        room, lines, used = sum(size) * share * 0.93, [], 0
        for p, n in zip(parts, size):
            if lines and used + n <= room:
                lines[-1] += r"\qquad " + p
                used += n
            else:
                lines.append(p)
                used = n
        if len(lines) > 1:
            return "\\begin{gathered}\n" + "\\\\\n".join(lines) + "\n\\end{gathered}"
    return tex if tex.startswith(r"\fitmath") else f"\\fitmath{{{tex}}}"


# ---------- the note's text ----------

def frontmatter(text):
    """(fields, rest of the note, number of lines removed). Only simple YAML: key: value and lists."""
    m = re.match(r"---[ \t]*\n((?:.*\n)*?)(?:---|\.\.\.)[ \t]*(?:\n|\Z)", text)
    if not m or not all(re.match(r"\s*$|[ \t]|#|-|[^\s:][^:]*:", ln) for ln in m.group(1).splitlines()):
        return {}, text, 0
    meta, key = {}, None
    clean = lambda v: re.sub(r"\[\[([^\]|]*\|)?([^\]]*)\]\]", r"\2", v.strip()).strip().strip("\"'").strip()
    for line in m.group(1).splitlines():
        item = re.match(r"\s*-\s+(.*)", line)
        field = re.match(r"([^\s:#-][^:]*):\s*(.*)$", line)
        if item and key:
            meta[key] = (meta[key] if isinstance(meta[key], list) else []) + [clean(item.group(1))]
        elif field:
            key, val = field.group(1).strip().lower(), re.sub(r"\s+#\s.*$", "", field.group(2)).strip()
            if val.startswith("[") and val.endswith("]") and not val.startswith("[["):
                meta[key] = [clean(v) for v in val[1:-1].split(",") if v.strip()]
            else:
                meta[key] = clean(val)
    return meta, text[m.end():], text[:m.end()].count("\n")


KEYCAPS = {"0": "⓪", **{str(n): chr(0x245F + n) for n in range(1, 10)}, "#": "#", "*": "*"}


def normalise(text):
    """Characters LaTeX can't digest go; emoji sequences become single characters."""
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\u2028", "\n").replace("\u2029", "\n\n")
    text = re.sub("([0-9#*])\ufe0f?\u20e3", lambda m: KEYCAPS[m.group(1)], text)
    text = re.sub("[\U0001f1e6-\U0001f1ff]", lambda m: chr(ord(m.group(0)) - 0x1F1E6 + 65), text)
    text = re.sub("[\ufe0e\ufe0f\u200b-\u200f\u2060\ufeff\u202a-\u202e\u2066-\u2069\xad\U0001f3fb-\U0001f3ff\U000e0000-\U000e007f]",
                  "", text)
    return "".join(c for c in text if c in "\n\t" or not (
        unicodedata.category(c) in ("Cc", "Co", "Cs") or ord(c) & 0xFFFE == 0xFFFE or 0xFDD0 <= ord(c) <= 0xFDEF))


def md_escape(text):
    return re.sub(r"([\\`*_{}\[\]<>()#+.!|~$^=-])", r"\\\1", text)


SPECIAL = re.compile(r"\\[^\n]|`+|%%|\$|!\[\[|\[\[|!\[|\]\(|==|<|#|\^|\n|--(?=[A-Za-z])|https?://", re.S)
LEAD = r"(?:[ \t]*(?:>|(?:[-*+]|\d{1,9}[.)])(?=[ \t])))*[ \t]*"      # quote marks and list markers
FENCE = re.compile(rf"({LEAD})(`{{3,}}|~{{3,}})([^\n]*)(?:\n|\Z)")
CALLOUT = re.compile(rf"({LEAD})\[!([^\]\n|]{{1,40}})(?:\|[^\]\n]*)?\]([+-]?)[ \t]*")
INLINE_MATH = re.compile(r"\$(?![\s$])((?:\\.|[^\\$\n`]|\n(?![ \t>]*(?:\n|\Z)))+?)(?:(?<!\s)|(?<=\\ ))\$(?!\d)", re.S)
DISPLAY_MATH = re.compile(r"\$\$((?:\\.|[^\\$]|\$(?!\$))*?)\$\$", re.S)
MD_IMAGE = re.compile(r"!\[((?:[^\[\]\\]|\\.|\[[^\[\]]*\])*)\]\(\s*(<[^<>\n]*>|(?:[^()\n]|\([^()\n]*\))*?)"
                      r"(?:\s+\"([^\"\n]*)\")?\s*\)")
LINK_TARGET = re.compile(r"\]\((?:<[^<>\n]*>|[^()\s]*(?:\([^()\s]*\)[^()\s]*)*)(?:\s+\"[^\"\n]*\")?\)")
TABLE_RULE = re.compile(r"[ \t>]*\|?[ \t]*:?-+:?[ \t]*(?:\|[ \t]*:?-+:?[ \t]*)*\|?[ \t]*$")
WRAP_TAGS = {"b": "b", "strong": "b", "i": "i", "em": "i", "u": "u", "ins": "u", "mark": "mark", "s": "s", "del": "s",
             "strike": "s", "sub": "sub", "sup": "sup", "kbd": "kbd", "code": "kbd", "tt": "kbd", "small": "small"}
BREAK_TAGS = {"p", "div", "tr", "li", "ul", "ol", "table", "center", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote",
              "section", "article", "figure", "dt", "dd", "pre", "hr"}
GONE_TAGS = {"span", "font", "a", "td", "th", "tbody", "thead", "header", "footer", "figcaption", "abbr", "cite",
             "time", "label", "nav", "main", "dl", "wbr", "button", "form", "video", "audio", "source", "summary",
             "colgroup", "col", "picture", "big", "q", "input"}


class Prep:
    """Turns the note into plain Markdown plus tokens. self.store: id -> what the token stands for."""

    def __init__(self, image=None, first_line=1):
        self.store, self.warnings = {}, []
        self.image = image or (lambda name: None)     # name -> {"file", "px"} or None
        self.first_line = first_line
        self.at = 0                                   # how much of the note is before the text being scanned

    def token(self, kind, raw="", **data):
        key = str(len(self.store) + 1)
        self.store[key] = {"k": kind, "raw": raw, **data}
        return f"{T0}{key}{T1}"

    def warn(self, pos, text):
        self.warnings.append(f"line {self.first_line + self.note.count(chr(10), 0, self.at or pos)}: {text}")

    def run(self, text):
        self.note = text
        joins = hard_wraps(text)
        return self.scan(text, joins)

    # -- one kind of token each --

    def math(self, raw, body, display, pos, table=False):
        if not body.strip():
            return ""
        try:
            return self.token("m", raw, d=display, t=clean_math(body, display, table), bad=False)
        except BadFormula as e:
            self.warn(pos, f"formula shown as code, {e}: {one_line(raw)}")
            return self.token("m", raw, d=display, t="", bad=True)

    def picture(self, name, caption, width, pos, raw):
        """caption is Markdown."""
        found = self.image(name)
        if not found:
            shown = "an embedded picture" if name.startswith("data:") else name
            self.warn(pos, f"picture not found or not readable: {shown[:100]}")
            found = {"px": 0}                    # no "file": the filter draws a box
        tok = self.token("i", raw, name="picture" if name.startswith("data:") else name, w=width, **found)
        return tok + (self.token("o", n="cap") + self.sub(caption, pos) + self.token("c", n="cap") if caption else "")

    def sub(self, text, pos):
        """Scan a piece (link text, caption) that is not the note's own running text."""
        before, self.at = self.at, self.at or pos
        try:
            return self.scan(text)
        finally:
            self.at = before

    def wiki(self, inner, embed, pos, raw):
        name, *opts = [p.strip() for p in re.split(r"\\?\|", inner)]
        if name.startswith("#@") and opts:         # conv_book.py: a jump inside the same PDF
            return self.token("o", raw, n="jump", t=name[2:]) + self.sub(opts[-1], pos) + self.token("c", n="jump")
        file, _, section = name.partition("#")
        section = re.sub(r"\^\S+$", "", section).strip("# ")
        ext = Path(file).suffix.lower()
        if embed and ext in IMAGES:
            width, caption = picture_options(opts)
            return self.picture(file, md_escape(caption), width, pos, raw)
        base = file.rsplit("/", 1)[-1].removesuffix(".md")
        label = " § ".join(p for p in (base, section.replace("#", " § ")) if p) or name
        if embed:
            return self.token("e", raw, t=label, file=bool(ext) and ext != ".md" and len(ext) < 6)
        body = self.sub(opts[-1], pos) if opts and opts[-1] else md_escape(label)
        return self.token("o", n="link") + body + self.token("c", n="link")

    def html(self, s, i, prefix):
        """(replacement, index after it) for a tag at s[i], or None if it is just a < sign."""
        m = re.compile(r"<!--.*?(?:-->|\Z)", re.S).match(s, i)
        if m:
            return "", m.end()
        m = re.compile(r"<(?:https?://|mailto:)[^<>\s]+>|<[\w.+-]+@[\w.-]+>").match(s, i)
        if m:
            return m.group(0), m.end()
        m = re.compile(r"<(script|style|iframe|object|svg|noscript|template)\b[^<>]*>.*?(?:</\1\s*>|\Z)", re.S | re.I).match(s, i)
        if m:
            self.warn(i, f"<{m.group(1).lower()}> block left out")
            return "", m.end()
        m = re.compile(r"<(/?)([A-Za-z][A-Za-z0-9]*)((?:\s[^<>]*)?)/?>").match(s, i)
        if not m:
            return None
        close, name, attrs = bool(m.group(1)), m.group(2).lower(), m.group(3)
        gap = "\n" + prefix.rstrip() + "\n" + prefix
        if name == "br":
            return self.token("br", " "), m.end()
        if name in WRAP_TAGS:
            return self.token("c" if close else "o", m.group(0), n=WRAP_TAGS[name]), m.end()
        if name == "details":
            if close:
                return gap + self.token("dc") + gap, m.end()
            t = re.compile(r"[\s>]*<summary\b[^<>]*>(.*?)</summary\s*>", re.S | re.I).match(s, m.end())
            title = self.sub(re.sub(r"\s*\n[ \t>]*", " ", t.group(1)).strip(), i) if t else "Details"
            return gap + self.token("do") + title + gap, (t or m).end()
        if name == "img":
            get = lambda a: (re.search(rf"\b{a}\s*=\s*(\"[^\"]*\"|'[^']*'|[^\s\"'>]+)", attrs, re.I) or [0, ""])[1].strip("\"'")
            width = re.match(r"\d+", get("width"))
            return self.picture(urllib.parse.unquote(get("src")), md_escape(get("alt")),
                                int(width.group(0)) if width else 0, i, m.group(0)), m.end()
        if name in BREAK_TAGS:
            return self.token("br", " ") + ("• " if name == "li" and not close else ""), m.end()
        if name in GONE_TAGS:
            return " " if name in ("td", "th") else "", m.end()
        return None

    # -- the scanner --

    def scan(self, s, joins=()):
        out, i, prefix, closers, callout = [], 0, "", set(), None
        line_start = True
        while i <= len(s):
            if line_start:
                line_start = False
                got = self.block_start(s, i)
                if got:
                    text, i, prefix, callout = got
                    out.append(text)
                    if i and s[i - 1:i] == "\n" and callout is None:
                        line_start = True
                        continue
                else:
                    prefix = re.sub(r"[^\s>]", " ", re.compile(LEAD).match(s, i).group(0))
            m = SPECIAL.search(s, i)
            if not m:
                out.append(s[i:])
                break
            j, t = m.start(), m.group(0)
            out.append(s[i:j])
            i = m.end()
            before = s[j - 1:j]
            if t[0] == "\\":
                out.append(t)
            elif t[0] == "`":
                end = re.compile(rf"(?<!`)`{{{len(t)}}}(?!`)").search(s, i)
                if end and not re.search(r"\n[ \t>]*\n", s[i:end.start()]):
                    out.append(s[j:end.end()])
                    i = end.end()
                else:
                    out.append("\\`" * len(t))
            elif t == "%%":
                end = s.find("%%", i)
                if end >= 0:
                    i = end + 2
                else:
                    out.append(t)
            elif t == "$":
                text, i = self.dollar(s, j, prefix)
                out.append(text)
            elif t in ("[[", "![["):
                w = re.compile(r"\[\[([^\[\]\n]+)\]\]").match(s, i - 2)
                if w:
                    out.append(self.wiki(w.group(1), t[0] == "!", j, s[j:w.end()]))
                    i = w.end()
                else:
                    out.append(t)
            elif t == "![":
                p = MD_IMAGE.match(s, j)
                if p:
                    alt, target = p.group(1), p.group(2).strip().strip("<>").strip()
                    if not target.startswith("data:"):
                        target = urllib.parse.unquote(target)
                    first, *opts = re.split(r"\\?\|", alt)
                    width, extra = picture_options(opts)
                    caption = (first.strip() or extra) or (p.group(3) or "")
                    if re.fullmatch(r"\s*(\S+\.\w{3,4}|image|img|picture|pasted image.*|untitled)?\s*", caption, re.I):
                        caption = ""             # a file name is not a caption
                    out.append(self.picture(target, caption, width, j, p.group(0) if len(p.group(0)) < 300 else "![](…)"))
                    i = p.end()
                else:
                    out.append(t)
            elif t == "](":
                p = LINK_TARGET.match(s, j)
                out.append(p.group(0) if p else t)
                i = p.end() if p else i
            elif t[:4] == "http":
                p = re.compile(r"[^\s<>\]|]*").match(s, j)
                out.append(p.group(0))
                i = p.end()
            elif t == "==":
                if j in closers:
                    out.append(self.token("c", "==", n="mark"))
                    continue
                p = re.compile(r"==(?![\s=])((?:(?!\n[ \t>]*\n).)+?)(?<![\s=])==(?!=)", re.S).match(s, j)
                if p and before != "=":
                    closers.add(p.end() - 2)
                    out.append(self.token("o", "==", n="mark"))
                else:
                    out.append(re.compile(r"=+").match(s, j).group(0))
                    i = re.compile(r"=+").match(s, j).end()
            elif t == "<":
                got = self.html(s, j, prefix)
                out.append(got[0] if got else r"\<")
                i = got[1] if got else i
            elif t == "#":
                p = re.compile(r"#(?=[\w/-]*[^\W\d])[\w/-]+").match(s, j)
                if p and (not before or before in " \t\n(,;" or not s[i - len(prefix) - 1:j].strip(" \t>")):
                    out.append(self.token("t", p.group(0), t=p.group(0)))
                    i = p.end()
                else:
                    out.append(t)
            elif t == "^":
                p = re.compile(r"\^[A-Za-z0-9-]+[ \t]*(?=\n|\Z)").match(s, j)
                if p and (not before or before.isspace() or before == ">"):
                    i = p.end()                  # ^block-id
                else:
                    out.append(t)
            elif t == "--":
                out.append(r"\-\-" if not before or before in " \t\n(['\"" else t)
            else:                                # "\n"
                if j in joins:
                    out.append(" ")
                    i = re.compile(r"[ \t>]*").match(s, i).end()
                    continue
                out.append("\n")
                if callout is not None:
                    out.append(callout.rstrip() + "\n")   # the title is a paragraph of its own
                    callout = None
                elif self.table_ahead(s, j, i):
                    out.append(re.compile(r"[ \t>]*").match(s, i).group(0).rstrip() + "\n")
                line_start = True
        return "".join(out)

    def table_ahead(self, s, j, i):
        """The next line starts a table and the line before it is text: a blank line is needed between."""
        nxt = s[i:].split("\n", 2) if "|" in s[i:i + 2000] else []
        this = s[s.rfind("\n", 0, j) + 1:j]
        return (len(nxt) > 1 and "|" in nxt[0] and "|" in nxt[1] and TABLE_RULE.match(nxt[1])
                and this.strip(" \t>") and "|" not in this)

    def block_start(self, s, i):
        """A code fence or a callout title at a line start: (text, next index, prefix, callout prefix)."""
        m = CALLOUT.match(s, i)
        if m and ">" in m.group(1):
            prefix = re.sub(r"[^\s>]", " ", m.group(1))
            return m.group(1) + self.token("co", m.group(0)[len(m.group(1)):], t=m.group(2).strip().lower()), m.end(), prefix, prefix
        m = FENCE.match(s, i)
        if not m or (m.group(2)[0] == "`" and "`" in m.group(3)):
            return None
        quoted, fence, pos, body = ">" in m.group(1), m.group(2), m.end(), []
        while pos < len(s):
            end = s.find("\n", pos)
            end = len(s) if end < 0 else end + 1
            line = s[pos:end]
            if quoted and not line.lstrip().startswith(">"):
                break                            # the quote ended, so did the code
            pos = end
            if re.fullmatch(rf"[ \t>]*{re.escape(fence[0])}{{{len(fence)},}}[ \t]*\n?", line):
                break
            body.append(line)
        prefix = re.sub(r"[^\s>]", " ", m.group(1))
        depth = m.group(1).count(">")
        lang = m.group(3).strip().lower().split(" ")[0]
        code = "".join(unquote(ln, depth) for ln in body)
        if lang == "math" or (lang in ("latex", "tex", "katex", "") and looks_like_formula(code, lang == "")):
            return m.group(1) + self.math(code, code, True, i) + "\n", pos, prefix, None
        # "1. ```sql" with code that is not indented: Markdown would end the list (and the block) there
        width = len(m.group(1).rsplit(">", 1)[-1].expandtabs(4)) - (1 if quoted else 0)
        if width > 0 and any(ln.strip() and len(ln) - len(ln.lstrip(" ")) < width for ln in code.split("\n")):
            pad = "> " * depth + " " * width
            lines = [pad + ln if ln.strip() else pad.rstrip() for ln in code.rstrip("\n").split("\n")]
            return "\n".join([m.group(1) + fence + m.group(3), *lines, pad + fence]) + "\n", pos, prefix, None
        text = s[i:pos]
        return text if text.endswith("\n") else text + "\n", pos, prefix, None

    def dollar(self, s, j, prefix):
        depth, table = prefix.count(">"), s[s.rfind("\n", 0, j) + 1:j].lstrip(" \t>").startswith("|")
        if s.startswith("$$", j):
            m = DISPLAY_MATH.match(s, j)
            lines = m.group(1).split("\n") if m else []
            if not m or any(re.match(r"[ \t>]*(#{1,6} |```)", ln) for ln in lines[1:]) or (
                    depth and any(not ln.lstrip().startswith(">") for ln in lines[1:])):
                self.warn(j, "$$ is never closed")
                return r"\$\$", j + 2
            body = "\n".join(lines[:1] + [unquote(ln, depth) for ln in lines[1:]])
            return self.math("$$" + body + "$$", body, True, j, table), m.end()
        m = INLINE_MATH.match(s, j)
        if not m:
            return r"\$", j + 1
        body = re.sub(r"\n[ \t>]*", " ", m.group(1)) if depth else m.group(1).replace("\n", " ")
        return self.math(f"${body}$", body, False, j, table), m.end()


def unquote(line, depth):
    return re.sub(rf"^[ \t]*(?:>[ \t]?){{0,{depth}}}", "", line) if depth else line


def one_line(text, limit=70):
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def picture_options(opts):
    """['caption', '400x200'] -> (400, 'caption')"""
    width, caption = 0, ""
    for o in opts:
        m = re.match(r"\s*(\d+)(?:\s*x\s*\d+)?\s*(?:$|,)", o)
        if m:
            width = int(m.group(1))
        elif o.strip():
            caption = o.strip()
    return width, caption


BLOCK_LINE = re.compile(r"\s*(?:$|#{1,6}\s|>|[-*+]\s|\d{1,9}[.)]\s|\||```|~~~|\$\$|\[\^|\[!|<|(?:[-*_]\s*){3,}$|=+\s*$|%%|!\[)")


def hard_wraps(text):
    """Positions of the newlines inside paragraphs that were wrapped by an editor at a fixed width.
    Obsidian shows every other single newline as a line break, and so does the PDF."""
    joins, run, code, pos = set(), [], None, 0

    def finish():
        lens = [len(ln) for _, ln in run]
        width = max(lens, default=0)
        if len(run) > 1 and 55 <= width <= 120 and all(
                a + 1 + len(ln.split()[0]) > width - 1 for a, (_, ln) in zip(lens, run[1:])):
            joins.update(p for p, _ in run[:-1])
        run.clear()

    for line in text.split("\n"):
        quote = re.match(r"[ \t]*(?:>[ \t]?)*", line).group(0)
        body = line[len(quote):]
        fence = re.match(r"(`{3,}|~{3,})", body)
        if fence:
            code = None if code and body.startswith(code) else code or fence.group(1)
        starts = BLOCK_LINE.match(body)
        plain = not code and not fence and body.strip() and "$$" not in body and not body.endswith(("  ", "\\")) \
            and "<br" not in body and not re.match(r"[ \t]*(?:>[ \t]*)*\[!", line)
        if not plain or (starts and not re.match(r"\s*(?:[-*+]|\d+[.)])\s", body)):
            finish()
        else:
            if starts:                           # a list item can be wrapped too
                finish()
            run.append((pos + len(line), body.strip() if not starts else line.strip()))
        pos += len(line) + 1
    finish()
    return joins


# ---------- fonts: every character of the note must print ----------

MARKS = {"✅": r"\okmark", "✔": r"\okmark", "✓": r"\okmark", "☑": r"\okmark", "❌": r"\crossmark", "✗": r"\crossmark",
         "✘": r"\crossmark", "❎": r"\crossmark", "✖": r"\crossmark", "⚠": r"\warnmark", "➕": r"\plusmark",
         "➖": "--", "★": r"\symbolchar{2605}", "☆": r"\symbolchar{2606}", "⭐": r"\symbolchar{2605}", "🌟": r"\symbolchar{2605}", "❗": r"\textbf{!}", "❕": r"\textbf{!}",
         "❓": r"\textbf{?}", "❔": r"\textbf{?}", "➡": r"\ensuremath{\rightarrow}", "⬅": r"\ensuremath{\leftarrow}",
         "⬜": r"\symbolchar{25A1}", "⬛": r"\symbolchar{25A0}", "ʻ": "‘", "ʼ": "’", "ʹ": "'", "\u2006": r"\,",
         "\u2009": r"\,", "\u200a": r"\,", "\u202f": r"\,", "\u2011": "-", "\u2010": "-", "\u2212": r"\ensuremath{-}",
         "\u3000": r"\quad{}"}


def unicode_setup(tex, main, mono, emoji):
    """\\newunicodechar lines for the characters the main font does not have. emoji(ch) -> picture file or None."""
    have, code_have = (font(main) or ("", frozenset()))[1], (font(mono) or ("", frozenset()))[1]
    symbols = [f for f in conv_fonts.SYMBOL if font(f)]
    lines, extra = [], {}
    for ch in sorted({c for c in tex if ord(c) > 126}):
        cat = unicodedata.category(ch)
        if ch == "\xa0" or (ord(ch) in have and (ord(ch) in code_have or cat[0] == "L")):
            continue
        name = unicodedata.name(ch, "")
        if ch in MARKS:
            new = MARKS[ch]
        elif ch in SUPER or ch in SUB:
            new = rf"\textsuperscript{{{SUPER[ch]}}}" if ch in SUPER else rf"\textsubscript{{{SUB[ch]}}}"
        elif ch in UNIMATH:
            new = rf"\ensuremath{{{UNIMATH[ch]}}}"
        elif symbols and ord(ch) in font(symbols[0])[1]:
            new = rf"\symbolchar{{{ord(ch):04X}}}"
        elif cat == "Mn":
            new = ""                             # an accent no font can place
        else:
            fam = next((f for f in symbols[1:] if ord(ch) in font(f)[1]), None) or conv_fonts.other(ch)
            if fam:
                cmd = extra.setdefault(fam, r"\otherfont" + chr(65 + len(extra) % 26))
                new = rf'{{{cmd}\symbol{{"{ord(ch):04X}}}}}'
            else:
                pic = emoji(ch)
                new = rf"\emojichar{{{pic}}}" if pic else rf"\textsf{{\footnotesize[{(name or 'symbol').lower()}]}}"
        lines.append(rf"\newunicodechar{{{ch}}}{{{new}}}" + (f"  % {name.lower()}" if name else ""))
    return "\n".join([rf"\newfontfamily{cmd}{{{fam}}}" for fam, cmd in extra.items()] + lines)


# ---------- running programs ----------

def sandbox(cmd, work, timeout=TIMEOUT):
    """Run cmd in bubblewrap with `work` as /work: no network, no home folder, nothing else writable. (exit code, what it said)"""
    if machine.WINDOWS:
        return windows_sandbox(cmd, work, timeout)
    import resource
    args = ["bwrap", "--die-with-parent", "--new-session", "--unshare-all", "--clearenv",
            "--ro-bind", "/usr", "/usr", "--symlink", "usr/bin", "/bin", "--symlink", "usr/bin", "/sbin",
            "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib", "/lib64"]
    for d in ("/etc/fonts", "/etc/texmf", "/etc/ld.so.cache", "/etc/ImageMagick-7", "/etc/paperspecs", "/etc/papersize",
              "/var/lib/texmf", "/var/cache/fontconfig"):
        args += ["--ro-bind-try", d, d]
    args += ["--dev", "/dev", "--proc", "/proc", "--tmpfs", "/tmp", "--bind", str(work), "/work", "--chdir", "/work"]
    for k, v in {"HOME": "/tmp", "PATH": "/usr/bin", "LANG": "C.UTF-8", "TEXMFVAR": "/tmp/texmf-var", "openin_any": "p",
                 "openout_any": "p", "shell_escape": "f", "max_print_line": "2000"}.items():
        args += ["--setenv", k, v]

    def limits():
        resource.setrlimit(resource.RLIMIT_FSIZE, (400_000_000, 400_000_000))

    try:
        r = subprocess.run(args + list(cmd), stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout,
                           preexec_fn=limits)
        return r.returncode, (r.stdout + r.stderr).decode("utf-8", "replace")
    except subprocess.TimeoutExpired:
        return 124, f"stopped after {timeout} seconds"
    except OSError as e:
        return 127, str(e)


def windows_sandbox(cmd, work, timeout):
    """The same in the closed box of Windows. LaTeX starts a second program for the PDF, so a few are allowed."""
    import winbox
    try:
        program = machine.program(cmd[0])
        if not program:
            return 127, f"{cmd[0]} is not installed (aglow convert install)"
        env = {"openin_any": "p", "openout_any": "p", "shell_escape": "f", "max_print_line": "2000", "TEXMFVAR": "texmf-var",
               "OSFONTDIR": os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "Fonts")}
        program = winbox.allow_program(program)
        tree = Path(*program.parts[:-3])                               # …/TinyTeX/bin/windows/xelatex.exe
        latex = (tree / "texmf-dist/web2c/texmf.cnf").is_file()
        with tempfile.TemporaryFile() as said, winbox.short_name(tree) if latex else contextlib.nullcontext() as name:
            if latex:                                                  # it starts under a short name, and its own files keep their real one
                program, root = "\\".join((name, *program.parts[-3:])), tree.as_posix()
                env |= {"TEXMFROOT": root, "TEXMFCNF": f"{root};{root}/texmf-dist/web2c"}
            code = winbox.run([program, *cmd[1:]], work, stdout=said, stderr=said, seconds=timeout, memory=4096,
                              disk=400_000_000, processes=8, env=env)
            said.seek(0)
            return code, said.read(20_000_000).decode("utf-8", "replace").replace("\r\n", "\n")
    except subprocess.TimeoutExpired:
        return 124, f"stopped after {timeout} seconds"
    except OSError as e:
        return 127, str(e)


def svg_command(file, out, side=2400):
    """ImageMagick draws an SVG itself on Windows, where rsvg-convert is not to be had. It says "drawn <width>", with 200 dots for an inch."""
    return ["magick", "-background", "none", "-density", "200", f"svg:{file}", "-strip", "-format", "drawn %w\n", "-write", "info:",
            "-resize", f"{side}x{side}", "-define", "png:exclude-chunks=pHYs", "-depth", "8", f"png:{out}"]


def real_size(png, inches):
    """Write into a PNG how wide it is meant to be. LaTeX shows it in this size."""
    data = png.read_bytes()
    dots = round(int.from_bytes(data[16:20], "big") / inches / 0.0254).to_bytes(4, "big")          # for a metre
    chunk = b"pHYs" + dots + dots + b"\x01"
    png.write_bytes(data[:33] + (9).to_bytes(4, "big") + chunk + zlib.crc32(chunk).to_bytes(4, "big") + data[33:])


def is_image(data):
    head = data[:400].lstrip()
    return (data.startswith((b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff", b"GIF8", b"BM", b"II*\0", b"MM\0*"))
            or data[:4] == b"RIFF" and data[8:12] == b"WEBP" or data[4:8] == b"ftyp"
            or head.startswith((b"<svg", b"<?xml", b"<!--", b"<!DOCTYPE svg")) and b"<svg" in data[:4000])


class Pictures:
    """Finds the note's pictures and puts clean copies into the output's picture folder."""

    def __init__(self, note, assets, work, folder):
        self.note, self.work, self.folder, self.done, self.names = note, work, folder, {}, set()
        vault = next((d for d in note.parents if (d / ".obsidian").is_dir()), None)
        self.near = [note.parent, *(note.parent / d for d in ATTACH_DIRS)]
        if vault:
            self.near += [vault, *(vault / d for d in ATTACH_DIRS)]
        self.assets = [Path(a).expanduser() for a in assets]
        self.roots = [note.parent if not vault else vault, *self.assets]

    def __call__(self, name):
        if name not in self.done:
            try:
                self.done[name] = self.fetch(name)
            except (OSError, cc.Refused, ValueError):
                self.done[name] = None
        return self.done[name]

    def find(self, name):
        if re.match(r"[a-z][a-z0-9+.-]+:", name, re.I) and not name.startswith("file://"):      # (one letter is a disk of Windows)
            return None                          # never fetched from the web
        path = machine.from_link(name[7:]) if name.startswith("file://") else Path(name)
        if path.suffix.lower() not in IMAGES:
            return None
        if path.is_absolute():
            tries = [path] if any(path.resolve().is_relative_to(r.resolve()) for r in self.roots) else []
        else:
            tries = [d / p for p in dict.fromkeys((path, Path(path.name))) for d in (*self.assets, *self.near)]
        for p in tries:
            try:
                p = cc.guard(p)
            except cc.Refused:
                continue
            if p.is_file():
                return p
        return self.walk(path.name) if not path.is_absolute() else None

    def walk(self, name):
        """Subfolders of the assets folders (never private or hidden ones)."""
        for root in self.assets:
            for folder, dirs, files in os.walk(root):
                dirs[:] = sorted(d for d in dirs if not d.startswith(".") and not cc.qwen.is_private(Path(folder) / d))
                if name in files:
                    return cc.guard(Path(folder) / name)
        return None

    def fetch(self, name):
        if name.startswith("data:"):
            m = re.match(r"data:image/[\w.+-]+;base64,([A-Za-z0-9+/=\s]+)$", name)
            data, stem = base64.b64decode(m.group(1)) if m else b"", "embedded"
        else:
            p = self.find(name)
            if not p or p.stat().st_size > MAX_IMAGE:
                return None
            data, stem = p.read_bytes(), p.stem
        if not is_image(data):
            return None
        return self.store(data, stem)

    def store(self, data, stem):
        """A fresh copy without metadata (photos carry GPS data), turned upright, in a format LaTeX reads.
        (8 bits for a colour: from a transparent PNG with 16 bits LaTeX makes a picture with holes, and says nothing.)"""
        base = cc.slug(stem)
        name = next(n for n in (base, *(f"{base}-{k}" for k in range(2, 999))) if n not in self.names)
        folder = self.work / self.folder
        folder.mkdir(exist_ok=True)
        (self.work / "picture.in").write_bytes(data)
        jpg = data.startswith(b"\xff\xd8")
        svg = b"<svg" in data[:4000] and not jpg
        ext = ".jpg" if jpg else ".pdf" if svg and not machine.WINDOWS else ".png"
        out = f"{self.folder}/{name}{ext}"
        if svg and machine.WINDOWS:
            cmd = svg_command("picture.in", out)
        elif svg:
            cmd = ["rsvg-convert", "-f", "pdf", "-o", out, "picture.in"]
        else:
            cmd = ["magick", "picture.in[0]", "-auto-orient", "-strip", "-resize", "2400x3200>",
                   *(["-quality", "90"] if jpg else ["-depth", "8"]), out]
        code, said = sandbox(cmd, self.work)
        target = self.work / out
        holes = data.startswith(b"\x89PNG") and data[24:26] in (b"\x10\x04", b"\x10\x06")
        if code == 127 and data[:4] in (b"\x89PNG", b"\xff\xd8\xff\xe0") and not holes:
            target.write_bytes(data)             # no ImageMagick: the original will do
        (self.work / "picture.in").unlink()
        if not target.is_file() or not target.stat().st_size:
            return None
        self.names.add(name)
        if svg and (drawn := re.search(r"^drawn (\d+)", said, re.M)):
            real_size(target, int(drawn.group(1)) / 200)
        return {"file": out, "px": 0 if svg else pixels(target)}

    def emoji(self, ch):
        fam = next((f for f in conv_fonts.EMOJI if font(f) and ord(ch) in font(f)[1]), None)
        out = f"{self.folder}/emoji-{ord(ch):x}.png"
        if (self.work / out).is_file():
            return out
        if not fam:
            return None
        (self.work / self.folder).mkdir(exist_ok=True)
        code, _ = sandbox(["magick", "-background", "none", f'pango:<span font="{fam} 72">{ch}</span>', "-strip",
                           "-depth", "8", out], self.work)
        return out if code == 0 and (self.work / out).is_file() else None


def pixels(path):
    """Width in pixels of a PNG or JPEG."""
    data = path.read_bytes()
    if data.startswith(b"\x89PNG"):
        return int.from_bytes(data[16:20], "big")
    i = 2
    while i + 9 < len(data) and data[i] == 0xFF:
        if data[i + 1] in (0xC0, 0xC1, 0xC2):
            return int.from_bytes(data[i + 7:i + 9], "big")
        i += 2 + int.from_bytes(data[i + 2:i + 4], "big")
    return 0


# ---------- building ----------

def tex_error(log):
    """(line in the .tex or 0, short message) of the first error in a TeX log."""
    gone = re.search(r"LaTeX Error: File [`']([^']+)' not found", log)
    if gone:
        return 0, f"the LaTeX file {gone.group(1)} is not installed"
    m = re.search(r"^[^\s:]*\.tex:(\d+): (.*)$", log, re.M)
    if not m:
        m2 = re.search(r"^! (.*)$", log, re.M)
        return 0, m2.group(1).strip() if m2 else "xelatex stopped without a clear message"
    line, msg = int(m.group(1)), m.group(2).strip()
    seen = re.search(rf"^l\.{line} (.*)$", log[m.end():], re.M)
    if "Undefined control sequence" in msg and seen:
        cmd = re.findall(r"\\[A-Za-z@]+", seen.group(1))
        msg = f"unknown command {cmd[-1]}" if cmd else msg
    if re.match(r"\s*==> Fatal error", msg):
        msg = "xelatex stopped with a fatal error"
    return line, msg[:200]


class Build:
    def __init__(self, work, store, fields, pictures):
        self.work, self.store, self.fields, self.pictures = work, store, fields, pictures
        self.main, self.mono, self.symbol = map(conv_fonts.pick, (conv_fonts.MAIN, conv_fonts.MONO, conv_fonts.SYMBOL))

    def render(self, md):
        """Markdown with tokens -> LaTeX. Raises RuntimeError with pandoc's message."""
        (self.work / "note.md").write_text(md, encoding="utf-8")
        cc.write_json(self.work / "store.json", {"tokens": self.store, "fields": self.fields})
        shutil.copyfile(FILTER, self.work / "filter.lua")
        shutil.copyfile(TEMPLATE, self.work / "template.tex")
        code, log = sandbox(["pandoc", "--sandbox", "-f", READER, "-t", "latex", "--standalone", "--wrap=auto",
                             "--columns=100", "--template=template.tex", "--lua-filter=filter.lua",
                             *conv_fonts.for_latex("main", self.main), *conv_fonts.for_latex("mono", self.mono), *conv_fonts.for_latex("symbol", self.symbol),
                             *(["-V", "nohyphens=true"] if self.fields.get("nohyphens") else []),
                             *(["-V", "book=true"] if self.fields.get("book") else []),
                             "-o", "note.tex", "note.md"], self.work)
        if code or not (self.work / "note.tex").is_file():
            raise RuntimeError(f"pandoc failed: {one_line(log, 300)}")
        tex = (self.work / "note.tex").read_text(encoding="utf-8")
        packages = "".join(f"\\usepackage{{{p}}}\n" for p, pat in {
            "mhchem": r"\\ce\b", "cancel": r"\\[bx]?cancel\b", "braket": r"\\(bra|ket|braket|Braket|Bra|Ket)\b"}.items()
            if re.search(pat, tex) and has_package(p))
        packages = packages.replace(r"\usepackage{mhchem}", r"\usepackage[version=4]{mhchem}")
        head, _, body = tex.partition(r"\begin{document}")
        # a blank line before a formula would start an empty line of text: only a formula after text or a formula
        body = re.sub(r"(?m)^(?!\\(?:begin|end|item|section|subsection|subsubsection|paragraph|par|notefigure|figurepair|missingfigure|noteitem"
                      r"|tableofcontents|vspace|noterule|spot)\b)(\S.*)\n\n(?=\\\[$)", r"\1\n", body)
        chars = unicode_setup(body, self.main, self.mono, self.pictures.emoji)
        return head.replace("%AGLOW-PACKAGES%\n", packages).replace("%AGLOW-CHARACTERS%\n", chars + "\n" if chars else "") \
            + r"\begin{document}" + body

    def xelatex(self, name, *flags):
        return sandbox(["xelatex", "-no-shell-escape", "-interaction=nonstopmode", "-file-line-error", *flags, name], self.work)

    def run(self, *flags):
        """(ok, log) of one xelatex run on build.tex."""
        code, out = self.xelatex("build.tex", "-halt-on-error", *flags)
        log = self.work / "build.log"
        text = log.read_text(encoding="utf-8", errors="replace") if log.is_file() else out
        driver = re.search(r"^xdvipdfmx:fatal: .*$", out, re.M)
        if code in (124, 127) or driver:
            text = f"! {driver.group(0) if driver else out}\n"
        elif code and not log.is_file():                          # it did not even begin: its last words, or the number Windows gives
            said = [x.strip() for x in out.splitlines() if x.strip()]
            text = f"! xelatex did not start ({code & 0xFFFFFFFF:#x}): {' / '.join(said[-3:])[-300:] or 'it said nothing'}\n"
        return code == 0, text

    def draft(self, tex):
        """First run: finds errors and lines that are too wide, and collects the page references."""
        for old in self.work.glob("build.*"):
            old.unlink()
        (self.work / "build.tex").write_text(tex, encoding="utf-8")
        return self.run("-no-pdf")

    def final(self):
        ok, log = self.run()
        return ok and (self.work / "build.pdf").is_file(), log

    def bad_formulas(self, tex):
        """Typeset every formula on its own and return the ids of those that give an error."""
        lines = [tex.partition(r"\begin{document}")[0], r"\begin{document}"]
        for key, tok in self.store.items():
            if tok["k"] == "m" and not tok["bad"]:
                body = f"\\[{tok['t']}\\]" if tok["d"] else f"\\({tok['t']}\\)"
                lines += [f"\\typeout{{FORMULA {key}}}", f"\\setbox0\\vbox{{{body}\\par}}", ""]
        lines += [r"\typeout{FORMULA 0}", r"\end{document}"]
        (self.work / "probe.tex").write_text("\n".join(lines), encoding="utf-8")
        self.xelatex("probe.tex", "-no-pdf")
        try:
            log = (self.work / "probe.log").read_text(encoding="utf-8", errors="replace")
        except OSError:
            return {}
        bad = {}
        for part in re.split(r"^FORMULA ", log, flags=re.M)[1:]:
            key = part.split("\n", 1)[0].strip()
            if key in self.store and re.search(r"^[^\s:]*\.tex:\d+: |^! ", part, re.M):
                bad[key] = tex_error(part)[1]
        return bad

    def too_wide(self, tex, log):
        """Rewrites display formulas that stick out of the page. True if something changed."""
        lines, changed = tex.split("\n"), False
        room = self.fields.get("width", 455) - 15
        for m in re.finditer(r"^Overfull \\hbox \(([\d.]+)pt too wide\) detected at line (\d+)", log, re.M):
            over, end = float(m.group(1)), int(m.group(2)) - 1
            if over < 2 or end >= len(lines) or not lines[end].startswith("\\]"):
                continue
            start = next((k for k in range(end, -1, -1) if lines[k] == "\\["), end)
            text = "\n".join(l for l in lines[start + 1:end] if not l.startswith("\\tag*{\\"))
            for tok in self.store.values():
                if tok["k"] == "m" and tok["d"] and tok["t"].strip() == text.strip():
                    tok["t"] = narrower(tok["t"], room / (room + over))
                    changed = True
        return changed


def how(package):
    return " (aglow convert install)" if machine.WINDOWS else f" (pacman package: {package})"


@functools.lru_cache(maxsize=None)
def has_package(name):
    try:
        return subprocess.run([machine.tool("kpsewhich"), f"{name}.sty"], capture_output=True, timeout=60).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def is_english(text):
    """English hyphenation would cut words of other languages in the wrong places."""
    words = re.findall(r"[^\W\d_]+", re.sub(r"```.*?```|\$[^$]*\$", " ", text, flags=re.S).lower())
    common = sum(w in {"the", "of", "and", "is", "to", "a", "in", "it", "for", "that", "with", "on", "are"} for w in words)
    return len(words) < 30 or common / len(words) > 0.08


def note_fields(meta, stem, text):
    flat = lambda v: " ".join((", ".join(v) if isinstance(v, list) else str(v or "")).split())
    tags = meta.get("tags") or meta.get("tag") or []
    if isinstance(tags, str):
        tags = re.split(r"[,\s]+", tags)
    return {"title": re.sub(r"(?<=[^\W\d_])'(?=[^\W\d_])", "’", " ".join(stem.split())), "date": next((flat(meta[k]) for k in ("date", "created", "converted") if meta.get(k)), ""),
            "tags": [t.lstrip("#") for t in tags if t.strip("# ")],
            "about": [[k.capitalize(), flat(meta[k])] for k in ("source", "checked", "reader") if meta.get(k)],
            "nohyphens": not is_english(text)}


def save(work, out, stem, folder, tex, pdf, warnings):
    """Copy the results into the output folder. A .tex that was edited by hand is kept under another name."""
    out.mkdir(parents=True, exist_ok=True)
    target = out / f"{stem}.tex"
    mark = lambda t: f"% aglow-check: {binascii.crc32(t.rstrip().encode()):08x}\n"
    if target.is_file():
        old = target.read_text(encoding="utf-8", errors="replace")
        body, _, last = old.rpartition("% aglow-check: ")
        if not body or mark(body) != "% aglow-check: " + last:
            keep = next(p for p in (out / f"{stem} (edited{n}).tex" for n in ("", *(f" {k}" for k in range(2, 999))))
                        if not p.exists())
            target.rename(keep)
            warnings.append(f"the old {target.name} had been changed by hand; it is kept as {keep.name}")
    if (work / folder).is_dir():
        shutil.copytree(work / folder, out / folder, dirs_exist_ok=True)
    tex = tex.rstrip() + "\n\n"
    target.write_text(tex + mark(tex), encoding="utf-8")
    if pdf:
        tmp = out / f"{stem}.pdf.tmp"
        shutil.copyfile(pdf, tmp)
        machine.replace(tmp, out / f"{stem}.pdf")
        return str(target), str(out / f"{stem}.pdf")
    if (out / f"{stem}.pdf").exists():
        warnings.append(f"{stem}.pdf in the folder is from an earlier export")
    return str(target), None


def export(md_path, out_dir, assets=(), book=None):
    """One note -> {"ok", "tex", "pdf", "warnings"}; tex and pdf are paths or None.
    book: what conv_book.py adds for a whole notebook in one file."""
    warnings = []
    result = {"ok": False, "tex": None, "pdf": None, "warnings": warnings}
    try:
        note, out = cc.guard(md_path), cc.guard(out_dir)
        text = normalise(note.read_text(encoding="utf-8", errors="replace"))
        have = available()
        if not have["pandoc"]:
            warnings.append(f"pandoc is not installed, so there is no .tex or .pdf{how('pandoc-cli')}")
            return result
        if not (machine.WINDOWS or machine.installed("bwrap")):
            warnings.append("bubblewrap is not installed; notes are only converted inside its sandbox")
            return result
        with tempfile.TemporaryDirectory(prefix="aglow-export-") as tmp:
            _export(note, out, assets, text, Path(tmp), have["xelatex"], result, book)
    except (cc.Refused, OSError, RuntimeError) as e:
        warnings.append(str(e))
    return result


def too_tall(log):
    """True if something in the log of a build does not fit on a page."""
    return ("upper box part has become overfull" in " ".join(log.split())
            or any(float(x) > 10 for x in re.findall(r"^Overfull \\vbox \(([\d.]+)pt too high\)", log, re.M)))


def _export(note, out, assets, text, work, can_compile, result, book=None):
    warnings, stem = result["warnings"], note.stem
    folder = cc.slug(stem) + ("" if stem.isascii() else f"-{binascii.crc32(stem.encode()):08x}") + "_files"
    meta, body, skipped = frontmatter(text)
    pictures = Pictures(note, assets, work, folder)
    prep = Prep(pictures, skipped + 1)
    md = prep.run(body)
    warnings += prep.warnings
    build = Build(work, prep.store, note_fields(meta, stem, body), pictures)
    if book:
        photos = [{**p, "file": found["file"]} for p in book["photos"] if (found := pictures(p["name"]))]
        build.fields.update(width=246, book={**book, "photos": photos})
    tex = build.render(md)
    if not can_compile:
        warnings.append(f"xelatex is not installed, so there is only the .tex{how('texlive-xetex')}")
        result["tex"], _ = save(work, out, stem, folder, tex, None, warnings)
        return

    good, probed, forced, fitted, fields = None, False, False, 0, build.fields
    for _ in range(10):
        ok, log = build.draft(tex)
        if ok and not (good or forced) and too_tall(log) and fields.get("open") is not False:
            # perhaps only a box inside a box: draw callouts without boxes, and go back if that does not help
            fields["open"] = "open" not in fields
            tex = build.render(md)
            continue
        if ok:
            good = tex
            if fitted < 3 and build.too_wide(tex, log):
                fitted += 1
                tex = build.render(md)
                continue
            break
        if not forced and re.search(r"too many pages|stopped after \d+ seconds", log):
            forced = fields["open"] = True       # a box that no page can hold
            tex = build.render(md)
            continue
        if good:                                 # a layout fix went wrong: back to the version that worked
            tex = good
            ok, log = build.draft(tex)
            break
        bad = {} if probed else build.bad_formulas(tex)
        probed = True
        if not bad:
            break
        for key, why in bad.items():
            tok = prep.store[key]
            tok["bad"] = True
            warnings.append(f"formula shown as code, {why}: {one_line(tok['raw'])}")
        tex = build.render(md)
    if ok and book:
        ok, log = build.run("-no-pdf")           # the contents list has moved the pages
    if ok:
        ok, log = build.final()
    result["ok"] = ok
    if ok:
        for ch in dict.fromkeys(re.findall(r"Missing character: There is no (\S+)", log)):
            warnings.append(f"no font has the character {ch}; it is missing in the PDF")
        if too_tall(log):
            warnings.append("something (a formula, a table row or a picture) is taller than a page and is cut off at the bottom")
    else:
        line, msg = tex_error(log)
        near = tex.split("\n")[line - 1].strip() if 0 < line <= tex.count("\n") + 1 else ""
        warnings.append(f"no PDF: {msg}" + (f" (line {line} of the .tex: {one_line(near, 80)})" if near else ""))
    result["tex"], result["pdf"] = save(work, out, stem, folder, tex, work / "build.pdf" if ok else None, warnings)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="aglow convert export", description="Export an Obsidian note to .tex and .pdf")
    ap.add_argument("note")
    ap.add_argument("--out", default=".", help="output folder (default: the current folder)")
    ap.add_argument("--assets", action="append", default=[], help="folder with pictures (can be given more than once)")
    a = ap.parse_args(argv)
    r = export(a.note, a.out, a.assets)
    for w in r["warnings"]:
        print("warning:", w, file=sys.stderr)
    for path in (r["tex"], r["pdf"]):
        if path:
            print(path)
    return 0 if r["ok"] else 1
