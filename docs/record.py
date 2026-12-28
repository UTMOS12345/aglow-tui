#!/usr/bin/env python3
"""Make the pictures and the video of the README again, after the screens have changed:

    uv run --all-extras docs/record.py            all of it
    uv run --all-extras docs/record.py --no-ai    without the chat (no local model needed)
    uv run --all-extras docs/record.py --types    only the picture of the ready-made types (types.png)

It drives the real program with the made-up data of demo.py; the answers of the chat are really from the local model.
Only the waiting is cut. Needs: Google Chrome or Chromium, ffmpeg and ImageMagick.
"""

import asyncio
import datetime as dt
import html
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MEDIA = ROOT / "docs/media"
CLOCK = dt.time(12, 40)            # the demo day always stands at this time
SIZE = (132, 38)
FONT = "'JetBrains Mono', 'DejaVu Sans Mono', monospace"
BROWSER = next((b for b in ("google-chrome-stable", "google-chrome", "chromium", "chromium-browser") if shutil.which(b)), None)


def stop_clock():
    """Every module that is imported after this lives at 12:40."""
    real = dt.datetime
    shift = real.combine(real.now().date(), CLOCK) - real.now()

    class Clock(real):
        @classmethod
        def now(cls, tz=None):
            t = real.now(tz) + shift
            return cls(t.year, t.month, t.day, t.hour, t.minute, t.second, t.microsecond, t.tzinfo, fold=t.fold)
    dt.datetime = Clock


def page(svg, caption, width):
    svg = re.sub(r"@font-face \{.*?\}", "", svg, flags=re.S).replace("Fira Code", "JetBrains Mono")
    w, h = map(float, re.search(r'viewBox="0 0 ([\d.]+) ([\d.]+)"', svg).groups())
    high = round(h * width / w)
    line = f'<p>{html.escape(caption) or "&nbsp;"}</p>' if caption is not None else ""
    return (f"<meta charset=utf-8><style>body{{margin:0;background:#000;width:{width}px}}svg{{display:block;width:{width}px;height:{high}px}}"
            f"p{{margin:0;height:56px;line-height:52px;text-align:center;color:#fff;font:600 24px/52px {FONT}}}</style>{svg}{line}"), high + (56 if line else 0)


def picture(svg, out, caption=None, width=1320, scale=1):
    with tempfile.TemporaryDirectory(prefix="aglow-page-") as tmp:
        text, high = page(svg, caption, width)
        (Path(tmp) / "p.html").write_text(text, encoding="utf-8")
        subprocess.run([BROWSER, "--headless=new", "--disable-gpu", "--hide-scrollbars", f"--user-data-dir={tmp}/profile", f"--force-device-scale-factor={scale}",
                        f"--window-size={width},{high}", f"--screenshot={out}", f"file://{tmp}/p.html"], check=True, capture_output=True, timeout=60)


class Film:
    def __init__(self, app, pilot):
        self.app, self.pilot, self.frames, self.caption, self.stills = app, pilot, [], "", {}

    async def shot(self, seconds=1.2, pause=0.25):
        await self.pilot.pause(pause)
        self.frames.append((self.app.export_screenshot(title="aglow"), self.caption, seconds))

    async def keys(self, *names, seconds=1.2):
        for k in names:
            await self.pilot.press(k)
            await self.shot(seconds)

    async def type(self, text, step=4, seconds=0.12):
        """Type like a person: one picture for every few letters."""
        for i in range(0, len(text), step):
            await self.pilot.press(*[{" ": "space"}.get(c, c) for c in text[i:i + step]])
            await self.shot(seconds, 0.02)

    async def still(self, name):
        await self.pilot.pause(0.3)
        self.stills[name] = self.app.export_screenshot(title="aglow")


async def tour(app, pilot, ai):
    f = Film(app, pilot)
    await pilot.pause(1.5)
    f.caption = "Your day, deadlines, projects and school on one screen"
    await f.still("dashboard")
    await f.shot(3)
    f.caption = "b starts a block and ends it. Aglow keeps the log"
    await f.keys("2", "b", seconds=1.6)
    await f.keys("i", seconds=0.8)
    await f.type("The drill bit slips. Mark the hole first")
    await f.keys("enter", seconds=1.6)
    f.caption = "Cards come back just before you forget them"
    await f.keys("equals_sign", seconds=2.8)
    await f.still("memory")
    await f.keys("enter", seconds=2)
    await f.keys("space", seconds=2)
    await f.keys("3", seconds=1.4)
    await f.keys("escape", seconds=0.6)
    f.caption = "Rough notes and photos become clean notes. You say yes or no"
    await f.keys("minus", seconds=2.2)
    await f.keys("enter", seconds=3)
    await f.still("note")
    await f.keys("escape", seconds=0.5)
    f.caption = "Search by meaning, not only by words"
    await f.keys("1", "slash", seconds=0.6)
    await f.type("why can the arm not lift more")
    await f.pilot.press("enter")
    await f.shot(2.6, 3)
    await f.still("search")
    await f.keys("escape", seconds=0.4)
    if ai:
        f.caption = "Ask the agent. It runs on your own computer"
        await f.keys("9", seconds=1.4)
        for words in ("Where did I get stuck this week?", "Add 30 minutes for drilling the base plate at 5 pm"):
            await f.type(words)
            await f.pilot.press("enter")
            await talk(f)
            await f.shot(2.8)
            await f.still("chat")
        await f.pilot.press("escape")
    f.caption = "Build your own dashboard: move, resize and add panels"
    await f.keys("1", "w", seconds=1)
    await f.keys("shift+right", "ctrl+down", "ctrl+down", seconds=0.8)
    await f.keys("enter", seconds=1.6)
    return f


async def talk(f):
    """Film an answer: the waiting is cut to a second, the writing runs as it is."""
    import tui
    chat, old, waited = f.app.query_one(tui.ChatPlate), None, 0
    for _ in range(400):
        await f.pilot.pause(0.25)
        now = f.app.export_screenshot(title="aglow")
        text = re.sub(r"\d\d:\d\d:\d\d", "", "".join(str(x) for x in chat.query_one("#chat-msgs").children)) + str(chat.buf)
        waited = 0 if text != old else waited + 1
        if waited < 4:
            f.frames.append((now, f.caption, 0.25))
        old = text
        if not chat.busy:
            return


def film(ai):
    with tempfile.TemporaryDirectory(prefix="aglow-film-") as tmp:
        sys.path.insert(0, str(ROOT))
        import demo
        model = demo.own_model() if ai else ""
        stop_clock()
        demo.enter(demo.build(Path(tmp)), model)
        import qwen
        import tui
        import embed
        ours = ai and not qwen.healthy()
        if ai:
            print("local model:", qwen.start())
        embed.Searcher().search("warm up", k=1)
        app = tui.AglowApp()

        async def go():
            async with app.run_test(size=SIZE) as pilot:
                return await tour(app, pilot, ai)
        try:
            return asyncio.run(go())
        finally:
            if ours:
                print("local model:", qwen.stop())


def dashboard_of(kind):
    """The first screen of one type, in a program of its own (the settings are read only once)."""
    with tempfile.TemporaryDirectory(prefix="aglow-type-") as tmp:
        code = (f"import sys, asyncio; sys.path[:0] = [{str(ROOT)!r}, {str(ROOT / 'docs')!r}]\nimport record, demo\nfrom pathlib import Path\nrecord.stop_clock()\n"
                f"demo.enter(demo.build(Path({tmp!r})), kind={kind!r})\nimport qwen, tui\nqwen.status = lambda: 'stopped'\n"
                "async def go():\n    app = tui.AglowApp()\n    async with app.run_test(size=(134, 36)) as pilot:\n        await pilot.pause(1.5)\n"
                f"        Path({tmp!r}, 'x.svg').write_text(app.export_screenshot(title={('aglow · ' + kind)!r}))\nasyncio.run(go())")
        subprocess.run([sys.executable, "-c", code], check=True, timeout=60, capture_output=True)
        return (Path(tmp) / "x.svg").read_text(encoding="utf-8")


def types():
    """types.png: four types side by side."""
    names = ("minimal", "student", "ib", "maker")
    with tempfile.TemporaryDirectory(prefix="aglow-types-") as tmp, ThreadPoolExecutor(4) as pool:
        files = [f"{tmp}/{n}.png" for n in names]
        list(pool.map(lambda x: picture(dashboard_of(x[0]), x[1], width=1100), zip(names, files)))
        subprocess.run(["magick", "montage", *files, "-tile", "2x2", "-geometry", "+10+10", "-background", "none", "-colors", "32", "-strip", f"PNG8:{MEDIA / 'types.png'}"], check=True)


def main():
    if "--types" in sys.argv:
        MEDIA.mkdir(parents=True, exist_ok=True)
        return types()
    if not (BROWSER and shutil.which("ffmpeg")):
        sys.exit("This needs Chrome or Chromium, and ffmpeg.")
    f = film("--no-ai" not in sys.argv)
    MEDIA.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="aglow-frames-") as tmp, ThreadPoolExecutor(max(2, (os.cpu_count() or 4) // 2)) as pool:
        todo = [(svg, MEDIA / f"{name}.png", None, 1320, 1.25) for name, svg in f.stills.items()]
        seen, listing = {}, []
        for svg, caption, seconds in f.frames:
            key = (svg, caption)
            if key not in seen:
                seen[key] = Path(tmp) / f"{len(seen):04}.png"
                todo.append((svg, seen[key], caption, 1200, 1))
            listing.append((seen[key], seconds))
        list(pool.map(lambda x: picture(*x), todo))
        (Path(tmp) / "list.txt").write_text("".join(f"file '{p}'\nduration {s}\n" for p, s in listing) + f"file '{listing[-1][0]}'\n", encoding="utf-8")
        read = ["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", f"{tmp}/list.txt"]
        gif = "fps=8,scale=1000:-1:flags=lanczos,split[a][b];[a]palettegen=max_colors=24:stats_mode=full[p];[b][p]paletteuse=dither=none:diff_mode=rectangle"
        subprocess.run([*read, "-vf", gif, str(MEDIA / "tour.gif")], check=True)
        subprocess.run([*read, "-vf", "fps=12,crop=trunc(iw/2)*2:trunc(ih/2)*2,format=yuv420p", "-c:v", "libx264", "-crf", "24", "-movflags", "+faststart", str(MEDIA / "tour.mp4")], check=True)
        if shutil.which("magick"):
            for p in MEDIA.glob("*.png"):
                subprocess.run(["magick", str(p), "-colors", "32", "-strip", f"PNG8:{p}"], check=True)
    types()
    print(f"{sum(s for _, s in listing):.0f} s, {len(seen)} pictures")
    print(json.dumps({p.name: f"{p.stat().st_size / 1e6:.2f} MB" for p in sorted(MEDIA.iterdir())}, indent=1))


if __name__ == "__main__":
    main()
