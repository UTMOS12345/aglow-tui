"""Makes a PDF of a note with everything in it that can go wrong on another system: fonts, signs, formulas, a picture. a_note.py <folder>"""

import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "system"), str(ROOT / "system/plugins/convert/tests")]
import pack  # noqa: E402, F401
import machine  # noqa: E402
from aglow_plugin_convert import conv_check, conv_export  # noqa: E402

NOTE = """---
tags: [physics]
---
# Plates in a field

Text **bold** *italic* ***both*** `code → x` ✅ ⚠️ ➕ → 你好 😀 oʻzbek 10⁻⁷ Привет

$$E=\\frac{\\sigma}{2\\varepsilon_0}\\qquad \\mathbb{R}\\ \\mathcal{L}$$

Water $\\ce{H2O}$, gone $\\cancel{x}$, state $\\bra{a}$.

![[drawing.svg]]

> [!note] A box
> with text

```python
print('hello')  # ✓
```

| a | b |
|---|---|
| 1 | 2 |

- [ ] to do
- [x] done
"""
SVG = ('<svg xmlns="http://www.w3.org/2000/svg" width="300" height="120"><rect x="10" y="10" width="280" height="100" fill="none" stroke="black"/>'
       '<circle cx="80" cy="60" r="30" fill="steelblue"/><text x="130" y="66" font-size="20">a drawing</text></svg>')

out = Path(sys.argv[1]).resolve()
out.mkdir(parents=True, exist_ok=True)
(out / "Plates.md").write_text(NOTE, encoding="utf-8")
(out / "drawing.svg").write_text(SVG, encoding="utf-8")
print(subprocess.run([machine.tool("magick"), "-version"], capture_output=True, text=True, encoding="utf-8").stdout)
t = time.time()
r = conv_export.export(out / "Plates.md", out / "made")
print(f"{time.time() - t:.0f} s", r)
for _ in range(2):
    t = time.time()
    maths = conv_check.run_script("from sympy import *\nx = symbols('x')\nprint(integrate(x**2, (x, 0, 3)))")
    print(f"{time.time() - t:.1f} s", maths)
text = subprocess.run([machine.tool("pdftotext"), "-layout", r["pdf"] or "none", "-"], capture_output=True, text=True, encoding="utf-8").stdout
print(text)
lost = [w for w in ("bold", "code → x", "Привет", "oʻzbek".replace("ʻ", "‘"), "你好", "hello", "to do") if w not in text]
print("missing in the PDF:", lost)
blue = 0                                                    # the ball of the drawing on the finished page
if r["pdf"]:
    subprocess.run([machine.tool("pdftoppm"), "-r", "72", "-singlefile", r["pdf"], str(out / "page")], check=True)
    page = (out / "page.ppm").read_bytes()
    dots = page[len(page) % 3:]
    blue = sum(abs(dots[i] - 70) + abs(dots[i + 1] - 130) + abs(dots[i + 2] - 180) < 30 for i in range(0, len(dots) - 2, 3))
print("blue dots of the drawing:", blue)
sys.exit(bool(lost or blue < 1000 or r["warnings"] or maths["stdout"].strip() != "9"))
