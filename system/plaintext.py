"""Formulas and Markdown as plain text for the terminal."""

import re

FUNCS = {"sin": "sin", "cos": "cos", "tan": "tan", "cot": "cot", "ln": "log", "exp": "exp", "arctan": "atan",
         "arcsin": "asin", "arccos": "acos", "sinh": "sinh", "cosh": "cosh", "tanh": "tanh"}
GREEK = dict(zip("alpha beta gamma delta epsilon zeta eta theta kappa lambda mu nu xi pi rho sigma tau phi chi "
                 "psi omega".split(), "αβγδεζηθκλμνξπρστφχψω"))
GREEK |= {"varepsilon": "ε", "varphi": "φ", "vartheta": "θ", "Delta": "Δ", "Omega": "Ω", "Phi": "Φ",
          "Sigma": "Σ", "Lambda": "Λ", "Gamma": "Γ", "Theta": "Θ", "Psi": "Ψ"}


SIGNS = {"times": "×", "cdot": "·", "cdots": "…", "ldots": "…", "dots": "…", "leq": "≤", "le": "≤", "leqslant": "≤", "geq": "≥", "ge": "≥",
         "geqslant": "≥", "neq": "≠", "ne": "≠", "approx": "≈", "sim": "~", "simeq": "≃", "equiv": "≡", "propto": "∝", "ll": "≪", "gg": "≫",
         "pm": "±", "mp": "∓", "to": "→", "rightarrow": "→", "Rightarrow": "⇒", "implies": "⇒", "Leftrightarrow": "⇔", "iff": "⇔",
         "infty": "∞", "in": "∈", "notin": "∉", "cap": "∩", "cup": "∪", "subset": "⊂", "subseteq": "⊆", "emptyset": "∅", "varnothing": "∅",
         "mid": "|", "perp": "⊥", "parallel": "∥", "angle": "∠", "circ": "°", "degree": "°", "partial": "∂", "nabla": "∇", "int": "∫",
         "sum": "Σ", "prod": "Π", "div": "÷", "forall": "∀", "exists": "∃", "neg": "¬", "land": "∧", "lor": "∨", "oplus": "⊕", "hbar": "ℏ",
         **{x: x for x in ("log", "lim", "max", "min", "gcd", "mod", "det", "sec", "csc")}}


def plain(tex):
    """LaTeX -> plain text for a search or a short report line (not exact maths)."""
    s, old = tex, None
    while s != old:
        old = s
        s = re.sub(r"\\(?:mathrm|text|mathbf|rm)\{([^{}]*)\}", r"\1", s)
        s = re.sub(r"\\[dt]?frac\{([^{}]*)\}\{([^{}]*)\}", r"(\1)/(\2)", s)
        s = re.sub(r"\\sqrt\{([^{}]*)\}", r"√(\1)", s)
        s = re.sub(r"([_^])\{([^{}]*)\}", r"\1\2", s)
    s = re.sub(r"\\[,;:! ]", " ", s).replace("^\\circ", "°")
    s = re.sub(r"\\([A-Za-z]+)", lambda m: GREEK.get(m[1]) or SIGNS.get(m[1]) or (m[1] if m[1] in FUNCS else " "), s)
    return " ".join(re.sub(r"[\\{}$]", "", s).split())


def readable(tex):
    """LaTeX -> plain text, for the terminal."""
    tex = re.sub(r"\s*\(topic: [^()]*(?:\([^()]*\)[^()]*)*\)", "", str(tex))     # context that the checker adds for itself
    return plain(tex)


def preview(md):
    """A draft for the dashboard: no frontmatter, formulas as plain text, short footnote marks."""
    body = re.sub(r"\A---\n.*?\n---\n", "", md, count=1, flags=re.S)
    body = re.sub(r"(?m)^((?:> ?)*)\$\$\n(.*?)\n(?:> ?)*\$\$$", lambda m: f"{m[1]}**{readable(m[2].replace('> ', ' '))}**",
                  body, flags=re.S)
    body = re.sub(r"\$([^$\n]+)\$", lambda m: readable(m[1]), body)
    body = re.sub(r"(?m)^\[\^c(\d+)\]:", r"- \1:", body)
    return re.sub(r"\[\^c(\d+)\]", r"[\1]", body)
