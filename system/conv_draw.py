#!/usr/bin/env python3
"""Note converter: a drawing cut out of a photographed page -> only the drawing.

    conv_draw.py IN.png OUT.png

A cut-out also has what stood next to the drawing: halves of words, the edge of the desk, the squares of the paper.
Taken away is only what touches the edge of the cut-out (so it is cut off anyway) and is much smaller than the drawing,
plus the letters that belong to such a cut-off word. The page itself stays in the note as a photo.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from conv_read import ToolError, image_info, magick  # noqa: E402

WORK = 640          # long side of the picture that is examined
INK = 217           # darker than this (white paper = 255) is ink; the squares of the paper are paler
SCALE_TO = 1100     # long side of a small drawing afterwards
MARGIN = 10


def components(mask, w, h):
    """Connected spots of ink (also across a gap of one pixel): [{"box": [x0, y0, x1, y1], "n": pixels, "dots": [...]}]"""
    seen, out = bytearray(w * h), []
    around = [(dx, dy) for dx in (-2, -1, 0, 1, 2) for dy in (-2, -1, 0, 1, 2) if (dx, dy) != (0, 0)]
    for start in range(w * h):
        if not mask[start] or seen[start]:
            continue
        seen[start] = 1
        todo, dots = [start], []
        x0 = y0 = 10 ** 6
        x1 = y1 = -1
        while todo:
            p = todo.pop()
            dots.append(p)
            y, x = divmod(p, w)
            x0, x1, y0, y1 = min(x0, x), max(x1, x), min(y0, y), max(y1, y)
            for dx, dy in around:
                a, b = x + dx, y + dy
                if 0 <= a < w and 0 <= b < h:
                    q = b * w + a
                    if mask[q] and not seen[q]:
                        seen[q] = 1
                        todo.append(q)
        out.append({"box": [x0, y0, x1, y1], "n": len(dots), "dots": dots})
    return out


def span(c):
    x0, y0, x1, y1 = c["box"]
    return ((x1 - x0) ** 2 + (y1 - y0) ** 2) ** 0.5


def solid(c):
    """Share of its box that is filled: the desk is nearly solid, a drawing is mostly white."""
    x0, y0, x1, y1 = c["box"]
    return c["n"] / ((x1 - x0 + 1) * (y1 - y0 + 1))


def gap(c, m):
    """Free pixels between two boxes: (sideways, up and down); negative = they overlap by that much."""
    a, b = c["box"], m["box"]
    return max(a[0] - b[2], b[0] - a[2]), max(a[1] - b[3], b[1] - a[3])


def words(small, letter):
    """Letters that stand next to each other on one line, as groups."""
    out = []
    for c in sorted(small, key=lambda c: c["box"][0]):
        def beside(m):
            dx, dy = gap(c, m)
            low = min(c["box"][3] - c["box"][1], m["box"][3] - m["box"][1]) + 1
            return dx < 0.45 * letter and -dy >= 0.4 * low
        mine = [g for g in out if any(beside(m) for m in g)]
        out = [g for g in out if g not in mine] + [[c, *(m for g in mine for m in g)]]
    return out


def label(c, word, drawing, w, letter):
    """A letter that stands nearer to the drawing than to the rest of the cut-off word belongs to the drawing."""
    near = min((max(gap(c, m)) for m in word if m is not c), default=0)
    cells = {(p % w // 5, p // w // 5) for p in c["dots"]}
    reach = int(min(near, 0.5 * letter) // 5)
    return any((x + dx, y + dy) in drawing for x, y in cells for dx in range(-reach, reach + 1) for dy in range(-reach, reach + 1))


def scraps(found, w, h):
    """The components that do not belong to the drawing. A word goes as a whole or stays as a whole."""
    edge = [c for c in found if c["box"][0] <= 2 or c["box"][1] <= 2 or c["box"][2] >= w - 3 or c["box"][3] >= h - 3]
    def desk(c):
        x0, y0, x1, y1 = c["box"]
        long, thin = max((x1 - x0) / w, (y1 - y0) / h), min((x1 - x0) / w, (y1 - y0) / h)
        return solid(c) > 0.42 and c["n"] > 0.008 * w * h and (long > 0.3 or thin < 0.1)
    strips = [c for c in edge if desk(c)]
    rest = [c for c in found if c not in strips and c["n"] > 3]
    if not rest:
        return []
    main, letter = max(rest, key=span), 0.09 * max(w, h)
    big = [c for c in rest if c is main or span(c) > max(0.3 * span(main), 2.6 * letter)]
    gone = strips + [c for c in edge if c in big and c is not main and span(c) < 0.45 * span(main)]
    cell = lambda p: (p % w // 5, p // w // 5)
    drawing = {cell(p) for m in big if m not in gone for p in m["dots"]}
    for word in words([c for c in rest if c not in big], letter):
        inside = sum(cell(p) in drawing for c in word for p in c["dots"])          # ink right beside a line of the drawing
        if any(c in edge for c in word) and inside < 0.15 * sum(c["n"] for c in word):
            gone += [c for c in word if c in edge or not label(c, word, drawing, w, letter)]
    for c in found:                                    # specks far away from everything
        if c not in gone and c["n"] < 0.09 * letter ** 2 and all(max(gap(c, m)) > 0.8 * letter for m in found if m is not c and m not in gone):
            gone.append(c)
    return gone


def flatten(src, dest):
    """The same picture with the paper white everywhere: divided by the brightness of the paper around each spot.
    A pale pencil line in the light and a dark one in a shadow then look alike, and the squares nearly vanish.
    Seen in red light, the printed red margin vanishes too; not if something is drawn with a red pen."""
    w, h, _ = image_info(src)
    red = float(magick(src.name, "-alpha", "remove", "-colorspace", "sRGB", "-format", "%[fx:mean]", "-fx", "(r > 0.35 && max(g,b) < 0.6*r) ? 1 : 0", "info:", cwd=src.parent))
    look = ("-colorspace", "gray") if red > 0.002 else ("-colorspace", "sRGB", "-channel", "R", "-separate", "+channel")
    r = max(2, round(max(w, h) / 140))
    magick(src.name, "-alpha", "remove", "-alpha", "off", *look, "(", "+clone", "-resize", "25%", "-morphology", "Close", f"Disk:{r}",
           "-blur", f"0x{r}", "-resize", f"{w}x{h}!", ")", "-compose", "Divide_Src", "-composite", "-depth", "8", f"png:{dest}", cwd=src.parent)


def clean(src, dest):
    """Write the cleaned drawing. True if it worked; the caller keeps the old one if not."""
    src, dest = Path(src).resolve(), Path(dest).resolve()
    if float(magick(src.name, "-alpha", "remove", "-colorspace", "gray", "-format", "%[fx:median]", "info:", cwd=src.parent)) < 0.45:
        return False                                   # not on white paper
    flat = dest.with_suffix(".flat.png")
    try:
        flatten(src, flat)
        return only_lines(flat, dest)
    finally:
        flat.unlink(missing_ok=True)


def only_lines(src, dest):
    w, h, _ = image_info(src)
    k = min(1.0, WORK / max(w, h))
    sw, sh = max(1, round(w * k)), max(1, round(h * k))
    raw = magick(src.name, "-alpha", "remove", "-colorspace", "gray", "-resize", f"{sw}x{sh}!", "-depth", "8", "gray:-", cwd=src.parent)
    if len(raw) != sw * sh:
        raise ToolError("the picture could not be read")
    mask = bytearray(1 if v < INK else 0 for v in raw)
    if sum(mask) > 0.3 * len(mask):
        return False                                   # a photo or a shaded picture, not lines on paper
    found = components(mask, sw, sh)
    gone = scraps(found, sw, sh)
    keep = [c for c in found if c not in gone and c["n"] > 3]
    if not keep or sum(c["n"] for c in keep) < 0.2 * sum(c["n"] for c in found if c["n"] > 3 and solid(c) < 0.42):
        return False                                   # hardly anything is left: this was not a line drawing
    cover = bytearray(b"\xff" * (sw * sh))             # black where something is wiped away
    for c in gone:
        for p in c["dots"]:
            y, x = divmod(p, sw)
            for b in range(max(0, y - 3), min(sh, y + 4)):
                cover[b * sw + max(0, x - 3):b * sw + min(sw, x + 4)] = bytes(min(sw, x + 4) - max(0, x - 3))
    for c in keep:
        for p in c["dots"]:
            cover[p] = 255
    x0, y0 = min(c["box"][0] for c in keep), min(c["box"][1] for c in keep)
    x1, y1 = max(c["box"][2] for c in keep), max(c["box"][3] for c in keep)
    pgm = dest.with_suffix(".cover.pgm")
    pgm.write_bytes(b"P5 %d %d 255\n" % (sw, sh) + bytes(cover))
    try:
        dark = sorted(raw[p] for c in keep for p in c["dots"])
        black = min(60, 100 * dark[len(dark) // 4] / 255)          # a pencil drawing is made as dark as one in ink
        cw, ch = round((x1 - x0) / k) + 2 * MARGIN, round((y1 - y0) / k) + 2 * MARGIN
        grow = min(3.0, max(1.0, SCALE_TO / max(cw, ch)))
        magick(src.name, "-alpha", "remove", "-alpha", "off", "(", f"pgm:{pgm}", "-negate", "-resize", f"{w}x{h}!", ")", "-compose", "Lighten", "-composite", "-compose", "Over",
               "-colorspace", "gray", "-crop", f"{cw}x{ch}{round(x0 / k) - MARGIN:+d}{round(y0 / k) - MARGIN:+d}", "+repage",
               "-filter", "Mitchell", "-resize", f"{100 * grow:.0f}%", "-level", f"{black:.0f}%,88%", "-bordercolor", "white", "-border", "4",
               "-strip", "+dither", "-colors", "32", f"png:{dest}", cwd=src.parent)
    finally:
        pgm.unlink()
    return True


if __name__ == "__main__":
    sys.exit(0 if clean(sys.argv[1], sys.argv[2]) else 1)
