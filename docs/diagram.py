#!/usr/bin/env python3
"""Draws docs/media/architecture.png in the style of a sketch:  python docs/diagram.py   (needs Google Chrome or Chromium)

Change the texts and places below and run it again.
"""

import html
import math
import random
import subprocess
import tempfile
from pathlib import Path

from record import BROWSER, MEDIA

W, H = 1500, 1130
FONT = "'FantasqueSansM Nerd Font', 'Comic Neue', 'Comic Sans MS', 'JetBrains Mono', monospace"
INK, SOFT = "#ffffff", "#a8a8a8"
hand = random.Random(4)            # the same picture every time
out = []


def wobble(points, soft=False, dash="", width=2.6):
    """A line drawn twice by hand: every point is a little beside its place."""
    for _ in range(1 if dash else 2):
        d = ""
        for i, (x, y) in enumerate(points):
            x, y = x + hand.uniform(-2, 2), y + hand.uniform(-2, 2)
            if i == 0:
                d = f"M{x:.1f},{y:.1f}"
            else:
                px, py = points[i - 1]
                bend = hand.uniform(-4, 4)
                d += f" Q{(px + x) / 2 + bend:.1f},{(py + y) / 2 - bend:.1f} {x:.1f},{y:.1f}"
        out.append(f'<path d="{d}" fill="none" stroke="{SOFT if soft else INK}" stroke-width="{width}" stroke-linecap="round" {f"stroke-dasharray={dash!r}" if dash else ""}/>')


def text(x, y, words, size=26, soft=False, bold=False, anchor="middle"):
    out.append(f'<text x="{x}" y="{y}" font-size="{size}" fill="{SOFT if soft else INK}" text-anchor="{anchor}" font-weight="{700 if bold else 400}">{html.escape(words)}</text>')


def box(x, y, w, h, title, *lines, dash="", size=28):
    r = 16
    wobble([(x + r, y), (x + w - r, y), (x + w, y + r), (x + w, y + h - r), (x + w - r, y + h), (x + r, y + h), (x, y + h - r), (x, y + r), (x + r, y)], soft=bool(dash), dash=dash)
    if title:
        text(x + w / 2, y + 42, title, size, bold=True)
    for i, line in enumerate(lines):
        text(x + w / 2, y + 74 + i * 28, line, 21, soft=True)


def arrow(x1, y1, x2, y2, both=False):
    wobble([(x1, y1), ((x1 + x2) / 2, (y1 + y2) / 2), (x2, y2)], width=2.2)
    for (x, y), a in [((x2, y2), math.atan2(y2 - y1, x2 - x1))] + ([((x1, y1), math.atan2(y1 - y2, x1 - x2))] if both else []):
        for turn in (2.65, -2.65):
            wobble([(x, y), (x + 20 * math.cos(a + turn), y + 20 * math.sin(a + turn))], width=2.2)


def draw():
    text(480, 70, "AGLOW", 52, bold=True)
    box(40, 110, 270, 118, "Dashboard", "tui.py, 10 views", "+ those of plugins")
    box(345, 110, 270, 118, "Terminal", "aglow, qwen, j", "aglow help")
    box(650, 110, 270, 118, "Other AI", "Claude Code asks the", "local AI over MCP")
    box(110, 330, 320, 118, "Agent", "control.py", "checks each action")
    box(540, 330, 320, 118, "Background jobs", "workers, night shift", "commands run in a sandbox")
    arrow(180, 236, 235, 322)
    arrow(450, 236, 330, 322)
    arrow(510, 236, 640, 322)
    arrow(785, 236, 735, 322)
    box(60, 560, 860, 190, "", dash="10 9")
    text(490, 602, "Engines (plain code, they work without AI)", 27, bold=True)
    for i, (name, what) in enumerate((("aglow.py", "day, deadlines"), ("recall.py", "search"), ("memory.py", "cards"), ("work.py", "work log"))):
        box(85 + i * 207, 630, 190, 96, name, what, size=25)
    arrow(270, 456, 270, 552)
    arrow(700, 456, 700, 552)
    box(1010, 330, 450, 580, "", dash="10 9")
    text(1235, 374, "Plugins (switch on or off)", 27, bold=True)
    box(1045, 404, 380, 146, "IB", "reads ManageBac data,", "works out grades and deadlines", "aglow plugin on ib")
    box(1045, 574, 380, 146, "Note converter", "photos, PDFs, rough text", "→ clean, checked notes", "aglow plugin on convert")
    box(1045, 744, 380, 146, "Your own", "a folder of notes, a panel,", "a tool, a command", "aglow plugin new")
    arrow(928, 655, 1002, 655, both=True)
    box(60, 860, 860, 210, "", dash="10 9")
    text(490, 902, "Files (the only truth)", 27, bold=True)
    box(85, 930, 255, 118, "Plans", "deadlines, projects", "Aglow only reads them")
    box(362, 930, 255, 118, "Vault", "notes, cards, inbox", "plain Markdown")
    box(640, 930, 255, 118, "Logs", "only grow,", "nothing is deleted")
    arrow(490, 758, 490, 852, both=True)


if __name__ == "__main__":
    draw()
    svg = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}" font-family="{FONT}"><rect width="100%" height="100%" fill="#0d0d0d"/>{"".join(out)}</svg>'
    with tempfile.TemporaryDirectory(prefix="aglow-page-") as tmp:
        (Path(tmp) / "p.html").write_text(f"<meta charset=utf-8><style>body{{margin:0}}svg{{display:block}}</style>{svg}", encoding="utf-8")
        subprocess.run([BROWSER, "--headless=new", "--disable-gpu", "--hide-scrollbars", f"--user-data-dir={tmp}/profile", f"--window-size={W},{H}",
                        f"--screenshot={MEDIA / 'architecture.png'}", f"file://{tmp}/p.html"], check=True, capture_output=True, timeout=60)
    subprocess.run(["magick", str(MEDIA / "architecture.png"), "-colors", "24", "-strip", f"PNG8:{MEDIA / 'architecture.png'}"], check=True)
    print(MEDIA / "architecture.png")
