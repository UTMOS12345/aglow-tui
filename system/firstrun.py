#!/usr/bin/env python3
"""The first setup: makes the folders for your notes, starter files for your plans, and your settings file.

    aglow setup            a few questions, then the list of what will be made, then yes or no
    aglow setup --show     only the list
    aglow setup --yes      no questions: standard answers, or the ones given as options

Files and folders that are there are never changed, only missing ones are made. In your settings only the lines you
answer are changed. So it can run again at any time, for example after you deleted a folder by mistake.
"""

import argparse
import os
import re
import shutil
import sys
from collections import namedtuple
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import aglow    # noqa: E402
import place    # noqa: E402
import machine  # noqa: E402
import plugins  # noqa: E402
import profiles  # noqa: E402

Step = namedtuple("Step", "kind path what")       # kind: folder, file, vault, layout, settings


class Stop(Exception):
    """It can't go on. The message says why, for the user."""


@dataclass
class Answers:
    folder: Path = None                # where the notes live; None = as it is
    profile: str = None                # a ready-made type (profiles.py); None = as it is
    goal: str = None
    day: date = None
    notes: Path = None                 # a folder of notes that is there already, to read
    private: list = field(default_factory=list)
    plugins: list = field(default_factory=list)


# ---------- starter files: the example rows stand in quotes (>), so Aglow does not read them ----------

STARTERS = {
    "timeline": """# Timeline

All dates that matter to you. You write this file, Aglow only reads it.

One row is one deadline. The date can be `Mar 14`, `Mar 14, 2027` or `Mar 14-16`; a ≈ before it means "about".
A ⭐ marks a big one. For example:

> | Mar 14, 2027 | school | ⭐ Science fair | A |

## Master Deadline List

| Date | Type | Milestone | Tier |
|---|---|---|---|
""",
    "main_plan": """# Main plan

What you do each day in the "Main" block of your schedule. You write this file, Aglow only reads it.

One row is one day, or some days like `Mar 14-16`. For example:

> | Mar 14 | 2 | Write the first page | A friend understands it |

## Day-by-day schedule

| Date | h | Do | Check |
|---|---|---|---|
""",
    "holiday_roadmap": """# Skills plan

What you practise each day in the "Skills" block of your schedule. You write this file, Aglow only reads it.

For example:

> | Mar 14 | Solder ten joints | soldering | Robot arm |

## Skills block, day by day

| Date | Do | Skill | Project |
|---|---|---|---|
""",
    "maker_dashboard": """# Projects

Your projects and the next small step of each. You write this file, Aglow only reads it.

For example:

> | Robot arm | Build | Mount the second servo | | Mar 20 |

| Project | Stage | Next action | Blocked | Expected |
|---|---|---|---|---|
""",
    "physics_plan": """---
start:
---
# Study plan

Optional: a plan by weeks, shown in the "Study" block of your schedule. You write this file, Aglow only reads it.

Write the first day of week 1 behind `start:` at the top, like `start: 2027-03-15`. Then one part for each week:

> ## Week 1 · Mar 15 - 21 · Light as rays
>
> | Day | Task |
> |---|---|
> | Mon | Read chapter 26 |
> | Wed | Three problems |
> | Done when | I can explain why a lens makes a picture |
""",
}

START_HERE = """---
tags: [aglow]
---
# Start here

This is your vault: a folder of Markdown files. Any editor can open it, Obsidian too.

| Folder | What goes in |
|---|---|
| `00_Inbox` | quick thoughts; press `c` in Aglow |
| `01_Daily` | one note for each day, made by Aglow |
| `02_Areas` | parts of your life, and your memory cards |
| `03_Knowledge` | what you learn, one idea in one note |
| `04_Sources` | summaries of books, pages and videos |
| `05_Reviews` | your weekly reviews |
| `06_Private` | the search and the chat never read it |
| `99_System` | files that Aglow needs |

## Your first day

1. Write your deadlines into {timeline}. Each plan file explains its own format.
2. Open Aglow and press `2`: that is your day. Change it with `a` (add) and `d` (delete).
3. Press `c` and write down one thought.
4. Write one note into `03_Knowledge`, then press `/` and look for it.

Press `?` in Aglow for all keys. You can delete this note when you don't need it.
"""

SETTINGS = """# Your settings for Aglow. Only lines that differ from the standard need to stand here.
# Everything you can change, with explanations: {standard}
#
# For example, what the chat should know about you:
# [agent]
# about = "I study biology. I like short answers."
"""


# ---------- checks ----------

nice = place.nice


def full(text):
    return Path(os.path.abspath(Path(text.strip()).expanduser()))


def notes_folder(text):
    """A folder for new notes, or Stop."""
    f = full(text)
    real = f.resolve()
    if place.HOME.resolve().is_relative_to(real):
        raise Stop("please choose a folder of its own, not your whole home folder")
    if real == Path(real.anchor):
        raise Stop(f"please choose a folder of its own, not the whole disk {real}")
    if any((p / "system/aglow.py").exists() for p in (real, *real.parents)):
        raise Stop(f"{nice(f)} belongs to a copy of the Aglow program; please choose a folder outside of it")
    if (f / ".obsidian").is_dir():
        raise Stop(f"{nice(f)} is an Obsidian vault already. Choose a new folder here; Aglow can read your vault, too (--notes, or the next question)")
    usable(f)
    return f


def usable(path):
    """Can this folder be made, or be written in? Checked before anything is made."""
    there = next(p for p in (path, *path.parents) if p.exists() or p.is_symlink())
    if not there.is_dir():
        raise Stop(f"{nice(there)} is there, but it is not a folder")
    if not os.access(there, os.W_OK | os.X_OK):
        raise Stop(f"you may not write in {nice(there)}")


def day_of(text, today=None):
    """2027-03-14, Mar 14 or Mar 14, 2027 -> a day from today on, or Stop."""
    today = today or date.today()
    try:
        day = date.fromisoformat(text.strip())
    except ValueError:
        found = aglow.parse_day_range(text.strip()[:1].upper() + text.strip()[1:], today)
        if not found:
            raise Stop("please write the date like 2027-03-14 or Mar 14") from None
        day = found[0]
        if day < today and not re.search(r"\d{4}", text):
            later = aglow.parse_day_range(f"{day:%b} {day.day}, {day.year + 1}", today)      # none for Feb 29
            day = later[0] if later else day
    if day < today:
        raise Stop(f"{day} is over already")
    return day


def goal_of(text):
    """One line without the signs that would break the table."""
    return re.sub(r"\s+", " ", re.sub(r"[|⭐*]", " ", text)).strip()


def existing_notes(text, private, data):
    """(folder, private folders in it) of notes that are there already, or Stop."""
    roots = [place.expand(r, data) for r in place.settings()["search"]["roots"]]
    try:
        return plugins.vault_folder(text, private, roots)
    except plugins.Broken as e:
        raise Stop(str(e)) from None


# ---------- what will be made ----------

def needed():
    """Has nobody set up Aglow yet?"""
    vault = place.expand(place.settings()["paths"]["vault"])
    return not (vault.exists() or place.settings_file().exists() or aglow.tui_file().exists())


def set_up():
    """Is there a vault in the notes folder of today?"""
    return place.expand(place.settings()["paths"]["vault"]).is_dir()


def make_plan(a, today=None):
    """([steps], [what the user has to do by hand]). Changes nothing."""
    today, s = today or date.today(), place.settings()
    data = a.folder or place.DATA
    if data != place.DATA:
        if os.environ.get("AGLOW_HOME"):
            raise Stop(f"AGLOW_HOME says your notes are in {nice(place.DATA)}; take it away to choose another folder")
        if set_up():
            raise Stop(f"your vault is already in {nice(place.expand(s['paths']['vault']))}. To move your notes, move the folder yourself and "
                       f"write the new place under [notes] in {nice(place.settings_file())}")
    steps, by_hand = [], []
    paths = {k: place.expand(v, data) for k, v in s["paths"].items()}
    vault = paths["vault"]

    if vault.is_dir() or vault.is_relative_to(data):
        usable(vault)
        for name in aglow.VAULT_FOLDERS:
            usable(vault / name)
            if not (vault / name).is_dir():
                steps.append(Step("folder", vault / name, ""))
        if not vault.is_dir():                       # only in a new vault: he may have deleted it later
            timeline = f"[{paths['timeline'].name}]({paths['timeline'].as_uri()})"
            steps.append(Step("file", vault / "Start here.md", START_HERE.format(timeline=timeline)))
    else:                                            # a place he chose himself: a typing mistake, or a disk that is not there
        by_hand.append(f"your vault {nice(vault)} is not there; look at [paths] in {nice(place.settings_file())}")

    row = f"| {a.day:%b} {a.day.day}, {a.day.year} | goal | ⭐ {a.goal} | A |" if a.goal and a.day else ""
    for key, text in STARTERS.items():
        if key not in paths or paths[key].exists():
            continue
        if not paths[key].is_relative_to(data):
            by_hand.append(f"{nice(paths[key])} is not there; look at [paths] in {nice(place.settings_file())}")
            continue
        usable(paths[key].parent)
        steps.append(Step("file", paths[key], text + (f"{row}\n" if key == "timeline" and row else "")))
        row = "" if key == "timeline" else row
    if a.goal and paths["timeline"].exists():
        dates, _ = aglow.read_deadlines({"paths": paths}, today)
        row = row if not any(a.goal in d.milestone for d in dates) else ""
        if row:
            by_hand.append(f"write this row into {nice(paths['timeline'])}, so your goal is counted down:\n      {row}")
    if a.goal and not a.day and not any(a.goal in d.milestone for d in aglow.read_deadlines({"paths": paths}, today)[0]):
        by_hand.append(f"write the date of \"{a.goal}\" into {nice(paths['timeline'])}, so it is counted down")

    lines, on, wanted = {}, list(s.get("plugins", {}).get("on", [])), list(a.plugins)
    if a.profile:
        f = aglow.tui_file()
        try:
            p = profiles.find(a.profile)
            text, _, _ = profiles.new_tui(p, aglow.read(f))
        except profiles.Broken as e:
            raise Stop(str(e)) from None
        except (ValueError, AttributeError, TypeError):
            raise Stop(f"{nice(f)} can't be read: aglow doctor") from None
        usable(f.parent)
        steps.append(Step("layout", f, (text + "\n", p.title)))
        lines, wanted = profiles.lines(p), [*p.plugins, *wanted]
    if data != place.DATA:
        lines["notes", "folder"] = plugins.text(nice(data))
    if a.goal is not None and a.goal != s["home"].get("goal", ""):
        lines["home", "goal"] = plugins.text(a.goal)
    new = [n for n in dict.fromkeys(wanted) if n not in on]
    reg = plugins.current()
    for n in new:
        if n not in reg.installed:
            raise Stop(reg.problems.get(n) or f"there is no plugin called {n}: aglow plugin list")
        if why := reg.installed[n].elsewhere():
            raise Stop(f"{reg.installed[n].title} {why}")
        by_hand += [f"{reg.installed[n].title} wants {x}" for x in reg.installed[n].missing()]
    if a.notes:
        folder, private = existing_notes(a.notes, a.private, data)
        known = next((p for p in reg.installed.values() if p.vault and p.vault.folder == folder), None)
        name = known.name if known else plugins.free_name(folder.name)
        if not known:
            usable(place.CONFIG / "plugins")
            steps.append(Step("vault", folder, (name, private)))
        if name not in [*on, *new]:
            new.append(name)
    if new:
        lines["plugins", "on"] = "[" + ", ".join(map(plugins.text, [*on, *new])) + "]"

    f = place.settings_file()
    old = f.read_text(encoding="utf-8") if f.exists() else None
    if lines or old is None:
        usable(f.parent)
        text = SETTINGS.format(standard=place.CODE / "config.toml") if old is None else old
        try:
            for (section, key), value in lines.items():
                text = place.with_value(text, section, key, value)
        except ValueError as e:
            raise Stop(str(e)) from None
        steps.append(Step("settings", f, (text, [f"{key if section != 'plugins' else 'plugins on'} = {v}" for (section, key), v in lines.items()])))
    return steps, by_hand


def show(steps):
    """The list for the user, files of one folder in one line."""
    groups = {}
    for x in steps:
        if x.kind in ("folder", "file"):
            groups.setdefault(x.path.parent, []).append(x.path.name + ("/" if x.kind == "folder" else ""))
    out = [f"  {nice(d)}/\n      {'  '.join(names)}" for d, names in groups.items()]
    for x in steps:
        if x.kind == "vault":
            out.append(f"  plugin {x.what[0]}\n      Aglow may search and read {nice(x.path)}, and never write there"
                       + (f"; nobody reads {', '.join(x.what[1])}" if x.what[1] else ""))
        if x.kind == "layout":
            out.append(f"  {nice(x.path)}\n      dashboard and day of the type {x.what[1]}")
        if x.kind == "settings":
            out.append(f"  {nice(x.path)}\n      your settings" + (": " + " · ".join(x.what[1]) if x.what[1] else ""))
    return "\n".join(out)


def make(steps):
    """Carry out the steps. The settings come last: when something fails before, the next run starts with the same questions."""
    for x in steps:
        try:
            if x.kind == "folder":
                x.path.mkdir(parents=True, exist_ok=True)
                if x.path.name == "06_Private":
                    x.path.chmod(0o700)
            elif x.kind == "file":
                x.path.parent.mkdir(parents=True, exist_ok=True)
                try:
                    with open(x.path, "x", encoding="utf-8") as f:       # x: never over a file that is there
                        f.write(x.what)
                except FileExistsError:
                    pass
            elif x.kind == "vault":
                plugins.create(x.what[0], x.path, x.what[1], title=x.path.name)
            else:
                x.path.parent.mkdir(parents=True, exist_ok=True)
                aglow.write_safe(x.path, x.what[0])
        except (OSError, plugins.Broken) as e:
            raise Stop(f"{nice(x.path)} could not be made: {e}. What was made before stays; run `aglow setup` again") from None


# ---------- the questions ----------

def ask(question, check, default=""):
    """Ask until the answer is good. Enter = default; check(text) -> value, or Stop."""
    while True:
        said = input(f"\n{question}\n> ").strip() or default
        try:
            return check(said) if said else None
        except Stop as e:
            print(f"  {e}")


def yes(question, default):
    said = input(f"\n{question} [{'Y/n' if default else 'y/N'}] ").strip().lower()
    return said in ("y", "yes") if said else default


def type_of(text):
    """A type by its number in the list, its name or its title."""
    good = profiles.installed()[0]
    if text.isdigit() and 1 <= int(text) <= len(good):
        return list(good)[int(text) - 1]
    found = next((n for n, p in good.items() if text.lower() in (n, p.title.lower())), None)
    if not found:
        raise Stop(f"please type a number from 1 to {len(good)}, or a name: {', '.join(good)}")
    return found


def interview(a, given):
    """Fill in what was not given as an option."""
    print("Aglow setup. Enter takes the answer in [ ]. Nothing is made before you say yes at the end.")
    if "folder" not in given and not set_up() and not os.environ.get("AGLOW_HOME"):
        a.folder = ask(f"Where should your notes live? [{nice(place.DATA)}]", notes_folder, str(place.DATA))
    data = a.folder or place.DATA
    if "profile" not in given and not aglow.tui_file().exists():
        print("\nWhich type fits you? You can change it later: aglow profile")
        a.profile = ask("\n".join([*profiles.table(numbers=True), f"[{profiles.STANDARD}]"]), type_of)
    if "notes" not in given:
        a.notes = ask("Do you have a folder of notes already? Aglow can search and read it, and never changes it. [no]",
                      lambda t: None if t.lower() in ("n", "no") else str(existing_notes(t, [], data)[0]))
        if a.notes:
            a.private = ask("Is there a folder in it that nobody may read, like a diary? Names with commas. [no]",
                            lambda t: [] if t.lower() in ("n", "no") else existing_notes(a.notes, [x.strip() for x in t.split(",") if x.strip()], data)[1]) or []
    if "goal" not in given:
        now = place.settings()["home"].get("goal", "")
        a.goal = ask(f"What are you working towards? Its days are counted down at the top. [{now or 'nothing'}]", goal_of)
        if a.goal:
            a.day = ask("When is it? Like 2027-03-14 or Mar 14. [I don't know yet]", day_of)
    if "plugins" not in given:
        reg, there = plugins.current(), profiles.find(a.profile).plugins if a.profile else []
        for n, p in reg.installed.items():
            if n not in [*reg.on, *there] and place.CODE in p.folder.parents and not p.elsewhere() and yes(f"Switch on {p.title}? {p.about}", False):
                a.plugins.append(n)
    return a


def start_command():
    mine = place.CODE / ("bin/aglow.cmd" if machine.WINDOWS else "bin/aglow")
    found = shutil.which("aglow")
    return "aglow" if found and Path(found).resolve() == mine.resolve() else str(mine.with_suffix("")) if machine.WINDOWS else nice(mine)


def main(argv=None, opens=False):
    """opens: the dashboard starts afterwards (first start of `aglow`)."""
    ap = argparse.ArgumentParser(prog="aglow setup", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--yes", action="store_true", help="no questions")
    ap.add_argument("--show", action="store_true", help="only show what would be made")
    ap.add_argument("--folder", help="where your notes live (standard: ~/aglow-notes)")
    ap.add_argument("--profile", metavar="TYPE", help="a ready-made type: " + ", ".join(profiles.installed()[0]))
    ap.add_argument("--goal", help="what you work towards")
    ap.add_argument("--date", help="the day of the goal, like 2027-03-14")
    ap.add_argument("--notes", metavar="FOLDER", help="a folder of notes you have already; Aglow only reads it")
    ap.add_argument("--private", metavar="NAME", action="append", default=[], help="a folder in it that nobody may read (can be repeated)")
    ap.add_argument("--plugin", metavar="NAME", action="append", default=[], help="switch this plugin on (can be repeated)")
    o, made = ap.parse_args(argv), False
    try:
        if o.date and not o.goal:
            raise Stop("--date needs --goal")
        if o.private and not o.notes:
            raise Stop("--private needs --notes")
        a = Answers(folder=notes_folder(o.folder) if o.folder else None, goal=goal_of(o.goal) if o.goal is not None else None,
                    day=day_of(o.date) if o.date else None, notes=o.notes, private=o.private, plugins=o.plugin, profile=type_of(o.profile) if o.profile else None)
        talk = not (o.yes or o.show)
        if talk and not sys.stdin.isatty():
            raise Stop("there is nobody to ask here: use --yes, or --show to see what would be made")
        if talk:
            given = {k for k, v in (("folder", o.folder), ("profile", o.profile), ("goal", o.goal), ("notes", o.notes), ("plugins", o.plugin)) if v}
            interview(a, given)
        steps, by_hand = make_plan(a)
        if not steps:
            print("\nEverything is there already, nothing to make.")
        else:
            print(f"\nThis {'would' if o.show else 'will'} be made:\n{show(steps)}\nNothing else is changed.")
        if steps and not o.show:
            if talk and not yes("Make it?", True):
                raise Stop("nothing was changed. `aglow setup` starts again")
            made = True
            make(steps)
            print("\nDone.")
        if by_hand:
            print("\nFor you to do:\n" + "\n".join(f"  - {x}" for x in by_hand))
        if not o.show:
            print(("" if opens else f"\nStart Aglow:  {start_command()}\n")
                  + "The local AI is optional. What it needs: " + start_command() + " ai\nWhat works and what is missing: " + start_command() + " doctor")
            if opens:
                input("\nEnter opens Aglow. ")
    except Stop as e:
        print(f"aglow setup: {e}", file=sys.stderr)
        return 1
    except (KeyboardInterrupt, EOFError):
        print("\naglow setup: stopped" + ("" if made else ", nothing was changed"), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
