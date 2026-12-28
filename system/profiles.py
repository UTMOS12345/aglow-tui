#!/usr/bin/env python3
"""Ready-made types of Aglow: which screens you see, the dashboard, the day and the plugins.

    aglow profile                 the types, and which one you have
    aglow profile use student     take this type; your notes, logs and your own schedule stay

A type is one small file. Those of Aglow are in system/profiles/, your own ones in ~/.config/aglow-tui/profiles/<name>.toml.
Taking a type only writes settings ([screen] and [plugins] in config.toml, dashboard and schedule in tui.json): you can change all of it later.
"""

import argparse
import json
import re
import sys
import tomllib
from collections import namedtuple
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import aglow  # noqa: E402
import dashlayout as dl  # noqa: E402
import place  # noqa: E402
import plugins  # noqa: E402

Profile = namedtuple("Profile", "name title about plugins views dashboard schedule number")
STANDARD = "full"
BLOCK = re.compile(r"([01]\d|2[0-3]):([0-5]\d)-([01]\d|2[0-3]):([0-5]\d) +([^|]*[^|\s])(?: *\| *([a-z0-9_]+))?$")


class Broken(Exception):
    """This file is no valid type. The message says why."""


def texts(data, key):
    value = data.get(key, [])
    if not isinstance(value, list) or not all(isinstance(x, str) for x in value):
        raise Broken(f"{key} must be a list of texts")
    return value


def read(file):
    """The type in this file. `"16:00-17:30 Homework | main"` is a block that shows the task of today from the main plan."""
    try:
        d = tomllib.loads(Path(file).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as e:
        raise Broken(str(e)) from None
    schedule = []
    for line in texts(d, "schedule"):
        m = BLOCK.match(line)
        if not m:
            raise Broken(f"“{line}” is not like “16:00-17:30 Homework” or “16:00-17:30 Homework | main”")
        schedule.append({"start": f"{m[1]}:{m[2]}", "end": f"{m[3]}:{m[4]}", "label": m[5], "source": m[6] or ""})
    columns = d.get("dashboard", [])
    if not isinstance(columns, list) or not all(isinstance(c, list) and c and all(isinstance(n, str) for n in c) for c in columns) or len(columns) > dl.GROUPS_MAX:
        raise Broken(f'dashboard must be a list of columns, like [["schedule"], ["countdown", "inbox"]], {dl.GROUPS_MAX} at most')
    board = {"split": "columns", "groups": [{"size": dl.SIZE, "panels": [dl.panel(n) for n in c]} for c in columns]} if columns else dl.default()
    title, about = d.get("title", Path(file).stem), d.get("about", "")
    if not (isinstance(title, str) and isinstance(about, str)):
        raise Broken("title and about must be texts")
    return Profile(Path(file).stem, title, about, texts(d, "plugins"), texts(d, "views"), board, schedule, d.get("number") if isinstance(d.get("number"), int) else 99)


def installed():
    """({name: type}, {name: why it is broken}). The names of Aglow's own types are taken."""
    good, bad = {}, {}
    for folder in (place.CODE / "profiles", place.CONFIG / "profiles"):
        for f in sorted(folder.glob("*.toml")):
            try:
                if f.stem in good:
                    raise Broken(f"there is already a type {f.stem}: give the file another name")
                good[f.stem] = read(f)
            except Broken as e:
                bad[f"{f.stem} ({place.nice(f)})"] = str(e)
    return dict(sorted(good.items(), key=lambda x: (x[1].number, x[0]))), bad


def standard():
    return read(place.CODE / "profiles" / f"{STANDARD}.toml")


def current():
    """The name of the type he took last, or "" if he never took one."""
    return place.settings()["screen"]["profile"]


def new_tui(p, old):
    """(text of tui.json, is his own schedule kept, is his own dashboard replaced). old: the text now, or None."""
    data = json.loads(old) if old else {}
    known = installed()[0].values()
    now = [{k: b.get(k, "") for k in ("start", "end", "label", "source")} for b in data.get("schedule") or []]
    kept = bool(now) and now not in [x.schedule for x in known]
    replaced = "dashboard" in data and data["dashboard"] not in [dl.default(), *(x.dashboard for x in known)]
    data["dashboard"] = p.dashboard
    if not kept and p.schedule:
        data["schedule"] = p.schedule
    return json.dumps(data, indent=2, ensure_ascii=False), kept, replaced


def plugins_on(p, on):
    """The plugins after the change: with those of this type, without those that only the old type wanted."""
    before = installed()[0].get(current())
    gone = [n for n in (before.plugins if before else []) if n not in p.plugins]
    return [*[n for n in on if n not in gone], *[n for n in p.plugins if n not in on]]


def lines(p):
    """What it changes in the settings, without the plugins: {(section, key): ready TOML}."""
    return {("screen", "profile"): plugins.text(p.name), ("screen", "views"): "[" + ", ".join(map(plugins.text, p.views)) + "]"}


def find(name):
    good, bad = installed()
    if name not in good:
        why = next((w for n, w in bad.items() if n.split(" ")[0] == name), None)
        raise Broken(f"{name}: {why}" if why else f"there is no type {name}. There are: {', '.join(good)}")
    return good[name]


def use(name):
    """Write the settings of this type. Returns lines for the user."""
    p, reg = find(name), plugins.current()
    for n in p.plugins:
        if n not in reg.installed:
            raise Broken(f"{p.title} needs the plugin {n}: {reg.problems.get(n) or 'it is not there (aglow plugin list)'}")
    conf, tui = place.settings_file(), aglow.tui_file()
    before = list(place.settings()["plugins"]["on"])
    after, old = plugins_on(p, before), aglow.read(conf) or ""
    for (section, key), value in {**lines(p), ("plugins", "on"): "[" + ", ".join(map(plugins.text, after)) + "]"}.items():
        old = place.with_value(old, section, key, value)
    was = aglow.read(tui)
    try:
        text, kept, replaced = new_tui(p, was)
    except (ValueError, AttributeError, TypeError):
        raise Broken(f"{place.nice(tui)} can't be read, so nothing was changed. Look at it: aglow doctor") from None
    said = [f"Aglow is now: {p.title}. Start it again to see it."]
    said.append("  screens   " + ", ".join(["dash", *p.views, *[n for n in after if n in reg.installed and n not in p.views]] if p.views else ["all of them"]))
    said += [f"  plugin    {n} is on now" for n in after if n not in before] + [f"  plugin    {n} is off now" for n in before if n not in after]
    if kept:
        said.append("  schedule  yours stays, as you made it")
    if replaced:
        copy = tui.with_name(tui.name + ".before")
        aglow.write_safe(copy, was)
        said.append(f"  dashboard your old one stands in {place.nice(copy)}")
    for n in p.plugins:
        said += [f"  {reg.installed[n].title} wants {x}" for x in reg.installed[n].missing()]
    for f in (tui, conf):
        f.parent.mkdir(parents=True, exist_ok=True)
    aglow.write_safe(tui, text + "\n")
    aglow.write_safe(conf, old)
    return said


def table(numbers=False):
    good, bad = installed()
    now = current()
    out = [(f"  {i}  {p.title:<11}" if numbers else f"{'*' if n == now else ' '} {n:<10}") + f" {p.about}" for i, (n, p) in enumerate(good.items(), 1)]
    return out + [f"!  {n}: {why}" for n, why in bad.items() if not numbers]


def main(argv=None):
    ap = argparse.ArgumentParser(prog="aglow profile", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("list")
    sub.add_parser("use").add_argument("name")
    a = ap.parse_args(argv)
    try:
        print("\n".join(use(a.name) if a.cmd == "use" else [*table(), "", "aglow profile use NAME takes one. Your notes and logs stay as they are."]))
    except (Broken, OSError, ValueError) as e:
        print(f"aglow profile: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
