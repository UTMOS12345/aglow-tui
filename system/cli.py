#!/usr/bin/env python3
"""The commands aglow, qwen and j: which word starts which program. The small starters in bin/ (one for Linux, one .cmd for Windows) call this file."""

import subprocess
import sys
from pathlib import Path

SYSTEM = Path(__file__).resolve().parent
sys.path.insert(0, str(SYSTEM))
import machine  # noqa: E402

AGLOW = {                       # word: (program, words before his own ones)
    "setup": ("firstrun.py",), "profile": ("profiles.py",), "ai": ("ai.py",), "doctor": ("doctor.py",), "search": ("embed.py",),
    "ask": ("assistant.py",), "do": ("assistant.py", "--do"), "work": ("work.py",), "review": ("memory.py",), "index": ("embed.py", "--index"),
    "links": ("links.py",), "calendar": ("ics.py",), "plugin": ("plugins.py",)}
QWEN = {"work": ("worker.py", "new"), "jobs": ("worker.py", "list"), "job": ("worker.py", "show"), "night": ("night.py",)}
HELP = """  aglow                open the dashboard (the first time: setup)
  aglow setup          make the folders and settings that are missing
  aglow profile        types of Aglow: minimal, student, ib, maker, full
  aglow ai             the local AI: what is there, what is missing, which model
  aglow doctor         what works, what is missing
  aglow search WORDS   search in all your notes
  aglow ask QUESTION   ask the agent about your notes (reads only)
  aglow do REQUEST     let the agent do something (asks before big changes)
  aglow work …         work log: start, done, part, no, note, must, late, undo
  aglow review …       cards: status, add, check, remind, timer on|off
  aglow index          read changed notes into the search index
  aglow links          [[links]] that lead nowhere
  aglow calendar       your deadlines as a calendar file (.ics)
  aglow plugin …       list, on, off, new: parts of Aglow and folders of notes"""
WITH_TEXTUAL = ("tui.py", "firstrun.py")        # these need the packages; on Linux all others run with the Python of the system


def command(name, words):
    """(program, its words) for what he typed."""
    first, rest = (words[0], words[1:]) if words else ("", [])
    if name == "j":
        if first in ("", "home", "today", "daily", "-h", "--help"):
            return "aglow.py", words or ["today"]
        return "aglow.py", ["capture", " ".join(words)]
    if name == "qwen":
        file, *before = QWEN.get(first) or ("qwen.py",)
        return file, [*before, *(rest if first in QWEN else words)]
    if first in AGLOW:
        file, *before = AGLOW[first]
        return file, [*before, *rest]
    return ("plugins.py", ["run", *words]) if words else ("tui.py", [])          # a word of a plugin, like convert


def line(file, words):
    """The whole command. On Windows this program itself was started by uv, so its Python has the packages."""
    if not machine.WINDOWS and file in WITH_TEXTUAL:
        return ["uv", "run", "--quiet", "--project", str(SYSTEM.parent), "python", *(["-I"] if file != "tui.py" else []), str(SYSTEM / file), *words]
    return machine.python(SYSTEM / file, *words)


def main(name, *words):
    if name == "aglow" and words[:1] in (("help",), ("-h",), ("--help",)):
        print(HELP, flush=True)
        subprocess.run(machine.python(SYSTEM / "plugins.py", "commands"))
        print("  j TEXT · qwen …      quick note into the inbox · the local AI (qwen help)")
        return
    file, words = command(name, list(words))
    try:
        machine.become(line(file, words))
    except FileNotFoundError:
        sys.exit("uv is not installed. Aglow needs it: https://docs.astral.sh/uv/")


if __name__ == "__main__":
    main(*(sys.argv[1:] or ["aglow"]))
